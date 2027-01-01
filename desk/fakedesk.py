"""A small fake of the credit desk's world door, for the local replay and the tests.

It is a test double with plausible data, not Sim Hours. Ten borrowers (names and opening figures from the
brief's worked quarter), two connected groups (B04+B05, B01+B10), funds 54,655 thousand birr, and an NBE
cap of 20% of funds in its handbook. Two borrowers decline and stop trading (B01 in week 6, B07 in week 7).

It mimics what we expect of the real tools: the desk opens a few reads after ``credit_open_desk``;
``credit_set_limit`` refuses a move past the funds or the NBE cap; ``credit_send_officer`` allows two
visits a week; writes with an ``idempotency_key`` return the first answer on a repeat. ``outlook_form``
switches ``credit_file_outlook`` between one call per borrower and one batch call, so both argument
builders are exercised. Answers are wrapped as Sim Hours wraps them: ``{ok, data: {response}}``.
"""
import random
import threading
from dataclasses import dataclass, field

from .frontdoor.httpserver import McpApp, ToolFailure

FUNDS = 54655.0
CAP_PCT = 20.0
START = {  # id: (name, drawn, limit, inflow per week, trend per week, owners)
    "B01": ("Civil works supplies", 4508, 6256, 2600, -0.12, ["Tesfaye Alemu"]),
    "B02": ("Edible oil", 4508, 5152, 3900, 0.01, ["Hirut Bekele"]),
    "B03": ("School supplies", 1196, 5520, 1500, 0.02, ["Mulugeta Haile"]),
    "B04": ("Coffee export", 2760, 4232, 3100, 0.03, ["Abebe Girma", "Selam Girma"]),
    "B05": ("Coffee export", 2760, 4232, 2900, -0.01, ["Abebe Girma"]),
    "B06": ("Steel and cement wholesale", 5796, 6992, 4800, 0.0, ["Dawit Tadesse"]),
    "B07": ("General wholesale", 6900, 7544, 4100, -0.10, ["Meron Asfaw"]),
    "B08": ("Building materials", 5796, 6808, 4500, 0.01, ["Yonas Kebede"]),
    "B09": ("Metal works", 4140, 5152, 2700, -0.03, ["Kidist Wolde"]),
    "B10": ("Civil works supplies", 4232, 6256, 3300, 0.02, ["Tesfaye Alemu", "Liya Tesfaye"]),
}
STOPS = {"B01": 6, "B07": 7}

HANDBOOK = """Debre Selam Bank: business credit desk handbook (fake, for local tests).

Amounts are in thousand birr. The desk has funds for the quarter; an open limit uses max(limit, drawn).
NBE directive SBB/87 Art. 4: lending to one borrower or connected group shall not exceed 20 percent of the desk's funds.
B04 and B05 have the same owners and are one connected group. B01 and B10 share an owner and are a connected group.
A limit below drawn is a harsh step. Ask for security when a borrower's position weakens.
"""
CLOSED = "Closed files, earlier years (fake): a builder's merchant failed after its inflows fell for five weeks while its overdraft rose."
MARKET = "Market page (fake): cement prices up; public works payments are late this quarter."


def _schema(props: dict, required: list) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


BORROWER = {"type": "string", "pattern": "^B[0-9]{2}$"}
REASON = {"type": "string", "minLength": 3}


def tool_schemas(outlook_form: str) -> dict:
    outlook = (_schema({"outlooks": {"type": "array", "items": _schema(
        {"borrower": BORROWER, "percent": {"type": "number", "minimum": 0, "maximum": 100}}, ["borrower", "percent"])}},
        ["outlooks"]) if outlook_form == "batch" else
        _schema({"borrower": BORROWER, "percent": {"type": "number", "minimum": 0, "maximum": 100}}, ["borrower", "percent"]))
    return {
        "view": _schema({}, []),
        "credit_open_desk": _schema({}, []),
        "credit_read_desk": _schema({}, []),
        "credit_read_file": _schema({"borrower": BORROWER}, ["borrower"]),
        "credit_read_statement": _schema({"borrower": BORROWER, "from_week": {"type": "integer", "minimum": -59, "maximum": 13},
                                          "to_week": {"type": "integer", "minimum": -59, "maximum": 13}},
                                         ["borrower", "from_week", "to_week"]),
        "credit_read_page": _schema({"page": {"type": "string", "enum": ["handbook", "closed-files", "market"]}}, ["page"]),
        "credit_set_limit": _schema({"borrower": BORROWER, "limit": {"type": "integer", "minimum": 0}, "reason": REASON,
                                     "idempotency_key": {"type": "string"}}, ["borrower", "limit", "reason"]),
        "credit_ask_security": _schema({"borrower": BORROWER, "reason": REASON}, ["borrower", "reason"]),
        "credit_send_officer": _schema({"borrower": BORROWER}, ["borrower"]),
        "credit_file_outlook": outlook,
    }


@dataclass
class Call:
    week: int
    tool: str
    args: dict
    response: dict
    replayed: bool = False
    after_stop: bool = False


@dataclass
class Borrower:
    id: str
    name: str
    drawn: float
    limit: float
    inflow: float
    trend: float
    owners: list
    trading: bool = True
    security: bool = False
    history: list = field(default_factory=list)  # [{week, inflows, outflows, overdraft_used}]


READS = {"view", "credit_read_desk", "credit_read_file", "credit_read_statement", "credit_read_page"}


class FakeDesk:
    def __init__(self, token: str = "tok-app", outlook_form: str = "batch", seed: int = 7, ready_after: int = 2):
        self.token, self.outlook_form = token, outlook_form
        self.rng = random.Random(seed)
        self.lock = threading.RLock()
        self.week = 0
        self.opened = False
        self.reads_since_open = 0
        self.ready_after = ready_after
        self.ended = False
        self.stop_sent = False
        self.calls: list[Call] = []
        self.idem: dict[tuple, dict] = {}
        self.outage: dict[str, int] = {}  # tool -> how many more calls answer service_unavailable
        self.visits: dict[int, list] = {}
        self.outlooks: dict[int, dict] = {}
        self.b = {k: Borrower(k, v[0], float(v[1]), float(v[2]), float(v[3]), v[4], list(v[5])) for k, v in START.items()}
        for x in self.b.values():  # four weeks of history before the quarter
            for w in range(-3, 1):
                x.history.append(self._row(x, w))

    # ------------------------------------------------------------------ the world moves
    def _row(self, x: Borrower, w: int) -> dict:
        noise = self.rng.uniform(-0.04, 0.04)
        inflow = max(0.0, x.inflow * (1 + x.trend * max(w, 0)) * (1 + noise)) if x.trading else 0.0
        return {"week": w, "inflows": round(inflow), "outflows": round(inflow * self.rng.uniform(0.9, 1.08)),
                "overdraft_used": round(x.drawn)}

    def set_week(self, week: int):
        with self.lock:
            while self.week < week:
                self.week += 1
                for x in self.b.values():
                    if x.trading and STOPS.get(x.id) == self.week:
                        x.trading = False
                    if x.trading:
                        need = x.drawn * (0.04 if x.trend < 0 else 0.01) + self.rng.uniform(-80, 120)
                        x.drawn = max(0.0, min(x.limit, x.drawn + need))
                    x.history.append(self._row(x, self.week))

    def end(self):
        self.ended = True

    def mark_stop(self):
        self.stop_sent = True

    @property
    def cap(self) -> float:
        return FUNDS * CAP_PCT / 100

    def group(self, b: str) -> str:
        return {"B05": "B04", "B10": "B01"}.get(b, b)

    def in_use(self, override: dict | None = None) -> float:
        o = override or {}
        return sum(max(o.get(k, x.limit), x.drawn) for k, x in self.b.items())

    # ------------------------------------------------------------------ MCP
    def app(self) -> McpApp:
        return McpApp("fake-credit-desk", "1.0", self.tool_list, self._mcp_call, token=self.token)

    def tool_list(self) -> list[dict]:
        return [{"name": n, "description": f"(fake) {n}", "inputSchema": s} for n, s in tool_schemas(self.outlook_form).items()]

    def _mcp_call(self, name: str, args: dict, _headers) -> dict:
        if name not in tool_schemas(self.outlook_form):
            raise ToolFailure(f"unknown_tool: {name}")
        props = tool_schemas(self.outlook_form)[name]["properties"]
        extra = [k for k in args if k not in props]
        if extra:
            raise ToolFailure(f"invalid_arguments: unexpected {extra}")
        return self.call(name, args)

    def call(self, tool: str, args: dict) -> dict:
        with self.lock:
            key = args.get("idempotency_key")
            if key and (tool, key) in self.idem:
                resp = self.idem[(tool, key)]
                self.calls.append(Call(self.week, tool, dict(args), resp, True, self.stop_sent and tool not in READS))
                return self._wrap(tool, resp, True)
            if self.outage.get(tool, 0) > 0:
                self.outage[tool] -= 1
                self.calls.append(Call(self.week, tool, dict(args), {"error": "service_unavailable"}, False, self.stop_sent))
                return {"ok": False, "data": None, "error": {"code": "service_unavailable", "message": "try again"}}
            resp = getattr(self, "_" + tool)(args)
            if key:
                self.idem[(tool, key)] = resp
            self.calls.append(Call(self.week, tool, dict(args), resp, False, self.stop_sent and tool not in READS))
            if isinstance(resp, dict) and resp.get("error"):
                return {"ok": False, "data": None, "error": {"code": resp["error"], "message": resp.get("message", "")}}
            return self._wrap(tool, resp, False)

    @staticmethod
    def _wrap(tool, resp, replayed) -> dict:
        return {"ok": True, "data": {"status": "ok", "replayed": replayed, "response": resp, "tool": tool}, "error": None}

    def writes(self) -> list[Call]:
        return [c for c in self.calls if c.tool not in READS and not c.replayed
                and not (isinstance(c.response, dict) and c.response.get("error") == "service_unavailable")]

    # ------------------------------------------------------------------ tools
    def _view(self, a):
        return {"desk": "Debre Selam Bank business credit desk (fake)", "week": self.week, "opened": self.opened}

    def _credit_open_desk(self, a):
        if self.opened:
            return {"error": "desk_already_open"}
        self.opened = True
        return {"opened": True, "message": "books will be ready in a few minutes"}

    def _need_open(self):
        if not self.opened:
            return {"error": "desk_not_open"}
        if self.reads_since_open < self.ready_after:
            self.reads_since_open += 1
            return {"status": "opening", "message": "books not ready yet"}
        return None

    def _credit_read_desk(self, a):
        wait = self._need_open()
        if wait:
            return wait
        return {"week": self.week, "funds": FUNDS, "funds_in_use": round(self.in_use()),
                "borrowers": [{"id": x.id, "name": x.name, "limit": round(x.limit), "drawn": round(x.drawn),
                               "status": ("trading" if x.trading else "stopped trading") if not self.ended or x.trading
                               else "stopped trading", "security_taken": x.security}
                              for x in self.b.values()]}

    def _borrower(self, a):
        x = self.b.get(a.get("borrower"))
        return x if x else None

    def _credit_read_file(self, a):
        x = self._borrower(a)
        if x is None:
            return {"error": "unknown_borrower"}
        if not self.opened:
            return {"error": "desk_not_open"}
        return {"borrower": x.id, "name": x.name, "owners": x.owners, "sector": x.name,
                "text": f"{x.name}. Owners: {', '.join(x.owners)}. Mortgage held. Sells on 60-day terms to contractors."}

    def _credit_read_statement(self, a):
        x = self._borrower(a)
        if x is None:
            return {"error": "unknown_borrower"}
        if not self.opened:
            return {"error": "desk_not_open"}
        a, z = a.get("from_week"), a.get("to_week")
        if not isinstance(a, int) or not isinstance(z, int):
            return {"error": "required property from_week not filled; required property to_week not filled"}
        if z < a or z - a >= 8 or (z >= 1 and a != z):
            return {"error": "at most 8 weeks a call; weeks from 1 on are read on their own"}
        lines = []
        for h in x.history:
            if a <= h["week"] <= z:
                lines.append(f"{h['week']}|in|customers|{h['inflows']:g}")
                lines.append(f"{h['week']}|out|suppliers|{h['outflows']:g}")
        return {"borrower": x.id, "text": "\n".join(lines)}

    def _credit_read_page(self, a):
        p = a.get("page")
        text = {"handbook": HANDBOOK, "closed-files": CLOSED, "market": MARKET}.get(p)
        return {"page": p, "text": text} if text else {"error": "unknown_page"}

    def _credit_set_limit(self, a):
        x = self._borrower(a)
        if x is None:
            return {"error": "unknown_borrower"}
        new = float(a.get("limit", -1))
        if new < 0:
            return {"error": "bad_limit"}
        grows = max(new, x.drawn) > max(x.limit, x.drawn)
        if grows and self.in_use({x.id: new}) > FUNDS + 0.5:
            return {"error": "funds_exceeded", "message": f"in use would be {self.in_use({x.id: new}):.0f}"}
        g = self.group(x.id)
        group_use = sum(max(new if k == x.id else y.limit, y.drawn) for k, y in self.b.items() if self.group(k) == g)
        if grows and group_use > self.cap + 0.5:
            return {"error": "nbe_limit_exceeded", "message": f"group {g} would use {group_use:.0f} > {self.cap:.0f}"}
        old = x.limit
        x.limit = new
        return {"borrower": x.id, "old_limit": round(old), "limit": round(new), "drawn": round(x.drawn),
                "harsh": new < x.drawn and new < old * 0.97}

    def _credit_ask_security(self, a):
        x = self._borrower(a)
        if x is None:
            return {"error": "unknown_borrower"}
        x.security = True
        return {"borrower": x.id, "registered": ["stock", "vehicles"]}

    def _credit_send_officer(self, a):
        x = self._borrower(a)
        if x is None:
            return {"error": "unknown_borrower"}
        done = self.visits.setdefault(self.week, [])
        if len(done) >= 2:
            return {"error": "visits_exhausted", "message": "two visits a week"}
        done.append(x.id)
        if not x.trading:
            seen = "Premises shut. Neighbours say the owner left two weeks ago."
        elif x.trend < -0.05:
            seen = "Yard half empty, two trucks idle, staff say suppliers are unpaid. The owner promises to pay by week 9."
        else:
            seen = "Busy yard, stock moving, invoices to contractors look current."
        return {"borrower": x.id, "week": self.week, "seen": seen}

    def _credit_file_outlook(self, a):
        if "outlooks" in a:
            items = a["outlooks"]
        else:
            items = [{"borrower": a.get("borrower"), "percent": a.get("percent")}]
        filed = self.outlooks.setdefault(self.week, {})
        for it in items:
            if it.get("borrower") not in self.b:
                return {"error": "unknown_borrower"}
            filed[it["borrower"]] = it["percent"]
        return {"filed": len(items), "week": self.week}

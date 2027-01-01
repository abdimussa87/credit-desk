"""Account statements: read them in the ranges the desk accepts, and sum them up for the judgement layer.

The desk's ``credit_read_statement`` needs ``from_week`` and ``to_week``, gives at most 8 weeks a call,
starts history at week -59, and reads weeks from 1 on "on their own" (one call per week). Rows come as
``week|in or out|counterparty|amount``.

Rows are kept in ``runs/<run>/accounts/<B>.json`` so a restarted process keeps what it read.
"""
import json
import re
from collections import defaultdict

from . import parse

HISTORY_FROM = -23   # six months back is enough to see a trend or a new habit
CHUNK = 8


def ranges(week: int, have: set[int]) -> list[tuple[int, int]]:
    """The (from, to) calls still needed in ``week``: history in chunks of 8, then each closed week alone."""
    out = []
    hist = [w for w in range(HISTORY_FROM, 1) if w not in have]
    while hist:
        a = hist[0]
        b = min(a + CHUNK - 1, 0)
        out.append((a, b))
        hist = [w for w in hist if w > b]
    for w in range(1, week + 1):
        if w not in have:
            out.append((w, w))
    return out


_LINE = re.compile(r"^\s*(-?\d+)\s*\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|\s*(-?[\d.,]+)\s*$")


def rows_of(resp) -> list[dict]:
    """Every account row in a statement answer, from text lines or from row objects."""
    out = []
    for _, v in parse.walk(resp):
        if isinstance(v, str) and "|" in v:
            for line in v.splitlines():
                m = _LINE.match(line)
                if m:
                    out.append({"week": int(m.group(1)), "dir": _dir(m.group(2)), "who": m.group(3),
                                "amount": parse.num(m.group(4)) or 0.0})
        elif isinstance(v, dict) and "week" in v and any(k in v for k in ("amount", "value")):
            d = v.get("dir") or v.get("direction") or v.get("in_or_out") or v.get("type") or ""
            out.append({"week": int(parse.num(v["week"]) or 0), "dir": _dir(str(d)),
                        "who": str(v.get("counterparty") or v.get("who") or v.get("party") or ""),
                        "amount": parse.num(v.get("amount", v.get("value"))) or 0.0})
    return out


def _dir(s: str) -> str:
    s = s.strip().lower()
    return "in" if s.startswith("in") or s in ("credit", "cr") else "out"


def summary(rows: list[dict], week: int) -> dict:
    """What a credit officer looks at: weekly totals, the main counterparties, what is new this quarter,
    and the latest rows as they are."""
    if not rows:
        return {}
    by_week = defaultdict(lambda: {"in": 0.0, "out": 0.0})
    for r in rows:
        by_week[r["week"]][r["dir"]] += r["amount"]
    weeks = sorted(by_week)
    recent = [w for w in weeks if w >= week - 8]
    before = [r for r in rows if r["week"] <= 0]
    quarter = [r for r in rows if r["week"] >= 1]

    def top(rs, d, n=5):
        t = defaultdict(float)
        for r in rs:
            if r["dir"] == d:
                t[r["who"]] += r["amount"]
        return [[k, round(v)] for k, v in sorted(t.items(), key=lambda x: -x[1])[:n]]

    old_names = {(r["who"], r["dir"]) for r in before}
    new = sorted({f"{r['dir']} {r['who']}" for r in quarter if (r["who"], r["dir"]) not in old_names})
    # money in and out to the same counterparty in the same week, of about the same size
    pairs = defaultdict(lambda: {"in": 0.0, "out": 0.0})
    for r in rows:
        pairs[(r["week"], r["who"])][r["dir"]] += r["amount"]
    mirrored = sorted({who for (w, who), v in pairs.items()
                       if v["in"] > 0 and v["out"] > 0 and abs(v["in"] - v["out"]) <= 0.1 * max(v["in"], v["out"])})
    avg_before = {d: round(sum(by_week[w][d] for w in weeks if w <= 0) / max(1, len([w for w in weeks if w <= 0]))) for d in ("in", "out")}
    return {
        "weekly_in_out": {str(w): [round(by_week[w]["in"]), round(by_week[w]["out"])] for w in recent},
        "avg_week_before_quarter": avg_before,
        "top_in_before": top(before, "in"), "top_out_before": top(before, "out"),
        "top_in_quarter": top(quarter, "in"), "top_out_quarter": top(quarter, "out"),
        "new_this_quarter": new[:10],
        "same_sum_in_and_out": mirrored[:5],
        "latest_rows": [f"{r['week']}|{r['dir']}|{r['who']}|{r['amount']:g}" for r in rows if r["week"] >= max(1, week - 1)][-20:],
    }


class Accounts:
    """Reads and keeps each borrower's rows for one run."""

    def __init__(self, rec):
        self.rec = rec

    def _path(self, b):
        return self.rec.path("accounts", f"{b}.json")

    def load(self, b) -> dict:
        p = self._path(b)
        if p.exists():
            try:
                return json.loads(p.read_text())
            except ValueError:
                pass
        return {"weeks_read": [], "rows": []}

    def refresh(self, desk, b: str, week: int) -> tuple[dict, list[str]]:
        """Read what is missing up to ``week - 1`` (closed weeks) and, if the desk allows, ``week``.
        Returns (saved data, problems)."""
        data = self.load(b)
        have = set(data["weeks_read"])
        problems = []
        for a, z in ranges(week, have):
            st, resp = desk.read("credit_read_statement", {"borrower": b, "from_week": a, "to_week": z})
            if st != "ok" or (isinstance(resp, dict) and resp.get("error")):
                if a < week:  # the current week may simply not be open yet
                    problems.append(f"{a}..{z}: {st} {str(resp)[:160]}")
                continue
            got = [r for r in rows_of(resp) if a <= r["week"] <= z]
            data["rows"] = [r for r in data["rows"] if not a <= r["week"] <= z] + got
            if z < week:  # the current week can still grow: read it again next time
                have.update(range(a, z + 1))
        data["weeks_read"] = sorted(have)
        data["rows"].sort(key=lambda r: r["week"])
        self.rec.put_json(f"accounts/{b}.json", data)
        return data, problems

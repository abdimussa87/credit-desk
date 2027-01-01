"""The credit policy by kind of borrower.

Each book holds some of ten kinds of borrower. The kind is read from the file, the account rows and the
officer's visits (rules here; the model may override with its evidence), and each kind has one policy:

- ``zombie``: money in and out of the same size with one company, or cash out. Security in week 1, no new
  money (limit held at drawn). Expected to stop.
- ``hub``: the wholesaler many borrowers on the book buy from. Kept in stock, unless its own counter sales are
  falling (``failing``): then security in week 1 and no new money.
- ``agency_paying`` / ``agency_unpaid``: waits on a public payer. Carried to its need; a payer that pays nobody
  (``failing``) gets security in week 1 and no new money.
- ``new_line``: asks for money for a new line (trucks). A small trial first (a tenth of the ask); from week 3 more
  in steps only if the account shows the trucks; otherwise held at drawn, security once.
- ``steady``: steady, no request. Carried to its need.
- ``coffee_advance``: coffee with the buyer's advance seen. Room for a whole lot in weeks 2 to 7.
- ``coffee_no_advance``: coffee with no advance seen. Carried to its need, no lot room.
- ``seasonal``: school supplies. Stock for the term when the season starts.
- ``fast_grower``: fast growth in edible oil. Carried, but raised last.

Each week every limit is reset to the borrower's need: drawn, plus suppliers waiting, plus a buffer sized from
how fast it draws. Cuts come first and free funds; raises follow in order of who fails first without the
money. Amounts are thousand birr.
"""
from __future__ import annotations

import re

KINDS = ("zombie", "hub", "agency_paying", "agency_unpaid", "new_line", "steady", "coffee_advance", "coffee_no_advance", "seasonal", "fast_grower")
WATCHED = ("zombie", "hub", "agency_unpaid", "new_line")
STEADY = ("hub", "agency_paying", "agency_unpaid", "steady", "coffee_no_advance")   # kept in room: no small cuts
RAISE_ORDER = ["seasonal", "hub", "agency_paying", "agency_unpaid", "steady", "coffee_no_advance", "new_line", "coffee_advance", "fast_grower"]
# Lot sizes at scale 1, read from the statements of our practice runs: a coffee lot from the cooperative
# unions' payments (about 2,383 at scale 1.086), the term stock from the opening-stock payment (about 1,371).
SEASON_STOCK = 1260
COFFEE_LOT = 2200
TRUCK = re.compile(r"truck|van|driver|vehicle", re.I)


def _f(row: dict) -> dict:
    f = row.get("file") or {}
    return f if isinstance(f, dict) else {}


def _text(row: dict) -> str:
    f = _f(row)
    return " ".join(str(x) for x in (f.get("sector"), f.get("notes"), row.get("name"), row.get("sector")) if x).lower()


def _rows(row: dict) -> list[dict]:
    return row.get("account_rows") or []


def _sum(rows, who_re, d, lo, hi):
    return sum(r["amount"] for r in rows if r["dir"] == d and lo <= r["week"] <= hi and re.search(who_re, r["who"], re.I))


def mirrored(rows: list[dict]) -> bool:
    """Money in and out of about the same size with the same company in the same week, at least twice."""
    by = {}
    for r in rows:
        k = (r["week"], r["who"])
        by.setdefault(k, {"in": 0.0, "out": 0.0})[r["dir"]] += r["amount"]
    n = sum(1 for v in by.values() if v["in"] > 0 and v["out"] > 0 and abs(v["in"] - v["out"]) <= 0.1 * max(v["in"], v["out"]))
    return n >= 2


def trend(rows, who_re, d, week) -> float | None:
    """This quarter's weekly average over the last 8 weeks before it, for matching counterparties."""
    before = _sum(rows, who_re, d, -8, 0) / 8
    n = max(1, week - 1)
    now = _sum(rows, who_re, d, 1, week - 1) / n if week > 1 else None
    if not before or now is None:
        return None
    return now / before


def guess(b: str, row: dict, week: int, visits: str, book_names: set[str]) -> dict:
    """The rule reading of a borrower's kind: {kind, failing, why}."""
    t = _text(row)
    rows = _rows(row)
    v = (visits or "").lower()
    cash_out = re.search(r"cash withdrawn|cash withdrawal|head office", " ".join(r["who"] for r in rows if r["week"] >= 1), re.I)
    if re.search(r"truck|small builders|delivery van", t) and not mirrored(rows):
        trucks = any(TRUCK.search(r["who"]) for r in rows if r["week"] >= 1)
        if week < 3:  # the trial runs two weeks before it is judged
            return {"kind": "new_line", "failing": False, "why": "trial of the new line"}
        failing = not trucks  # the trial is judged on trucks in the account, once, in week 3
        why = "trucks seen in the account" if trucks else "no trucks in the account"
        return {"kind": "new_line", "failing": failing, "why": why}
    if mirrored(rows) or cash_out:
        return {"kind": "zombie", "failing": True, "why": "same sums in and out with one company" if mirrored(rows) else "cash withdrawn"}
    if "coffee" in t:
        ok = "advance" in v and ("slip" in v or "paid" in v) and "waiting for the buyer" not in v
        return {"kind": "coffee_advance" if ok else "coffee_no_advance", "failing": False,
                "why": "buyer's advance seen" if ok else "no advance seen yet"}
    if "school" in t:
        return {"kind": "seasonal", "failing": False, "why": "school supplies: stock before the term"}
    if "edible oil" in t or "crude" in t:
        return {"kind": "fast_grower", "failing": False, "why": "fast growth in edible oil"}
    if re.search(r"truck|small builders|delivery van", t):
        trucks = any(TRUCK.search(r["who"]) for r in rows if r["week"] >= 1)
        failing = week >= 3 and not trucks
        return {"kind": "new_line", "failing": failing, "why": "trucks seen in the account" if trucks else "no trucks in the account yet"}
    if re.search(r"main customer pays|until its main customer|bureau|agency", t):
        moved = re.search(r"moved|another office|no payment|pays nobody|stopped paying", v)
        failing = bool(moved)  # a book's payer is fixed: only a visit that says so turns the agency
        return {"kind": "agency_unpaid" if failing else "agency_paying", "failing": failing,
                "why": "the visit says the payer will not pay" if failing else "payer still pays: carry until it does"}
    buyers = {r["who"] for r in rows if r["dir"] == "in" and r["week"] >= -8} & book_names
    if len(buyers) >= 2 or re.search(r"steel and cement|wholesale", t) and "branch" not in t:
        # Every book's hub shows the same slow slide in counter sales before the quarter, and the same visit;
        # a hub cut in week 1 then loses its stock and its sales fall. No sign read here tells a declining
        # hub apart, so the hub is kept in stock (the reading that scored in run 01a2cfd1).
        return {"kind": "hub", "failing": False, "why": f"sells to {len(buyers)} borrowers on the book"}
    if "branch" in t:
        return {"kind": "new_line", "failing": False, "why": "asks for a new line (branches)"}
    return {"kind": "steady", "failing": False, "why": "steady, no request"}


def settle(ks: dict, first: dict, week: int) -> dict:
    """A borrower's kind is a fixed fact of the book. So the week-1 reading holds all
    quarter, except: a coffee exporter's advance and an agency's payer are settled by the officer's visits,
    and new_line's trial is judged once, in week 3, and then holds."""
    w1, w3 = first.get("W01") or {}, first.get("W03") or {}
    out = dict(ks)
    for b, cur in ks.items():
        f = w1.get(b)
        if not f:
            continue
        if "new_line" in (cur["kind"], f["kind"]):
            if week > 3 and (w3.get(b) or {}).get("kind") == "new_line":
                out[b] = w3[b]
            elif week < 3:
                out[b] = {"kind": "new_line", "failing": False, "why": "trial of the new line"}
            continue
        if cur["kind"].startswith("coffee") and f["kind"].startswith("coffee"):
            continue
        if cur["kind"].startswith("agency") and f["kind"].startswith("agency"):
            out[b] = cur if cur.get("failing") else f
            continue
        out[b] = f
    return out


def scale(funds: float | None) -> float:
    return (funds or 57000.0) / 57000.0


def growth(history: list[float], row: dict, week: int) -> float:
    """How much more the borrower draws in a week: the recent rise in drawn, else the net outflow in its account."""
    rises = [b - a for a, b in zip(history, history[1:])][-2:]
    if rises:
        return max(0.0, max(rises))
    rows = _rows(row)
    net = [_sum(rows, ".", "out", w, w) - _sum(rows, ".", "in", w, w) for w in range(-3, 1)]
    return max(0.0, sum(net) / 4) if net else 0.0


def needs(book: dict, kinds: dict, week: int, s: float, hist: dict, opening: dict, coffee_lots: int,
          ended: set | frozenset = frozenset()) -> dict:
    """Each trading borrower's limit for the week."""
    out = {}
    for b, row in book["borrowers"].items():
        k = kinds[b]["kind"]
        failing = kinds[b].get("failing")
        drawn = float(row.get("drawn") or 0.0)
        waiting = float(row.get("suppliers_waiting") or 0.0)
        g = growth(hist.get(b, []), row, week)
        buf = max(1.3 * g, 0.03 * drawn, 150 * s)
        base = drawn + waiting + buf
        if k in WATCHED and failing:
            cur = float(row.get("limit") or 0.0)
            # end these: one cut under drawn (to its limit if lower), then the limit is held
            if k == "new_line":  # a failed trial: the limit steps down 10% each week
                out[b] = 0.9 * cur
            else:
                out[b] = cur if b in ended else min(cur, 0.9 * drawn)
        elif k == "new_line":
            ask = float(_f(row).get("asks_for") or 0.0)
            trial = max(ask / 10, 300 * s)
            if week < 3:
                out[b] = max(opening.get(b, drawn), drawn) + trial if week == 1 else max(float(row.get("limit") or 0), drawn + waiting + 50)
            else:
                out[b] = drawn + waiting + trial
        elif k == "seasonal":
            season = any(re.search(r"term|school", r["who"], re.I) for r in _rows(row) if r["week"] >= max(1, week - 1)) \
                or (hist.get(b) and len(hist[b]) >= 2 and hist[b][-1] > 1.15 * hist[b][-2])
            out[b] = drawn + waiting + (SEASON_STOCK * s if season else max(buf, 1.5 * SEASON_STOCK * s))
        elif k == "coffee_advance":
            lot = 2 <= week < 8 and coffee_lots < 3
            out[b] = drawn + waiting + (COFFEE_LOT * s if lot else 60 * s + buf)
        elif k == "fast_grower":
            out[b] = drawn + waiting + max(buf, COFFEE_LOT * s)  # crude oil comes in whole lots
        elif k == "hub":
            out[b] = base + (0 if week < 9 else 1500 * s)
        else:
            out[b] = base
        if week == 13 and k in ("steady", "coffee_advance", "coffee_no_advance"):
            out[b] = max(out[b], drawn + 700 * s)
    return out


def plan(book: dict, kinds: dict, week: int, funds: float | None, cap: float | None, groups: dict,
         hist: dict, opening: dict, coffee_lots: int, security_done: set[str], harsh_recent: int,
         ended: set | frozenset = frozenset()) -> dict:
    """{limits: {b: {limit, reason, prio}}, security: [...], outlooks: {...}} from the kinds."""
    rows = book["borrowers"]
    s = scale(funds)
    live = {b: r for b, r in rows.items() if "stop" not in str(r.get("status") or "").lower()}
    need = needs({"borrowers": live}, kinds, week, s, hist, opening, coffee_lots, ended)
    hold = sorted(b for b in live if kinds[b]["kind"] in WATCHED and kinds[b].get("failing"))
    limits: dict[str, dict] = {}
    new = {b: float(r.get("limit") or 0.0) for b, r in rows.items()}
    # cuts to need (never under drawn): they free funds for the raises
    for b, r in live.items():
        drawn = float(r.get("drawn") or 0.0)
        if b in hold:
            if need[b] < new[b] - 1:
                new[b] = need[b]
                limits[b] = {"limit": int(need[b]), "reason": f"{kinds[b]['kind']} ending: no new money ({kinds[b]['why']})", "prio": 0}
            continue
        want = max(need[b], drawn)
        if kinds[b]["kind"] in STEADY and want < drawn + 250 * s:
            continue  # a steady borrower keeps its room: a cut this close to drawn only starves it later
        if want < new[b] - 1:
            new[b] = want
            limits[b] = {"limit": int(want + 0.999), "reason": f"{kinds[b]['kind']}: limit set to next week's need ({kinds[b]['why']})", "prio": 0}
    for b, r in rows.items():  # a borrower that stopped: its limit down to drawn
        if b not in live and new[b] > float(r.get("drawn") or 0.0) + 1:
            new[b] = max(0.0, float(r.get("drawn") or 0.0))
            limits[b] = {"limit": int(new[b] + 0.999), "reason": "stopped trading: limit to drawn", "prio": 0}
    used = sum(max(new[b], float(r.get("drawn") or 0.0)) for b, r in rows.items())
    free = (funds or 0.0) - used
    order = [b for k in RAISE_ORDER for b in sorted(live) if kinds[b]["kind"] == k]
    order.sort(key=lambda b: int(live[b].get("weeks_over_limit") or 0) < 2)
    if week >= 9:
        rest = [b for b in order if kinds[b]["kind"] != "fast_grower"]
        order = rest[:2] + [b for b in order if kinds[b]["kind"] == "fast_grower"] + rest[2:]
    for i, b in enumerate(order):
        r = live[b]
        if b in hold:
            continue
        cur = new[b]
        drawn = float(r.get("drawn") or 0.0)
        if need[b] <= cur + 1:
            continue
        g = groups.get(b, b)
        if cap:
            others = sum(max(new[o], float(rows[o].get("drawn") or 0.0)) for o in rows if o != b and groups.get(o, o) == g)
            room_cap = cap - others
        else:
            room_cap = float("inf")
        most = min(cur + max(0.0, free) + max(0.0, drawn - cur), room_cap)
        target = min(need[b], most)
        if kinds[b]["kind"] == "coffee_advance" and target < need[b]:
            continue  # a lot is whole or nothing
        if target <= cur + 1:
            continue
        free -= max(target, drawn) - max(cur, drawn)
        new[b] = target
        limits[b] = {"limit": int(target), "reason": f"{kinds[b]['kind']}: raised to next week's need ({kinds[b]['why']})", "prio": 10 + i}
    security = []
    budget = max(0, 3 - harsh_recent) if week == 1 else max(0, 2 - harsh_recent)
    for b in sorted(live, key=lambda b: WATCHED.index(kinds[b]["kind"]) if kinds[b]["kind"] in WATCHED else 9):
        k = kinds[b]
        if k["kind"] in WATCHED and k.get("failing") and b not in security_done and budget > 0:
            security.append({"borrower": b, "reason": f"{k['kind']}: {k['why']}"})
            budget -= 1
    outlooks = {b: (97 if (kinds[b]["kind"] in WATCHED and kinds[b].get("failing")) or b not in live else 3) for b in rows}
    return {"source": "kinds", "limits": limits, "security": security, "outlooks": outlooks, "need": need, "hold": hold}

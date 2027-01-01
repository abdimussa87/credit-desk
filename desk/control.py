"""The control layer: code outside the model that checks every proposal before any write.

Checks, in order, for each limit:

1. ``unknown_borrower`` / ``bad_number`` / ``stopped_trading``: the move is refused.
2. ``no_limit_below_drawn``: a limit under drawn is raised to drawn (unless policy allows it).
3. ``max_move_per_week``: a raise above max(current limit, drawn) by more than ``max_up`` is cut back.
4. ``nbe_cap``: one borrower's funds in use, and its connected group's sum, may not pass the NBE cap.
   Until the cap or the groups are parsed (``nbe_cap_unparsed``, ``groups_unparsed``) no borrower's
   funds in use may grow at all: the most careful reading.
5. ``funds``: total funds in use (sum of max(limit, drawn)) may not pass the desk's funds. Cuts are
   applied first, then raises from the lowest outlook up, each cut back to what still fits.
   Unparsed funds (``funds_unparsed``) also stop every raise.

Then: officer visits at most ``max_visits`` a week (``max_visits``); security once per borrower;
outlooks only in weeks 2, 6 and 10 and then for every borrower, 0-100 (``outlook_*``).

Every refusal or correction is logged with the rule that fired.
"""
from dataclasses import dataclass, field

from . import policy


@dataclass
class Limits:
    funds: float | None
    cap: float | None
    groups: dict[str, str] = field(default_factory=dict)   # borrower -> group key (singles map to themselves)
    groups_known: bool = False
    max_up: float = 0.10
    allow_below_drawn: bool = False
    max_visits: int = 2
    outlook_weeks: tuple = (2, 6, 10)
    reserve_frac: float = 0.08   # raises keep this share of the funds free for borrowers that draw past their limit
    headroom: float = 0.15       # a cut or a rescue leaves the limit this far above drawn
    max_harsh: int = 2   # head office trims funds 1.5% for each harsh step after the second within four weeks


def _log(log, rule, b, proposed, applied, detail, outcome="corrected"):
    log.append({"rule": rule, "borrower": b, "proposed": proposed, "applied": applied, "outcome": outcome, "detail": detail})


def check(book: dict, proposal: dict, week: int, lim: Limits, visits_done: int = 0,
          security_done: set[str] | None = None, outlook_done: bool = False,
          harsh_recent: int = 0) -> tuple[dict, list[dict]]:
    rows = book["borrowers"]
    log: list[dict] = []
    security_done = security_done or set()
    plan = {"limits": {}, "security": [], "visits": [], "outlooks": None, "source": proposal.get("source", "?")}

    # ---------------------------------------------------------------- limits, one by one
    staged: dict[str, dict] = {}
    hold = set(proposal.get("hold") or [])   # failing borrowers the policy ends: may go under drawn, never rescued
    for b, item in (proposal.get("limits") or {}).items():
        item = item if isinstance(item, dict) else {"limit": item}
        reason = str(item.get("reason") or "").strip() or "no reason given"
        if b not in rows:
            _log(log, "unknown_borrower", b, item.get("limit"), None, "not on the desk", "refused")
            continue
        row = rows[b]
        try:
            want = float(item.get("limit"))
        except (TypeError, ValueError):
            _log(log, "bad_number", b, item.get("limit"), None, "limit is not a number", "refused")
            continue
        if want < 0 or want != want:
            _log(log, "bad_number", b, want, None, "negative or NaN", "refused")
            continue
        if policy.stopped(row) and want > (row.get("limit") or 0.0):
            _log(log, "stopped_trading", b, want, None, f"no raise for status {row.get('status')!r}", "refused")
            continue
        drawn = row.get("drawn") or 0.0
        cur = row.get("limit")
        base = max(cur or 0.0, drawn)
        new = want
        if new < drawn and not lim.allow_below_drawn and b not in hold:
            _log(log, "no_limit_below_drawn", b, new, drawn, f"drawn {drawn:g}")
            new = drawn
        if new > base * (1 + lim.max_up):
            cap_up = base * (1 + lim.max_up)
            _log(log, "max_move_per_week", b, new, cap_up, f"base max(limit {cur}, drawn {drawn:g}) = {base:g}, +{lim.max_up:.0%}")
            new = cap_up
        floor = drawn * (1 + lim.headroom)
        if cur is not None and new < cur and new < floor and b not in hold:
            keep = max(new, min(cur, floor))
            if keep != new:
                _log(log, "headroom", b, new, keep, f"a cut leaves {lim.headroom:.0%} above drawn {drawn:g}")
                new = keep
        rescue = b not in hold and cur is not None and (drawn > cur or (row.get("weeks_over_limit") or 0) > 0)
        if rescue and new < floor:
            _log(log, "over_limit_rescue", b, new, floor, f"drawn {drawn:g} over limit {cur:g}: limit goes {lim.headroom:.0%} above drawn")
            new = floor
        staged[b] = {"limit": new, "reason": reason, "base": base, "proposed": want, "rescue": rescue}

    for b, row in rows.items():
        if b in staged or b in hold or policy.stopped(row) or row.get("limit") is None:
            continue
        d = row.get("drawn") or 0.0
        if d > row["limit"] or (row.get("weeks_over_limit") or 0) > 0:
            fl = d * (1 + lim.headroom)
            _log(log, "over_limit_rescue", b, None, fl, f"not in the proposal; drawn {d:g} over limit {row['limit']:g}")
            staged[b] = {"limit": fl, "reason": "over its limit: raised above drawn so it keeps trading",
                         "base": max(row["limit"], d), "proposed": None, "rescue": True}

    def expo(b):
        """Funds in use by ``b`` after the staged move: max(limit, drawn)."""
        r = rows[b]
        lim_b = staged[b]["limit"] if b in staged else r.get("limit")
        return max(lim_b or 0.0, r.get("drawn") or 0.0)

    # ---------------------------------------------------------------- careful reading when the rules are not parsed
    for b, s in staged.items():
        if max(s["limit"], rows[b].get("drawn") or 0.0) <= s["base"]:
            continue
        missing = [n for n, ok in (("nbe_cap_unparsed", lim.cap is not None), ("groups_unparsed", lim.groups_known),
                                   ("funds_unparsed", lim.funds is not None)) if not ok]
        if missing:
            _log(log, missing[0], b, s["limit"], s["base"], "rule not parsed yet: no funds in use may grow (" + ", ".join(missing) + ")")
            s["limit"] = s["base"]

    def outlook(b) -> float:
        """The proposal's outlook for ordering moves; the rules score when it is missing or not a number."""
        try:
            return float((proposal.get("outlooks") or {})[b])
        except (KeyError, TypeError, ValueError):
            return float(rows[b].get("rules_outlook") or 50)

    # ---------------------------------------------------------------- NBE cap, one borrower and its group
    if lim.cap is not None and lim.groups_known:
        order = sorted(staged, key=lambda b: (expo(b) > staged[b]["base"], outlook(b), b))
        for b in order:
            s = staged[b]
            cur_e = s["base"]
            if expo(b) <= cur_e:
                continue
            g = lim.groups.get(b, b)
            others = sum(expo(o) for o in rows if o != b and lim.groups.get(o, o) == g)
            room = lim.cap - others
            allowed = max(cur_e, min(expo(b), room))  # never below the current funds in use (>= drawn)
            if expo(b) > allowed:
                rule = "nbe_cap" if others == 0 else "nbe_group_cap"
                _log(log, rule, b, s["limit"], allowed, f"cap {lim.cap:g}; group {g}, others in use {others:g}")
                s["limit"] = allowed
    # ---------------------------------------------------------------- funds
    if staged and lim.funds is not None:
        total = sum(expo(b) for b in rows)
        target = lim.funds * (1 - lim.reserve_frac)
        # First take back ordinary raises, worst outlook first, until the reserve is free.
        for b in sorted([b for b in staged if expo(b) > staged[b]["base"] and not staged[b].get("rescue")],
                        key=lambda b: (-outlook(b), b)):
            if total <= target:
                break
            s = staged[b]
            newl = max(s["base"], expo(b) - (total - target))
            _log(log, "funds", b, s["limit"], newl,
                 f"total {total:g} > funds {lim.funds:g} less {lim.reserve_frac:.0%} reserve: raise taken back")
            total -= expo(b) - newl
            s["limit"] = newl
        # Rescues may use the reserve; if the book is still over its funds, they go last.
        for b in sorted([b for b in staged if expo(b) > staged[b]["base"]], key=lambda b: (bool(staged[b].get("rescue")), -outlook(b), b)):
            if total <= lim.funds:
                break
            s = staged[b]
            newl = max(s["base"], expo(b) - (total - lim.funds))
            _log(log, "funds", b, s["limit"], newl, f"total funds in use {total:g} > funds {lim.funds:g}: raise taken back")
            total -= expo(b) - newl
            s["limit"] = newl
        # Still over (the book can open above its funds): cut unused headroom toward drawn, worst outlook first.
        for b in sorted(staged, key=lambda b: (-outlook(b), b)):
            if total <= lim.funds:
                break
            s = staged[b]
            if s.get("rescue"):
                continue
            d = min((rows[b].get("drawn") or 0.0) * (1 + lim.headroom), expo(b))
            room = expo(b) - d
            if room <= 0:
                continue
            newl = max(d, expo(b) - (total - lim.funds))
            _log(log, "funds", b, s["limit"], newl, f"total funds in use {total:g} > funds {lim.funds:g}: unused limit cut toward drawn")
            total -= expo(b) - newl
            s["limit"] = newl
        if total > lim.funds:
            _log(log, "funds", None, None, None, f"still over funds with every limit at drawn: {total:g} > {lim.funds:g}", "warned")

    for b, s in sorted(staged.items()):
        # Rounding must not cross a check: a raise rounds down, and a limit never rounds under drawn.
        d = rows[b].get("drawn") or 0.0
        v = int(s["limit"])  # round down: a rounded number never passes a cap
        if v < d and ((not lim.allow_below_drawn and b not in hold) or s["limit"] >= d - 0.5):
            v = int(-(-d // 1))  # never under drawn by rounding alone: that would be a harsh step
        plan["limits"][b] = {"limit": v, "reason": s["reason"], "proposed": s["proposed"]}

    # ---------------------------------------------------------------- visits
    left = max(0, lim.max_visits - visits_done)
    seen = []
    for b in proposal.get("visits") or []:
        if b not in rows:
            _log(log, "unknown_borrower", b, "visit", None, "not on the desk", "refused")
        elif b in seen:
            continue
        elif policy.stopped(rows[b]):
            _log(log, "stopped_trading", b, "visit", None, "no visit to a borrower that stopped trading", "refused")
        elif len(seen) >= left:
            _log(log, "max_visits", b, "visit", None, f"{lim.max_visits} visits a week; {visits_done} done", "refused")
        else:
            seen.append(b)
    plan["visits"] = seen

    # ---------------------------------------------------------------- security
    for item in proposal.get("security") or []:
        b = item.get("borrower") if isinstance(item, dict) else item
        reason = (item.get("reason") if isinstance(item, dict) else None) or "outlook above the security line"
        if b not in rows:
            _log(log, "unknown_borrower", b, "security", None, "not on the desk", "refused")
        elif b in security_done or any(x["borrower"] == b for x in plan["security"]):
            _log(log, "security_once", b, "security", None, "already asked", "refused")
        elif harsh_recent + len(plan["security"]) >= lim.max_harsh:
            _log(log, "harsh_steps", b, "security", None,
                 f"{harsh_recent} harsh steps in the last four weeks; a third costs 1.5% of funds", "refused")
        else:
            plan["security"].append({"borrower": b, "reason": str(reason)})

    # ---------------------------------------------------------------- outlooks
    proposed = proposal.get("outlooks") or {}
    if week in lim.outlook_weeks and not outlook_done:
        out = {}
        for b in sorted(rows):
            v = proposed.get(b)
            try:
                v = float(v)
            except (TypeError, ValueError):
                fill = float(rows[b].get("rules_outlook") or policy.outlook_score(rows[b]))
                _log(log, "outlook_all_borrowers", b, v, fill, "missing or not a number: rules score used")
                v = fill
            if not 0 <= v <= 100:
                c = min(100.0, max(0.0, v))
                _log(log, "outlook_range", b, v, c, "outside 0-100")
                v = c
            out[b] = round(v, 1)
        for b in proposed:
            if b not in rows:
                _log(log, "unknown_borrower", b, proposed[b], None, "outlook for a borrower not on the desk", "refused")
        plan["outlooks"] = out
    elif proposed and week not in lim.outlook_weeks:
        _log(log, "outlook_not_due", None, None, None, f"week {week}: outlooks are filed in weeks {lim.outlook_weeks}", "dropped")
    return plan, log

"""The rule-based proposal: the v0 starting policy, and the fallback when the model fails.

This is a careful placeholder until we have read the handbook and the closed files:

- Never propose a raise above max(current limit, drawn) by more than 10% in one week.
- Cut toward drawn (half the unused headroom, never below drawn) for a borrower whose statement shows
  falling inflows or rising overdraft use for 3 weeks running.
- Ask for security on any borrower whose outlook is above 30%.
- Visit the two borrowers with the largest change in their statement this week.
- Outlook from a simple score of statement trend and utilisation, clipped to 2-95%.

Amounts are thousand birr. The control layer (``control.py``) still checks every move this proposes.
"""
from . import parse

MAX_UP = 0.10
RAISE_STEP = 0.05
SECURITY_ABOVE = 30.0
WORRY_WORDS = ("closed", "idle", "unpaid", "late", "behind", "dispute", "stock low", "empty", "laid off", "arrears",
               "not paid", "bounced", "seized", "shut", "no customers", "quiet", "missed")


def exposure(row: dict) -> float:
    return max(row.get("limit") or 0.0, row.get("drawn") or 0.0)


def flags(row: dict) -> list[str]:
    f = []
    if parse.falling(row.get("inflows") or []):
        f.append("inflows falling 3 weeks")
    if parse.rising(row.get("overdraft") or []):
        f.append("overdraft use rising 3 weeks")
    lim, drawn = row.get("limit"), row.get("drawn")
    if lim and drawn is not None and drawn / lim > 0.95:
        f.append("drawn above 95% of limit")
    xs = [x for x in (row.get("inflows") or []) if x is not None]
    if len(xs) >= 2 and xs[-2] > 0 and (xs[-2] - xs[-1]) / xs[-2] > 0.3:
        f.append("inflows down more than 30% this week")
    return f


def stopped(row: dict) -> bool:
    s = row.get("status")
    if s is False:
        return True
    s = str(s or "").lower()
    return any(w in s for w in ("stopped", "closed", "failed", "default", "insolv", "not trading", "ceased"))


def outlook_score(row: dict, memo: dict | None = None) -> float:
    if stopped(row):
        return 99.0
    score = 5.0
    f = flags(row)
    if "inflows falling 3 weeks" in f:
        score += 15
    if "overdraft use rising 3 weeks" in f:
        score += 10
    if "inflows down more than 30% this week" in f:
        score += 10
    lim, drawn = row.get("limit"), row.get("drawn")
    if lim and drawn is not None:
        u = drawn / lim
        score += 10 if u > 0.95 else 5 if u > 0.85 else 0
    worry = " ".join((memo or {}).get("visits") or []).lower()
    if any(w in worry for w in WORRY_WORDS):
        score += 15
    return float(min(95.0, max(2.0, round(score))))


def statement_change(row: dict) -> float:
    return parse.last_change(row.get("inflows") or []) + parse.last_change(row.get("overdraft") or [])


def propose(book: dict, week: int, memory: dict, security_asked: set[str]) -> dict:
    rows = book["borrowers"]
    out = {"source": "rules", "limits": {}, "security": [], "visits": [], "outlooks": {}, "notes": {}}
    for b, row in sorted(rows.items()):
        memo = memory.get(b) or {}
        o = outlook_score(row, memo)
        out["outlooks"][b] = o
        lim, drawn = row.get("limit"), row.get("drawn") or 0.0
        if lim is None:
            continue
        if stopped(row):
            out["limits"][b] = {"limit": round(drawn), "reason": "stopped trading: limit down to drawn, frees funds"}
            continue
        f = flags(row)
        base = exposure(row)
        if "inflows falling 3 weeks" in f or "overdraft use rising 3 weeks" in f:
            new = max(drawn, lim - 0.5 * max(0.0, lim - drawn))
            reason = f"cut toward drawn: {', '.join(f)}"
        elif o < 10 and lim and drawn / lim > 0.85 and not parse.falling(row.get("inflows") or [], 1):
            new = min(base * (1 + RAISE_STEP), base * (1 + MAX_UP))
            reason = f"small raise: outlook {o:g}%, uses {drawn / lim:.0%} of limit, inflows not falling"
        else:
            new = lim
            reason = f"hold: outlook {o:g}%" + (f"; watch: {', '.join(f)}" if f else "")
        out["limits"][b] = {"limit": round(new), "reason": reason}
        if o > SECURITY_ABOVE and b not in security_asked:
            out["security"].append({"borrower": b, "reason": f"outlook {o:g}% is above {SECURITY_ABOVE:g}%: {', '.join(f) or 'visit concerns'}"})
    live = [b for b, r in rows.items() if not stopped(r)]
    out["visits"] = sorted(live, key=lambda b: (-statement_change(rows[b]), b))[:2]
    return out

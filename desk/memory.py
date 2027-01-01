"""A short note per borrower, carried week to week: doubts, promises, visit findings. Not the history.

Each note keeps at most 3 doubts, 3 promises, the 2 latest visit findings, the latest flags, the last
outlook and the model's one-line note. Old items fall off the front.
"""
import re

PROMISE = re.compile(r"[^.]*\b(promis\w*|will pay|will repay|expects?|committed|plans? to|by week \d+)\b[^.]*\.?", re.I)


def _push(xs: list, item: str, keep: int) -> list:
    item = item.strip()[:220]
    if item and item not in xs:
        xs = xs + [item]
    return xs[-keep:]


def update(note: dict | None, week: int, flags: list[str], outlook: float | None, visit_text: str | None,
           model_note: str | None) -> dict:
    n = dict(note or {})
    n.setdefault("doubts", [])
    n.setdefault("promises", [])
    n.setdefault("visits", [])
    for f in flags or []:
        n["doubts"] = _push(n["doubts"], f"W{week:02d} {f}", 3)
    if visit_text:
        n["visits"] = _push(n["visits"], f"W{week:02d} {visit_text}", 2)
        for m in PROMISE.finditer(visit_text):
            n["promises"] = _push(n["promises"], f"W{week:02d} {m.group(0)}", 3)
    if model_note:
        n["note"] = model_note[:300]
        for m in PROMISE.finditer(model_note):
            n["promises"] = _push(n["promises"], f"W{week:02d} {m.group(0)}", 3)
    n["flags"] = list(flags or [])
    if outlook is not None:
        n["last_outlook"] = outlook
    n["week"] = week
    return n

"""Offline replay of a recorded run: week 1 through the current judgement and control layers, then the
recorded demand (drawn plus suppliers waiting) played against the new limits.

    uv run python -m desk.offline runs/<run_id> [--no-llm]

The old runs have no account rows (every statement read was refused), so the model sees files, visits and
pages only. The demand check holds the week-1 limits for the whole quarter: it shows which borrowers the
week-1 cuts would push over their limit and when, before any later raise. Demand after a borrower stopped
trading in the recorded run is unknown, so that borrower is followed only up to its stop.
"""
import argparse
import json
import os
import time
from pathlib import Path

from . import control, judge, parse, policy


def load(p: Path):
    return json.loads(p.read_text())


def week1_book(run: Path) -> tuple[dict, dict, dict]:
    desk = load(run / "weeks/W01/desk.json")
    view = parse.desk_view(desk)
    rules = load(run / "rules.json")
    book = {"borrowers": {}}
    visits = load(run / "weeks/W01/visits.json") if (run / "weeks/W01/visits.json").exists() else {}
    for b, row in view["borrowers"].items():
        f = load(run / f"weeks/W01/files/{b}.json")
        row = dict(row, inflows=[], overdraft=[], account={}, account_problems=["not read in this old run"],
                   file_text=json.dumps(f, ensure_ascii=False), visit=visits.get(b, ""))
        row["flags"] = policy.flags(row)
        row["rules_outlook"] = policy.outlook_score(row, None)
        book["borrowers"][b] = row
    groups = dict(rules.get("groups") or {})
    for b in book["borrowers"]:
        groups.setdefault(b, b)
    lim = control.Limits(funds=view["funds"], cap=rules.get("cap"), groups=groups, groups_known=bool(rules.get("groups_known")))
    return book, rules, {"lim": lim, "view": view}


def pages(run: Path) -> str:
    out = []
    for page in ("handbook", "closed-files", "market"):
        p = run / "pages" / (f"{page}.json" if page == "market" else f"{page}.txt")
        out.append(f"== {page.upper()}\n" + (p.read_text()[:1500] if p.exists() else ""))
    return "\n\n".join(out)


def demand(run: Path) -> dict[str, list[tuple[int, float, str]]]:
    """Per borrower: (week, drawn + suppliers waiting, status) from the recorded desk reads."""
    out: dict[str, list] = {}
    for w in range(1, 14):
        p = run / f"weeks/W{w:02d}/desk.json"
        if not p.exists():
            continue
        d = load(p)
        d = d.get("desk", d)
        for r in d.get("borrowers", []):
            out.setdefault(r["id"], []).append((w, (r.get("drawn") or 0) + (r.get("suppliers_waiting") or 0), r.get("status")))
    return out


def hold(limits: dict, dem: dict) -> dict:
    """Weeks each borrower's recorded need would sit above a held limit, and the first such week."""
    res = {}
    for b, rows in dem.items():
        L = limits.get(b)
        over = [w for w, need, st in rows if st == "trading" and L is not None and need > L]
        peak = max((need for w, need, st in rows if st == "trading"), default=0)
        res[b] = {"limit": L, "peak_need": round(peak), "weeks_need_over": len(over), "first": over[0] if over else None}
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--no-llm", action="store_true")
    a = ap.parse_args(argv)
    run = Path(a.run)
    if a.no_llm:
        os.environ["NO_LLM"] = "1"
    book, rules, extra = week1_book(run)
    lim = extra["lim"]
    rules_prop = policy.propose(book, 1, {}, set())
    t0 = time.monotonic()
    prop, trace = judge.propose(book, 1, {}, rules_prop, pages(run), {"funds": lim.funds, "cap": lim.cap,
                                "group_list": rules.get("group_list")}, False, timeout_s=90.0)
    secs = round(time.monotonic() - t0, 1)
    plan, clog = control.check(book, {**prop, "visits": []}, 1, lim)
    new = {b: v["limit"] for b, v in plan["limits"].items()}
    old_plan = load(run / "weeks/W01/plan.json")
    old = {b: v["limit"] for b, v in (old_plan.get("limits") or {}).items()}
    opening = {b: r.get("limit") for b, r in book["borrowers"].items()}
    dem = demand(run)
    for b in opening:
        new.setdefault(b, opening[b])
        old.setdefault(b, opening[b])
    hn, ho = hold(new, dem), hold(old, dem)
    in_use = lambda L: round(sum(max(L[b] or 0, book["borrowers"][b].get("drawn") or 0) for b in L))
    print(f"run {run.name}: funds {lim.funds:g}, cap {lim.cap}, model {trace.get('model')} in {secs} s"
          + (f", FALLBACK {trace['fallback']}" if trace.get("fallback") else ""))
    print(f"funds in use after week 1: old {in_use(old)}, new {in_use(new)}")
    print(f"{'':4} {'open':>6} {'old':>6} {'new':>6} {'peak':>6}  old-over new-over  reason (new)")
    for b in sorted(opening):
        r = (prop.get("limits", {}).get(b) or {}).get("reason", "")
        print(f"{b:4} {opening[b]:>6.0f} {old[b]:>6.0f} {new[b]:>6.0f} {hn[b]['peak_need']:>6}  "
              f"{ho[b]['weeks_need_over']:>2} from W{ho[b]['first'] or '-':<3} {hn[b]['weeks_need_over']:>2} from W{hn[b]['first'] or '-':<3} {r[:110]}")
    print("security:", prop.get("security"))
    print("control:", [(c["rule"], c["borrower"], c["outcome"]) for c in clog][:12])
    out = run / "offline-week1.json"
    out.write_text(json.dumps({"seconds": secs, "trace": {k: v for k, v in trace.items() if k != "raw"}, "raw": trace.get("raw"),
                               "proposal": prop, "plan": plan, "control": clog, "hold_new": hn, "hold_old": ho}, indent=1, default=str))
    print("saved", out)


if __name__ == "__main__":
    main()

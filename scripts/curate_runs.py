"""Build the curated run records in runs/NN-<id>/ from the raw records in runs/<run id>/.

Each curated run has README.md (link, version, score, what happened), weeks.md (every week's decisions
with the evidence and the reason, the writes that were refused, the visits) and outlooks.md (the outlooks
beside what happened, with the Brier score). Every number comes from the raw files.

    uv run python scripts/curate_runs.py
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "runs"
PRACTICE = "https://simhours.10academy.org/practice/runs/{}/debrief"

# The runs in the order they were played, with what Sim Hours reported and the policy that played.
RUNS = [
    {"id": "01a2ccaf-267b-72f2-8104-7ebb6237abc0", "kind": "practice 1", "score": 0, "cases": "0 of 14",
     "version": "v1: LLM judge; statement reads broken"},
    {"id": "01a2cde4-c64a-7577-9903-71275d567184", "kind": "practice 2", "score": 0, "cases": "0 of 14",
     "version": "v1: LLM judge; statement reads broken"},
    {"id": "01a2cf64-9e35-7305-93e5-2cff8939ba23", "kind": "practice 3", "score": 0, "cases": "0 of 14",
     "version": "v2: LLM judge with account statements (from_week/to_week fixed)"},
    {"id": "01a2cfd1-52f8-701c-9cc6-814eb3d2f8c1", "kind": "practice 4", "score": 28, "cases": "4 of 14 (weeks 1 to 4)",
     "version": "v3: rules by kind of borrower (desk/kinds.py), no LLM in the loop"},
    {"id": "01a2cff1-1e23-748c-a784-16149309319c", "kind": "practice 5", "score": 0, "cases": "0 of 14",
     "version": "v4: kinds, failing borrowers cut once then held; hub decline read from history"},
    {"id": "01a2d013-67a9-750e-8db1-93a54205243a", "kind": "practice 6", "score": 0, "cases": "0 of 14",
     "version": "v5: v4 plus: a tick waits for the session; steady borrowers keep their room; visits settle kinds"},
    {"id": "01a2d038-e077-71e9-af73-c505cdb1e147", "kind": "practice 7", "score": 0, "cases": "0 of 14",
     "version": "v6: kinds fixed from week 1; hub never marked failing; failed trial stepped down weekly"},
    {"id": "01a2d0e6-97bc-70a1-bb84-80eb681f6467", "kind": "practice 8", "score": 92, "cases": "13 of 14",
     "version": "v7: needs funded before parked room; at most 2 harsh steps in 4 weeks; ending borrowers held at drawn"},
]


def load(p: Path, default=None):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def lines(p: Path) -> list[dict]:
    try:
        return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
    except OSError:
        return []


def desk_rows(d) -> dict:
    d = (d or {}).get("desk", d) or {}
    return {str(r["id"]): r for r in d.get("borrowers") or []}


def money(x) -> str:
    return "" if x is None else f"{float(x):,.0f}"


def curate(n: int, run: dict) -> dict:
    raw = RAW / run["id"]
    out = RAW / f"{n:02d}-{run['id'][:8]}"
    out.mkdir(exist_ok=True)
    dec = lines(raw / "decisions.jsonl")
    weeks = lines(raw / "weeks.jsonl")
    end = load(raw / "end.json", {}) or {}
    opening = desk_rows(load(raw / "desk_at_open.json"))
    stopped = set(end.get("stopped_trading") or [])
    calls = lines(raw / "calls.jsonl")
    stmt = {}
    for c in calls:
        if c.get("tool") == "credit_read_statement":
            stmt[c.get("status")] = stmt.get(c.get("status"), 0) + 1
    names = {b: r.get("name") for b, r in opening.items()}
    sectors = {}
    for b in opening:
        f = load(raw / f"weeks/W01/files/{b}.json", {}) or {}
        sectors[b] = f.get("sector", "")
    funds = (load(raw / "desk_at_open.json", {}) or {}).get("funds")

    # weeks.md
    w = [f"# {run['kind']}: each week's decisions\n",
         "Amounts in thousand birr. `limit` is the limit at the week's open, `drawn` what was drawn then, "
         "`set` what the desk wrote (`refused` when the desk refused it). The reason is the one sent with the write.\n"]
    for wk in range(1, 14):
        desk = desk_rows(load(raw / f"weeks/W{wk:02d}/desk.json"))
        kinds = (load(raw / f"weeks/W{wk:02d}/kinds.json", {}) or {}).get("kinds") or {}
        visits = [x for x in dec if x.get("week") == wk and x.get("action") == "visit"]
        writes = {x["borrower"]: x for x in dec if x.get("week") == wk and x.get("action") == "set_limit"}
        sec = [x for x in dec if x.get("week") == wk and x.get("action") == "ask_security"]
        meta = next((x for x in weeks if x.get("week") == wk), {})
        w.append(f"\n## Week {wk}\n")
        if meta:
            w.append(f"Worked in {meta.get('seconds')} s by `{meta.get('source')}`.\n")
        if not desk:
            w.append("No desk was recorded for this week.\n")
            continue
        w.append("| Borrower | Sector | Read as | Limit | Drawn | Suppliers waiting | Set | Reason |")
        w.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for b in sorted(desk):
            r = desk[b]
            k = kinds.get(b) or {}
            kind = f"{k.get('kind', '')}{' (failing)' if k.get('failing') else ''}" if k else ""
            x = writes.get(b)
            if x:
                s = money(x.get("to")) + (" refused" if x.get("status") != "ok" else "")
                reason = str(x.get("reason") or "").replace("|", "/").replace("\n", " ")
            else:
                s, reason = "=", ""
            status = "" if r.get("status") == "trading" else f" ({r.get('status')})"
            w.append(f"| {b}{status} | {sectors.get(b, '')} | {kind} | {money(r.get('limit'))} | {money(r.get('drawn'))} | "
                     f"{money(r.get('suppliers_waiting'))} | {s} | {reason[:220]} |")
        for x in sec:
            w.append(f"\nSecurity asked of {x['borrower']}: {x.get('reason')} ({x.get('status')}).")
        for x in visits:
            seen = x.get("seen") or ""
            try:
                seen = json.loads(seen).get("seen", seen)
            except (ValueError, AttributeError):
                pass
            w.append(f"\nVisit to {x['borrower']}: {seen}")
        w.append("")
    (out / "weeks.md").write_text("\n".join(w) + "\n")

    # outlooks.md
    outl = lines(raw / "outlooks.jsonl")
    o = [f"# {run['kind']}: outlooks beside what happened\n",
         "The chance in percent the desk gave each borrower of stopping trading before the valuation, filed at the "
         "open of weeks 2, 6 and 10, and what happened. Brier is the mean squared distance from what happened "
         "(0 is perfect, 1 is worst).\n"]
    if end.get("status") != "ok":
        o.append("The desk could not read the book at the quarter's end in this run (the run had already ended), "
                 "so what happened is not recorded and no Brier score is given.\n")
    o.append("| Borrower | Week 2 | Week 6 | Week 10 | What happened |")
    o.append("| --- | --- | --- | --- | --- |")
    by = {x.get("week"): x.get("outlooks") or {} for x in outl if x.get("status") == "ok"}
    sq = []
    for b in sorted(opening):
        vals = [by.get(wk, {}).get(b) for wk in (2, 6, 10)]
        happened = "unknown" if end.get("status") != "ok" else ("stopped trading" if b in stopped else "trading")
        if end.get("status") == "ok":
            y = 1.0 if b in stopped else 0.0
            sq += [((v or 0) / 100 - y) ** 2 for v in vals if v is not None]
        o.append(f"| {b} | " + " | ".join("" if v is None else f"{v:.0f}" for v in vals) + f" | {happened} |")
    brier = sum(sq) / len(sq) if sq else None
    if brier is not None:
        o.append(f"\nBrier score over all filed outlooks: {brier:.3f}.")
    (out / "outlooks.md").write_text("\n".join(o) + "\n")

    # README.md
    limits_ok = sum(1 for x in dec if x.get("action") == "set_limit" and x.get("status") == "ok")
    limits_no = sum(1 for x in dec if x.get("action") == "set_limit" and x.get("status") != "ok")
    sec = [x["borrower"] for x in dec if x.get("action") == "ask_security" and x.get("status") == "ok"]
    link = PRACTICE.format(run["id"])
    rd = [f"# {run['kind']}: {run['id']}\n",
          f"- Link: {link}",
          f"- Version that played: {run['version']}",
          f"- Score: {run['score']} ({run['cases']} cases correct)",
          f"- Funds: {money(funds)}",
          f"- Limit writes: {limits_ok} accepted, {limits_no} refused by the desk (over the desk's funds)",
          f"- Statement reads: {', '.join(f'{v} {k}' for k, v in sorted(stmt.items())) or 'none'}"
          + (" (`not_sent`: our client refused the call before sending it, because it had no from_week/to_week)"
             if "not_sent" in stmt else ""),
          f"- Security asked of: {', '.join(sec) or 'none'}",
          f"- Stopped trading by the valuation: {', '.join(sorted(stopped)) or ('not recorded' if end.get('status') != 'ok' else 'none')}",
          f"- Outlook Brier score: {'not recorded' if brier is None else f'{brier:.3f}'}",
          "",
          "| Borrower | Name | Sector | Limit at open | Drawn at open | At the valuation |",
          "| --- | --- | --- | --- | --- | --- |"]
    endb = end.get("borrowers") or {}
    for b in sorted(opening):
        r = opening[b]
        e = endb.get(b) or {}
        at = ("stopped trading" if b in stopped else f"trading, {money(e.get('drawn'))} drawn") if e else "not recorded"
        rd.append(f"| {b} | {names.get(b, '')} | {sectors.get(b, '')} | {money(r.get('limit'))} | {money(r.get('drawn'))} | {at} |")
    rd += ["", "Each week's decisions with the evidence and the reason: [weeks.md](weeks.md). "
           "The outlooks beside what happened: [outlooks.md](outlooks.md)."]
    (out / "README.md").write_text("\n".join(rd) + "\n")
    return {"n": n, "dir": out.name, "brier": brier, "stopped": sorted(stopped), "limits_ok": limits_ok,
            "limits_no": limits_no, "stmt": stmt, **run}


def main():
    rows = [curate(i + 1, r) for i, r in enumerate(RUNS)]
    idx = ["# Runs\n", "Every run this desk played, in order. Each folder has the run's link, the version that "
           "played, its score, each week's decisions with the evidence and the reason, and the outlooks beside "
           "what happened. Built from the raw records by `scripts/curate_runs.py`; the raw records stay local.\n",
           "| # | Run | Kind | Version | Score | Stopped trading | Limit writes refused | Brier |",
           "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        brier = "" if r["brier"] is None else f"{r['brier']:.3f}"
        idx.append(f"| {r['n']} | [{r['id'][:8]}]({r['dir']}/README.md) | {r['kind']} | {r['version'].split(':')[0]} | "
                   f"{r['score']} | {len(r['stopped'])} | {r['limits_no']} | {brier} |")
    (RAW / "README.md").write_text("\n".join(idx) + "\n")
    print("\n".join(idx))


if __name__ == "__main__":
    main()

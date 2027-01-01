"""Replay a whole quarter against the fake desk: start_session, CD-W01..CD-W13, CD-END, with a tick
delivered twice (in turn and at the same time) and a process restart in the middle of a week.

The driver waits for the endpoint to go idle after each tick, as the real run's 2-4 real minutes
between ticks allow. When the endpoint dies (the injected crash), it is started again on the same
SQLite file; the restarted process finds the open tick and works it again with the same keys.
"""
import json
import threading
import time
from datetime import datetime, timedelta, timezone

from .fakedesk import FakeDesk

ORIGIN = "2027-01-04T06:00:00Z"
RUN_ID = "fake-credit-desk-run-1"


class EndpointDown(Exception):
    pass


def iso(day: float) -> str:
    t = datetime.fromisoformat(ORIGIN.replace("Z", "+00:00")) + timedelta(days=day)
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ticks() -> list[dict]:
    out = []
    for w in range(1, 14):
        day = 0 if w == 1 else w + 1  # week 1 is open three virtual days
        out.append({"event_id": f"CD-W{w:02d}", "kind": "tick", "virtual_now": iso(day),
                    "payload": {"week": w, "note": f"Week {w} opens."}})
    out.append({"event_id": "CD-END", "kind": "tick", "virtual_now": iso(14 + 91),
                "payload": {"week": None, "note": "The book has been valued."}})
    return out


class Replay:
    def __init__(self, endpoint, world: FakeDesk, world_url: str, crash_on: str | None = "CD-W07",
                 duplicate_on: tuple = ("CD-W04", "CD-W05"), wait_s: float = 120.0):
        self.ep, self.world, self.world_url = endpoint, world, world_url
        self.crash_on, self.duplicate_on, self.wait_s = crash_on, duplicate_on, wait_s
        self.report: list[dict] = []
        self.restarts = 0

    def wait_idle(self, label: str):
        end = time.monotonic() + self.wait_s
        while time.monotonic() < end:
            try:
                st = self.ep.call("status", {})
            except EndpointDown:
                self.restarts += 1
                self.report.append({"step": label, "note": "endpoint died (injected crash); restarting"})
                self.ep.restart()
                continue
            if st.get("state") == "idle":
                return st
            time.sleep(0.1)
        raise TimeoutError(f"endpoint not idle after {label}")

    def run(self):
        world = {"mcp_url": self.world_url, "expires_at": iso(200), "app_token": self.world.token}
        args = {"run_id": RUN_ID, "client_name": "Business credit desk", "brief": "Run the business credit desk for one quarter.",
                "goal": {"text": "Leave the bank with the most valuable book.", "measure": "book value at valuation"},
                "world": world, "virtual_now": iso(0), "owner_brief_id": "handbook", "products": ["business-loans"]}
        a = self.ep.call("start_session", args)
        self.report.append({"step": "start_session", "answer": a})
        again = self.ep.call("start_session", args)
        self.report.append({"step": "start_session (again)", "same": again == a})
        for t in ticks():
            eid = t["event_id"]
            if eid == "CD-END":
                self.world.end()
            else:
                self.world.set_week(t["payload"]["week"])
            crash = eid == self.crash_on
            t0 = time.monotonic()
            try:
                ans = self.ep.call("deliver", t, crash=crash)
            except EndpointDown:  # the process died inside the call: restart and retry, as Sim Hours retries once
                self.report.append({"step": f"{eid} endpoint died mid-call", "retry": True})
                self.ep.restart()
                ans = self.ep.call("deliver", t)
            row = {"step": eid, "answer": ans, "latency_s": round(time.monotonic() - t0, 3)}
            if eid == self.duplicate_on[0]:
                row["repeat_same"] = self.ep.call("deliver", t) == ans
            self.report.append(row)
            if eid == self.duplicate_on[1]:
                res = []
                th = [threading.Thread(target=lambda: res.append(self.ep.call("deliver", t))) for _ in range(3)]
                [x.start() for x in th]
                [x.join() for x in th]
                self.report.append({"step": f"{eid} x3 at once", "all_same": all(r == ans for r in res)})
            st = self.wait_idle(eid)
            self.report.append({"step": f"{eid} idle", "status": st})
        late = self.ep.call("deliver", ticks()[3])
        first = next(r["answer"] for r in self.report if r.get("step") == "CD-W04")
        self.report.append({"step": "CD-W04 again after the quarter", "same": late == first})
        return self.report

    def summary(self, runs_dir) -> dict:
        w = self.world
        writes = w.writes()
        per = {}
        for c in writes:
            if c.tool == "credit_set_limit":
                k = (c.week, c.args.get("borrower"))
                per[k] = per.get(k, 0) + 1
        refused = [(c.week, c.tool, c.args.get("borrower"), c.response.get("error")) for c in writes
                   if isinstance(c.response, dict) and c.response.get("error")]
        rd = runs_dir / RUN_ID
        control_rows = []
        if (rd / "decisions.jsonl").exists():
            control_rows = [json.loads(x) for x in (rd / "decisions.jsonl").read_text().splitlines() if '"control"' in x]
        end = json.loads((rd / "end.json").read_text()) if (rd / "end.json").exists() else {}
        return {
            "restarts": self.restarts,
            "limit_writes": sum(per.values()),
            "limit_set_twice_in_a_week": {f"W{k[0]:02d}:{k[1]}": n for k, n in per.items() if n > 1},
            "visits_per_week": {f"W{k:02d}": v for k, v in sorted(w.visits.items())},
            "outlooks_filed_weeks": {f"W{k:02d}": len(v) for k, v in sorted(w.outlooks.items())},
            "security_asked": sorted({c.args.get("borrower") for c in writes if c.tool == "credit_ask_security"}),
            "open_desk_calls": sum(1 for c in writes if c.tool == "credit_open_desk"),
            "world_refusals": refused,
            "writes_after_stop": sum(1 for c in writes if c.after_stop),
            "control_rules_fired": sorted({r["rule"] for r in control_rows}),
            "control_events": len(control_rows),
            "stopped_trading_recorded": end.get("stopped_trading"),
            "final_limits": {k: round(x.limit) for k, x in w.b.items()},
            "final_in_use": round(w.in_use()),
        }

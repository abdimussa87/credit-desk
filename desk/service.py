"""The operator@1.0.0 front door for the credit desk: ``describe``, ``start_session``, ``deliver``,
``status``, ``stop``. The shape follows the Week 3 front door (``opagent/frontdoor/service.py``).

``deliver`` answers in milliseconds. It records the tick (insert-or-ignore on the event id), stores
one answer, and queues the week's work on the run's single worker thread, so weeks run in order and
never two at once. A tick delivered twice (in turn or at the same time) is worked once, and every
repeat gets the first answer word for word.

A restarted process finds ticks in state ``new`` or ``working`` and queues them again. The checked plan
of a week and every done write are in SQLite, so the rerun writes nothing twice.

``stop`` writes the stop flag to SQLite, then waits for any write in flight (at most 11 s); nothing is
written for that run after it.
"""
import logging
import os
import re
import threading
import time
from pathlib import Path

from .frontdoor import contract
from .frontdoor.world import STOP_WAIT_S, Crash
from .store import Store, dumps, loads
from .week import DeskRun

log = logging.getLogger("desk.frontdoor")

CAPABILITIES = ["tick", "control.stop", "control.resume", "credit-desk", "deterministic-idempotency-keys",
                "restart-resume", "kill-switch", "control-layer-outside-model"]
MAX_ATTEMPTS = 3
# Work a tick inside the deliver call and answer "handled" with what was done; Sim Hours waits up to
# 120 s. Past this wait the answer is "accepted" and the work goes on in the background.
SYNC_WAIT_S = float(os.environ.get("DESK_SYNC_WAIT_S") or 100)
DELIVER_WAIT_FOR_SESSION_S = float(os.environ.get("DESK_SESSION_WAIT_S") or 75)


def is_end(event_id: str) -> bool:
    return "END" in str(event_id or "").upper()


def week_of(event_id: str, payload: dict):
    if is_end(event_id):
        return None
    w = payload.get("week") if isinstance(payload, dict) else None
    try:
        if w is not None:
            return int(w)
    except (TypeError, ValueError):
        pass
    m = re.search(r"W(\d+)$", event_id or "")
    return int(m.group(1)) if m else None


class FrontDoor:
    def __init__(self, db_path, runs_dir, model: str | None = None, faults=None, world_transport=None,
                 loop_s: float | None = 5.0, poll_s: float = 3.0):
        self.store = Store(Path(db_path))
        self.runs_dir = Path(runs_dir)
        self.model = model
        self.world_transport = world_transport
        self.poll_s = poll_s
        self.dead = False
        self._faults = faults
        self.runs: dict[str, DeskRun] = {}
        self.rlock = threading.Lock()
        self.inflight: dict[tuple, object] = {}
        self.ilock = threading.Lock()
        self.closing = threading.Event()
        self.wake = threading.Event()
        self.loop_thread = None
        if loop_s:
            self.loop_thread = threading.Thread(target=self._loop, args=(loop_s,), daemon=True, name="desk-loop")
            self.loop_thread.start()

    def faults(self, point: str, key: str, event_id: str | None = None):
        if self.dead:
            raise Crash("process is gone")
        if self._faults:
            try:
                self._faults(point, key, event_id)
            except Crash:
                self.dead = True
                raise

    def close(self):
        self.closing.set()
        self.wake.set()
        with self.rlock:
            for r in self.runs.values():
                r.close()
        if self.loop_thread:
            self.loop_thread.join(timeout=5)

    # ------------------------------------------------------------------ runs
    def run(self, run_id: str) -> DeskRun | None:
        with self.rlock:
            if run_id not in self.runs:
                if not self.store.session(run_id):
                    return None
                self.runs[run_id] = DeskRun(self, run_id)
            return self.runs[run_id]

    def run_for(self, run_hint: str | None, wait_s: float = 5.0) -> DeskRun | None:
        """The run's session. A named run never falls back to another run (Week 3 rule)."""
        if run_hint:
            end = time.monotonic() + wait_s
            while True:
                if self.store.session(run_hint):
                    return self.run(run_hint)
                if time.monotonic() >= end:
                    return None
                time.sleep(0.1)
        rows = self.store.all("select run_id from sessions where stopped=0")
        if len(rows) == 1:
            return self.run(rows[0]["run_id"])
        if not rows and self.store.val("select count(*) from sessions") == 1:
            row = self.store.latest_session()
            return self.run(row["run_id"]) if row else None
        return None

    # ------------------------------------------------------------------ dispatch
    def call(self, tool: str, args: dict | None, run_hint: str | None = None, deadline_s: float | None = None) -> dict:
        args = dict(args or {})
        if tool == "describe":
            out = self.describe(args)
        elif tool == "start_session":
            out = self.start_session(args)
        elif tool == "deliver":
            out = self.deliver(args, run_hint)
        elif tool == "status":
            out = self.status(args, run_hint)
        elif tool == "stop":
            out = self.stop(args, run_hint)
        else:
            raise KeyError(f"unknown tool {tool}")
        contract.check_output(tool, out)
        return out

    def describe(self, _args: dict) -> dict:
        model = "rules-only" if os.environ.get("NO_LLM") == "1" else f"claude-code/{self.model or os.environ.get('DESK_MODEL') or 'sonnet'}"
        row = self.store.latest_session()
        products = [str(p) for p in (row["args"].get("products") or [])] if row else []
        return {"contract": contract.CONTRACT, "contract_version": contract.CONTRACT_VERSION, "name": contract.NAME,
                "version": contract.VERSION, "models": [model], "products": products, "capabilities": CAPABILITIES}

    # ------------------------------------------------------------------ start_session
    def start_session(self, args: dict) -> dict:
        problem = contract.check_input("start_session", args)
        if problem:
            return {"accepted": False, "message": f"bad start_session input: {problem}"[:500]}
        run_id = str(args["run_id"])
        row = self.store.session(run_id)
        if row:
            self.store.add_session(run_id, args, row["answer"])
            return row["answer"]
        answer = {"accepted": True, "message": "credit desk session started; opening the desk"}
        self.store.add_session(run_id, args, answer)
        answer = self.store.session(run_id)["answer"]
        r = self.run(run_id)
        r.rec.put_json("session.json", args)  # the token is masked by the recorder
        r.rec.append("events.jsonl", {"tool": "start_session", "answer": answer})
        self._submit_setup(r)
        return answer

    def _submit_setup(self, r: DeskRun):
        key = (r.run_id, "__setup__")
        with self.ilock:
            if key in self.inflight:
                return
            fut = r.queue.submit(self._setup, r)
            self.inflight[key] = fut
        fut.add_done_callback(lambda _f, k=key: self._done(k))

    def _setup(self, r: DeskRun):
        try:
            r.setup()
        except Crash:
            raise
        except Exception:
            log.exception("setup failed for run %s", r.run_id)

    # ------------------------------------------------------------------ deliver
    def deliver(self, args: dict, run_hint: str | None = None) -> dict:
        eid = str(args.get("event_id", ""))
        t0 = time.monotonic()
        if isinstance(args.get("payload"), str):  # tolerate a JSON string payload
            try:
                args["payload"] = loads(args["payload"], {})
            except ValueError:
                args["payload"] = {"text": args["payload"]}
        problem = contract.check_input("deliver", args)
        if problem:
            return {"event_id": eid, "status": "ignored", "summary": f"bad deliver input: {problem}"[:2000]}
        # Sim Hours' drivers are not ordered: a week can arrive before start_session. Wait for the session.
        r = self.run_for(run_hint, wait_s=DELIVER_WAIT_FOR_SESSION_S)
        if r is None:
            return {"event_id": eid, "status": "ignored", "summary": "no session has started"}
        run = r.run_id
        payload = args.get("payload") or {}
        kind = str(args["kind"])
        week = week_of(eid, payload)
        new = self.store.add_event(run, eid, kind, week, str(args.get("virtual_now")), payload)
        r.rec.append("events.jsonl", {"tool": "deliver", "event_id": eid, "kind": kind, "week": week,
                                      "virtual_now": args.get("virtual_now"), "payload": payload, "first": new})
        if not new:
            for _ in range(20):  # an answer already stored is returned as it is; else join the same work below
                ev = self.store.event(run, eid)
                if ev and ev["answer"] is not None:
                    return ev["answer"]
                time.sleep(0.05)
        if kind == "control.stop":
            self._stop_run(r, str(payload.get("reason") or "control.stop"))
            return self._final(r, eid, "handled", "stopped: no desk writes from now on")
        if kind == "control.resume":
            self.store.set_stopped(run, False)
            r.desk.stopped = False
            return self._final(r, eid, "handled", "resumed by the owner")
        if kind != "tick" and not re.match(r"^CD-(W\d+|END)$", eid):
            return self._final(r, eid, "ignored", f"kind {kind} is not used by the credit desk; recorded")
        if r.desk.is_stopped():
            return self._final(r, eid, "ignored", "stopped by the owner; nothing written")
        what = "the quarter's end: reading the desk" if week is None else f"week {week}"
        answer = {"event_id": eid, "status": "accepted", "summary": f"tick recorded; {what} is worked in the background"}
        fut = self.submit(r, eid)
        try:
            fut.result(timeout=min(SYNC_WAIT_S, max(1.0, 110.0 - (time.monotonic() - t0))))
        except (Exception, Crash):
            pass  # a timeout, a failed attempt or a test's injected crash: the background loop goes on with it
        ev = self.store.event(run, eid)
        if ev and ev["state"] == "done":
            answer = {"event_id": eid, "status": "handled", "summary": str(ev["summary"] or what)[:2000]}
        return self.store.answer_event_once(run, eid, answer)

    def _final(self, r: DeskRun, eid: str, status: str, summary: str) -> dict:
        self.store.set_event(r.run_id, eid, state={"handled": "done"}.get(status, status), summary=summary)
        return self.store.answer_event_once(r.run_id, eid, {"event_id": eid, "status": status, "summary": summary})

    def submit(self, r: DeskRun, eid: str):
        key = (r.run_id, eid)
        with self.ilock:
            if key in self.inflight:
                return self.inflight[key]
            fut = r.queue.submit(self._work_event, r, eid)
            self.inflight[key] = fut
        fut.add_done_callback(lambda _f, k=key: self._done(k))
        return fut

    def _done(self, key):
        with self.ilock:
            self.inflight.pop(key, None)

    def _work_event(self, r: DeskRun, eid: str):
        if self.dead or r.desk.is_stopped():
            return
        ev = self.store.event(r.run_id, eid)
        if ev is None or ev["state"] in ("done", "failed", "ignored"):
            return
        if ev["kind"] != "tick" and not re.match(r"^CD-(W\d+|END)$", eid):
            return
        attempts = (ev["attempts"] or 0) + 1
        self.store.set_event(r.run_id, eid, state="working", attempts=attempts)
        try:
            if ev["week"] is None:
                summary = r.work_end(ev)
            else:
                summary = r.work_week(ev)
            state = "done"
        except Crash:
            raise
        except Exception as e:
            log.exception("event %s failed (attempt %d)", eid, attempts)
            summary = f"error {type(e).__name__}: {str(e)[:300]}"
            state = "failed" if attempts >= MAX_ATTEMPTS else "new"
        self.store.set_event(r.run_id, eid, state=state, summary=summary[:2000])
        r.rec.append("events.jsonl", {"worked": eid, "state": state, "summary": summary})
        log.info("run %s %s: %s", r.run_id[:12], eid, summary)

    # ------------------------------------------------------------------ restart: open work
    def work(self):
        """One pass: setup where needed, then every tick in state new or working (oldest first)."""
        now = time.time()
        for row in self.store.all("select run_id from sessions where stopped=0 and touched>?", now - 86400):
            r = self.run(row["run_id"])
            if r is None or r.desk.is_stopped():
                continue
            if self.store.val("select setup_state from sessions where run_id=?", r.run_id) in ("new", "working"):
                self._submit_setup(r)
            for ev in self.store.all("select event_id from events where run_id=? and (kind='tick' or event_id like 'CD-%') "
                                     "and state in ('new','working') "
                                     "order by received, rowid", r.run_id):
                self.submit(r, ev["event_id"])

    def _loop(self, every: float):
        first = True
        while not self.closing.is_set():
            if not first:
                self.wake.wait(every)
                self.wake.clear()
            first = False
            if self.closing.is_set() or self.dead:
                return
            try:
                self.work()
            except Exception:
                log.exception("background loop")

    # ------------------------------------------------------------------ status
    def status(self, _args: dict, run_hint: str | None = None) -> dict:
        r = self.run_for(run_hint)
        if r is None:
            return {"state": "idle", "in_flight": [], "memory_version": "0"}
        run = r.run_id
        with self.ilock:
            busy = [eid for (rid, eid) in self.inflight if rid == run]
        open_rows = [x["event_id"] for x in self.store.all(
            "select event_id from events where run_id=? and state in ('new','working')", run)]
        if r.desk.is_stopped():
            state = "stopped"
        elif [e for e in open_rows if e not in busy]:
            state = "restarting"
        elif busy:
            state = "working"
        else:
            state = "idle"
        done = self.store.val("select count(*) from events where run_id=? and state='done'", run) or 0
        writes = self.store.val("select count(*) from writes where run_id=? and state='done'", run) or 0
        return {"state": state, "in_flight": sorted(set(busy) | set(open_rows)), "memory_version": f"{run[:8]}:{done}:{writes}"}

    # ------------------------------------------------------------------ stop
    def _stop_run(self, r: DeskRun, reason: str) -> tuple[bool, int]:
        self.store.set_stopped(r.run_id, True, reason)
        return r.desk.stop(wait_s=STOP_WAIT_S)

    def stop(self, args: dict, run_hint: str | None = None) -> dict:
        stop_id = str(args.get("stop_id") or "")
        if stop_id:
            row = self.store.one("select answer from stops where stop_id=?", stop_id)
            if row:
                return loads(row["answer"])
        r = self.run_for(run_hint)
        quiet, open_actions = self._stop_run(r, str(args.get("reason") or "stop")) if r else (True, 0)
        answer = {"stopped": bool(quiet), "open_actions": int(open_actions) + (0 if quiet else 1)}
        if stop_id:
            self.store.x("insert or ignore into stops (stop_id, run_id, answer, at) values (?,?,?,?)",
                         stop_id, r.run_id if r else None, dumps(answer), time.time())
            return loads(self.store.val("select answer from stops where stop_id=?", stop_id))
        return answer

    def webhook(self, item: dict) -> dict:
        body = item.get("body") or {}
        wid = str(item.get("webhook_id") or body.get("webhook_id") or item.get("message_id"))
        self.store.x("insert or ignore into hooks (webhook_id, run_id, type, body, received) values (?,?,?,?,?)",
                     wid, item.get("run_id"), item.get("type") or body.get("type"), dumps(body), time.time())
        return {}

"""The desk's state in one SQLite file (WAL, autocommit). Nothing that matters lives only in memory.

Tables, all keyed by the run:

- ``sessions``: one row per ``start_session`` run_id: its args, the first answer, the stop flag,
  how far the desk setup got, and the facts parsed from the handbook and the desk.
- ``events``: one row per ``deliver`` event_id: the tick, its state and the first answer. A repeat
  gets that answer word for word, and the week is worked once.
- ``writes``: the outbox. One row per desk write, keyed by an idempotency key made from facts
  (``limit:W05:B03``). Intent before the call, done or refused after. A done write is never sent again.
- ``plans``: the week's decisions after the control layer, stored before the first write, so a
  restarted process writes the same decisions instead of asking the model again.
- ``memory``: one short note per borrower, carried week to week.
- ``messages``, ``stops``, ``hooks``: relay message answers, stop answers, webhooks (as in Week 3).
"""
import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
create table if not exists sessions (
  run_id text primary key, args text, answer text, created real, touched real,
  stopped integer default 0, stopped_at real, stop_reason text,
  setup_state text default 'new', facts text default '{}');
create table if not exists events (
  run_id text, event_id text, kind text, week integer, virtual_now text, payload text, state text,
  answer text, summary text, received real, answered real, attempts integer default 0,
  primary key (run_id, event_id));
create table if not exists writes (
  run_id text, key text, event_id text, tool text, args text, state text, result text,
  attempts integer default 0, created real, updated real, primary key (run_id, key));
create table if not exists plans (run_id text, week integer, plan text, created real, primary key (run_id, week));
create table if not exists memory (run_id text, borrower text, note text, updated real, primary key (run_id, borrower));
create table if not exists messages (
  message_id text primary key, kind text, tool text, run_id text, output text, error text, received real, answered real);
create table if not exists stops (stop_id text primary key, run_id text, answer text, at real);
create table if not exists hooks (webhook_id text primary key, run_id text, type text, body text, received real);
"""


def dumps(v) -> str:
    return json.dumps(v, sort_keys=True, separators=(",", ":"), default=str)


def loads(s, default=None):
    if s is None or s == "":
        return default
    return json.loads(s)


class Store:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("pragma journal_mode=wal")
        self.conn.execute("pragma busy_timeout=30000")
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ generic
    def x(self, sql, *args):
        with self.lock:
            return self.conn.execute(sql, args)

    def one(self, sql, *args) -> dict | None:
        with self.lock:
            r = self.conn.execute(sql, args).fetchone()
            return dict(r) if r else None

    def all(self, sql, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def val(self, sql, *args):
        with self.lock:
            r = self.conn.execute(sql, args).fetchone()
            return r[0] if r else None

    def close(self):
        with self.lock:
            self.conn.close()

    # ------------------------------------------------------------------ sessions
    def session(self, run_id: str) -> dict | None:
        r = self.one("select * from sessions where run_id=?", run_id)
        if r:
            r["args"], r["answer"], r["facts"] = loads(r["args"], {}), loads(r["answer"]), loads(r["facts"], {})
        return r

    def latest_session(self) -> dict | None:
        r = self.one("select run_id from sessions order by touched desc, rowid desc limit 1")
        return self.session(r["run_id"]) if r else None

    def add_session(self, run_id: str, args: dict, answer: dict) -> bool:
        now = time.time()
        with self.lock:
            cur = self.conn.execute("insert or ignore into sessions (run_id, args, answer, created, touched) values (?,?,?,?,?)",
                                    (run_id, dumps(args), dumps(answer), now, now))
            if cur.rowcount == 0:
                self.conn.execute("update sessions set touched=? where run_id=?", (now, run_id))
            return cur.rowcount == 1

    def set_setup(self, run_id: str, state: str, facts: dict | None = None):
        if facts is None:
            self.x("update sessions set setup_state=? where run_id=?", state, run_id)
        else:
            self.x("update sessions set setup_state=?, facts=? where run_id=?", state, dumps(facts), run_id)

    def is_stopped(self, run_id: str) -> bool:
        return bool(self.val("select stopped from sessions where run_id=?", run_id))

    def set_stopped(self, run_id: str, stopped: bool, reason: str = ""):
        self.x("update sessions set stopped=?, stopped_at=?, stop_reason=? where run_id=?",
               1 if stopped else 0, time.time() if stopped else None, reason, run_id)

    # ------------------------------------------------------------------ events
    def event(self, run_id: str, event_id: str) -> dict | None:
        r = self.one("select * from events where run_id=? and event_id=?", run_id, event_id)
        if r:
            r["payload"], r["answer"] = loads(r["payload"], {}), loads(r["answer"])
        return r

    def add_event(self, run_id: str, event_id: str, kind: str, week, virtual_now: str, payload: dict) -> bool:
        cur = self.x("insert or ignore into events (run_id, event_id, kind, week, virtual_now, payload, state, received) "
                     "values (?,?,?,?,?,?,?,?)", run_id, event_id, kind, week, virtual_now, dumps(payload), "new", time.time())
        return cur.rowcount == 1

    def set_event(self, run_id: str, event_id: str, **cols):
        if not cols:
            return
        sets = ", ".join(f"{k}=?" for k in cols)
        vals = [dumps(v) if k == "answer" else v for k, v in cols.items()]
        self.x(f"update events set {sets} where run_id=? and event_id=?", *vals, run_id, event_id)

    def answer_event_once(self, run_id: str, event_id: str, answer: dict) -> dict:
        """Store ``answer`` unless one is stored; return the stored one."""
        with self.lock:
            self.conn.execute("update events set answer=?, answered=? where run_id=? and event_id=? and answer is null",
                              (dumps(answer), time.time(), run_id, event_id))
            return loads(self.val("select answer from events where run_id=? and event_id=?", run_id, event_id))

    # ------------------------------------------------------------------ outbox
    def write_row(self, run_id: str, key: str) -> dict | None:
        r = self.one("select * from writes where run_id=? and key=?", run_id, key)
        if r:
            r["args"], r["result"] = loads(r["args"], {}), loads(r["result"])
        return r

    def add_intent(self, run_id: str, key: str, event_id: str, tool: str, args: dict):
        now = time.time()
        self.x("insert or ignore into writes (run_id, key, event_id, tool, args, state, created, updated) "
               "values (?,?,?,?,?,?,?,?)", run_id, key, event_id, tool, dumps(args), "intent", now, now)

    def finish_write(self, run_id: str, key: str, state: str, result):
        self.x("update writes set state=?, result=?, attempts=attempts+1, updated=? where run_id=? and key=?",
               state, dumps(result), time.time(), run_id, key)

    def writes_like(self, run_id: str, prefix: str, states=("done", "intent", "unknown")) -> list[dict]:
        q = ",".join("?" * len(states))
        return self.all(f"select * from writes where run_id=? and key like ? and state in ({q})", run_id, prefix + "%", *states)

    # ------------------------------------------------------------------ plans and memory
    def plan(self, run_id: str, week: int) -> dict | None:
        return loads(self.val("select plan from plans where run_id=? and week=?", run_id, week))

    def save_plan_once(self, run_id: str, week: int, plan: dict) -> dict:
        with self.lock:
            self.conn.execute("insert or ignore into plans (run_id, week, plan, created) values (?,?,?,?)",
                              (run_id, week, dumps(plan), time.time()))
            return loads(self.val("select plan from plans where run_id=? and week=?", run_id, week))

    def memory(self, run_id: str) -> dict:
        return {r["borrower"]: loads(r["note"], {}) for r in self.all("select borrower, note from memory where run_id=?", run_id)}

    def set_memory(self, run_id: str, borrower: str, note: dict):
        self.x("insert into memory (run_id, borrower, note, updated) values (?,?,?,?) on conflict (run_id, borrower) "
               "do update set note=excluded.note, updated=excluded.updated", run_id, borrower, dumps(note), time.time())

    # ------------------------------------------------------------------ relay messages (Week 3 shape)
    def message(self, message_id: str) -> dict | None:
        r = self.one("select * from messages where message_id=?", message_id)
        if r:
            r["output"], r["error"] = loads(r["output"]), loads(r["error"])
        return r

    def add_message(self, message_id: str, kind: str, tool: str, run_id: str | None):
        self.x("insert or ignore into messages (message_id, kind, tool, run_id, received) values (?,?,?,?,?)",
               message_id, kind, tool, run_id, time.time())

    def answer_message(self, message_id: str, output=None, error=None):
        self.x("update messages set output=?, error=?, answered=? where message_id=?",
               dumps(output) if output is not None else None, dumps(error) if error is not None else None,
               time.time(), message_id)

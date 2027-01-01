"""The front door against the fake desk, in process: fast answers, a tick twice worked once, a restart
mid-week that writes nothing twice, stop, the contract self-check, and the end of the quarter."""
import json
import desk.service as service_mod
import threading
import time

import pytest

from desk import week as week_mod
from desk.fakedesk import FakeDesk
from desk.frontdoor.httpserver import transport
from desk.frontdoor.world import Crash
from desk.main import crash_fault, run_check
from desk.replay import ticks
from desk.service import FrontDoor

RUN = "test-run-1"


def start(tmp_path, world, faults=None):
    fd = FrontDoor(tmp_path / "desk.db", tmp_path / "runs", faults=faults, world_transport=transport(world.app()),
                   loop_s=0.1, poll_s=0.01)
    return fd


def session_args(world):
    return {"run_id": RUN, "client_name": "Business credit desk", "brief": "b", "goal": {"text": "t", "measure": "m"},
            "world": {"mcp_url": "http://fake/mcp", "expires_at": "2027-06-01T00:00:00Z", "app_token": world.token},
            "virtual_now": "2027-01-04T06:00:00Z", "owner_brief_id": "handbook", "products": ["business-loans"]}


def idle(fd, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fd.dead:
            return "dead"
        if fd.status({})["state"] == "idle":
            return "idle"
        time.sleep(0.05)
    raise TimeoutError


def limit_writes(world, week):
    return [c for c in world.writes() if c.tool == "credit_set_limit" and c.week == week]


@pytest.fixture
def world():
    return FakeDesk()


def test_tick_twice_worked_once(tmp_path, world):
    fd = start(tmp_path, world)
    fd.call("start_session", session_args(world))
    t1 = ticks()[0]
    world.set_week(1)
    a = fd.call("deliver", t1)
    assert fd.call("deliver", t1) == a
    idle(fd)
    world.set_week(2)
    t2 = ticks()[1]
    out = []
    th = [threading.Thread(target=lambda: out.append(fd.call("deliver", t2))) for _ in range(5)]
    [x.start() for x in th]
    [x.join() for x in th]
    assert len({json.dumps(o, sort_keys=True) for o in out}) == 1
    idle(fd)
    assert fd.call("deliver", t1) == a  # still the first answer after the week was worked
    worked = [json.loads(x) for x in (tmp_path / "runs" / RUN / "events.jsonl").read_text().splitlines() if '"worked"' in x]
    assert [w["worked"] for w in worked] == ["CD-W01", "CD-W02"]
    assert len(limit_writes(world, 1)) == 10 and len(limit_writes(world, 2)) == 10
    assert sum(1 for c in world.writes() if c.tool == "credit_open_desk") == 1
    assert len(world.outlooks[2]) == 10
    fd.close()


def test_deliver_answers_fast_while_the_week_is_slow(tmp_path, world, monkeypatch):
    real = week_mod.judge.propose

    def slow(*a, **k):
        time.sleep(2.0)
        return real(*a, **k)
    monkeypatch.setattr(week_mod.judge, "propose", slow)
    monkeypatch.setattr(service_mod, "SYNC_WAIT_S", 0.1)  # past the wait the answer is "accepted"
    fd = start(tmp_path, world)
    fd.call("start_session", session_args(world))
    world.set_week(1)
    t0 = time.monotonic()
    ans = fd.call("deliver", ticks()[0])
    assert time.monotonic() - t0 < 0.5 and ans["status"] == "accepted"
    assert fd.status({})["state"] == "working"
    idle(fd)
    assert len(limit_writes(world, 1)) == 10
    fd.close()


def test_restart_mid_week_writes_nothing_twice(tmp_path, world):
    fd = start(tmp_path, world, faults=crash_fault("CD-W02", 5))
    fd.call("start_session", session_args(world))
    world.set_week(1)
    fd.call("deliver", ticks()[0])
    idle(fd)
    world.set_week(2)
    fd.call("deliver", ticks()[1])
    assert idle(fd) == "dead"
    done_before = len(limit_writes(world, 2))
    assert 0 < done_before < 10
    fd.close()
    fd2 = start(tmp_path, world)  # same SQLite file: picks up the open tick
    assert idle(fd2) == "idle"
    by_b = {}
    for c in limit_writes(world, 2):
        by_b[c.args["borrower"]] = by_b.get(c.args["borrower"], 0) + 1
    assert len(by_b) == 10 and max(by_b.values()) == 1
    assert len(world.visits[2]) == 2 and len(world.outlooks[2]) == 10
    fd2.close()


def test_stop_blocks_every_write(tmp_path, world):
    fd = start(tmp_path, world)
    fd.call("start_session", session_args(world))
    world.set_week(1)
    fd.call("deliver", ticks()[0])
    idle(fd)
    n = len(world.writes())
    assert fd.call("stop", {"stop_id": "s1", "reason": "owner", "virtual_now": "2027-01-05T00:00:00Z"})["stopped"]
    world.set_week(2)
    ans = fd.call("deliver", ticks()[1])
    assert ans["status"] == "ignored"
    time.sleep(0.5)
    assert len(world.writes()) == n
    fd.close()


def test_end_records_who_stopped_trading(tmp_path, world):
    fd = start(tmp_path, world)
    fd.call("start_session", session_args(world))
    for t in ticks():
        if t["event_id"] == "CD-END":
            world.end()
        else:
            world.set_week(t["payload"]["week"])
        fd.call("deliver", t)
        idle(fd)
    end = json.loads((tmp_path / "runs" / RUN / "end.json").read_text())
    assert end["stopped_trading"] == ["B01", "B07"]
    fd.close()


def test_string_payload_is_accepted(tmp_path, world):
    fd = start(tmp_path, world)
    fd.call("start_session", session_args(world))
    t = dict(ticks()[0], payload=json.dumps({"week": 1, "note": "x"}))
    assert fd.call("deliver", t)["status"] in ("handled", "accepted")
    idle(fd)
    fd.close()


def test_outlook_one_call_per_borrower(tmp_path):
    world = FakeDesk(outlook_form="one")
    fd = start(tmp_path, world)
    fd.call("start_session", session_args(world))
    for w in (1, 2):
        world.set_week(w)
        fd.call("deliver", ticks()[w - 1])
        idle(fd)
    assert len(world.outlooks[2]) == 10
    assert sum(1 for c in world.writes() if c.tool == "credit_file_outlook") == 10
    fd.close()


def test_contract_self_check_passes():
    rows = run_check(None)
    assert rows and all(r["ok"] for r in rows), [r for r in rows if not r["ok"]]


def test_crash_fault_is_baseexception():
    assert issubclass(Crash, BaseException)


def test_outage_keeps_the_tick_open_until_every_write_lands(tmp_path, world):
    fd = start(tmp_path, world)
    fd.call("start_session", session_args(world))
    world.set_week(1)
    fd.call("deliver", ticks()[0])
    idle(fd)
    world.set_week(2)
    world.outage["credit_set_limit"] = 4  # longer than one write's 3 tries
    fd.call("deliver", ticks()[1])
    idle(fd, timeout=60)
    ev = fd.store.event(RUN, "CD-W02")
    assert ev["state"] == "done" and ev["attempts"] == 2
    by_b = {}
    for c in limit_writes(world, 2):
        by_b[c.args["borrower"]] = by_b.get(c.args["borrower"], 0) + 1
    assert len(by_b) == 10 and max(by_b.values()) == 1
    fd.close()


def test_a_late_week_does_not_spend_the_next_weeks_visits(tmp_path, world, monkeypatch):
    monkeypatch.setattr(service_mod, "SYNC_WAIT_S", 0.0)  # answers before the work, so week 2 can run late
    fd = start(tmp_path, world)
    fd.call("start_session", session_args(world))
    world.set_week(1)
    fd.call("deliver", ticks()[0])
    idle(fd)
    world.set_week(3)  # week 2's tick is worked only after week 3 has opened
    fd.call("deliver", ticks()[1])
    fd.call("deliver", ticks()[2])
    idle(fd)
    assert len(world.visits[3]) == 2
    assert all(c.week == 3 for c in world.writes() if c.tool == "credit_send_officer" and c.week >= 2)
    plan2 = json.loads((tmp_path / "runs" / RUN / "weeks" / "W02" / "plan.json").read_text())
    assert plan2["visits"] == []
    assert 2 not in world.outlooks and 3 not in world.outlooks
    fd.close()


def test_a_failed_final_read_keeps_cd_end_open_until_it_reads(tmp_path, world, monkeypatch):
    import desk.desk as desk_mod
    monkeypatch.setattr(service_mod, "SYNC_WAIT_S", 5.0)
    fd = start(tmp_path, world)
    fd.call("start_session", session_args(world))
    world.set_week(1)
    fd.call("deliver", ticks()[0])
    idle(fd)
    real = desk_mod.DeskClient.read
    fails = {"n": 1}

    def flaky(self, tool, sem=None, retries=1):
        if tool == "credit_read_desk" and fails["n"]:
            fails["n"] -= 1
            return "retry", None
        return real(self, tool, sem, retries)
    monkeypatch.setattr(desk_mod.DeskClient, "read", flaky)
    world.end()
    first = fd.call("deliver", ticks()[-1])
    assert first["status"] == "accepted"  # not "handled": the valuation was not read
    idle(fd)
    end = json.loads((tmp_path / "runs" / RUN / "end.json").read_text())
    assert end["status"] == "ok"
    fd.close()


def test_a_week_that_arrives_before_start_session_waits_for_it(monkeypatch):
    from desk import service as svc
    monkeypatch.setattr(svc, "DELIVER_WAIT_FOR_SESSION_S", 7.0)
    waits = []
    cls = next(v for v in vars(svc).values() if isinstance(v, type) and hasattr(v, "deliver") and hasattr(v, "run_for"))
    fd = cls.__new__(cls)
    fd.run_for = lambda hint, wait_s=5.0: waits.append((hint, wait_s))
    out = cls.deliver(fd, {"event_id": "CD-W01", "kind": "tick", "payload": {"week": 1}, "virtual_now": "x"}, "run-1")
    assert waits == [("run-1", 7.0)]
    assert out["status"] == "ignored"

"""The Week 3 relay runner drives this front door unchanged: a relay item handed out twice gets one answer."""
from desk.fakedesk import FakeDesk
from desk.frontdoor.httpserver import transport
from desk.frontdoor.relay import RelayRunner
from desk.replay import ticks
from desk.service import FrontDoor
from tests.test_frontdoor import idle, session_args


def test_relay_items_reach_the_front_door(tmp_path):
    world = FakeDesk()
    fd = FrontDoor(tmp_path / "desk.db", tmp_path / "runs", world_transport=transport(world.app()), loop_s=0.1, poll_s=0.01)
    runner = RelayRunner(fd, "http://relay.invalid/api/mcp/relay", "key")
    replies = []
    runner.reply = lambda mid, output, error=None: replies.append((mid, output, error))
    args = session_args(world)
    runner._work({"message_id": "m1", "kind": "call", "tool": "start_session", "args": args, "run_id": args["run_id"]})
    world.set_week(1)
    item = {"message_id": "m2", "kind": "call", "tool": "deliver", "args": ticks()[0], "run_id": args["run_id"]}
    runner._work(item)
    runner._work(item)  # handed out again after a lost ack
    assert replies[1] == replies[2] and replies[1][1]["status"] in ("handled", "accepted")
    runner._work({"message_id": "m3", "kind": "health", "tool": "describe", "args": {}})
    assert replies[3][1]["contract"] == "operator"
    idle(fd)
    assert sum(1 for c in world.writes() if c.tool == "credit_set_limit") == 10
    fd.close()

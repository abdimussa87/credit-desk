"""``desk``: run the credit desk operator.

  desk relay  [--db PATH] [--runs DIR] [--env-file .env] [--model sonnet]
      connect out to Sim Hours over the relay (SIMHOURS_RELAY_URL, SIMHOURS_RELAY_KEY)
  desk local  [--port 8765] [--db PATH] [--runs DIR]
      serve MCP Streamable HTTP on http://127.0.0.1:<port>/mcp (loopback only)
  desk replay [--mode inprocess|subprocess|both] [--crash-at CD-W07|none] [--outlook-form batch|one]
      a whole quarter against the fake desk, with a duplicate tick and a restart mid-week
  desk check  [--url http://127.0.0.1:8765/mcp]
      Sim Hours's contract check rules, run locally (Week 3's self-check)

Secrets come from the environment or an env file; their values are never printed.
"""
import argparse
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .fakedesk import FakeDesk
from .frontdoor import contract, selfcheck
from .frontdoor.httpserver import LoopbackServer, McpApp, transport
from .frontdoor.mcpclient import McpClient, McpError
from .frontdoor.world import Crash
from .replay import EndpointDown, Replay
from .service import FrontDoor

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "state" / "desk.db"
DEFAULT_RUNS = ROOT / "runs"
ENV_NAMES = ("SIMHOURS_RELAY_URL", "SIMHOURS_RELAY_KEY", "SIMHOURS_ENDPOINT_ID", "DESK_MODEL", "NO_LLM")


def load_env(path: Path) -> list[str]:
    """KEY=VALUE lines into os.environ (existing values win). Returns the names only."""
    if not path.exists():
        return []
    names = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            names.append(k.strip())
    return names


def frontdoor_app(fd: FrontDoor) -> McpApp:
    def call_tool(name, args, headers):
        if name not in contract.TOOLS:
            raise KeyError(name)
        return fd.call(name, args, run_hint=headers.get("x-simhours-run-id"))
    return McpApp(contract.NAME, contract.VERSION, contract.mcp_tools, call_tool)


def crash_fault(event_id: str, nth: int = 3, hard: bool = False):
    """Die before the ``nth`` desk write of ``event_id``. Once."""
    state = {"n": 0, "fired": False}

    def fault(point, key, eid=None):
        if state["fired"] or eid != event_id or point != "before_call":
            return
        state["n"] += 1
        if state["n"] >= nth:
            state["fired"] = True
            logging.getLogger("desk.frontdoor").warning("injected crash before write %s", key)
            if hard:
                os._exit(137)
            raise Crash(f"injected crash before {key}")
    return fault


# ---------------------------------------------------------------------- endpoints for the replay
class DirectEndpoint:
    """The front door in this process; the fake desk behind an in-memory transport."""

    def __init__(self, db: Path, runs: Path, world: FakeDesk, crash_event: str | None):
        self.db, self.runs, self.world, self.crash_event = db, runs, world, crash_event
        self.fd = self._make(None)

    def _make(self, faults):
        return FrontDoor(self.db, self.runs, faults=faults, world_transport=transport(self.world.app()),
                         loop_s=0.2, poll_s=0.01)

    def call(self, tool, args, crash=False):
        if crash and self.crash_event:
            self.fd._faults = crash_fault(self.crash_event, 3)
        if self.fd.dead:
            raise EndpointDown()
        try:
            return self.fd.call(tool, args)
        except Crash:
            raise EndpointDown() from None

    def restart(self):
        self.fd.close()
        self.fd = self._make(None)

    def close(self):
        self.fd.close()


class SubprocessEndpoint:
    """``desk local`` in a child process, killed for real (os._exit) at the injected crash."""

    def __init__(self, db: Path, runs: Path, crash_event: str | None, log_path: Path):
        self.db, self.runs, self.crash_event, self.log_path = db, runs, crash_event, log_path
        self.proc = None
        self.start(crash=False)

    def start(self, crash: bool):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = {**os.environ, "NO_LLM": "1", "DESK_POLL_S": "0.05", "DESK_LOOP_S": "0.3"}
        env.pop("DESK_CRASH", None)
        if crash and self.crash_event:
            env["DESK_CRASH"] = f"{self.crash_event}:3"
        logf = open(self.log_path, "a")
        self.proc = subprocess.Popen([sys.executable, "-m", "desk.main", "local", "--port", str(port), "--db", str(self.db),
                                      "--runs", str(self.runs), "--env-file", "/dev/null"],
                                     env=env, stdout=logf, stderr=logf, cwd=str(ROOT))
        self.client = McpClient(f"http://127.0.0.1:{port}/mcp", None, timeout=60)
        for _ in range(200):
            try:
                self.client.call_tool("describe", {})
                return
            except McpError:
                time.sleep(0.05)
        raise RuntimeError("endpoint did not start")

    def call(self, tool, args, crash=False):
        if crash and self.crash_event:  # restart the child with the crash armed for this tick
            self.stop_child()
            self.start(crash=True)
        try:
            data, is_error, text = self.client.call_tool(tool, args, timeout=60)
        except McpError:
            if self.proc.poll() is not None:
                raise EndpointDown() from None
            raise
        if is_error:
            raise RuntimeError(text)
        return data

    def stop_child(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def restart(self):
        self.stop_child()
        self.start(crash=False)

    def close(self):
        self.stop_child()


def run_replay(mode: str, crash_at: str | None, outlook_form: str, out_root: Path, quiet: bool = False) -> dict:
    world = FakeDesk(outlook_form=outlook_form)
    runs = out_root / f"fake-replay-{mode}-{outlook_form}"
    shutil.rmtree(runs, ignore_errors=True)
    runs.mkdir(parents=True)
    os.environ.setdefault("NO_LLM", "1")
    with tempfile.TemporaryDirectory(prefix="desk-replay-") as d:
        db = Path(d) / "desk.db"
        server = None
        if mode == "subprocess":
            server = LoopbackServer(world.app())
            url = server.start()
            ep = SubprocessEndpoint(db, runs, crash_at, runs / "endpoint.log")
        else:
            url = "http://fake-desk.local/mcp"
            ep = DirectEndpoint(db, runs, world, crash_at)
        t0 = time.monotonic()
        try:
            rep = Replay(ep, world, url, crash_on=crash_at)
            rep.run()
        finally:
            ep.close()
            if server:
                server.stop()
    summary = rep.summary(runs)
    summary["seconds"] = round(time.monotonic() - t0, 1)
    (runs / "replay.json").write_text(json.dumps({"report": rep.report, "summary": summary}, indent=2, default=str))
    if not quiet:
        print(f"\n=== fake quarter ({mode}, outlooks {outlook_form}, crash at {crash_at or 'none'}) -> {runs}")
        for r in rep.report:
            print("  " + json.dumps(r, default=str)[:220])
        print(json.dumps(summary, indent=2, default=str))
    return summary


def replay_ok(s: dict) -> bool:
    return (not s["limit_set_twice_in_a_week"] and all(len(v) <= 2 for v in s["visits_per_week"].values())
            and all(s["outlooks_filed_weeks"].get(f"W{w:02d}") == 10 for w in (2, 6, 10)) and s["open_desk_calls"] == 1
            and not s["world_refusals"] and s["stopped_trading_recorded"] is not None)


def run_check(url: str | None) -> list[dict]:
    if url:
        client = McpClient(url, None, timeout=60)

        def call(tool, args, message_id=None):
            t0 = time.monotonic()
            try:
                data, is_error, _ = client.call_tool(tool, args)
            except McpError:
                return False, None, time.monotonic() - t0
            return not is_error, data, time.monotonic() - t0
        return selfcheck.run(call)
    with tempfile.TemporaryDirectory(prefix="desk-check-") as d:
        fd = FrontDoor(Path(d) / "desk.db", Path(d) / "runs", loop_s=None)
        client = McpClient("http://frontdoor.local/mcp", None, transport=transport(frontdoor_app(fd)))

        def call(tool, args, message_id=None):
            t0 = time.monotonic()
            data, is_error, _ = client.call_tool(tool, args)
            return not is_error, data, time.monotonic() - t0
        try:
            return selfcheck.run(call)
        finally:
            fd.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="desk", description="credit desk operator (operator@1.0.0)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("relay", "local"):
        p = sub.add_parser(name)
        p.add_argument("--db", default=str(DEFAULT_DB))
        p.add_argument("--runs", default=str(DEFAULT_RUNS))
        p.add_argument("--model", default=None, help="Claude Code model for the judgement layer (default sonnet)")
        p.add_argument("--env-file", default=str(ROOT / ".env"))
        if name == "local":
            p.add_argument("--host", default="127.0.0.1")
            p.add_argument("--port", type=int, default=8765)
        else:
            p.add_argument("--pollers", type=int, default=3)
    r = sub.add_parser("replay")
    r.add_argument("--mode", default="both", choices=["inprocess", "subprocess", "both"])
    r.add_argument("--crash-at", default="CD-W07")
    r.add_argument("--outlook-form", default="batch", choices=["batch", "one"])
    r.add_argument("--out", default=str(DEFAULT_RUNS))
    c = sub.add_parser("check")
    c.add_argument("--url", default=None)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if a.cmd == "replay":
        logging.getLogger().setLevel(logging.WARNING)
        crash = None if a.crash_at == "none" else a.crash_at
        modes = ["inprocess", "subprocess"] if a.mode == "both" else [a.mode]
        bad = 0
        for m in modes:
            s = run_replay(m, crash, a.outlook_form, Path(a.out))
            ok = replay_ok(s)
            print(f"{'PASS' if ok else 'FAIL'}  replay {m}")
            bad += not ok
        return 1 if bad else 0
    if a.cmd == "check":
        rows = run_check(a.url)
        for row in rows:
            print(f"{'PASS' if row['ok'] else 'FAIL'}  {row['rule']:<18} {row['tool']}")
        return 0 if all(r["ok"] for r in rows) else 1

    names = load_env(Path(a.env_file))
    if names:
        logging.info("env file read: %s", ", ".join(n for n in names if n in ENV_NAMES or n.startswith("SIMHOURS_")))
    faults = None
    if os.environ.get("DESK_CRASH"):
        eid, nth = os.environ["DESK_CRASH"].rsplit(":", 1)
        faults = crash_fault(eid, int(nth), hard=True)
    model = a.model or os.environ.get("DESK_MODEL") or "sonnet"
    fd = FrontDoor(Path(a.db), Path(a.runs), model=model, faults=faults,
                   loop_s=float(os.environ.get("DESK_LOOP_S") or 5), poll_s=float(os.environ.get("DESK_POLL_S") or 3))
    logging.info("credit desk ready: judgement %s, state %s, runs %s",
                 "rules only (NO_LLM=1)" if os.environ.get("NO_LLM") == "1" else f"claude-code/{model}", a.db, a.runs)
    try:
        if a.cmd == "local":
            server = LoopbackServer(frontdoor_app(fd), host=a.host, port=a.port)
            logging.info("serving MCP on %s", server.start())
            try:
                while True:
                    time.sleep(3600)
            except KeyboardInterrupt:
                server.stop()
            return 0
        url, key = os.environ.get("SIMHOURS_RELAY_URL"), os.environ.get("SIMHOURS_RELAY_KEY")
        if not url or not key:
            logging.error("set SIMHOURS_RELAY_URL and SIMHOURS_RELAY_KEY (in the environment or %s)", a.env_file)
            return 2
        from .frontdoor.relay import RelayRunner
        runner = RelayRunner(fd, url, key, pollers=a.pollers)
        logging.info("relay: polling %s", url)
        try:
            runner.run()
        except KeyboardInterrupt:
            pass
        return 3 if runner.refused else 0
    finally:
        fd.close()


if __name__ == "__main__":
    sys.exit(main())

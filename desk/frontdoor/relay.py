"""(Reused unchanged in logic from the Week 3 repo, opagent/frontdoor/relay.py.)

The relay track: connect out to Sim Hours's relay MCP server (``/api/mcp/relay``) with the endpoint's
relay key, long-poll the inbox and answer each item. No public URL is needed.

Relay tools: ``endpoint_inbox_next {wait_s}`` gives the next item or
null; ``endpoint_inbox_ack {message_id}`` says we have it; ``endpoint_reply {message_id, output | error}``
answers it (the first answer wins). An item not acknowledged nor answered in 30 s is handed out again
with the same ``message_id``, so answers are stored by message id and a repeat gets the stored one.

Item kinds: ``call`` and ``health`` (a contract tool with ``args``), ``webhook`` (a world event such as
``approval.decided``), ``probe``. ``deadline_ms`` is an absolute wall time in ms.

Failures back off (1, 2, 4 ... 60 s, with jitter). A refused key (HTTP 401 or 403) ends the runner:
no retry can fix it. The key is a bearer secret: it is never logged.
"""
import logging
import random
import threading
import time

from .mcpclient import McpClient, McpError

log = logging.getLogger("desk.relay")


def backoff_s(failures: int) -> float:
    return min(60.0, 2.0 ** max(0, failures - 1)) * random.uniform(0.8, 1.2)


class RelayRunner:
    def __init__(self, fd, url: str, key: str, pollers: int = 3, wait_s: float = 20.0):
        self.fd, self.url, self._key = fd, url, key
        self.pollers, self.wait_s = pollers, wait_s
        self.stop_event = threading.Event()
        self.refused = False
        self.replier = McpClient(url, key, timeout=30, client_name="credit-desk-relay")

    def __repr__(self):
        return f"RelayRunner({self.url!r})"

    def _tool(self, client: McpClient, name: str, args: dict, timeout: float | None = None) -> dict:
        data, is_error, text = client.call_tool(name, args, timeout=timeout)
        if is_error:
            raise McpError(f"{name}: {text[:200]}")
        return data if isinstance(data, dict) else {}

    def run(self):
        threads = [threading.Thread(target=self._poll, args=(i,), daemon=True, name=f"relay-poll-{i}")
                   for i in range(self.pollers)]
        for t in threads:
            t.start()
        try:
            while not self.stop_event.is_set() and any(t.is_alive() for t in threads):
                self.stop_event.wait(1.0)
        finally:
            self.stop_event.set()

    def _poll(self, n: int):
        client = McpClient(self.url, self._key, timeout=self.wait_s + 15, client_name=f"credit-desk-relay-{n}")
        failures = 0
        while not self.stop_event.is_set():
            try:
                found = self._tool(client, "endpoint_inbox_next", {"wait_s": self.wait_s})
            except McpError as e:
                if e.status in (401, 403):
                    log.error("the relay refused the key (HTTP %s): stopping", e.status)
                    self.refused = True
                    self.stop_event.set()
                    return
                failures += 1
                delay = backoff_s(failures)
                log.warning("poller %d: %s; retrying in %.1f s", n, str(e)[:120], delay)
                client.reset()
                self.stop_event.wait(delay)
                continue
            failures = 0
            item = found.get("item")
            if isinstance(item, dict) and item.get("message_id"):
                log.info("item %s %s %s", item.get("kind"), item.get("tool") or item.get("type") or "", item["message_id"])
                threading.Thread(target=self._ack, args=(item["message_id"],), daemon=True).start()
                threading.Thread(target=self._work, args=(item,), daemon=True, name="relay-item").start()

    def _ack(self, message_id: str):
        try:
            self._tool(self.replier, "endpoint_inbox_ack", {"message_id": message_id}, timeout=20)
        except McpError as e:
            log.warning("ack %s: %s", message_id, str(e)[:120])

    def _work(self, item: dict):
        mid = item["message_id"]
        seen = self.fd.store.message(mid)
        if seen and (seen["output"] is not None or seen["error"] is not None):
            self.reply(mid, seen["output"], seen["error"])
            return
        self.fd.store.add_message(mid, item.get("kind"), item.get("tool"), item.get("run_id"))
        output, error = None, None
        try:
            output = self.handle(item)
        except Exception as e:  # the item failed: say so, never crash the loop
            log.exception("item %s failed", mid)
            error = {"code": "tool_error", "message": type(e).__name__}
        self.fd.store.answer_message(mid, output, error)
        self.reply(mid, output, error)

    def handle(self, item: dict) -> dict:
        kind = item.get("kind")
        if kind in ("call", "health"):
            deadline = item.get("deadline_ms")
            remaining = None
            if isinstance(deadline, (int, float)):
                remaining = deadline / 1000 - time.time() if deadline > 1e12 else deadline / 1000
            return self.fd.call(str(item.get("tool") or "describe"), dict(item.get("args") or {}),
                                run_hint=item.get("run_id"), deadline_s=remaining)
        if kind == "webhook":
            return self.fd.webhook(item)
        if kind == "probe":
            return {"status": 200, "body": self.fd.describe({})}
        raise ValueError(f"unknown item kind {kind}")

    def reply(self, mid: str, output, error=None):
        args = {"message_id": mid, **({"error": error} if error else {"output": output})}
        for attempt in range(3):
            try:
                self._tool(self.replier, "endpoint_reply", args, timeout=20)
                return
            except McpError as e:
                log.warning("reply %s failed (%s), retrying", mid, str(e)[:120])
                self.replier.reset()
                time.sleep(1 + attempt)

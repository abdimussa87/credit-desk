"""The desk's tools on the run's world MCP door: schema discovery, argument building, the outbox.

We do not know the desk tools' argument names before the first run. ``DeskClient.discover`` calls
``tools/list`` once, records it verbatim, and every call builds its arguments from that schema: our
meaning (``borrower``, ``limit``, ``reason``, ``page``, ``percent``) goes to the first property whose
name is a known synonym. A required property we cannot fill is logged and the call is not sent.

Every call, read or write, goes into ``calls.jsonl`` with its full raw result and error text.

Writes go through an outbox keyed by facts (``limit:W05:B03``). A done or refused write is never sent
again. A write whose answer was lost in a crash (state ``intent``) is sent again only when the tool
is safe to repeat (same limit, same outlook) or takes an idempotency key; an officer visit is not
repeated (it would spend a second visit), it is marked ``unknown`` and logged.
"""
import logging
import threading
import time

from .frontdoor.mcpclient import McpClient, McpError
from .frontdoor.world import STOP_WAIT_S, WRITE_TIMEOUT_S, Crash, classify, token_of, url_of

log = logging.getLogger("desk.tools")

SYN = {
    "borrower": ["borrower", "borrower_id", "borrower_code", "code", "account", "id"],
    "limit": ["limit", "new_limit", "limit_kbirr", "limit_k", "amount", "value"],
    "reason": ["reason", "rationale", "note", "notes", "why", "comment"],
    "page": ["page", "page_id", "name", "which", "id"],
    "week": ["week", "week_no", "week_number"],
    "percent": ["percent", "pct", "probability", "chance", "outlook", "p", "value"],
    "idempotency_key": ["idempotency_key", "idem_key", "request_id"],
}
#: Writes that do no harm when sent twice with the same arguments.
SAFE_REPEAT = {"credit_set_limit", "credit_file_outlook", "credit_open_desk", "credit_ask_security"}
READS = {"view", "credit_read_desk", "credit_read_file", "credit_read_statement", "credit_read_page"}


def _norm(s) -> str:
    return str(s).lower().replace("-", "_").replace(" ", "_")


def _coerce(value, prop: dict, meaning: str):
    t = prop.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), None)
    if meaning == "percent" and isinstance(value, (int, float)):
        mx = prop.get("maximum")
        if isinstance(mx, (int, float)) and mx <= 1:
            value = value / 100.0
    if prop.get("enum"):
        want = _norm(value)
        for e in prop["enum"]:
            if _norm(e) == want:
                return e
        for e in prop["enum"]:
            if want in _norm(e) or _norm(e) in want:
                return e
    if t == "integer":
        return int(round(float(value)))
    if t == "number":
        return float(value)
    if t == "string":
        return str(value)
    return value


def build_args(schema: dict | None, sem: dict) -> tuple[dict, list[str]]:
    """Map our meanings to the schema's property names. Returns (args, problems)."""
    schema = schema if isinstance(schema, dict) else {}
    props = schema.get("properties") or {}
    problems: list[str] = []
    if not props:  # nothing discovered: send our own names (and say so)
        args = {k: v for k, v in sem.items() if k != "idempotency_key" and v is not None}
        if sem:
            problems.append("no input schema: sent our own argument names")
        return args, problems
    args, used = {}, set()
    for meaning, value in sem.items():
        if value is None:
            continue
        names = SYN.get(meaning, [meaning])
        hit = next((p for p in props if p not in used and _norm(p) == meaning), None)
        if hit is None:
            hit = next((n for n in names if n in props and n not in used), None)
        if hit is None:
            if meaning != "idempotency_key":
                problems.append(f"no property for {meaning}")
            continue
        used.add(hit)
        try:
            args[hit] = _coerce(value, props[hit] or {}, meaning)
        except (TypeError, ValueError):
            problems.append(f"cannot coerce {meaning}={value!r} to {props[hit]}")
    for req in schema.get("required") or []:
        if req not in args:
            problems.append(f"required property {req} not filled")
    return args, problems


def missing_required(schema: dict | None, args: dict) -> list[str]:
    schema = schema if isinstance(schema, dict) else {}
    return [r for r in schema.get("required") or [] if r not in args]


class DeskClient:
    """One run's desk door, its recorder and its outbox."""

    def __init__(self, store, run_id: str, world: dict, recorder, transport=None, faults=None):
        self.store, self.run_id, self.rec = store, run_id, recorder
        self.faults = faults or (lambda point, key, event_id=None: None)
        url = url_of(world or {})
        self.client = None
        if url and str(url).startswith(("http://", "https://")):
            self.client = McpClient(str(url), token_of(world or {}), timeout=20.0, client_name="credit-desk",
                                    transport=transport)
        self.tools: dict[str, dict] = {}
        self.gate = threading.Lock()
        self.stopped = False

    # ------------------------------------------------------------------ discovery
    def discover(self) -> dict[str, dict]:
        if self.client is None:
            raise RuntimeError("no usable world door (world.mcp_url)")
        try:
            listed = self.client.list_tools()
        except McpError as e:
            self.rec.append("calls.jsonl", {"tool": "tools/list", "status": "error", "error": str(e)})
            raise
        self.rec.put_json("tools_list.json", listed)
        self.rec.append("calls.jsonl", {"tool": "tools/list", "status": "ok", "result": listed})
        self.tools = {t.get("name"): t for t in listed if isinstance(t, dict)}
        return self.tools

    def schema(self, tool: str) -> dict:
        t = self.tools.get(tool) or {}
        return t.get("inputSchema") or t.get("input_schema") or {}

    def has(self, tool: str) -> bool:
        return not self.tools or tool in self.tools

    def is_stopped(self) -> bool:
        return self.stopped or self.store.is_stopped(self.run_id)

    # ------------------------------------------------------------------ raw call with full logging
    def _call(self, tool: str, args: dict, timeout: float | None, note: dict) -> tuple[str, object]:
        t0 = time.monotonic()
        row = {"tool": tool, "args": args, **note}
        if self.client is None:
            row.update(status="refused", error="no world door")
            self.rec.append("calls.jsonl", row)
            return "refused", {"error": "no world door"}
        try:
            data, is_error, text = self.client.call_tool(tool, args, timeout=timeout)
        except McpError as e:
            status = "refused" if e.status in (401, 403) else "retry"
            row.update(status=status, error=str(e), seconds=round(time.monotonic() - t0, 2))
            self.rec.append("calls.jsonl", row)
            return status, {"error": str(e)[:300]}
        status, resp = classify(data, is_error, text)
        row.update(status=status, seconds=round(time.monotonic() - t0, 2), is_error=is_error, result=data)
        if is_error or status != "ok":
            row["error"] = text if is_error else resp
            log.warning("tool %s %s: %s", tool, status, (text or str(resp))[:300])
        self.rec.append("calls.jsonl", row)
        return status, resp

    def read(self, tool: str, sem: dict | None = None, retries: int = 1) -> tuple[str, object]:
        if self.is_stopped():
            return "stopped", None
        args, problems = build_args(self.schema(tool), sem or {})
        if problems and missing_required(self.schema(tool), args):
            self.rec.append("calls.jsonl", {"tool": tool, "status": "not_sent", "sem": sem, "problems": problems})
            return "refused", {"error": "; ".join(problems)}
        status, resp = "retry", None
        for attempt in range(retries + 1):
            status, resp = self._call(tool, args, 20.0, {"kind": "read", "attempt": attempt + 1,
                                                         **({"problems": problems} if problems else {})})
            if status != "retry":
                break
            time.sleep(1.0)
        return status, resp

    # ------------------------------------------------------------------ writes through the outbox
    def write(self, event_id: str, key: str, tool: str, sem: dict | None, raw: dict | None = None) -> tuple[str, object]:
        """Send one write through the outbox. ``sem`` is mapped to the schema; ``raw`` is sent as built
        (the batch outlook form), with the idempotency key added when the schema has a property for it."""
        row = self.store.write_row(self.run_id, key)
        if row and row["state"] in ("done", "refused", "unknown"):
            return {"done": "ok"}.get(row["state"], row["state"]), row["result"]
        if self.is_stopped():
            return "stopped", None
        if row:
            args = row["args"]  # replay exactly what was meant the first time
            idem = any(n in args for n in SYN["idempotency_key"])
            if tool not in SAFE_REPEAT and not idem and row["state"] == "intent":
                self.store.finish_write(self.run_id, key, "unknown", {"error": "answer lost in a crash; not repeated"})
                self.rec.append("calls.jsonl", {"tool": tool, "key": key, "status": "unknown",
                                                "error": "answer lost in a crash; not repeated (not safe to repeat)"})
                return "unknown", None
        else:
            if raw is not None:
                args, problems = dict(raw), []
                props = (self.schema(tool) or {}).get("properties") or {}
                idem = next((n for n in SYN["idempotency_key"] if n in props), None)
                if idem:
                    args[idem] = key
            else:
                args, problems = build_args(self.schema(tool), {**(sem or {}), "idempotency_key": key})
            if missing_required(self.schema(tool), args) and not problems:
                problems = [f"required property {r} not filled" for r in missing_required(self.schema(tool), args)]
            if missing_required(self.schema(tool), args):
                self.store.add_intent(self.run_id, key, event_id, tool, args)
                self.store.finish_write(self.run_id, key, "refused", {"error": "; ".join(problems)})
                self.rec.append("calls.jsonl", {"tool": tool, "key": key, "status": "not_sent", "sem": sem,
                                                "problems": problems})
                return "refused", {"error": "; ".join(problems)}
            self.store.add_intent(self.run_id, key, event_id, tool, args)
        self.faults("before_call", key, event_id)
        repeatable = tool in SAFE_REPEAT or any(n in args for n in SYN["idempotency_key"])
        status, resp = "retry", None
        for attempt in range(3 if repeatable else 1):  # an outage: try again, but never spend a visit twice
            if attempt:
                time.sleep(1.5 * attempt)
            with self.gate:
                if self.is_stopped():
                    return "stopped", None
                status, resp = self._call(tool, args, WRITE_TIMEOUT_S,
                                          {"kind": "write", "key": key, "event_id": event_id, "attempt": attempt + 1})
            if status != "retry":
                break
        self.faults("after_call", key, event_id)
        self.store.finish_write(self.run_id, key, {"ok": "done", "refused": "refused"}.get(status, "intent"), resp)
        return status, resp

    def stop(self, wait_s: float = STOP_WAIT_S) -> tuple[bool, int]:
        """Set the flag, then wait until no write is in flight. (no write in flight, writes left undone)."""
        self.stopped = True
        quiet = self.gate.acquire(timeout=wait_s)
        if quiet:
            self.gate.release()
        left = self.store.val("select count(*) from writes where run_id=? and state='intent'", self.run_id)
        return quiet, int(left or 0)

    def close(self):
        if self.client:
            self.client.close()


__all__ = ["DeskClient", "build_args", "Crash", "READS", "SAFE_REPEAT"]

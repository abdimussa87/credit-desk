"""(Reused from the Week 3 repo, opagent/frontdoor/httpserver.py.)

MCP over Streamable HTTP, server side, with the standard library only.

``McpApp`` turns JSON-RPC (``initialize``, ``tools/list``, ``tools/call``, ``ping``) into calls on two
functions. ``LoopbackServer`` serves an app on 127.0.0.1 only (a threaded ``http.server``). ``transport``
wraps an app as an ``httpx.MockTransport``, so tests reach it with no socket at all.

Answers are plain JSON (``application/json``), which the Streamable HTTP spec allows and which Sim Hours's
client reads (it accepts JSON or SSE). A tool's output goes out both as ``structuredContent`` and as
JSON text.
"""
import ipaddress
import json
import logging
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

log = logging.getLogger("desk.mcp")
PROTOCOLS = ("2025-06-18", "2025-03-26", "2025-11-25")


class ToolFailure(Exception):
    """A tool error the caller should see as ``isError`` (not a protocol error)."""


class McpApp:
    def __init__(self, name: str, version: str, list_tools, call_tool, token: str | None = None):
        self.name, self.version = name, version
        self.list_tools, self.call_tool = list_tools, call_tool
        self.token = token

    def handle(self, body: bytes, headers) -> tuple[int, dict, bytes]:
        h = {k.lower(): v for k, v in dict(headers).items()}
        if self.token and h.get("authorization") != f"Bearer {self.token}":
            return 401, {"content-type": "application/json"}, b'{"error":"unauthorized"}'
        try:
            msg = json.loads(body or b"{}")
        except ValueError:
            return 400, {"content-type": "application/json"}, json.dumps(_err(None, -32700, "parse error")).encode()
        out_headers = {"content-type": "application/json"}
        if isinstance(msg, list):
            replies = [r for r in (self._one(m, h, out_headers) for m in msg) if r is not None]
            return (200, out_headers, json.dumps(replies).encode()) if replies else (202, out_headers, b"")
        reply = self._one(msg, h, out_headers)
        if reply is None:
            return 202, out_headers, b""
        return 200, out_headers, json.dumps(reply, default=str).encode()

    def _one(self, msg: dict, h: dict, out_headers: dict):
        mid, method = msg.get("id"), msg.get("method", "")
        if mid is None:  # a notification
            return None
        if method == "initialize":
            asked = (msg.get("params") or {}).get("protocolVersion")
            out_headers["mcp-session-id"] = uuid.uuid4().hex
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": self.name, "version": self.version}}}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": self.list_tools()}}
        if method == "tools/call":
            p = msg.get("params") or {}
            try:
                out = self.call_tool(p.get("name", ""), p.get("arguments") or {}, h)
            except ToolFailure as e:
                return {"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": str(e)}], "isError": True}}
            except KeyError as e:
                return _err(mid, -32602, f"unknown tool {e}")
            except Exception as e:  # a bug on our side: say so without the details
                log.exception("tool %s failed", p.get("name"))
                return {"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": f"internal_error: {type(e).__name__}"}], "isError": True}}
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": json.dumps(out, default=str)}],
                "structuredContent": out, "isError": False}}
        return _err(mid, -32601, f"method not found: {method}")


def _err(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def transport(app: McpApp) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        status, headers, body = app.handle(request.content, request.headers)
        return httpx.Response(status, headers=headers, content=body)
    return httpx.MockTransport(handler)


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class LoopbackServer:
    """Serves one app at ``http://127.0.0.1:<port><path>``. Refuses any non-loopback host."""

    def __init__(self, app: McpApp, host: str = "127.0.0.1", port: int = 0, path: str = "/mcp"):
        if not is_loopback(host):
            raise ValueError(f"refusing to bind {host}: the local server binds loopback only")
        self.app, self.path = app, path
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):  # quiet; never logs bodies
                pass

            def _send(self, status, headers, body):
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def do_POST(self):
                if self.path.split("?")[0].rstrip("/") != outer.path.rstrip("/"):
                    return self._send(404, {"content-type": "text/plain"}, b"not found")
                n = int(self.headers.get("content-length") or 0)
                status, headers, body = outer.app.handle(self.rfile.read(n), self.headers)
                self._send(status, headers, body)

            def do_GET(self):
                self._send(405, {"allow": "POST"}, b"")

            def do_DELETE(self):
                self._send(200, {}, b"")

        self.httpd = ThreadingHTTPServer((host, port), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="mcp-http")

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}{self.path}"

    def start(self) -> str:
        self.thread.start()
        return self.url

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

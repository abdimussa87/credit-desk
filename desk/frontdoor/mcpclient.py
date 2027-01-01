"""(Reused from the Week 3 repo, opagent/frontdoor/mcpclient.py.)

A minimal MCP client over Streamable HTTP (plain JSON-RPC POSTs), safe to share between threads.

The same shape as the Week 2 harness's ``harness/minimcp.py``: ``initialize`` once, keep the
``Mcp-Session-Id``, read a JSON or an SSE answer. Never logs the bearer token.
"""
import itertools
import json
import threading

import httpx

PROTOCOL = "2025-06-18"


class McpError(Exception):
    """A transport or protocol failure (``status`` is the HTTP status when there was one)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class McpClient:
    def __init__(self, url: str, token: str | None, timeout: float = 30.0, client_name: str = "credit-desk",
                 transport: httpx.BaseTransport | None = None):
        self.url, self._token = url, token
        self.http = httpx.Client(timeout=httpx.Timeout(timeout, connect=10.0), transport=transport)
        self.session_id: str | None = None
        self.ids = itertools.count(1)
        self.lock = threading.Lock()
        self.ready = False
        self.client_name = client_name

    def __repr__(self):  # never show the token
        return f"McpClient({self.url!r})"

    def _headers(self):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "MCP-Protocol-Version": PROTOCOL}
        if self._token:
            h["Authorization"] = f"Bearer {self._token}"
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        return h

    @staticmethod
    def _read(resp: httpx.Response, want_id):
        ctype = resp.headers.get("content-type", "")
        if "text/event-stream" in ctype:
            for line in resp.text.splitlines():
                if line.startswith("data:"):
                    try:
                        msg = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    if isinstance(msg, dict) and msg.get("id") == want_id:
                        return msg
            raise McpError("no answer in the event stream")
        return resp.json() if resp.content else {}

    def _post(self, method: str, params: dict | None = None, notify: bool = False, timeout: float | None = None):
        body = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})}
        rid = None
        if not notify:
            rid = next(self.ids)
            body["id"] = rid
        try:
            r = self.http.post(self.url, json=body, headers=self._headers(),
                               timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT)
        except httpx.HTTPError as e:
            raise McpError(f"{type(e).__name__}: {str(e)[:200]}") from None
        if r.status_code == 404 and self.session_id:
            self.ready, self.session_id = False, None
            raise McpError("session expired", 404)
        if r.status_code >= 400:
            raise McpError(f"HTTP {r.status_code}", r.status_code)
        if "mcp-session-id" in r.headers:
            self.session_id = r.headers["mcp-session-id"]
        if notify:
            return None
        msg = self._read(r, rid)
        if "error" in msg:
            raise McpError(json.dumps(msg["error"])[:300])
        return msg.get("result", {})

    def connect(self):
        with self.lock:
            if self.ready:
                return
            self._post("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                      "clientInfo": {"name": self.client_name, "version": "0.2"}})
            self._post("notifications/initialized", notify=True)
            self.ready = True

    def call_tool(self, name: str, args: dict, timeout: float | None = None):
        """``(data, is_error, text)``: structuredContent (else the JSON text), the error flag, the text."""
        self.connect()
        try:
            res = self._post("tools/call", {"name": name, "arguments": args}, timeout=timeout)
        except McpError as e:
            if e.status != 404:
                raise
            self.connect()
            res = self._post("tools/call", {"name": name, "arguments": args}, timeout=timeout)
        text = "".join(c.get("text", "") for c in res.get("content") or [] if isinstance(c, dict))
        data = res.get("structuredContent")
        if data is None:
            try:
                data = json.loads(text) if text else {}
            except ValueError:
                data = {"text": text}
        return data, bool(res.get("isError")), text

    def list_tools(self) -> list[dict]:
        self.connect()
        return self._post("tools/list", {}).get("tools", [])

    def reset(self):
        with self.lock:
            self.ready, self.session_id = False, None

    def close(self):
        self.http.close()

"""The run's world door (Sim Hours's MCP server for the run) and the outbox in front of it.

(Reused from the Week 3 repo, opagent/frontdoor/world.py: the door and the answer classifier. The
outbox moved to ``desk/desk.py``, because the credit desk builds its arguments from the discovered schema.)

Answers are classified: ``ok``; ``retry`` (an outage: ``service_unavailable``, a timeout, a 5xx);
``refused`` (the world said no for a reason; trying again changes nothing); ``stopped``.
"""
from .mcpclient import McpClient, McpError

#: A world write may take this long; stop waits STOP_WAIT_S for it (stop has 15 s).
WRITE_TIMEOUT_S = 8.0
STOP_WAIT_S = 11.0
RETRYABLE = ("service_unavailable", "unavailable", "timeout", "temporarily")


class Crash(BaseException):
    """Raised by a test fault hook to stand for the process dying at that point."""


def token_of(world: dict) -> str | None:
    """The operator principal's bearer token from start_session's ``world`` (endpoint_runs.envelope)."""
    for k in ("app_token", "operator_token", "agent_token"):
        if world.get(k):
            return str(world[k])
    for k, v in world.items():  # the credit desk's principal is "app"; take any other *_token too
        if k.endswith("_token") and k not in ("webhook_token",) and isinstance(v, str) and v:
            return v
    auth = ((world.get("mcp") or {}).get("headers") or {}).get("Authorization", "")
    return auth.split(" ", 1)[1] if auth.lower().startswith("bearer ") else None


def url_of(world: dict) -> str | None:
    return world.get("mcp_url") or (world.get("mcp") or {}).get("url")


def classify(data, is_error: bool, text: str) -> tuple[str, object]:
    """``(status, response)`` from a tool result (Sim Hours wraps it as {ok, data: {status, response}, error})."""
    if is_error:
        code = text or "tool_error"
        return ("retry" if any(r in code.lower() for r in RETRYABLE) else "refused"), {"error": code[:300]}
    if isinstance(data, dict) and data.get("ok") is False:
        err = data.get("error")
        code = str(err.get("code") if isinstance(err, dict) else err or "tool_error")
        return ("retry" if any(r in code.lower() for r in RETRYABLE) else "refused"), {"error": code[:300]}
    resp = data
    if isinstance(data, dict) and "ok" in data and "data" in data:
        inner = data["data"]
        resp = inner.get("response", inner) if isinstance(inner, dict) else {"value": inner}
    if isinstance(resp, dict) and isinstance(resp.get("error"), str):
        code = resp["error"]
        return ("retry" if any(r in code.lower() for r in RETRYABLE) else "refused"), resp
    if isinstance(resp, dict) and resp.get("ok") is False:
        return "refused", resp
    return "ok", resp


class WorldDoor:
    """MCP client to one run's world door, as the operator principal."""

    def __init__(self, world: dict, timeout: float = 20.0, transport=None):
        url = url_of(world)
        if not url or not str(url).startswith(("http://", "https://")):
            raise ValueError("world.mcp_url is not an http(s) URL")
        self.client = McpClient(str(url), token_of(world), timeout=timeout, client_name="credit-desk",
                                transport=transport)

    def call(self, tool: str, args: dict, timeout: float | None = None) -> tuple[str, object]:
        try:
            data, is_error, text = self.client.call_tool(tool, args, timeout=timeout)
        except McpError as e:
            if e.status in (401, 403):
                return "refused", {"error": f"http_{e.status}"}
            return "retry", {"error": str(e)[:300]}
        return classify(data, is_error, text)

    def close(self):
        self.client.close()

"""(Reused from the Week 3 operator-agent repo, opagent/frontdoor/contract.py.)

The operator@1.0.0 contract, read from the contract file next to this module.

Sim Hours checks every answer against the tool's output_schema, so
the front door checks its own answers the same way before it sends them.
"""
from functools import lru_cache
from pathlib import Path

import jsonschema
import yaml

CONTRACT = "operator"
CONTRACT_VERSION = "1"
NAME = "credit-desk-operator"
VERSION = "0.1.0"
TOOLS = ("describe", "start_session", "deliver", "status", "stop")
DELIVER_STATUSES = ("handled", "deferred", "ignored", "accepted")
STATES = ("working", "idle", "stopped", "restarting")


@lru_cache(maxsize=1)
def spec() -> dict:
    return yaml.safe_load((Path(__file__).with_name("operator-1.0.0.yaml")).read_text())


def tool(name: str) -> dict:
    for t in spec()["tools"]:
        if t["name"] == name:
            return t
    raise KeyError(name)


def input_schema(name: str) -> dict:
    return tool(name).get("input_schema") or {"type": "object", "properties": {}}


def output_schema(name: str) -> dict:
    return tool(name)["output_schema"]


def timeout_s(name: str) -> float:
    return float(tool(name)["timeout_s"]["default"])


def check_output(name: str, output: dict) -> None:
    """Raise if ``output`` breaks the tool's output_schema."""
    jsonschema.validate(output, output_schema(name))


def check_input(name: str, args: dict) -> str | None:
    """The first problem with ``args``, or None."""
    try:
        jsonschema.validate(args, input_schema(name))
    except jsonschema.ValidationError as e:
        return f"{e.message} at {list(e.absolute_path)}"
    return None


def mcp_tools() -> list[dict]:
    """``tools/list`` entries: the contract's own schemas."""
    out = []
    for t in spec()["tools"]:
        out.append({"name": t["name"], "description": t["description"],
                    "inputSchema": t.get("input_schema") or {"type": "object", "properties": {}},
                    "outputSchema": t["output_schema"]})
    return out

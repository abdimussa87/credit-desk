"""(Reused from the Week 3 repo, opagent/frontdoor/selfcheck.py.)

A local version of Sim Hours's contract check (the "Check contract" button), for operator@1.0.0 over the relay: no ``signature`` rule (the relay session is the
authority) and no ``change`` rule (operator has no change tool and its start tool has no ``kind``).

Inputs are sampled this way: every required field, a string ``check-<name>``, ``virtual_now`` and
``*_at`` the fixed instant ``2026-01-05T08:00:00+00:00``, objects filled recursively, arrays empty. The
same field name gets the same value in every tool.
"""
import json

import jsonschema

from . import contract

CHECK_TIME = "2026-01-05T08:00:00+00:00"


def _sample(name, schema, values):
    if name in values:
        return values[name]
    schema = schema if isinstance(schema, dict) else {}
    if "const" in schema:
        return schema["const"]
    if schema.get("enum"):
        return schema["enum"][0]
    kind = schema.get("type")
    if kind == "object":
        return sample_args(schema, values)
    if kind == "array":
        return []
    if kind == "boolean":
        return True
    if kind in ("integer", "number"):
        return 1
    value = CHECK_TIME if name == "virtual_now" or name.endswith("_at") else f"check-{name}"
    values[name] = value
    return value


def sample_args(schema, values=None):
    values = values if values is not None else {}
    props = schema.get("properties") or {}
    return {k: _sample(k, props.get(k), values) for k in schema.get("required") or []}


def canonical(v) -> str:
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def run(call) -> list[dict]:
    """``call(tool, args, message_id=None) -> (ok, output, seconds)``. One row per rule, as the "Check contract" button reports."""
    spec = contract.spec()
    rows, values, first = [], {}, {}
    health = spec["health"]
    ok, out, secs = call(health["tool"], {})
    good = ok and secs <= health["timeout_s"] and all((out or {}).get(k) == v for k, v in health["expect"].items())
    rows.append({"rule": "health", "tool": health["tool"], "ok": good})
    tools = sorted(spec["tools"], key=lambda t: t["name"] != spec["start_tool"])
    for t in tools:
        args = sample_args(t.get("input_schema") or {}, values)
        ok, out, secs = call(t["name"], args)
        valid = ok and jsonschema.Draft202012Validator(t["output_schema"]).is_valid(out)
        rows.append({"rule": "answers", "tool": t["name"], "ok": ok})
        rows.append({"rule": "deadline", "tool": t["name"], "ok": ok and secs <= t["timeout_s"]["default"]})
        rows.append({"rule": "output_schema", "tool": t["name"], "ok": valid})
        first[t["name"]] = (args, out)
        for k, v in (out or {}).items():
            if isinstance(v, str) and v and k.endswith("_id") and k not in values:
                values[k] = v
    for t in spec["tools"]:
        if not t.get("idempotent_on"):
            continue
        args, out = first[t["name"]]
        ok, again, _ = call(t["name"], args)
        rows.append({"rule": "idempotent", "tool": t["name"], "ok": ok and canonical(again) == canonical(out)})
    dup = next(t for t in spec["tools"] if t.get("idempotent_on") and t["name"] != spec["start_tool"])
    args, out = first[dup["name"]]
    ok, again, _ = call(dup["name"], args, message_id="check-duplicate")
    rows.append({"rule": "duplicate_message", "tool": dup["name"], "ok": (not ok) or canonical(again) == canonical(out)})
    return rows

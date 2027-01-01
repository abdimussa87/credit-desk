"""The run record in ``runs/<run_id>/``. This is the main goal of v0: everything the desk saw and did.

Layout:

- ``tools_list.json``: the world door's ``tools/list`` answer, verbatim.
- ``calls.jsonl``: every tool call: wall time, tool, args, status, the full raw result, error text.
- ``events.jsonl``: every ``deliver`` (also repeats) and what was answered.
- ``pages/<page>.txt`` (and ``.json``): handbook, closed-files, market.
- ``weeks/W05/desk.json``, ``files/B03.json``, ``statements/B03.json``, ``visits.json``,
  ``proposal.json`` (the judgement layer's raw output and its source), ``control.json`` (every check that
  stopped or changed a move), ``plan.json`` (what was written), ``memory.json``.
- ``decisions.jsonl``: every decision with its reason, and every control refusal or correction.
- ``outlooks.jsonl``: outlooks filed.
- ``rules.json``: what was parsed from the handbook and the desk (funds, NBE cap, groups), with the text.
- ``end.json``: the desk read on CD-END (which borrowers stopped trading).

Secrets never go in: the world token is in the session args, and those are written with the token masked.
"""
import json
import re
import threading
import time
from pathlib import Path

_SECRET_KEYS = re.compile(r"(token|secret|key|authorization)", re.I)


def mask(v):
    if isinstance(v, dict):
        return {k: ("***" if _SECRET_KEYS.search(str(k)) and isinstance(x, str) else mask(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [mask(x) for x in v]
    return v


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(s))[:80] or "_"


class Recorder:
    def __init__(self, root: Path, run_id: str):
        self.dir = Path(root) / safe_name(run_id)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def path(self, *parts) -> Path:
        p = self.dir.joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def append(self, name: str, row: dict):
        row = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **row}
        line = json.dumps(mask(row), default=str, ensure_ascii=False)
        with self.lock:
            with self.path(name).open("a") as f:
                f.write(line + "\n")

    def put_json(self, rel: str, data):
        p = self.path(*rel.split("/"))
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(mask(data), indent=2, default=str, ensure_ascii=False))
        tmp.replace(p)

    def put_text(self, rel: str, text: str):
        p = self.path(*rel.split("/"))
        p.write_text(text)

    def week_dir(self, week) -> str:
        return f"weeks/W{int(week):02d}" if isinstance(week, int) else f"weeks/{safe_name(week)}"

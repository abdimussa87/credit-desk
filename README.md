# Credit desk operator (TRP2 Week 4)

An operator agent that runs the business credit desk of Debre Selam Bank in Sim Hours (scenario
`credit-desk-final`, practice "the credit desk"). It answers the `operator@1.0.0` contract over the Sim
Hours relay, opens the desk, and each week reads the books, sends the officer, sets limits, asks for
security and files outlooks.

- [CREDIT_POLICY.md](CREDIT_POLICY.md): how the desk decides who gets the bank's money.
- [DESIGN.md](DESIGN.md): the parts, what enters the policy, what the desk remembers, what it may not do alone.
- [RESULTS.md](RESULTS.md): every run, the general agent's quarter beside ours, and each change with the runs before and after.
- [runs/](runs/README.md): each run's link, version, score, weekly decisions and outlooks.

## How to start it

Python 3.12 and [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run desk check                      # Sim Hours's contract check rules, run locally
uv run desk replay                     # a whole fake quarter, in process and as a child process killed mid-week
uv run pytest -q                       # unit tests (control checks, duplicate ticks, restart, relay)
uv run desk relay                      # connect to Sim Hours for a real run (policy: rules by kind of borrower)
DESK_POLICY=llm uv run desk relay      # the v1/v2 policy: Claude Code (sonnet) proposes the limits
uv run python scripts/curate_runs.py   # rebuild the curated runs/NN-*/ from the raw run records
```

`desk relay` reads `SIMHOURS_RELAY_URL` and `SIMHOURS_RELAY_KEY` from `.env` (gitignored; copy
`.env.example`). The values are never printed. The endpoint registered in Sim Hours is the Week 3 one
(contract `operator` 1.0.0, relay transport), so the same relay key works. Start `desk relay`, leave it
running, then start the run from the endpoint's page in Sim Hours. Only one program may poll the relay
key at a time: stop any Week 3 `opagent-endpoint relay` first.

Settings: `DESK_POLICY` (`kinds`, the default, or `llm`), `DESK_MODEL` (Claude Code model when the
policy is `llm`, default `sonnet`), `NO_LLM=1` (with `llm`: the older rules only), `DESK_SESSION_WAIT_S` (how
long a tick waits for `start_session`, default 75), `DESK_WEEK_BUDGET_S` (real seconds a week's work may take, default 90; week 1 gets twice that).
State is in `state/desk.db` (`--db`); the run record goes to `runs/<run_id>/` (`--runs`).

## What it does

- `start_session`: answers at once, then in the background lists the desk tools (`tools/list`, recorded
  verbatim), calls `credit_open_desk` once, polls `credit_read_desk` until the books are ready, reads the
  handbook, closed-files and market pages and every borrower's file, and parses the funds, the NBE cap
  and the connected groups (`runs/<run_id>/rules.json`).
- `deliver` (a `tick`, CD-W01..CD-W13): records the tick (once per event id; a repeat gets the first
  answer word for word) and answers `accepted` in milliseconds. The week is worked on the run's single
  worker thread: read the desk, files and statements; send the officer to at most two borrowers; ask the
  judgement layer for a proposal; check it with the control layer; store the checked plan; write limits,
  security and, in weeks 2, 6 and 10, the outlooks for all ten borrowers; update the per-borrower notes.
- `CD-END`: reads the desk and records which borrowers stopped trading (`end.json`).
- `stop` (and `control.stop`): a durable flag; no desk write leaves after it.

Argument names are not hard-coded: each call is built from the schema `tools/list` gave, with a list of
synonyms (`borrower`, `borrower_id`, ...). A required property it cannot fill is logged and not sent.

### Two layers

1. Policy. Since v3 (practice run 4) the default is `desk/kinds.py`: rules by kind of borrower, described in
   `CREDIT_POLICY.md`, with no model in the loop. The v1 and v2 policy (`desk/judge.py`, `desk/policy.py`,
   `DESK_POLICY=llm`): Claude Code (`claude -p`, no tools, 60 s timeout, strict
   JSON) proposes limits, security, next week's visits, outlooks and a one-line note per borrower. On a
   timeout, bad JSON or `NO_LLM=1`, the rule-based proposal is used: never raise more than 10% over
   max(limit, drawn) a week; cut toward drawn after 3 weeks of falling inflows or rising overdraft use;
   security above a 30% outlook; visit the two biggest statement changes; outlook from trend and
   utilisation, 2-95%. These rules are a careful start, to be replaced after reading the handbook.
2. Control (`desk/control.py`), code outside the model, on every proposal before any write: total funds
   in use (sum of max(limit, drawn)) within the desk's funds; the NBE cap for one borrower and for a
   connected group (until the cap, the groups or the funds are parsed, no borrower's funds in use may
   grow); at most +10% a week; never below drawn; two visits a week; security once per borrower;
   outlooks for all ten in weeks 2, 6 and 10. Every refusal or correction is logged with its rule in
   `decisions.jsonl` and `weeks/Wnn/control.json`. `tests/test_control.py` shows each check at work.

### The run record (`runs/<run_id>/`)

`tools_list.json`, `calls.jsonl` (every tool call with its args, full result and error text),
`events.jsonl`, `pages/*.txt`, `rules.json`, `weeks/Wnn/` (`desk.json`, `files/`, `statements/`,
`visits.json`, `proposal.json` with the model's raw output, `control.json`, `plan.json`, `memory.json`),
`decisions.jsonl`, `outlooks.jsonl`, `weeks.jsonl` (time per week) and `end.json`. Tokens are masked.

### Safety for restarts and repeats

Every desk write goes through an outbox in SQLite keyed by facts (`limit:W05:B03`, `visit:W05:B07`,
`security:B07`, `outlook:W06`). A done write is never sent again. A write whose answer was lost in a crash
is sent again only when repeating it is harmless (same limit, same outlook) or the tool takes an
idempotency key; an officer visit is not repeated. The checked plan of a week is stored before the first
write, so a restarted process writes the same plan. A restarted process picks up an open tick by itself.

## Models and frameworks

- Judgement: Claude Code CLI (`claude -p`) on the subscription, model `sonnet` by default. Rules when it fails.
- No agent framework. Python 3.12, `httpx` (MCP over Streamable HTTP), `jsonschema`, `pyyaml`, SQLite.
- The fake desk (`desk/fakedesk.py`) is a test double with plausible data, not Sim Hours.

## Which program answered which runs

Every run was answered by this program, `uv run desk relay`, through the Sim Hours relay, on the Week 3
endpoint. Practice runs 1 to 3 used the LLM judge (`desk/judge.py`, Claude Code sonnet) with
the control layer; practice runs 4 to 7 used `desk/kinds.py` with the control layer and no model. The version
of each run is in [runs/README.md](runs/README.md).

## Credit for reused code

The front door comes from our Week 3 repo (`operator-agent`, `opagent/frontdoor/`), copied into
`desk/frontdoor/`:

- `operator-1.0.0.yaml`: the operator@1.0.0 contract, as in the Week 3 repo.
- `contract.py`, `selfcheck.py`, `httpserver.py`, `mcpclient.py`, `relay.py`: reused; only the name,
  version and logger names changed.
- `world.py`: the world door's answer classifier and token reader (now also reads an `app_token`); the
  Week 3 outbox moved to `desk/desk.py` and builds its arguments from the discovered schema.
- `desk/service.py` and `desk/store.py` follow the Week 3 `service.py` and `store.py` (first answer wins per
  event id, durable stop flag behind a write gate, relay message ids). `desk/judge.py` calls Claude Code the
  way Week 3's `opagent/backends/claude_code.py` did.

The credit logic (`policy.py`, `kinds.py`, `account.py`, `control.py`, `week.py`, `parse.py`, `memory.py`),
the fake desk and the replay are new for this week.

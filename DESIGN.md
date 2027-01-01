# Design

## The parts and their tools

```
Sim Hours ──relay (MCP)──> front door ──> service ──> week loop ──> desk tools (MCP door of the run)
                             contract        idempotent     reads → kinds policy → control → writes
                             check           events, store
```

| Part | Files | What it does | Tools it calls |
| --- | --- | --- | --- |
| Front door | `desk/frontdoor/relay.py`, `httpserver.py`, `contract.py` | Connects out to the Sim Hours relay, answers `describe`, `start_session`, `deliver`, `status`, `stop`. Checks every answer against the `operator@1.0.0` output schema before it sends it | relay `endpoint_inbox_next`, `endpoint_inbox_ack`, `endpoint_reply` |
| Service | `desk/service.py`, `desk/store.py` | Records each tick once in SQLite, waits up to 75 s for the session when a tick arrives before `start_session`, answers within the 120 s deadline and works the week in the background | none |
| Week loop | `desk/week.py` | Opens the desk, reads, visits, asks the policy, runs the control checks, writes, records | all desk tools |
| Reads | `desk/account.py`, `desk/parse.py` | Statement history from week -23 in 8-week calls, then each week of the quarter alone; parses rows to `week, in/out, counterparty, amount` | `credit_read_desk`, `credit_read_file`, `credit_read_statement`, `credit_read_page` |
| Policy | `desk/kinds.py` | Reads each borrower's kind and plans limits, security and outlooks (see `CREDIT_POLICY.md`) | none |
| LLM judge (off) | `desk/judge.py` | The v1 and v2 policy: Claude Code (sonnet) proposed limits from a brief of each borrower. `DESK_POLICY=llm` turns it back on | none |
| Control | `desk/control.py` | Checks every proposed write outside the policy | none |

## What enters the policy, and what is kept out

For each borrower, once a week:

| Input | Source | Size |
| --- | --- | --- |
| Limit, drawn, suppliers waiting, weeks over limit, status | `credit_read_desk` | one row |
| Sector, notes, request, group | `credit_read_file`, read once in week 1 | one short file |
| Account rows, weeks -23 to now | `credit_read_statement` | 70 to 280 rows by week 13, summarised to weekly in/out, top counterparties, new payees and matching sums |
| What the officer saw | `credit_send_officer`, 2 visits a week | one or two sentences a visit |
| Funds, central bank cap, groups | `credit_read_desk` and the handbook | a few numbers |

Kept out: the handbook and closed files as text (read once, and their rules are coded in `kinds.py` and `control.py`), other runs' books, and the full history of earlier weeks. The LLM judge, when on, got the same per-borrower brief plus the handbook, closed files and market page, cut to 9,000 characters.

## What the desk remembers from week to week

- The kind read in week 1 (`weeks/W01/kinds.json`) and the new line's week-3 judgement (`weeks/W03/kinds.json`). These hold for the quarter.
- Each week's desk, plan and writes, in the store and in `weeks/Wnn/`. The policy reads only what it needs from them: drawn amounts for the recent rise, coffee lots given, borrowers already cut, and security already asked.
- A short note per borrower (`desk/memory.py`): at most 3 doubts, 3 promises, the 2 latest visits and the last outlook. It is not the history.

## What the agent may not do alone

`desk/control.py` checks every write before it is sent, and logs each correction in `decisions.jsonl`:

- No raise over the desk's unallocated funds. A raise the desk refuses anyway (`over_the_desk_funds`) is recorded as refused, not done.
- No limit over the central bank's limit for one borrower or a connected group.
- No limit under drawn, also not by rounding: a limit under drawn and more than 3% under the old one is a harsh step.
- No raise for a borrower that stopped trading.
- At most 2 visits a week, security once a borrower, and at most 2 harsh steps in any 4 weeks, counted from the decision log (security asks and cuts under drawn).
- Outlooks only in weeks 2, 6 and 10, one for every borrower, each between 0 and 100.

In practice run 7 the control corrected 25 raises for funds, rescued 23 borrowers that were over their limit, and cut one limit to the group cap. `tests/test_control.py` has a test for each check.

A tick that arrives twice is worked once: the store keys every event and every write, so a repeat gets the stored answer (`tests/test_frontdoor.py::test_tick_twice_worked_once`, `test_restart_mid_week_writes_nothing_twice`). `stop` blocks every write after it (`test_stop_blocks_every_write`).

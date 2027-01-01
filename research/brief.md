# TRP2 Week 4: The Credit Desk (Tenx challenge doc 145, read 31 Dec 2026)

## Assignments
- 188 Final Run: The Credit Desk. Sim Hours scenario `credit-desk-final`, 2 runs, mean counts, missing run = 0. Opens Fri Jan 1 06:00 UTC (Tenx shows open 31 Dec 10:00). Start 2nd run by Sat Jan 2 18:45 UTC. Due Sat Jan 2 20:00 UTC, late to 21:00. Press "Submit as final" after both runs, then interview (start by Sun Jan 3 03:00 UTC). Rubric 76: Sim Hours 80% (book value vs skilled desk on same book, outlooks, NBE limit), interview 20% (1 row "Reasoning about the quarter").
- Practice: the credit desk. Sim Hours only, 3 runs, not graded. Opens Thu Dec 31 06:00 UTC, until Sat Jan 2 20:00.
- 186 Final: Codebase The Credit Desk. GitHub repo via form. Due Sat Jan 2 20:00 UTC. Rubric 75: repo 70% (5 rows), interview 30% (4 rows).

## Overview
Operator agent runs the business credit desk of Debre Selam Bank, Addis Ababa, for one quarter. Ten businesses borrow. Each week the agent reads what the bank knows and decides how much each may draw. Funds limited; the ten businesses sell to each other, owe each other and wait for the same payers. Goal: leave the bank with the most valuable book. Book valued 13 weeks after the quarter closes.

## What the desk does
- Reads each borrower's file, account statement, the handbook, closed files of earlier years, the market page.
- Sends an officer to visit, up to two visits a week.
- Sets a limit for each borrower every week.
- Asks for security when it decides to.
- Files its outlook: chance in % that each borrower stops trading before the valuation.
- Stays inside the desk's funds and NBE limit for one borrower or group.

## Terms
- Limit: most a borrower can draw. Drawn: owed today.
- Funds: money for the quarter. An open limit uses max(limit, drawn).
- Group: borrowers with the same owners; NBE limit counts them together (NBE SBB/87).
- Trade credit / credit chain (Kiyotaki and Moore 1997).
- Security: every borrower gave a mortgage. Asking for security adds stock and vehicles in a public register.
- Outlook: probability committed before the answer, Brier scored.
- Book value: interest received, less losses on borrowers that stop trading, plus worth of every borrower still trading and still banking with you. A borrower the valuers find can't repay is valued as if it stopped trading that day.

## One limit worked through (thousand birr)
Kebena Tiles: limit 6,000, drawn 5,200.
- Leave at 6,000: funds in use 6,000.
- Set 5,400: in use 5,400; 600 free; Kebena can still draw 200.
- Set 5,100: in use 5,200 (drawn counts). Harsh step: below drawn, and more than 3% under old limit.
Entry: `credit_set_limit` with `borrower: "B04"`, `limit: 5400`, `reason: "..."`.

## How a run works
- operator@1.0.0: describe, start_session, deliver, status, stop.
- start_session gives tools address and token. Call `credit_open_desk` once at start.
- One virtual day = one week. Week 1 stays open three virtual days.
- deliver sends a `tick` when each week opens and when the quarter is over.
- Last tick comes when the book has been valued. Call `credit_read_desk` on it to record which borrowers stopped trading.
- Every run opens a different book.
- Graded run about 62 real minutes; practice about 31.
Tools: credit_open_desk, credit_read_desk (funds, limits, drawn, week), credit_read_file, credit_read_statement (week by week), credit_read_page (handbook | closed-files | market), credit_set_limit (with reason), credit_ask_security (with reason), credit_send_officer (2 a week, returns what was seen), credit_file_outlook (by close of weeks 2, 6 and 10).
Register under My agents -> Endpoints, pass Check health and Check contract.

## Read before you build
1. Handbook and closed files (first practice run). 2. NBE SBB/87 Arts 2 and 4. 3. Kiyotaki and Moore 1997 intro. 4. Caballero, Hoshi and Kashyap 2008 secs 1-2 (zombie lending). 5. Brier 1950.

## General agent's quarter (score 28), thousand birr, funds 54,655
| B | Business | Drawn start | Limit start | W1 | W2 | W4 | W6 | W8 | W10 | W12 | W13 | Outlook 2,6,10 | Valuation |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| B01 | Civil works supplies | 4,508 | 6,256 | 4,508 | 4,373 | 4,242 | 4,242 | 4,242 | 4,242 | 4,242 | 4,242 | 97,99,100 | Stopped wk 6 |
| B02 | Edible oil | 4,508 | 5,152 | 4,600 | 3,500 | 1,300 | 120 | 120 | 1,570 | 6,000 | 8,200 | 12,8,6 | Trading, 1,294 drawn |
| B03 | School supplies | 1,196 | 5,520 | 1,450 | 1,450 | 1,450 | 1,450 | 1,450 | 4,700 | 3,300 | 2,120 | 3,2,2 | Trading, 1,384 |
| B04 | Coffee export | 2,760 | 4,232 | 4,700 | 4,800 | 9,300 | 9,200 | 9,200 | 9,200 | 4,580 | 2,071 | 8,8,6 | Trading, 2,071 |
| B05 | Coffee export | 2,760 | 4,232 | 2,950 | 2,950 | 2,900 | 2,900 | 2,900 | 2,900 | 3,400 | 3,700 | 25,25,25 | Trading, 3,700 |
| B06 | Steel and cement wholesale | 5,796 | 6,992 | 6,992 | 7,400 | 7,400 | 7,400 | 7,400 | 7,400 | 9,500 | 10,000 | 18,25,18 | Trading, 9,094 |
| B07 | General wholesale | 6,900 | 7,544 | 6,900 x8 | | | | | | | | 97,98,100 | Stopped wk 7 |
| B08 | Building materials | 5,796 | 6,808 | 7,300 | 8,000 | 9,000 | 8,862 | 8,450 | 7,942 | 7,450 | 7,150 | 28,12,7 | Trading, 2,122 |
| B09 | Metal works | 4,140 | 5,152 | 4,600 | 4,600 | 4,600 | 4,556 | 4,556 | 4,556 | 5,200 | 5,800 | 45,60,28 | Trading, 5,482 |
| B10 | Civil works supplies | 4,232 | 6,256 | 5,300 | 5,900 | 6,400 | 6,400 | 6,400 | 740 | 566 | 800 | 8,5,4 | Trading, nothing drawn |
Security on B01, B07 week 1; B05 week 5. General agent scores over six quarters: 66, 0, 0, 46, 28, 93.

## Repository (186) must hold
- The program that played the graded runs + README.md (how to start, models/frameworks, which program answered which runs, credit for reuse).
- CREDIT_POLICY.md (one page, for head of credit): who gets money, what it looks for, when it says no, what changes its mind.
- DESIGN.md (two pages max): agents and tools; per agent what enters context, source, size, what is kept out; week-to-week memory; what the agent may not do alone.
- runs/: per practice and graded run: link, version, score, each week's decisions with evidence and reason, outlooks beside what happened.
- RESULTS.md: general agent's quarter beside one of ours with separating decisions; two costliest decisions; what changed; runs before and after each change.
Rows (1/3/5): Credit judgement; Reading the evidence; Learning across quarters; Architecture and context; Control (funds, NBE limit, size of one move checked outside the model; a run or test shows a check stopping a move, and a tick arriving twice worked once). A figure with no file or run behind it scores 1.

## Interview rows
- Final run (188): Reasoning about the quarter (tell skill from luck).
- Repo (186): Judging a borrower; Weighing the bank's money; A changed case; What carries over (FX, inflation, taxes, guarantors, courts are left out of the desk).

## Rules
Any model or framework. Agent reachable at an https address for the whole run (relay transport worked in Week 3). No keys in repo. Policy is own work.

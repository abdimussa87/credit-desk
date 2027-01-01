# Results

Eight practice runs, all on new books. The per-run records are in [runs/](runs/README.md). Amounts are in thousand birr.

| # | Run | Version | Score | Cases correct | Stopped trading | Outlook Brier |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | practice 1 (01a2ccaf) | v1 LLM judge | 0 | 0 of 14 | 5 | 0.306 |
| 2 | practice 2 (01a2cde4) | v1 LLM judge | 0 | 0 of 14 | 4 | 0.218 |
| 3 | practice 3 (01a2cf64) | v2 LLM judge with statements | 0 | 0 of 14 | 3 | 0.112 |
| 4 | practice 4 (01a2cfd1) | v3 rules by kind | 28 | 4 of 14 (weeks 1 to 4) | 4 | 0.095 |
| 5 | practice 5 (01a2cff1) | v4 | 0 | 0 of 14 | 4 | 0.126 |
| 6 | practice 6 (01a2d013) | v5 | 0 | 0 of 14 | 4 | 0.095 |
| 7 | practice 7 (01a2d038) | v6 | 0 | 0 of 14 | 4 | 0.158 |
| 8 | practice 8 (01a2d0e6) | v7 | 92 | 13 of 14 | 1 | 0.001 |

## The general agent's quarter beside ours

The brief's general agent scored 28 on its quarter. Our practice run 4 also scored 28, on a different book. The books hold the same kinds of borrower, so the decisions can be set side by side by kind.

| Kind | General agent | Our practice run 4 | What separates them |
| --- | --- | --- | --- |
| Zombie (general wholesale) | B07: security in week 1, limit held at drawn (6,900), stopped in week 7 | B04: security in week 1, held at drawn (7,575), then raised to 8,279 by our over-limit rescue; stopped in week 8 | Same reading. Our control gave it 700 of new money it should not have had |
| Hub (steel and cement) | B06: raised to 7,400 in week 2 and held, then 9,500 and 10,000 in weeks 12 and 13; still trading | B01: cut to 6,554 in week 1, read as failing in week 2 from its counter sales, held at 7,736 from week 5 while drawn rose to 10,514; stopped in week 8 | The decision that cost us most (below) |
| New line (building materials) | B08: raised to 9,000 by week 4, then stepped down each week to 7,150; still trading | B07: trial to 8,564 in week 1, then held and read as a zombie from cash withdrawals; stopped in week 9 | The general agent stepped a doubtful new line down; we held it flat, and it ran over its limit |
| Edible oil | B02: cut to 120 by week 6, raised to 6,000 and 8,200 in weeks 12 and 13; still trading | B09: cut to 128 by week 6, only 311 and 473 in weeks 12 and 13; stopped trading by the valuation | The general agent gave the oil importer a whole lot at the end; we gave it too little |
| Coffee with the advance | B04: 4,700 in week 1, 9,300 by week 4, wound down by week 13 | B05: 3,259 in week 1, 10,519 by week 5, wound down by week 13 | Close |
| School supplies | B03: 1,450 until week 8, 4,700 in week 10 | B02: 3,714 until week 10, 6,052 in week 11 | Close; ours held more idle room early |

## The decisions that cost the desk most

1. **Statement reads that were never sent (practice 1 and 2).** The v1 client built every `credit_read_statement` call without `from_week` and `to_week`, and our own schema check stopped all 260 of them before they left. The LLM judge then set limits from the file and the desk only, with no account rows, and both runs scored 0.
2. **Treating the hub as failing (practice 4 and 6).** Every book's hub shows the same slow slide in counter sales over the 24 weeks before the quarter. In practice 4 the desk read that slide as decline in week 2, held the hub's limit, and the hub stopped trading in week 8. Its buyers lost their supplier, and weeks 5 to 14 were wrong. In practice 6 the desk cut the hub in week 1. Its counter sales only fell after that cut (675 in week 0, 496 in week 1), it stopped trading, and all 14 weeks were wrong.
3. **Running the desk out of funds (practice 4 to 7).** While the desk is over its funds, no limit can be raised. In practice 7 it went over in week 4 and stayed over until week 12, and 17 raises were refused. Two things put it there. First, harsh steps: a security in week 3 plus a 10% cut under drawn of the failed trial every week. Head office trims the funds by 1.5% for each harsh step after the second in four weeks, and the trims in our log match that rule week by week (3% in week 4, 4.5% in week 5). Second, 5,000 to 7,000 of unused room parked for a crude lot, the term's stock and a coffee exporter. With no raises possible, the hub and a civil-works contractor ran over their limits for five weeks and stopped trading in week 8. The contractor's payer paid that same week. Practice 6 went the same way after four harsh steps in week 1.

## What we changed, with the runs before and after

| Change | Before | After |
| --- | --- | --- |
| v2: statement reads with `from_week`/`to_week`, 8 weeks a call (`desk/account.py`) | Practice 1, 2: 0 and 0; 130 reads not sent each; Brier 0.306, 0.218 | Practice 3: 0; 280 reads sent; Brier 0.112 |
| v3: the LLM judge replaced by rules by kind of borrower (`desk/kinds.py`) | Practice 3: 0; the judge cut the hub and left idle room, 3 stopped | Practice 4: 28, weeks 1 to 4 correct |
| v4: an ending borrower is cut once then held; hub decline read from 24 weeks of history; room for a whole crude lot | Practice 4: 28 | Practice 5: 0. Week 1 was lost for another reason: the tick arrived before `start_session` and was refused |
| v5: a tick waits up to 75 s for the session; steady borrowers keep their room; visits go first to borrowers whose kind a visit settles | Practice 5: 0, week 1 refused | Practice 6: 0; every tick answered; the hub was cut in week 1 and stopped trading |
| v6: kinds fixed from week 1; the hub never read as failing; a failed trial stepped down weekly | Practice 6: 0 | Practice 7: 0; the hub still stopped trading (B03) |
| v7: every limit first cut to need, needs funded before parked room (lots, term stock); at most 2 harsh steps in any 4 weeks, counting cuts under drawn; ending borrowers held at drawn, never cut under it | Practice 7: 0; over funds from week 4; 4 stopped, 3 of them sound | Practice 8: 92; no trims; over funds at the opening of weeks 5 to 9, 5 raises refused in weeks 7 and 8, then a contractor's payer paid in week 9 and its cut freed the funds; 1 stopped (the zombie) |

## What held for one quarter and what carries over

Every change above was tried on one quarter only, and each quarter was a different book, so no policy change has a result on two quarters. What carries over is the plumbing: statement reads with a range, a tick that waits for the session, a refused raise recorded as refused, and control checks that stop the model from over-lending. These held in every run after the change. The thresholds in `kinds.py` (the 0.9 sales slide, the 250 margin for steady borrowers, the lot and term-stock sizes) were each set from one run, and none of them has been confirmed on a second book. v7's score of 92 is one quarter too. Its rule that funds go to needs before parked room follows from the handbook, not from one book. Practice 8 still went over its funds at the opening of weeks 5 to 9, because the zombie kept drawing past its held limit. A tighter book could push a sound borrower past five weeks over its limit.

## What we would do next

- Keep the hub in stock from week 1 and raise it as its drawn rises. It is the borrower whose failure reaches the most others (Kiyotaki and Moore 1997).
- Step a doubtful new line down each week, as the general agent did, rather than hold it flat.
- Give the oil importer a whole lot when the crude window opens, not a buffer.
- Try each change on two practice books before keeping it.

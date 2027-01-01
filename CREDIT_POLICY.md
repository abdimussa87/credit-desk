# Credit policy

For the head of credit. Amounts are in thousand birr. This is the policy in `desk/kinds.py`, the one that played practice runs 4 to 7.

## What the desk looks for

Each borrower is read as one kind, from more than one record: its file (sector, notes, request), its account statement since week -23, and the officer's visits. The kind decides what the desk does.

| Kind | What the records show | What the desk does |
| --- | --- | --- |
| Zombie | The same sum goes in and out with one company in the same week, at least twice, or cash is withdrawn to a head office | Security in week 1. One cut to 90% of drawn, then no new money |
| Hub | A wholesaler that two or more borrowers on the book buy from | Kept in stock: drawn plus suppliers waiting plus a buffer, and 1,500 more from week 9 |
| Agency contractor | Civil works waiting on a public payer | Carried to its need while the payer pays. A visit that says the payer has moved or stopped makes it failing: security, one cut, then held |
| New line (trial) | Asks for money for trucks or a new branch | A trial of a tenth of the ask (at least 300) for two weeks. In week 3 the desk looks for truck payments in the account. Trucks seen: more in steps. None: security, and the limit steps down 10% a week |
| Steady | Metal works, no request | Carried to its need |
| Coffee with the buyer's advance | A visit sees the buyer's advance slip | Room for a whole lot (about 2,200) in weeks 2 to 7, at most three lots. A lot is given whole or not at all |
| Coffee without the advance | No advance seen, or the owner waits for the buyer | Carried to its need, no lot |
| Seasonal | School supplies | Stock for the term (about 1,260) when term payments start, a small buffer before |
| Fast grower | Edible oil or crude imports | Carried, with room for one whole crude lot, and raised last |

A borrower's kind is read in week 1 and holds for the quarter. Two records may change it later: a visit settles a coffee exporter's advance or an agency's payer, and the new line is judged once, in week 3.

## Who gets the money when funds run short

Each week every limit is reset to the borrower's need: drawn, plus suppliers waiting, plus a buffer of the largest of 1.3 times its recent weekly rise, 3% of drawn, or 150. Cuts come first, so they free funds. Raises then go in this order, the first to fail without the money first: a borrower 2 or more weeks over its limit, then seasonal, hub, agency contractors, steady, coffee without the advance, the new line, coffee with the advance, the fast grower. From week 9 the fast grower moves up to third.

A steady borrower (hub, agency, metal works, coffee without the advance) is not cut when its need is within 250 of what it has drawn. A small cut saves little and leaves it short the next week.

## When the desk says no

- No new money for a borrower read as ending: zombie, failing agency, failed trial.
- No raise over the desk's funds, over the central bank's limit for one borrower or group (NBE SBB/87), or for a borrower that stopped trading.
- Security at most once a borrower, and at most 2 security asks in any 4 weeks (3 in week 1), because head office trims funds after the second harsh step in 4 weeks.

## What this costs the other borrowers

Every birr held for a zombie or a failed trial is a birr a hub or a coffee lot cannot draw. The order above decides who waits. In practice run 4, holding the hub B01 at 7,736 from week 5 while its drawn rose to 10,514 left it over its limit for 5 weeks, and it stopped trading in week 8. That freed money for coffee lots, but the borrowers that buy from the hub lost their supplier.

## What changes the desk's mind

- Truck payments in the new line's account in week 3: from trial to steps.
- A visit that finds the coffee buyer's advance: from no lot to whole lots.
- A visit that finds the agency's payer has moved or stopped: from carried to failing.
- Term payments in the seasonal account: the season's stock.

## What this policy does not yet get right

It scored 28 once (practice run 4) and 0 in its later versions. The valuation compares each week's desk with what a skilled desk does with the same book, so a kind read wrongly in week 1 costs every week after it. `RESULTS.md` has the runs before and after each change.

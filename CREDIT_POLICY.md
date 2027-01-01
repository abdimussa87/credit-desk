# Credit policy

For the head of credit. Amounts are in thousand birr. This is the policy in `desk/kinds.py` as of v7. Earlier versions of it played practice runs 4 to 7.

## What the desk looks for

Each borrower is read as one kind, from more than one record: its file (sector, notes, request), its account statement since week -23, and the officer's visits. The kind decides what the desk does.

| Kind | What the records show | What the desk does |
| --- | --- | --- |
| Zombie | The same sum goes in and out with one company in the same week, at least twice, or cash is withdrawn to a head office | Security in week 1. Limit down to drawn, then no new money |
| Hub | A wholesaler that two or more borrowers on the book buy from | Kept in stock: drawn plus suppliers waiting plus a buffer. From week 9, 1,500 more from the funds left over |
| Agency contractor | Civil works waiting on a public payer | Carried to its need while the payer pays. A visit that says the payer has moved or stopped makes it failing: security, then its limit is held at drawn |
| New line (trial) | Asks for money for trucks or a new branch | A trial of a tenth of the ask (at least 300) for two weeks. In week 3 the desk looks for truck payments in the account. Trucks seen: more in steps. None: security when the harsh-step count allows, and the limit is held at drawn |
| Steady | Metal works, no request | Carried to its need |
| Coffee with the buyer's advance | A visit sees the buyer's advance slip | Room for a whole lot (about 2,200) in weeks 2 to 7, at most three lots, from the funds left over. A lot is given whole or not at all |
| Coffee without the advance | No advance seen, or the owner waits for the buyer | Carried to its need, no lot |
| Seasonal | School supplies | Keeps its opening limit until the schools pay. It buys the term's stock for three weeks before they do, and a statement shows each purchase only after its week, so a limit set to need is always one purchase short. After the first school payment it is carried to its need |
| Fast grower | Edible oil or crude imports | Carried to its need. Room for one whole crude lot only from the funds left over |

A borrower's kind is read in week 1 and holds for the quarter. Two records may change it later: a visit settles a coffee exporter's advance or an agency's payer, and the new line is judged once, in week 3.

## Who gets the money when funds run short

The desk must never be over its funds. While it is, no limit can be raised, and a sound borrower that runs over its limit for five weeks stops trading. So each week has three steps:

1. Every limit comes down to the borrower's need: drawn, plus suppliers waiting, plus a buffer of the largest of 1.3 times its recent weekly rise, 3% of drawn, or 150. A limit never goes under drawn. Cuts are written first, so they free funds.
2. Needs are funded in order. Borrowers over their limit or with suppliers waiting come first, then seasonal, hub, agency contractors, steady, coffee without the advance, the new line, coffee with the advance, and the fast grower.
3. Whatever is left pays for parked room, in the same order: a whole coffee or crude lot, the hub's room from week 9, and the seasonal borrower's opening limit if an earlier week cut it. The seasonal borrower's room is never cut before the schools pay.

A steady borrower (hub, agency, metal works, coffee without the advance) keeps 250 over its need. A cut right to drawn leaves it short the next week.

## When the desk says no

- No new money for a borrower read as ending: zombie, failing agency, failed trial. Its limit comes down to drawn and stays there.
- No raise over the desk's funds, over the central bank's limit for one borrower or group (NBE SBB/87), or for a borrower that stopped trading.
- At most 2 harsh steps in any 4 weeks. A harsh step is a security registration, or a limit set under drawn and more than 3% under the old limit. Head office trims the funds by 1.5% for each one after the second. So the desk asks for security at most once per borrower, and never cuts under drawn.

## What this costs the other borrowers

Every birr held for a zombie or a failed trial is a birr a hub, a contractor or a coffee lot cannot draw. In practice run 7 the desk ran out of funds in week 4 and 17 raises were refused. Two harsh steps in week 3 and a weekly cut of the failed trial trimmed the funds by up to 4.5%. At the same time the desk held 5,000 to 7,000 of unused room for the oil importer, the school supplier and a coffee exporter. The hub and a contractor then ran over their limits for five weeks and stopped trading in week 8. The contractor's payer paid that same week.

## What changes the desk's mind

- Truck payments in the new line's account in week 3: from trial to steps.
- A visit that finds the coffee buyer's advance: from no lot to whole lots.
- A visit that finds the agency's payer has moved or stopped: from carried to failing.
- The first school payment in the seasonal account: from the opening limit to its need.

## What this policy does not yet get right

The book's value is what counts: interest, less losses on borrowers that stop trading, plus the worth of every borrower still trading. Versions 1 to 6 lost two or three sound borrowers in most runs. Each one takes its worth out of the book and adds its loss. v7 targets that failure. It does not yet read which hub is declining for good, and it parks lot room only from leftover funds, so a coffee or crude lot may still be skipped in a tight quarter. `RESULTS.md` has the runs before and after each change.

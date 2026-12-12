# Morning Move

**Team:** [team name]
**Problem:** Near-date food
**Built at:** Houston Claude Code Impact Lab, December 12, 2026

## In one line

Each morning, Morning Move tells the Retail Sourcing Coordinator which short-life pallets must move today, which partners could still hand them out in time, and what the warehouse should pull once a partner says yes.

## Who it's for

**The Retail Sourcing Coordinator** at the Montgomery County Food Bank. Today, bread, fruit and deli food that can't wait for the 48-hour ordering cycle is placed from memory: who usually takes it, who might have room. With this, the coordinator starts the day with a ranked list, a first partner to call for each pallet, and a message already drafted.

The **warehouse lead** gets one printed page, sorted by rack. No screen needed.

**Owner at the food bank:** the VP of Operations & Impact.

## What it does

The approval page opens on a short morning briefing and three work queues:

1. **Check before loading.** Pallets past the date on record are kept out of every offer. The ones with cases already on open orders are listed first.
2. **Make offers.** Each short-life pallet is ranked by the last partner distribution it can still reach, not just by its date. Every suggested partner comes with its reasons: storage on record, same-day answer, whether a pickup or delivery is already on file or an additional trip is required, and when it distributes. Staff record the reply as accept all, accept some, or pass. A "Still needs a home" list shows what is free for a new offer, separate from cases reserved in open offers.
3. **Confirm and print.** Only what a partner accepted and a staff member approved is printed, on one page sorted by rack.

Every calculated date shows where it came from: the printed date, the guide rule applied, and whether staff have confirmed that rule mapping.

### Guide-based prototype results

On the sample files for Friday, December 11:

- 37 short-life pallets to place (1,310 cases, about 24,900 lb), with 53 offers suggested for 21 partners
- 16 pallets (540 cases) that are good through Sunday, when no partner distributes, so their last chance is Saturday
- 7 pallets past the date on record, 2 of them with cases already on open orders
- 5 pallets past the printed date but still inside the mapped guide window

These figures depend on our mapping of item codes to the food bank's guide. Of the 44 pallets listed, 35 use a mapping staff have not confirmed yet and 9 use the estimate on the export. They show the size of the opportunity. They are not food saved, and the software never decides that food is safe.

## How to try it

You need Python 3.10 or newer. Nothing else to install.

1. Open a terminal in this folder.
2. Make the morning plan from the sample exports:
   ```
   python morning_move.py plan --today 2026-12-11
   ```
3. Open `outputs/approval_desk.html` in a browser. On the first card, enter 12 under **Accept some**, tick **Staff approve for the pull sheet**, and press **Print pull sheet** in section 3.

Without the browser page, the same steps work in a spreadsheet: fill in the `reply` and `staff_approved` columns of `outputs/decisions.csv`, then run `python morning_move.py sheet --today 2026-12-11` to get `outputs/pull_sheet.html`.

To run the checks: `python -m unittest`

## What's real and what's faked

**Works today:**

- Reading the six exports and the rules table, and producing the ranked list, offers, drafts, approval page and pull sheet
- The reply loop: a pass releases the cases, a partial yes releases the difference, a reply above the offer is rejected, and nothing prints without staff approval
- Cases reserved in an open offer are never shown as free for another partner
- Decisions are saved in the browser and survive a refresh. If the exports change, saved decisions are set aside instead of being applied to a different plan
- Dates worked out from the food bank's own shelf-life guide, with the rule and its confirmation status shown on every pallet
- The pull sheet prints on one page with 18 approved lines (checked by printing to PDF)
- 31 automated checks, including that no partner name ever appears in an output and that the same inputs always give the same offers

**Faked or stubbed for the demo:**

- No partner was contacted. Replies in the demo are typed in by us.
- The same-day flag on each partner is invented in the sample data. For a third of partners it is blank, and those are shown as unknown.
- Offers are sized at 25 lb per expected household so one partner isn't offered everything. Staff told us there is no cap, so this number is our assumption and is one setting to change (`--ask`).
- Which guide line applies to which item code is our mapping, and no date rule has been confirmed by staff yet. Only "mixed produce boxes can be split" was confirmed. The rules table has a `date_rule_confirmed` and a `split_confirmed` column for staff to fill in.
- The Claude step was written and its safeguards are tested with stand-in replies, but it has **not been run against the live API**.
- A partner's listed storage and a truck's planned pallets say nothing about spare room today. Staff confirm that on the call.

**Data:** the food bank's invented sample files, copied into `data/`. No real partner, store, donor or neighbor is in them. Partners appear only by ID.

## How it works

`morning_move.py` does all the counting, ranking and matching with plain rules, so staff can see the reason for every suggestion and get the same answer every time.

Dates come from `rules/product_rules.csv`, built from the food bank's "Expiration Date Grace Periods" guide and the Feeding America retail guideline on its second page:

- If a pallet has a label date, use it plus the food bank's grace period for that product.
- If it has no label and came from a store pickup, count from the pickup date.
- Prepared food and cut produce use whichever is earlier.
- Otherwise, use the estimate on the export, or list the pallet as "no date on record".

**Claude's part is language, not decisions.** With `--use-claude`, Claude reads partner comment-box text in English or Spanish into a short note for staff, and words the offer drafts, adding a Spanish copy for partners who write in Spanish. Every number in a draft is compared with the fixed template afterwards. If any number changed, the template is used. Without a key, or if the call fails, the tool carries on with the templates. This project was built with Claude Code.

## What the food bank would need to use this

- **Six exports each morning**, in `data/`:
  - from Primarius: the inventory on hand, the orders, and the order lines
  - from Airtable: the partner list and the distribution schedule
  - the day's delivery sheets, as a file
- **One rules table that staff own**, `rules/product_rules.csv`. It is not an export: it is the food bank's shelf-life guide written as one row per item code, and it is meant to be edited.
- **Someone to run it:** one command, or one request to Claude with the folder attached. Office staff have Claude; the warehouse lead only needs the printout.
- **Staff to review the rules table once:** which guide line applies to each item code, and which products can be split.
- **A real same-day flag for partners.** Even "yes / call first / no" for the top 30 partners would sharpen the list.
- **For the Claude step:** an API key in the `ANTHROPIC_API_KEY` environment variable, and `pip install anthropic`. It sends partner IDs, order numbers, comment text, item names and case counts. No names or contact details.

Nothing here writes to Primarius, Airtable or any other system, and nothing is sent to anyone.

## What we'd build next

- A trial over several mornings beside the current process, counting three things separately: cases identified, cases a partner accepted, and cases actually collected or delivered. Only the last one is food moved.
- A way for a partner to reply to the offer without a phone call, using a channel they already have.

## Team

- [Name], [what you did]
- [Name], [what you did]

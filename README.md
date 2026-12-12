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

1. **Sorts the short-life pallets.** Anything past its date is set aside for a staff check and kept out of every offer. Everything with three days or less is ranked by the last partner distribution it can still reach, not just by its date.
2. **Suggests who could take it.** A partner is suggested only if its storage fits, it distributes in time, and it hasn't said no to same-day offers. Partners with a trip already scheduled come first.
3. **Drafts the offers.** One message per partner, with a `YES 12` or `PASS` reply line for each item. Staff review and send them.
4. **Prints the pull sheet.** Only what a partner accepted and a staff member approved is printed.

On the sample files for Friday, December 11 it found:

- 37 short-life pallets to place (1,310 cases, about 24,900 lb), with 53 offers drafted for 21 partners
- 16 pallets (540 cases) that are good through Sunday, when no partner distributes, so their real deadline is Saturday
- 7 pallets past their date, 2 of them with cases already on open orders
- 5 pallets past the printed date but still inside the food bank's own grace period

## How to try it

You need Python 3.10 or newer. Nothing else to install.

1. Open a terminal in this folder.
2. Make the morning plan from the sample exports:
   ```
   python morning_move.py plan --today 2026-12-11
   ```
3. Open `outputs/approval_desk.html` in a browser. For any offer, record what the partner said, tick **Approve**, and press **Print pull sheet**.

Without the browser page, the same steps work in a spreadsheet: fill in the `reply` and `staff_approved` columns of `outputs/decisions.csv`, then run `python morning_move.py sheet --today 2026-12-11` to get `outputs/pull_sheet.html`.

To run the checks: `python -m unittest`

## What's real and what's faked

**Works today:**

- Reading the six exports and the rules table, and producing the ranked list, offers, drafts, approval page and pull sheet
- The reply loop: a pass releases the cases, a partial yes releases the difference, a reply above the offer is rejected, and nothing prints without staff approval
- Dates worked out from the food bank's own shelf-life guide, with the rule shown on every row
- 24 automated checks, including that no partner name ever appears in an output

**Faked or stubbed for the demo:**

- No partner was contacted. Replies in the demo are typed in by us.
- The same-day flag on each partner is invented in the sample data. For a third of partners it is blank, and those are shown as unknown.
- Offers are sized at 25 lb per expected household so one partner isn't offered everything. Staff told us there is no cap, so this number is our assumption and is one setting to change (`--ask`).
- Which guide line applies to which item code is our mapping. Only "mixed produce boxes can be split" was confirmed by staff. Every row has a `confirmed_by_staff` column.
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

- **Six exports each morning:** the Primarius inventory, orders and order lines; the Airtable partner list and distribution schedule; and the day's delivery sheets as a file.
- **Someone to run it:** one command, or one request to Claude with the folder attached. Office staff have Claude; the warehouse lead only needs the printout.
- **Staff to review `rules/product_rules.csv` once:** which guide line applies to each item code, and which products can be split.
- **A real same-day flag for partners.** Even "yes / call first / no" for the top 30 partners would sharpen the list.
- **For the Claude step:** an API key in the `ANTHROPIC_API_KEY` environment variable, and `pip install anthropic`. It sends partner IDs, order numbers, comment text, item names and case counts. No names or contact details.

Nothing here writes to Primarius, Airtable or any other system, and nothing is sent to anyone.

## What we'd build next

- A one-morning trial beside the current process, measured by time to first confirmed placement and cases actually collected.
- A way for a partner to reply to the offer without a phone call, using a channel they already have.

## Team

- [Name], [what you did]
- [Name], [what you did]

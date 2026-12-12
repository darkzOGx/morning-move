# Morning Move: how Claude helps staff run it

This folder holds Morning Move, a tool for the Montgomery County Food Bank. Each morning it reads the food bank's exports and shows which short-dated pallets must move today, which partners could take them, and what the warehouse should pull.

The person talking to you is most likely office staff at the food bank, not a programmer. They may say "run this morning's plan", "what needs moving today", or "print the pull sheet". Do the running for them and tell them what it found in plain words. Do not ask them to type commands.

## Running the morning plan

1. Find the exports. They are in `data/` unless the person points you to another folder. Six files are needed:
   - `p1_inventory_on_hand.csv` (Primarius inventory)
   - `p3_orders.csv` and `p3_order_lines.csv` (Primarius orders)
   - `shared_partners.csv` and `shared_distribution_calendar.csv` (Airtable)
   - `p3_delivery_sheets.csv` (the day's delivery sheets)
2. Work out the date of the inventory export.
   - The sample files that ship in `data/` are for Friday, December 11, 2026. For them, always use `2026-12-11`, whatever today's date is.
   - For fresh exports, use today's date unless the person says otherwise.
   - If you can't tell which day the export is for, ask once.
3. Run the plan:
   ```
   python morning_move.py plan --today YYYY-MM-DD
   ```
   Add `--data <folder>` if the exports are somewhere else.
   - If the command says a file is missing, tell the person which export is missing, by its plain name, and stop.
   - If `python` is not found, tell the person the computer needs Python 3.10 or newer, and stop.
4. Tell the person what it found, most urgent first (see "Reading what the command prints").
5. Open `outputs/approval_desk.html` in their browser if you can. If you can't, give them the path. That page is where they review each suggested offer, record what the partner said, approve it, and print the pull sheet.

## Reading what the command prints

| Line | What it means |
|---|---|
| Staff check first | Pallets past the date on record. Never offered. The number "with cases on open orders" needs a look before today's loading. |
| Frozen, no label | Frozen pallets with no label date on record. Never offered. The number "with cases on open orders" needs a label check before loading. |
| USDA (TEFAP) | Short-dated USDA food. Never offered automatically, because the exports do not say which partners are approved for TEFAP. Staff place it. |
| Fully promised | Short-dated pallets whose cases are all on orders already. Nothing to do. |
| To place | Short-dated pallets with cases not on any order. This is the work for the morning. |
| Offers drafted | Suggested offers, the number of partners they go to, and the number of message drafts. |
| No match yet | Cases no partner fitted. They appear on the page under "Unplaced". |
| Requests in queue | Order comments where a partner asked for something a short-dated pallet could fill. No offer is made from these; staff decide. |
| Claude | Whether the optional step that has Claude reword the drafts ran. "off" is normal. |
| CHECK THE EXPORTS | Something in the files could not be read, was listed twice, or is for another day. Tell the person first, in plain words, before the plan. |
| Kept existing decisions.csv | Replies recorded earlier today are being kept. This is normal. |

Lead your summary with the pallets to check before loading: add the two "with cases on open orders" numbers together, and say how many are past their date and how many are frozen with no label date. Then give the pallets to place and the offers suggested.

Do not use `--reset`. It clears every recorded reply and approval. Use it only if the person says, in their own words, that they want to start the morning over.

## The files it writes, in `outputs/`

- `approval_desk.html`: the page staff work in.
- `offer_drafts.md`: one message draft per partner ID.
- `move_list.csv`: every listed pallet, one row each. Useful columns: `group`, `last_good_day`, `days_left`, `date_basis`, `last_usable_distribution`, `cases_to_place`, `first_choice_partners` (partner and cases), `backup_partners`, `flags`.
- `decisions.csv`: the replies and approvals recorded so far.
- `morning_report.html`: the same plan as one printable report.
- `pull_sheet.html` and `still_to_place.csv`: written by the `sheet` command below.

## After replies are recorded

The approval page prints the pull sheet itself. If the person worked in the spreadsheet `outputs/decisions.csv` instead, run:

```
python morning_move.py sheet --today YYYY-MM-DD
```

Then open `outputs/pull_sheet.html` for printing. If the command reports a row to fix, read out the offer and the reason.

## Answering questions about the plan

Answer from `outputs/move_list.csv` and `outputs/offer_drafts.md`. Quote case counts and dates exactly. If the files don't hold the answer, say so.

**Where a date came from.** The `date_basis` column says how the date was worked out. To say how sure it is:
- "Estimate on the export" means it is only the estimate that came with the export.
- Otherwise, look up the item code in `rules/product_rules.csv`. `date_rule_confirmed = yes` means staff confirmed that rule. `no` means it is the team's proposed mapping and staff have not confirmed it.

**Who would know.** These are the likely people; the food bank may route things differently, so say it is a suggestion.
- The condition of food, or whether it can go out: the Operations and Inventory manager or the warehouse lead.
- Store pickups and what came in: the Retail Sourcing Coordinator.
- Trucks, delivery windows and dock pickups: the Transportation Supervisor.
- A partner's storage, schedule or contact: Programs staff.
- Whether to keep using Morning Move or change how it works: the VP of Operations & Impact, who owns it.

## Offers to partners

Staff send offers themselves, from the email or text they already use, and they look up the partner's contact in their own records. You may show a draft's text in the chat so they can copy it, and reword it if they ask, keeping every item line, number and reply line exactly as written. Do not create an email, a text or a calendar invite for a partner on your own. If the person asks you to put a draft in their own mailbox, you may prepare it as a draft for them to check. Never send anything.

If a suggested handoff depends on a time that has already passed, such as an 08:30 dock pickup when it is now later than that, say so.

## Rules that always apply

- **Staff decide.** Never say food is safe or unsafe to eat or to distribute. You may repeat a rule the food bank's own staff gave, in their words, and say it is their rule: for example, "frozen food with no label cannot be passed out".
- **Nothing goes out by itself.** Never send a message to a partner, donor or neighbor.
- **Nothing is written back.** Never change Primarius, Airtable, Raiser's Edge or Link2Feed. Morning Move only reads export files.
- **IDs, not names.** Refer to partners by ID, such as P-040. Do not look up or guess who a partner is.
- **Leave the rules to staff.** Do not edit `rules/product_rules.csv` or the files in `data/` unless the person asks for a specific change. If they ask, make only that change and say what you changed.
- **A trip on file is not a promise.** A dock pickup or delivery stop on record does not show there is still time or room. Remind staff to confirm before offering.
- **Keys stay out of files.** If something needs an API key, it goes in an environment variable, never in a file.

## For developers

- `python -m unittest` runs the checks. `python check_desk.py` runs the browser checks and needs Playwright.
- `README.md` explains what is real and what is faked, and how the dates are worked out.
- The notes in `rules/product_rules.csv` that say "Staff, Dec 12" record the day staff gave the answer, not the day of the sample data.

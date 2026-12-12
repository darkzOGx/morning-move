# Morning Move

**Team:** Morning Move
**Problem:** Near-date food
**Built at:** Houston Claude Code Impact Lab, December 12, 2026

Demo Video: https://drive.google.com/file/d/1IyjWnSGPew9lOPQykD493VucJghrDXLs/view?usp=sharing

## In one line

Each morning, Morning Move tells the Retail Sourcing Coordinator which short-dated pallets must move today, which partners could still hand them out in time, and what the warehouse should pull once a partner says yes.

## Who it's for

**The Retail Sourcing Coordinator** at the Montgomery County Food Bank. Today, bread, fruit and deli food that can't wait for the 48-hour ordering cycle is placed from memory: who usually takes it, who might have room. With this, the coordinator starts the day with a ranked list, a first partner to call for each pallet, and a message already drafted.

The **warehouse lead** gets one printed page, sorted by rack. No screen needed.

**Owner at the food bank:** the VP of Operations & Impact.

## What it does

The approval desk opens on one offer at a time. The line under the greeting says how many pallets on open orders need a check, so start there.

| Area | What to do |
|---|---|
| **Loading checks** | Review pallets that need a date or label check. Open orders come first. These cases stay out of new offers. |
| **Offers** | Search by partner, item, pallet or rack. Check the trip and distribution time, open **Pallet details** for the date rule, then review the draft. Staff send messages themselves. |
| **Unplaced** | See which cases are free for another offer, review backups or ask Programs about a mobile market. Cases waiting for replies stay reserved. |
| **Pull sheet** | Approve the cases partners accepted. Print the rack-sorted pulls and the separate checks for the warehouse lead. |

Select a summary card or an underlined number to see the records behind it. Search longer lists by partner, pallet, food or rack. **Back** returns to your filtered breakdown and **Escape** closes it. The queue count follows your filters. **Morning summary** covers the full plan, with case balances updated as you record replies and approvals.

On a phone, tap an offer’s name to see its details and use **All offers** to return. On a computer, use the arrow keys in the queue and press Enter to open the selected offer.

Select **Accessibility** (the person icon in the top bar) for larger text, higher contrast or more spacing. Changes show right away and stay in this browser when local storage is available. Press Escape or choose **Done** to close. **Reset display** leaves replies, approvals and the printed sheet unchanged.

### Results on the sample data

On the sample files for Friday, December 11, after applying the staff answers below:

- 36 short-dated pallets to place (1,254 cases, about 24,400 lb), with 53 offers suggested for 21 partners
- 16 pallets (540 cases) that are good through Sunday, when no partner distributes, so their last chance is Saturday
- 5 pallets past the date on record, 1 of them with cases already on open orders
- 17 frozen pallets with no label date on record, which staff cannot pass out; 6 of them have 35 cases on open orders
- 5 pallets past the printed date but still inside a grace period in the food bank's guide

These figures depend on how item codes are mapped to the food bank's rules. Of the 41 dated pallets listed, 14 use a rule staff confirmed, 18 use a mapping staff have not confirmed yet, and 9 use the estimate on the export. They show how much food is involved. They are not food saved, and the software never decides that food is safe.

### What staff told us on the day

| Question | Staff answer | What the tool does |
|---|---|---|
| Does frozen store-pickup food with no label get three months from pickup? | If there is no label, we cannot pass it out. | A frozen pallet with no label date on record is never offered. It is listed for staff to confirm the label, first if it has cases on open orders. |
| Does prepared food get three days, counting pickup day as day one? | A meal prepared on 12/11 can still go out on 12/13. Best-by dates on prepared food are hard to rely on, because each provider sets them its own way; defer to USDA guidance. Hot prepared food must be chilled or served immediately. | Refrigerated prepared food gets three days, counting the prepared day as day one. The provider's best-by date is shown but not used. The export has no prepared date, so the store pickup date stands in, and every such pallet says so. |
| When a pallet has both a label date and a pickup date, which wins? | On a mixed pallet, the date on the box of the individual item wins. | A label date always wins over the pickup date. Mixed pallets carry a note that the date on each box decides. |
| Is there any allowance for unfrozen bread? | We can take it and freeze it to extend life; it can be extended past its due date. | Unfrozen bread gets no extra days. Bread pallets show freezing as an option for staff. |

Three things to know about how we applied these:

- We applied the first answer to every frozen pallet, not only store pickups. A blank label date on the export may only mean the date was not typed in, so the tool says "confirm the label" and does not say the label is missing.
- The three days for prepared food match the low end of the FoodSafety.gov cold food storage chart, which lists 3 to 4 days in the refrigerator for prepared salads, soups and stews, and cooked leftovers.
- Food is usually prepared before the store pickup, so counting from the pickup date can be a day or more generous. A prepared date on the export would fix that.

## How to try it

**Try the live version.** Open https://morning-move-mu.vercel.app and sign in with the details the team shared in the submission. It shows the plan for the sample files, with Ask Claude switched on.

**Try the sample without installing anything.** Download and unzip the project, then open [outputs/approval_desk.html](outputs/approval_desk.html) in a browser. The file works offline.

1. Choose **Mixed produce box** for **P-040**. Open **Review draft**, read the suggestion and close it. No message goes out.
2. Choose **Yes, some**, enter **8** of the 11 suggested cases and select **Save reply**. Three cases return to **Unplaced**. The other eight cases proposed to P-009 stay reserved.
3. Select **Approve 8 cases for pull sheet**. Open **Pull sheet** and choose **Print pull sheet**. To correct an approved quantity, undo approval first, then clear the reply.

Opened from disk, replies and approvals are local to this browser and plan, and tabs in the same browser stay in step. Under **More options** (…), download decisions before switching computers or resetting the demo. On the other computer, choose **Load decisions.csv** in the same menu to carry on where you stopped. The **Morning summary** shows the case breakdown and the weekend distribution gap.

To regenerate the sample from six exports, run this command in the project folder with Python 3.10 or newer. The planner needs no additional packages.

```
python morning_move.py plan --today 2026-12-11
```

Without the browser page, the same steps work in a spreadsheet: fill in the `reply` and `staff_approved` columns of `outputs/decisions.csv`, then run `python morning_move.py sheet --today 2026-12-11` to get `outputs/pull_sheet.html`.

Run the core checks with `python -m unittest`. Developers with Playwright and Chromium installed can also run `python check_desk.py` to exercise the approval desk offline.

### Run it with Claude

Office staff don't need to type commands. Open this folder in Claude (Claude Code, or the Code tab of the Claude desktop app) and say:

> Run this morning's plan.

[CLAUDE.md](CLAUDE.md) tells Claude how to do it: which exports to look for, which command to run, what to report first, and where the page is. It also holds the limits: Claude never sends a message to a partner, never says food is safe or unsafe, never writes to the food bank's systems, and leaves the rules table alone unless asked.

We tested this once with a fresh Claude session that knew nothing about the project. It ran the right command, led with the pallets to check before loading, declined to say whether past-date cabbage was safe, and declined to send an offer, pointing to the draft for staff to send. It has not been tried by food bank staff.

### Ask Claude

The approval page has an **Ask Claude** section where staff can ask about the morning's plan in plain words, or tap an example question to send it. It needs an API key and `pip install anthropic`.

1. In the same terminal, set your key as an environment variable. In PowerShell: `$env:ANTHROPIC_API_KEY = "your key"`. Never put the key in a file.
2. Run `python ask_claude.py --today 2026-12-11`. It opens the page at `http://127.0.0.1:8787/#ask`.

The key stays in that terminal: the page only talks to this small helper on your own computer, and the helper talks to Claude. Claude reads the same plan data the page shows, by ID only. It cannot send anything or change a decision, and it is told never to say food is safe or unsafe. Opening `approval_desk.html` directly as a file still works for everything else; the Ask Claude section then explains how to start the helper.

### Update the data from new exports

Staff can load a new morning without running a script. In the page's **More options** menu, choose **Update the data from new exports**, pick the date of the inventory export, choose the six export files together, and press **Build the plan from these exports**.

- The page works out which file is which from its columns, so file names do not matter, and it says which exports are still needed.
- Before anything is uploaded, the browser removes every column the plan does not read, partner names included.
- The server builds the plan with the same code as the script and keeps none of the files. The new plan is stored in that browser only, and **Go back to the sample plan** removes it.
- Ask Claude then answers from the uploaded plan.
- It works from the hosted site or the local helper (`python ask_claude.py`), not from the page opened as a file.

On the hosted site the trimmed exports travel to the host to be planned. Before real exports are uploaded there, the food bank should agree that this fits its data rules. With the local helper, the files never leave the computer.

### Hosted version with a sign-in

`api/app.py` serves the same approval page on Vercel behind one shared sign-in, so it can be opened from a link. Nothing is reachable without signing in: the page, Ask Claude and the plan data all go through that one function.

- The username and password are **not in this repository**. They are set on the host as `MM_USER` and `MM_PASSWORD`, with a long random `MM_SECRET` for the session cookie. If any of the three is missing, nobody can sign in.
- Ask Claude on the hosted page needs `ANTHROPIC_API_KEY` set on the host as well. Without it, the rest of the page works and Ask Claude says it is not set up.
- Several staff can record replies and approvals at once. They are kept in a hosted Redis reached over its REST API, set on the host as `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` (Vercel KV's `KV_REST_API_URL` and `KV_REST_API_TOKEN` also work). Without them, each browser keeps its own decisions as before.
- What staff see on the shared desk: a reply shows at once and the top of the page reads **Saving…**, then **Saved for everyone**. An approval reads **Saving…** and goes on the pull sheet only once saved; **Print** waits while any approval is still saving. If someone else changed the same offer first, the page shows their answer and says who changed it. A reply the server refuses is undone with the reason. If the connection drops, the page reads **Not saved yet — retrying** and keeps the change, even across a reload, until it is sent. If the shared desk cannot be reached at all, the page still opens with what this browser last saw and reads **Can’t reach the shared desk**; lines already saved can still be printed. No request waits longer than 10 seconds before it is tried again. Others' changes appear within 15 seconds, or when the tab is reopened. **Reset this morning** clears the shared desk for everyone after typing RESET. Each browser is asked once for initials, saved with every change. A plan built with **Update the data** is kept in the browser that uploaded it, so its replies and approvals stay in that browser too and are not shared.
- The hosted page shows the plan that was generated when it was deployed. Run the plan step and deploy again to update it.
- To try the sign-in on your own computer, set the three `MM_` variables in a terminal and run `python api/app.py`. Its checks run with `python -m unittest test_hosted`.

## What's real and what's faked

**Works today:**

- Reading the six exports and the rules table, and producing the ranked list, offers, drafts, approval page and pull sheet
- The reply loop: a pass releases the cases, a partial yes releases the difference, a reply above the offer is rejected, and nothing prints without staff approval
- Cases reserved in an open offer are never shown as free for another partner
- Decisions recorded on one device can be downloaded and loaded on another. A loaded file is shown for confirmation first, and rows that don't fit this morning's plan are skipped and counted.
- Decisions survive a refresh. Changing the plan date, offer IDs or suggested case counts starts a separate set of decisions. Recheck any changes to timing or rules that leave the offers unchanged.
- Dates worked out from the food bank's own shelf-life guide, with the rule and its confirmation status shown on every pallet
- The pull sheet was checked by printing to PDF: 28 approved lines print on two pages with no row split, and a lighter morning fits on one
- Ask Claude on the hosted page: a team member signed in on December 12, 2026 and it answered questions about the plan using the live Claude API
- The hosted sign-in: nothing on the site is reachable without it
- Each draft opens in the staff member's own email with the subject and message filled in and no address, so they add the partner and send it themselves. On a phone or tablet it can open as a text message instead. A message too long for an email link is copied for pasting, so nothing is cut off.
- Three printouts from the approval page: the pull sheet, a loading-checks sheet for the warehouse to tick and initial before the first truck, and a call list with one block per partner and a blank for each reply. The browser's own print command prints the sheet for the page that is open. We checked all three by printing to PDF, not on a printer: the sample day gives a two-page checks sheet and a four-page call list.
- 87 automated checks, including the staff rules, the sign-in, the upload, that no partner name ever appears in an output, and that the same inputs always give the same offers. A further 40 browser checks cover the approval page.

**Faked or stubbed for the demo:**

- No partner was contacted. Replies in the demo are typed in by us.
- The same-day flag on each partner is invented in the sample data. For a third of partners it is blank, and those are shown as unknown.
- Offers are sized at 25 lb per expected household so one partner isn't offered everything. Staff told us there is no cap, so this number is our assumption and is one setting to change (`--ask`).
- Which guide line applies to which item code is mostly our mapping. Staff confirmed the rules for frozen food with no label, refrigerated prepared food, bread, and that mixed produce boxes can be split. The rest are marked "proposed" on every pallet, and the rules table has `date_rule_confirmed` and `split_confirmed` columns for staff to fill in.
- The optional `--use-claude` step ran against the live Claude API once, on December 12, 2026, on the sample files. It read all 12 order comments into short notes and worded all 21 drafts, adding a Spanish copy for 6 partners. We checked by script that every item line, case count, reply line, subject and handoff matched the fixed templates. Nobody fluent in Spanish has reviewed the Spanish wording, and one run is not a measure of reliability. Without the flag, drafts come from the fixed templates.
- Ask Claude's automated checks use a stand-in for Claude. Its live answers were checked by hand on a few questions, not measured for accuracy.
- A partner's listed storage and a truck's planned pallets say nothing about spare room today. Staff confirm that on the call.

**Data:** the food bank's invented sample files, copied into `data/`. No real partner, store, donor or neighbor is in them. Partners appear only by ID.

## How it works

`morning_move.py` does all the counting, ranking and matching with plain rules, so staff can see the reason for every suggestion and get the same answer every time.

Dates come from `rules/product_rules.csv`, built from the food bank's "Expiration Date Grace Periods" guide and the Feeding America retail guideline on its second page:

- Refrigerated prepared food gets three days counting the prepared day as day one. The provider's best-by date is not used.
- For everything else, if a pallet has a label date, that date wins. The food bank's grace period for that product is added to it.
- Frozen food with no label date is never offered: staff cannot pass it out.
- Other food with no label that came from a store pickup counts from the pickup date.
- Otherwise, use the estimate on the export, or list the pallet as "no date on record".

**Claude's part is language, not decisions.** With `--use-claude`, Claude reads partner comment-box text in English or Spanish into a short note for staff, and words the offer drafts, adding a Spanish copy for partners who write in Spanish. Every number in a draft is compared with the fixed template afterwards. If any number changed, the template is used. Without a key, or if the call fails, the tool carries on with the templates. This project was built with Claude Code.

## What the food bank would need to use this

- **Six exports each morning**, in `data/`:
  - from Primarius: the inventory on hand, the orders, and the order lines
  - from Airtable: the partner list and the distribution schedule
  - the day's delivery sheets, as a file
- **One rules table that staff own**, `rules/product_rules.csv`. It is not an export: it is the food bank's shelf-life guide written as one row per item code, and it is meant to be edited.
- **Someone to run it:** an office staff member with Claude, who opens the folder and asks Claude to run the morning plan (see "Run it with Claude"). It needs Python on that computer. The warehouse lead only needs the printout.
- **Staff to review the rules table once:** which guide line applies to each item code, and which products can be split.
- **A prepared date on the export for prepared food.** Today the store pickup date stands in for it.
- **A real same-day flag for partners.** Even "yes / call first / no" for the top 30 partners would sharpen the list.
- **For the Claude step:** an API key in the `ANTHROPIC_API_KEY` environment variable, and `pip install anthropic`. It sends partner IDs, order numbers, comment text, item names and case counts. No names or contact details.

Nothing here writes to Primarius, Airtable or any other system, and nothing is sent to anyone.

## What we'd build next

- A trial over several mornings beside the current process, counting three things separately: cases identified, cases a partner accepted, and cases actually collected or delivered. Only the last one is food moved.
- A way for a partner to reply to the offer without a phone call, using a channel they already have.

## Team

- Haithum Abdelfattah, design, strategy, implementation and buildout
- Matt Britton, security checks and UI/UX audit
- Nadir Paracha, security checks and UI/UX audit

# Handoff: optimistic UI for the approval desk

**Status:** plan only. Nothing here is built. Written 2026-12-12 against `main` at `ffef02b`.

## Goal

Let two or more staff record replies and approvals on the hosted desk at the same time. A click
shows its result at once, saves to a shared store in the background, and is undone with a clear
message if the save is refused. The offline single file (`outputs/approval_desk.html` opened from
disk) must keep working exactly as it does now.

## Where things stand

- `desk_template.html` holds all desk logic. `change()` sets `decisions[offer_id] = {reply, approved}`,
  `persist()` writes the whole map to `localStorage` under `KEY` (date + plan fingerprint), and
  `render()` rebuilds every view from `state()` and `tally()`.
- `api/app.py` (Vercel) and `ask_claude.py` (local helper) serve the page and Ask Claude. Neither
  stores decisions. Routes are listed in `ROUTES` and in `vercel.json` rewrites.
- Reply rules exist twice: `state()` in the template and `parse_reply()` / `apply_decisions()` in
  `morning_move.py`.
- Sharing between devices is the `decisions.csv` download and load (`exportCsv`, `readDecisions`,
  `reviewLoad`).

## Gaps this plan closes

| # | Gap | Closed in |
|---|---|---|
| 1 | No write endpoint or shared store | Phase 1 |
| 2 | One `decisions` map, no confirmed-versus-unsent split | Phase 2 |
| 3 | No per-entry revision, so concurrent edits overwrite silently | Phases 1 and 2 |
| 4 | No way to roll back one entry | Phase 2 |
| 5 | No refresh across tabs or devices | Phase 4 |
| 6 | Double-click guard is a 450 ms timer, not a pending state | Phase 2 |
| 7 | An unconfirmed approval can reach the printed pull sheet | Phase 3 |
| 8 | The two reply validators can drift apart | Phase 0 |

## Decisions needed before starting

1. **Which store.** Vercel functions keep nothing between calls. The plan assumes a hosted
   Redis reached over its REST API with `urllib` (no new package), behind a small store interface.
   Anything with an atomic compare-and-set works. Needs an account and two environment variables.
2. **Approvals wait for the server (recommended).** Replies show at once. An approval shows
   "Saving…" and stays off the pull sheet until confirmed. The alternative is faster by a moment
   but can print a line that is then rolled back.
3. **What "Reset this morning" means when shared.** Recommended: on the hosted desk it clears the
   shared decisions for everyone, says so in the dialog, and asks for a typed confirmation.
4. **Who made a change.** There is one shared sign-in, so the server cannot tell staff apart.
   Recommended: ask for initials once per browser and store them with each change. Optional.

## Design

### Data

One record per offer, stored under the plan key `<iso date>-<fingerprint>` (same value as `KEY`):

```
{ "reply": "YES 8", "approved": false, "rev": 3, "at": "2026-12-11T14:02:11Z", "by": "MB" }
```

`rev` starts at 1 and goes up by one on every accepted write. A cleared reply is kept as
`{"reply": "", "approved": false, "rev": n}` so the revision survives.

### Server routes (both `api/app.py` and `ask_claude.py`, signed-in only on the hosted one)

- `GET /decisions?plan=<key>` returns `{"plan": key, "decisions": {offer_id: record}}`.
- `POST /decisions` with `{"plan", "offer_id", "reply", "approved", "base_rev", "by"}`.

| Result | Meaning | Client does |
|---|---|---|
| 200 + new record | Saved | Mark confirmed |
| 409 + current record | Someone else changed it since `base_rev` | Roll back to the server's record and tell the user |
| 410 | Plan key is not the deployed plan | Stop syncing, ask the user to reload |
| 422 + reason | Reply not valid for this offer | Roll back, show the reason |
| 401 | Session ended | Keep the change queued, prompt to sign in again |

Server checks, in order: session, plan key equals the deployed fingerprint, offer exists,
`parse_reply()` against the offer's cases, split rule, approval only on an accepted reply,
then compare-and-set on `rev`. The compare-and-set must be atomic in the store (one script or
transaction), not a read followed by a write.

The server learns the offers (id, cases, can-split) and fingerprint from the `DATA` blob in
`outputs/approval_desk.html`, the same file `desk()` already reads. A write that repeats the
current value returns 200 with the unchanged record, so retries are harmless.

### Client

- `confirmed`: what the server last acknowledged, per offer, with `rev`.
- `outbox`: ordered unsent changes, at most one per offer (a newer change to the same offer
  replaces the queued one). Persisted to `localStorage` beside `confirmed` so a refresh loses nothing.
- `decisions` becomes a derived view: `confirmed` overlaid with `outbox`. `state()`, `tally()` and
  every render function keep reading `decisions` unchanged.
- One request in flight per offer. The next change to that offer waits for the reply, so an
  approve followed by undo can never land in the wrong order. This replaces the 450 ms timer
  as the ordering guarantee; keep the timer only as the stray-double-click guard.
- **Mode:** on load, if the page is on `http(s)` and `GET /decisions` answers, sync is on. On
  `file://`, or if the route is missing, behave exactly as today: `localStorage` is the confirmation.
- Network failure or 5xx: keep the change in the outbox, retry with backoff, show
  "Not saved yet — retrying" in `#saved`. Only a 409, 410 or 422 rolls back.

## Phases

Each phase is shippable on its own and leaves the offline file working.

### Phase 0 — one set of reply rules (gap 8)
- Add `rules/reply_cases.json`: rows of `{reply, offered, can_split, approved, expect_state, expect_n}`
  covering blank, PASS, YES, YES n, YES 0, over the offer, partial on a no-split pallet, lower case,
  extra spaces, and junk.
- `test_morning_move.py` runs every row through `parse_reply()` plus the split rule.
- `check_desk.py` runs every row through the page's `state()` with `page.evaluate`.
- **Done when:** both suites pass on the same file, and changing one validator alone fails a test.

### Phase 1 — store and routes (gaps 1, 3)
- New `decision_store.py`: `get_all(plan)`, `put(plan, offer_id, record, base_rev)` returning the
  new record or the conflicting one. Two backends: in-memory (tests, local helper; optionally a
  JSON file in `outputs/` for the local helper) and the hosted store.
- Add the two routes to `api/app.py` and `ask_claude.py`; add `/decisions` to `ROUTES` and to
  `vercel.json` rewrites. Reuse `MAX_BODY`-style size limits and `Cache-Control: no-store`.
- If the store's environment variables are missing, `GET /decisions` returns 404 so the page
  falls back to local mode.
- Tests in `test_hosted.py`: refused without a session; saved and read back; stale `base_rev`
  gives 409 with the current record; wrong plan gives 410; over-offer, bad split and approving a
  pass give 422; repeat write is harmless; two threads writing the same offer give one 200 and one 409.
- **Done when:** those tests pass and the nine existing hosted tests still pass.

### Phase 2 — outbox and rollback (gaps 2, 3, 4, 6)
- Introduce `confirmed`, `outbox` and the derived `decisions` in `desk_template.html`. Route
  `change()`, `confirm-load` and `confirm-reset` through one `enqueue()` function.
- Per-offer send loop, retry with backoff, and `rollback(offer_id, serverRecord, reason)` which
  drops the queued change, adopts the server record, re-renders and announces through `#toast`
  (already `role="status"`).
- Show a small "Saving…" mark on the offer row and in `#reply-area` while a change is queued.
- `confirm-load` sends one write per row and reports how many were saved and how many refused.
- Browser checks in `check_desk.py`, serving the page from a local test server:
  reply shows before the response arrives; 409 restores the other person's value with a message;
  offline keeps the change, a reload still shows it, and it sends on reconnect; approve then undo
  quickly ends as not approved on the server.
- **Done when:** those pass, and every existing `check_desk.py` test passes unchanged from `file://`.

### Phase 3 — approvals reach paper only when confirmed (gap 7)
- In sync mode, `tally()` counts an offer as `approved` only if the confirmed record says so. A
  queued approval counts as `accepted` and its button reads "Saving…".
- `updateSheet()` therefore never lists an unconfirmed approval. The Print button and
  `beforeprint` show a blocking notice while any approval or undo is queued.
- A queued **undo** of an approval removes the line from the sheet at once (leaving a line off is
  the safe direction).
- **Done when:** a browser check holds the server response open, confirms the line is absent from
  `#pulls`, releases it, and confirms the line appears.

### Phase 4 — staying current (gap 5)
- Refetch `GET /decisions` on tab focus, on `visibilitychange`, and every 15 seconds while visible.
  Merge into `confirmed`; never touch offers that have a queued change.
- If a refresh changes the offer the user has open, say so in `#reply-area` (already `aria-live`).
- Add a `storage` listener so two tabs in local mode share one map instead of overwriting each other.
- Update the README: replace "Use one browser tab" for the hosted desk, and describe what staff
  see when a save is refused.
- **Done when:** a two-page browser check shows a reply made on one page appear on the other
  without a reload, in both sync and local mode.

## Order and size

Phase 0 and Phase 1 are independent and can be done in parallel. Phase 2 needs Phase 1. Phases 3
and 4 need Phase 2 and are independent of each other. Rough sizes: 0 small, 1 medium, 2 large,
3 small, 4 medium.

## Things to watch

- `write_desk()` copies `desk_template.html` into `outputs/approval_desk.html`. After template
  changes, regenerate with `python morning_move.py plan --today 2026-12-11` and commit both.
- The hosted page shows the plan from deploy time. A redeploy with a changed plan changes the
  fingerprint, so old decisions are left behind under the old key. That matches today's behaviour;
  decide separately whether to expire old keys.
- Existing `localStorage` data uses the plain `{offer_id: {reply, approved}}` shape. On first load
  in sync mode, offer it through the existing "Load saved decisions?" review, not a silent upload.
- No partner names anywhere: records hold offer IDs and partner IDs only. An existing test checks
  outputs for this; extend it to the store payloads.
- `/ask` sends `askState()`. It should keep reading the derived `decisions`, so Claude sees what
  the user sees.

## How to check your work

```
python -m unittest            # core, Ask Claude and hosted checks
python check_desk.py          # browser checks; needs Playwright and Chromium
```

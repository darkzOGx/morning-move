# Nadir's proposed changes

For the group to review. Not merged into the main version.

## Changes

Built on the group's version `d41bf9c` (Dec 12, 2026).

1. Dates saved by Excel (12/11/2026) are read correctly, with a note on the page.
2. The upload date is filled in from the newest date in the files, with a warning if the day looks wrong.
3. USDA (TEFAP) food is held for staff and never offered automatically.
4. "Yes" and "yes" mean the same thing.
5. Counts like "1,200" are read correctly.
6. A pallet listed twice is counted once. If the two rows differ, it is held for staff.
7. Every message says when to reply by. The 8:30 AM time is our guess, so staff need to confirm it.

Also added:

- A pallet with a date or count that can't be read is kept out of offers, and staff are told.
- Messages say when a printed date has passed.
- 12 new automated checks.

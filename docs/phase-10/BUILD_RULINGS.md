# Phase 10 — build rulings

Decisions taken while building, where `DESIGN.md` and the numbered decisions of `IMPLEMENTATION_PLAN.md` left something open.
Each says what was decided, why, and what it costs if it is wrong.

## Milestone 1 — uploads for Marketing, personal data

1. **With `assets.upload` the Marketing Operator also edits title, description, tags and source of the assets of the unit.** It is one
   permission and always was. Archiving and confirming rights stay with others. *If wrong:* a permission of its own.
2. **A request points at the person with two columns** (`kopi_customer_id`, `client_id`, exactly one), not with a kind and an id: the
   database then refuses a request about nobody. *If wrong:* nothing a page shows.
3. **Reasons to refuse are a list** (`NOT_IDENTIFIED`, `WITHDRAWN`, `STILL_OPEN`, `KEPT_BY_LAW`), because free text would be the place where
   an erased name survives. *If wrong:* one more word in the list needs a migration.
4. **The new name comes from the id** ("Pelanggan dihapus 4F2A"), so an erasure repeated after a restore ends with the same row.
5. **Erasing a client also removes what the agent had of them:** drafts, what its runs were shown, the audience of a studio brief. This
   goes through one function of the database (`app.erase_client_traces`), which refuses while the client is not erased; the application
   has no right to change a run. *Kept:* links between tasks and the client, because the page uses them to show which tasks may name them.
6. **The copy holds our note about the person,** and reasons we wrote in their bookkeeping. They are data about them. What our people wrote
   to each other about a decision is not in it. `tests/integration/test_privacy_columns.py` lists the decision for every column.
7. **Who cannot see a telephone number cannot change it.** Changing only the name stays possible.
8. **`privacy-reapply` works from a list beside the backup,** not from the requests in the restored database as first planned: an old
   database does not know what was erased later. `make backup` writes `kbt-<time>.erased.jsonl` (kind, id, when, by whom). *If wrong:* who
   erased somebody after the newest list is found in the log lines `privacy.person_erased`.
9. **A request about somebody who was erased meanwhile is only closed.** Nothing is left to do.
10. **Unused proofs are found by a function of the database,** because the media worker may not read payments or costs. They become `PURGED`
    first and lose their file after that, so nothing can start to refer to a file that is going.
11. **"Two years without an order" is an erasure nobody asked for:** the way in is `RETENSI`, only for a customer of the coffee shop on
    the list, and it says so instead of claiming that somebody was recognised.
12. **The reminder for the Owner comes a day before the deadline** (adjustable from 0 to 3 days) and names nobody.

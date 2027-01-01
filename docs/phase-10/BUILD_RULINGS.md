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
13. **Search words never stand in the address of the page,** because they are names and telephone numbers. The address is logged and kept by
    the browser. The reverse proxy also leaves the search out of its error log.
14. **The browser tests erase one person without open work.** The refusal while work is open is tested against the API and the component:
    the browser would need the whole catalog of the shop first.

## Milestone 2 — the health of the system

15. **The API checks the audit log at night, not the scheduler** as first planned. The scheduler may not read what the audit log holds,
    a test says so since Phase 6, and a check is no reason to give that up. The API looks every ten minutes whether the night (from 02.00
    WIB) was already checked, so a machine that was off catches up. *If wrong:* one more loop in the API process.
16. **The chain of the audit log is compared with its own past length.** A log cut short is a whole chain too, only a shorter one.
    A full restore brings the old records along and raises no alarm. *Cost:* whoever owns the administrator of the database can remove
    the records as well; what is left then are the log lines of the API and the older backups (runbook SYSTEM_HEALTH §5).
17. **Backups record only that they succeeded.** What failed records nothing, and the age raises the alarm, so a backup that never
    started is found too. The record is written by `scripts/system-record.sh` as the administrator of the database; no application role
    may claim that a backup was made. *If it cannot be recorded* the backup still counts as made: it warns.
18. **"Never made a backup" wants attention and is not serious,** because every new installation starts there.
19. **An AI worker that was never started, or is off while agents are paused, is "not installed",** no trouble. Without the key and the
    user's word on cost that is the normal state.
20. **One notice a day for a check, and one more when it becomes serious.** Better than before is no news. What only follows from
    another trouble is not told and not counted. The budget keeps its own notice from Phase 6.
21. **The simulated login is on the page and in no notice:** the scheduler does not know it, and a daily reminder would be read by nobody.
22. **The media worker speaks for the scanner and the sandbox,** the only process that reaches them. Without a sign of life from it, both
    are unknown, and unknown is serious.
23. **The first look waits five minutes after the start,** because after a night with the machine off every sign of life is old.
24. **Steps of a video count in the AI queue:** the same worker does them.
25. **The home page has one line, only while something is serious.** A line that is always there is read by nobody.
26. **No name on the page:** not who was refused, not which job died, not a host. The audit log and the logs have them.

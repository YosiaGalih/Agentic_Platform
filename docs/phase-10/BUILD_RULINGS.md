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

## Milestone 3 — videos without their place

27. **The film is packed anew, not compressed again.** The pictures and the sound of the copy are the very bytes of the original, so a copy
    takes seconds and looks the same. Fourteen kinds of file (HEVC 10 bit, ProRes, fragmented, turned, cut, with a cover picture, with two
    sound tracks …) were copied in the real sandbox and compared picture by picture. *Cost:* a copy is as large as its original.
28. **What may be in a copy is a list, and everything else is refused.** The worker reads the file the sandbox made box by box (`media/container.py`).
    Looking for known places of a location would miss the next phone. *If wrong:* an honest video is refused and is exported again.
29. **After that the whole file is searched for a coordinate,** because a camera may also write one between the pictures. A chance hit refuses
    an honest video; the patterns are long enough to make that very rare.
30. **Messages between the pictures go too.** With them goes the moving part of HDR10+ (the video stays HDR10). The name of the program that
    made an HEVC file stays in its header: it names no person, place or phone.
31. **Every video of a post goes out as a copy, also one the application made.** One rule is easier to check than "only those from a phone".
32. **The video of a Stock publication without a post stays the original,** as designed: those are AI clips and motion graphics. The page for
    uploading says so. *If wrong* (a clip filmed with a phone): its place goes along. Sending it through a post avoids that.
33. **A video that was asked for before this version is not handed out any more,** and what is already online is not taken down for it. The
    request is withdrawn and made again.
34. **The table keeps its name `photo_copies`** and says of what it is a copy (`kind`). Renaming it would rewrite guards and history for a word.
35. **ProRes inside an `.mp4` cannot be copied** and fails with `VIDEO_FAILED`. No camera or editor we know writes that.

## Review of milestones 1 and 2

36. **The AI queue counts only what the worker would take.** Steps of a finished, stopped or failed video never run, so they do not wait. A
    paused assistant waits on purpose: the page says how many and calls it fine.
37. **A queue follows its worker.** When the worker is dead the queue behind it is not told and not counted a second time; a worker that was
    never installed is no cause, so then the queue speaks for itself.
38. **The AI worker says that it lives beside its jobs, not between them.** One call of the model can take longer than the alarm allows.
39. **An erasure of a client reaches the work of the assistant and the studio.** What a run was shown, answered and did, its notifications,
    and the target audience of a brief go. A run belongs to a client by its task, by its studio project, or by what it was shown. *Cost:*
    the history of those runs is empty afterwards; their cost and outcome stay.
40. **Titles of projects and videos become their codes.** They hold a name more often than not and no screen can change them afterwards, so
    pointing the Owner to them was a dead end. Only tasks are pointed to now. *If wrong:* an honest title is gone; the code still finds it.
41. **The audience of a linked studio project goes when it is the old name or what the first version said,** because the first version was
    filled with the name by the system. *Cost:* an audience somebody typed in a first version goes too.
42. **Reasons, notes and references of payment are counted, not emptied.** They explain decisions about money, and the bookkeeping is kept.
    The page says how many there are, each wording once.
43. **Whoever reads a client or a proof to use it holds the row** (`FOR KEY SHARE`), so an erasure or the purge waits for them, or they for it.
    The purge looks a second time under its own lock.
44. **`privacy-reapply` goes on past a person it cannot erase,** names them by id and ends with exit code 1. All lists are worked off, not the
    newest: after one restore the newest list comes from the older database.
45. **The first backup after an update is made before the migration,** so a database that does not know erasures is backed up without a list.
    Any other failure stays a failure, and no half file is left.
46. **A coffee customer who was archived can still be corrected;** one who was erased cannot (`PERSON_ERASED`), and neither can a client.
47. **The copy holds every version of a quote,** not only the current one, and its last lines count what is not in it.
48. **A page of an account is not the address of a post** on any of the three platforms (`/@name`, `/PageName`, `/profile.php`, `/people/…`, and
    their tabs). Everything else of the platform stays accepted, so a new kind of post address is not refused. *Cost:* an unknown page that is
    neither still gets through; a person reads the address before the post counts.
49. **A document of the Knowledge Base gets its id from the person and the `Idempotency-Key`.** Sent twice, it is found instead of written again;
    another text under the same key is refused. No table of keys, no migration.
50. **The hour at which the day turns cannot be changed while it decides which day it is** (between midnight and the later of the two hours):
    `DAY_IS_TURNING`. This is a new refusal for the Owner. *Cost:* one waits until the morning.
51. **A paid video shows in the log that it goes on:** one line for every answered call, with ids and cost, never words.
    The media worker already said when the drawing was finished.
52. **The telephone number of a customer stands under the name,** in every width. Three columns fit on 375 pixels.
53. **The apt step of CI limits every connection** to 20 seconds with three tries, and the whole step to ten minutes. Nothing is skipped.
54. **The login server is set up by code, at every start** (`login-init`, like `storage-init`), not by a file that is read once: what is loosened by
    hand is put back, the accounts stay. Keycloak 26.8.4, pinned by digest; its login pages are in Indonesian.
55. **Everybody signs in with a password and a code, every time.** The application asks that only of Owner and Administrator; the login server asks
    it of all, and remembers nobody, because the till is shared: signing out of the application must be enough. *Cost:* after half an hour
    without use, one types the password and a code again.
56. **The first login of a new account ends with one more login.** Keycloak sets up the code without asking for it, so the token says "password"
    only, and the application refuses an Owner or Administrator once. We do not take the set-up as proof; the login page says what to do.
57. **Accounts are made and reopened in the terminal of the server** (`login-add`, `login-reset`), with a temporary password shown once. The
    application cannot make or open an account, so whoever breaks into it cannot either; the administration pages of Keycloak are not reachable
    from outside, and its pages for people (`account`) are off. *Cost:* a forgotten password or a lost phone needs whoever runs the server.
58. **Five wrong guesses lock an account for a minute, then longer, at most a quarter of an hour,** never for good: a lock for good would let
    anybody who knows the address of the Owner keep them out.
59. **Only the name of an account is asked, and only the server changes it or the address.** Many people have one name; and an address that a
    person could change themselves would let them take somebody else's invitation.

## Milestone 4 — the server package

60. **Two host names, and the one for signing in never changes.** The login server needs its own, so that its cookies are not those of the
    office. Every account is bound to issuer and subject, so `siapkan` refuses another login name. *If wrong:* a company that loses its
    domain has to invite everybody again.
61. **Certificates inside hold ten years and the key of the authority is thrown away.** Nobody here would remember to renew them, and a kept key
    could sign anything. *Cost:* renewing them is a step by hand (`SECRET_MANAGEMENT.md` §4).
62. **The images are built on the server.** No registry, no account there, no second place that could be tampered with. *Cost:* the first start
    takes a quarter of an hour and wants the memory of the whole package.
63. **Of the login server only the pages that signing in needs can be reached,** by a list of paths; paths with `;`, `%`, `..` or `//` are refused
    before the list is asked. Queries and headers stay out of the logs of the front door, because a login code stands in one.
64. **The health page looks at the free disk** (below 10 GB and below 3 GB). Not in `DESIGN.md`; found while writing the runbook: one server
    that is full stops taking orders and backups, and nothing said so.
65. **The login server keeps writing the name that was typed at a failed login into its local log.** Somebody may type a password into that box.
    Without the line nobody could see an attack. It stays on the server, in files of at most 50 MB.
66. **`/readyz` is reachable from outside,** once a second for each caller, as `SYSTEM_HEALTH.md` had promised: both edges answered 404 before.
    `/healthz` stays inside.
67. **One encrypted snapshot a day holds everything, the secrets too.** Two databases without their keys would be a backup nobody can start.
    The password of the backup is the one thing that must be kept elsewhere, and the command says so.
68. **A restore takes the newest backup, and only on an empty server.** An older one can be opened with restic by somebody technical. Whoever
    needs "back to Wednesday" on a running server needs a person who weighs what gets lost. *If wrong:* a command with a date.
69. **Where no AI is installed a request to it is refused** (`AI_NOT_INSTALLED`) in agents and automatic video. Before, a run waited for ever and
    the queue raised the alarm. Only the server package says so (`AI_INSTALLED`); on a laptop everything stays as it was.
70. **Each start removes the images it replaced** and build leftovers older than a week, only after the new ones run.
71. **The restore drill names the database it checks.** With the connection string of the server package the check of the audit log would have
    read the live database and called the copy fine.
72. **After a restore everybody signs in again:** a session that was ended after the backup would otherwise live again.

## Review of the whole phase (T13)

73. **Every finding of the two reviewers was true and is fixed or named as a risk that stays;** none was turned down.
74. **A video that was cut without being exported again is refused** when more than three seconds stay hidden in its file
    (`VIDEO_HIDES_PICTURES`). A cut of that kind only changes what is shown; the pictures go out with the file. Up to three seconds remain,
    because a copy has to begin at a whole picture. *If wrong:* one number, `HIDDEN_LIMIT_S`.
75. **The length of a copy is compared track by track.** A second sound that went on after the film had made good copies fail.
76. **A file without its copy is not played either.** Playing hands the same file to the browser as downloading does.
77. **The page names the reason a copy failed and offers "again" only where again can help.** The same file fails in the same way.
78. **Where no AI is installed its forms are not shown** (`ai_installed` in `/me`). Typing a whole script to be refused is worse than reading one
    line. The server still refuses.
79. **What brings data back marks it first and unmarks it last.** While the mark stands the server starts nothing. Opening with half of the data
    would be worse than staying shut.
80. **Left-over locks and containers of a backup are removed at the start of the next one.** One lock file decides that only one of us runs, so
    nothing that is removed can be at work. restic's own rule (half an hour, by host) made every night after a power cut fail.
81. **Going back from an update is one command** (`mundur`), and it goes to the newest backup, which `perbarui` has just made. It wants a typed
    word and keeps what it replaces for two weeks. *If wrong:* an evening of work, with a technician.
82. **`perbarui` refuses the version that was just left.** The next morning somebody would install the same fault again.
83. **The off-site copy only adds** (`--ignore-existing`, no `--delete`), in a new folder every three months. A server that was emptied by
    somebody must not empty its copy; an old copy must not keep erased people for ever.
84. **A disk too small to hold the files twice still gets its weekly drill:** the databases come back, the files are read and compared with their
    own fingerprints. A drill that fails for lack of room would be switched off.
85. **The login address has no limit per visitor.** Caddy has none built in, and every account locks itself and wants a second code. Named as a
    risk that stays (T-LOG-01).
86. **Addresses are compared as they were sent,** not as Caddy tidies them up: `/a/../realms/kbt/…` is refused although it leads to a page that
    is open anyway.

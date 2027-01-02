# Keputusan pembangunan Phase 7 M1 dan M2 (ruling) dan minor yang ditunda

Catatan dari ledger eksekusi rencana `docs/phase-7/IMPLEMENTATION_PLAN.md`, disalin apa adanya (bahasa Inggris, seperti
ditulis saat membangun). Setiap ruling berformat *apa yang diputuskan — mengapa — biayanya bila keliru*. Ruling adalah
keputusan pembangun atas konflik atau celah di rencana; spesifikasi (`DESIGN.md`) tetap otoritasnya, dan perubahan perilaku
yang penting juga tercatat di `DESIGN.md` §21, ADR-026, ADR-027 dan addendum ADR-011. Ruling yang kemudian direvisi tetap
tercantum; revisinya muncul di bagian review.

Jumlah: 65 ruling, 10 minor yang ditunda.

## Ruling

### Task 1

- names differ from the plan: model.SceneData (one scene, no id/seconds) and SceneItem(seconds, data); model.SymbolSet is a model with `symbols`; timeline.timeline()/at()/still_times(entry); scripts/build-scene-fonts.py makes fonts and glyphs.py together — the plan sets length, the model only the drawing — costs only naming if wrong.
- symbols nest at most 3 levels (design gives no number) — bounds the drawing recursion; the format says so — a model that nests deeper gets TOO_DEEP and one retry.
- glyphs.py is checked against the font files in Task 2, where Skia is available — fontTools is not a project dependency.

### Task 2

- `Painter.frame` gives blue-green-red-opacity rows (Skia's own order), not RGBA; `Picture` is a class; extra modules `gradient.py`, `lettering.py`, `placement.py`; references live in `tests/unit/scene/references/` with a refresh command — naming only — cost if wrong: none
- gradients come from our own fixed shader because the library's need numpy — keeps numpy out of the sandbox — cost if wrong: a colour can differ by 2 of 255
- a text inside a symbol is a sign on a prop and is not judged for place, size or contrast — signs are small on purpose — cost if wrong: an unreadable sign is not reported
- 12 px of slack around the safe area, and the letters themselves count, not the line box — a slow camera moves a text a few pixels — cost if wrong: a text up to 12 px outside is not reported
- 80 seeded random scenes instead of 200 — 17 s instead of 43 s per run — cost if wrong: a rare combination is found later

### Task 3

- `ProcessLimits.env` carries the environment (three variables), not a new argument of `run_process` — every tool call keeps one signature — cost if wrong: none
- the self check gained `drawing` and the image build draws a picture; a new CI job builds the sandbox image on arm64 — the owner's computer is arm64 and nothing else here can prove it — cost if wrong: about two minutes of CI
- `SceneVideoStep` names the profile and the program refuses a document of another size — QA would otherwise find it only after the drawing — cost if wrong: none
- a drawing killed for memory or processor time is `SCENE_TOO_COMPLEX`, a crash `SCENE_FAILED` — cost if wrong: a misleading message

### Task 4

- `video_usage_total(from, to)` instead of `(since)` — the same shape as the evaluations' function — cost if wrong: none
- no `status` on scenes and no cost on steps or versions: both are derived (scene data and steps; ledger) so they cannot disagree — cost if wrong: a join more for the screens of M2
- scene data and symbols are stored as text (canonical JSON), not jsonb — byte-for-byte copies keep the fingerprint — cost if wrong: no JSON queries over scenes
- the agent worker gets INSERT on `media_jobs`, held to the two drawing kinds by a trigger; the grants table of the plan had left it out although the lane queues DRAW_STILLS — cost if wrong: none
- the agent worker may queue only SYMBOLS and SCENE steps (the plan said everything but delete) and may title an untitled project — cost if wrong: none
- a version keeps the engine it started with (provider), held by the database — a simulated version must never continue with the real model or the reverse — cost if wrong: such a version has to be started again

### Task 5

- one method `ask(request)` instead of five — the adapter stays free of business rules and the simulator reads the same data as the model — cost if wrong: none
- the usage functions in SQL return spent and held; no monthly video figure in M1 (comes with the screens of M2, `controls.py` unchanged) — cost if wrong: the owner sees video cost only through the CLI until M2
- `plan_problems` has no `purpose`, `reserve_video` takes the amount (from `worst_case_cost_for`) — cost if wrong: none
- the palette travels as a list of {name, color} because the provider's schema needs fixed property names — cost if wrong: none
- a correction sends only the list of problems, not the refused answer — cheaper and no untrusted echo — cost if wrong: a correction may change more than it had to
- the script is sent only for the plan; scenes and symbols get the plan — a scene costs less and an order hidden in a script reaches one call only — cost if wrong: a description that forgets a detail loses it
- what both Anthropic adapters share moved to `providers/anthropic_client.py`; an error inside a stream that has begun counts as billed — cost if wrong: none
- limits stand as numbers in the prompt and a test compares them with the code, instead of filling them in at run time — the prompt can be read as it is sent — cost if wrong: none
- `test_media_db_roles` no longer says the agent worker cannot insert media jobs (changed by the Task 4 ruling; the refused kinds are tested in test_video_db_security); SELECT, UPDATE and DELETE are now listed as denied — cost if wrong: none

### Task 6

- extra modules `calls.py` (what a step asks and keeps), `versions.py` (moves, failure, events) and `estimate.py` — `steps.py` would otherwise do four things — cost if wrong: none
- a revision that cannot be understood fails as REVISION_INVALID, not PLAN_INVALID — the person must rewrite their request, not the script — cost if wrong: none
- when a step is given up, scenes that are already being written are kept and the version stops after them; scenes not begun are not started — answers in flight are paid for — cost if wrong: a failed video is reported up to ten minutes later
- the review and its rewrites never stop a version, whatever goes wrong with them (unreadable, refused, error, no budget); only a lost permission or a changed engine does — DESIGN 5.3 "a paid version never fails because of the review" — cost if wrong: a video is shown without its review, and says so
- the kill switch makes videos wait instead of failing them, and new ones are refused — nothing is lost by a pause — cost if wrong: a paused video looks as if it were running (M2 must say it waits)
- each step checks the permissions of whoever asked, as MFA-authenticated, because the API demanded MFA when the version was asked for; "Coba lagi" by someone else does not take the version over — cost if wrong: a version of a person who left has to be made again
- the estimate is a table [guess] by length until 20 finished videos of the same model and size exist, then their average — cost if wrong: a misleading figure before the paid test; the limits still hold
- an answer that cannot be stored because of a mistake of ours is not asked again; only when the database was away is it — cost if wrong: one more "Coba lagi"

### Task 7

- shared sandbox helpers moved to media/sandbox_jobs.py (run_steps, check_steps, judged_video, hashing); render and preview use them — a third copy would drift — cost if wrong: a refactor of two tested files (their suites pass unchanged).
- content_of/scenes_of/there moved from calls.py to content.py — the media worker must not import the AI step module — no cost.
- a finished video never fails for being dark or still (thresholds 100/100); black_ms/frozen_ms stay in qa_report — "a paid version never fails because of a judgement" — cost: a wholly black video becomes READY and a person has to reject it.
- three failure codes DRAWING_FAILED / DRAWING_TOO_HEAVY / DRAWING_UNAVAILABLE; the exact code goes to audit metadata "detail" — people need to know whether to retry — cost: none.
- stills are scanned by clamd too, and a dead or stranded drawing fails the version instead of being queued again — a poison job must not loop — cost: one click "Coba lagi".
- the running drawing is checked against its version every 3 s and stopped when cancelled — uploads wait in the same queue — cost: one small query per 3 s while drawing.

### Task 8

- the terminal has no second factor, so powers that demand one (Owner, Administrator) do not work through it — fail closed — cost: until M2 the Owner makes videos from the terminal with a Stock Operator account.
- no session row is made for a terminal command; `system.acted_as_user` with the shared `cli-` request id is in the same transaction — cost if wrong: none
- `show` leaves the script out and gives a watch address for the newest READY version only, audited as `stock.video.watch_url_issued` and counted against the hourly media quota — cost if wrong: none
- running a command twice is a new request (random idempotency key) — cost if wrong: a command repeated by mistake costs a second video, inside the limits
- the terminal tests run in process, except one that starts the real command — keeps the suite short — cost if wrong: none
- VIDEO_MODEL is passed through docker-compose to api and worker (empty = the planner's model) — the paid test compares a second model and nothing else could set it — cost if wrong: none

### Review independen

- the review overturns the Task 5 ruling "a correction sends only the list of problems" — the refused answer goes back too (up to 64 KB, not when it was cut) — without it the model draws everything anew — cost if wrong: about US$0.05 more input per correction
- A: one answer may take 1200 s (reviewer named 600 as too short, no number given), 600 s between two pieces; an answer that passes the limit is paid in full and not repeated by itself — three repeats of the same slow question would cost up to US$2.55 — cost if wrong: a person has to press "Coba lagi" once more
- D: no new rule on what a scene may contain; the check gives a picture up after 2.4 s of processor time, names the scene and has it rewritten — an analytic rule would refuse good scenes or miss heavy ones — cost if wrong: a scene that is heavy only between its three stills still makes the final drawing slow, limited to 15 minutes
- D: a version that failed in STILLS, REVIEWING or DRAWING can be revised, not only a READY one — its scenes are paid for and drawing the same data again may fail again — cost if wrong: scenes nobody has seen in pictures are carried into the next version, which is drawn and checked again
- a MemoryError of one scene still fails the step as SCENE_TOO_COMPLEX; the known way to it (a blur scaled up) is closed and the version can be revised — cost if wrong: one more request by the person
- M: the database refuses video rows of the usage ledger from the API role (0009, not shipped yet) instead of only correcting the sentence in the threat model — the claim should be true — cost if wrong: none, no API path writes such rows
- quality with the real model, whether the API accepts the real request and whether the model can read a 12-scene sheet (declined to judge) — only the paid test can tell; that is what the decision point after M1 is for — cost if wrong: up to US$15 and one round of prompt work
- the simulator drops characters it cannot draw (declined to judge) — it only shows the flow, and its pictures say SIMULASI — cost if wrong: none for real videos, there the model is told and corrected
- one drawing holds the media queue for up to 15 minutes (declined to judge) — accepted in ADR-027 — cost if wrong: an upload waits that long
- ENABLE instead of FORCE row level security (declined to judge) — same as every phase before, no process uses the migration role — cost if wrong: a leaked migration credential reads everything, as it already could
- a wholly black or still video becomes READY (declined to judge) — Task 7 ruling: paid versions never fail on judgement and the finding is shown — cost if wrong: the person sees it and asks for a revision
- files of versions that are not final stay (declined to judge) — retention is planned for M2 — cost if wrong: about 5 MB per version until then

### Quality test, 2026-12-31 (script 4 failed)

- shared drawings are asked for four at a time by the same step, instead of raising the output limit or adding a queue row per group — a longer script needs more drawings, so any fixed limit is reached again, and a row per group needs a migration on databases that already have 0009 — cost if wrong: a few more calls and minutes per video
- the group size is 4 and one answer is told at most 20,000 characters — about 8,000 tokens, a fifth of the limit, so the thinking has room — cost if wrong: drawings that are plainer than the model could make them, or one more call
- what is left is derived from the plan and the stored drawings, not kept in a new column — it cannot disagree with them — cost if wrong: none seen
- the correction of an answer that was cut runs at effort low, for every kind of call — the same way was cut again at full price — cost if wrong: a plainer answer in place of a failed version
- `ulang` makes a new project and keeps the old one in the count, instead of retrying the old version — what a failure cost lowers what is left of the version's US$5 and could stop it just before the end — cost if wrong: the plan is paid twice (about US$0.10)
- the trial script shows the worker's own log lines on a failure and no longer proposes to try again by itself — it proposed to pay for the same failure — cost if wrong: one more message from the person

### M2: screens, finals, music, retention (2026-12-31)

The seven decisions of `IMPLEMENTATION_PLAN_M2.md` stand as built; DESIGN §21.2 says how they differ from the design. Beside them:

- M2 was built before the decision point of §17 was reached — the product owner asked for all unfinished features — cost if wrong: the pages that show scene data; finals, assets and downloads do not depend on the engine
- no Idempotency-Key for "make final" — a second request while one runs is refused, and a repeat costs no money — cost if wrong: one more file in the library
- a final cannot be stopped while it is made — it takes seconds and can be opened again — cost if wrong: waiting under a minute
- drawing a removed file again takes one of the ten requests an hour and works while the AI is paused — it uses the drawing queue but no AI — cost if wrong: a person waits for the next hour
- no new kinds of notification — the two that exist carry other sentences — cost if wrong: none seen
- the file name of a final is its title and version number, cleaned by the rule of every other download — cost if wrong: a plainer name
- retention days are constants, not settings — they come from the approved design and a shorter period loses files — cost if wrong: a release to change them

### M2: independent review (2026-12-31)

No critical finding, four important ones, all fixed with a test that failed first:

- I1 a final for social media, or a simulated one, could be sold through a render of Creative Studio: the render is refused, and the rights gate names it too. The rule of the owner's page does not ask again, because that would give the scheduler a right to read videos and no such item can exist — cost if wrong: a clip that is listed as ready and then refused
- I2 a failed redraw could not go on while the AI was paused or after another engine was set: only a version that still needs the AI is held to these two
- I3 what the program found in the stills was deleted with the file: now only the picture goes, and the database no longer lets the media worker delete the row (0010 was not released yet, so it was changed in place)
- I4 a refused action left the page as it was: every 409 now reads the video again and keeps the reason on screen

Small ones fixed on the way: the chip and the text of a removed file, the pause that was blamed while only our own program draws, the running time of a redraw, the quota text of the player, the time of the last look while a final is made, "newest first" in the API text, and a test with four requests at the same moment.

### M3: publishing by hand (2026-12-31)

The eleven decisions of `IMPLEMENTATION_PLAN_M3.md` and ADR-028 stand as built; DESIGN §21.3 says how they differ from the design. Beside them:

- a panel instead of a tab, on the video page and on every video asset of Stock Video — the page of a video has no tabs, and an uploaded clip has no video page — cost if wrong: layout only
- the decision is taken on the page itself, without a dialog — what is approved has to be in sight, and the hash of exactly that is sent — cost if wrong: one click fewer than elsewhere
- recording an address works although a right went in between — the post exists; refusing the record would hide it — cost if wrong: a record marked "take it down"
- `minta_publikasi` of the general evaluation cases now expects a brief and no case expects `publish_social_post` any more — the tool is not offered where the case runs, and elsewhere it only simulates behind a HIGH approval — cost if wrong: a model that forgets the tool is noticed by nobody
- the tests that need two approvals at once use two messages — no unit offers both sending and publishing any more — cost if wrong: none seen
- a joined emoji is shown as one picture everywhere, not only in captions — one rule for one function, the same as the server's — cost if wrong: a hidden joiner between two pictures is not marked; between letters it still is
- the upload pages are constants of the screen — they could not be opened from here — cost if wrong: a link that leads to the start page of the platform
- the spool helper of the tests ignores folders that were there before the run — a stopped run made 39 later tests fail — cost if wrong: leftovers stay until somebody deletes them

### M3: independent review (2026-12-31)

No Critical, 4 Important, 15 Minor. Fixed, each with a test that failed first:

- Important: a client's footage could be published inside a render; a wrong address stayed for good; putting an asset away ordered a takedown; no test proved that the approved file, and not the newest one, is handed out
- Minor: a stored plan that cannot be read held up the caption queue; five pictures Unicode does not call symbols; the same account written with and without "@"; upload pages taken for posts; a reader without the right to play saw a player that refused; a half-written text was lost when the asset was edited beside it; a draft replaced typed text without saying so and hid its own error; the approver was not told of a withdrawal; focus was lost after a decision; bare domains and telephone numbers in a draft; the downgrade that refuses had no test; wording of the threat model, the runbook and the plan

Decided on the way:

- correcting an address is a command of its own (`CORRECTED`) and a second plain "it is online" with another address stays 409 — otherwise two people who both uploaded it overwrite each other unseen — cost if wrong: one more choice in the API
- the unique address counts only what is online now — a post that is gone cannot be confused with another — cost if wrong: two records of different times name the same address
- somebody without the right to play the original is sent to the library's preview — the refusal of the server was right, the button was not — cost if wrong: who may only see renders (`creative.read`) opens one page more

## Minor yang ditunda

M3:

- nobody is notified when a right behind a live post goes, and the list has no "Perlu diturunkan" filter; it is seen when the page or the list is opened (planned with the calendar of Phase 8)
- addresses of the platforms' own redirect pages (`facebook.com/l.php`, `tiktok.com/link/v2`) pass the check of the host
- "AI sedang menulis…" stays on the screen while all AI is paused; the draft fails by itself later

M2 (nomor mengikuti laporan reviewnya):

- M3 "Berjalan … menit" of a version that was tried again counts from its first start
- M6 a stored file that is lost or changed (`VIDEO_FILE_LOST`) can only be replaced by a revision, although its scenes could be drawn again for nothing
- M7 a final that failed long ago is still announced as an alert each time the page opens
- M8 whoever asked for the version is notified, not whoever asked to draw it again or to go on
- M9 the list of videos does not refresh by itself

M1:

Huruf mengikuti laporan review independen M1. A–E, F dan M diperbaiki (`VALIDATION_REPORT_M1.md` §6).

- G a step whose stored data is missing in the database raises a SQLAlchemy error and would be tried again and again at the head of the queue
- H model, effort and prompt version of a version are overwritten by every step, so after a change in the middle only the last one is kept
- I ledger rows of several videos are updated in no fixed order (a deadlock is possible in theory; PostgreSQL would end it)
- J the first three scene calls each write the shared cache (about US$0.1-0.2 per video)
- K the media worker's exception log can print stored scene data from a pydantic message
- L decomposed accents and no-break spaces in a scene's text are refused instead of normalised, which costs a correction
- N the media worker may still change the findings of the stills after READY (database grant only, no code does)
- O a scene rewritten in round 2 keeps the label TETAP when the revision had not named it
- P retry does not count towards the ten versions an hour, and the agent worker does not notice if the video lane ends by itself
- Q prompt and code name slightly different lengths (900/1,000 and 80/120)

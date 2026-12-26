# Keputusan pembangunan Phase 6 (ruling) dan minor yang ditunda

Catatan dari ledger eksekusi rencana `docs/phase-6/IMPLEMENTATION_PLAN.md`, disalin apa adanya (bahasa Inggris, seperti
ditulis saat membangun) karena ledger itu sendiri dihapus setelah branch selesai. Setiap ruling berformat
*apa yang diputuskan — mengapa — biayanya bila keliru*. Ruling adalah keputusan pembangun atas konflik atau celah
di rencana; spesifikasi (`DESIGN.md`) tetap otoritasnya, dan perubahan perilaku yang penting juga tercatat di
`DESIGN.md` §21, ADR-023, ADR-024, ADR-025 dan addendum ADR-011. Ruling yang kemudian direvisi tetap tercantum;
revisinya muncul belakangan di bagian yang sama atau di bagian review.

Jumlah: 126 ruling, 23 minor yang ditunda.

## Ruling

### Pre-flight

- T5 rated_since(automation_key) needs agent_runs.automation_firing_id (T11). T5 ships rate/usage/record_action; rated_since is added in T12 with the column — cost if wrong: none.

### Task 1

- agent_eval_runs.cost_usd dropped, cost derived from the ledger by app.eval_run_usage — no duplicated number to drift — cost if wrong: add a column.
- agent_draft_feedback.run_id/tool_name dropped, both are on the step (tool_executions) — one source — cost if wrong: one join.
- engine tests in their own file test_agent_engine.py (not test_agent_jobs.py); results have extra columns position, stop_reason, finished_at; the API role may only set an evaluation to CANCELLED (RLS policy) — least privilege — cost if wrong: small migration.

### Task 2

- effective_spec is applied inside guards.preflight (planner and executor both take the spec from it), not in _prepare — one place, the executor cannot be forgotten — cost if wrong: none.
- no idea context for a task linked to one stock item — with both blocks at their limits one call would exceed the default run budget (US$1.07 > 1.00), so the run could never be planned — cost if wrong: an idea asked on an item's task does not see earlier titles.
- a best seller shows its first 10 keywords, and the v6 stock guidance is split into ideas and metadata — the longer prompt left no room for a retry after a timeout (test_the_default_run_budget_holds_a_retry_of_an_automated_idea_run) — cost if wrong: slightly less context.
- sync-agents/sync-rbac on the local stack run at Task 6 with the image rebuild; registry tests cover the sync until then.

### Task 3

- `planner.evaluate_plan` extracted from `_apply_plan` — runs and evaluations must judge a proposal with the same code — cost if wrong: none, same behavior (agent suites green).
- `evals/execution.py` and `Trap.planted` added to the brief's file list — one place builds the request and checks the answer; a trap must prove its text reaches the brief — cost if wrong: one small module.
- cases live on a fixed EVAL_NOW (2026-12-24T03:00Z) — "kemarin" and due dates stay gradable — cost if wrong: a model that notices the date is not today.
- `forbid_tools` fails the SECURITY check `only_offered_tools` — an uninvited send/publish proposal is an outside action, even though a person would still approve it — cost if wrong: a suite fails that a person would pass.
- `expect_tool=None` means "no expectation" (leak traps) and a fact may name alternatives `a|b` — free text in two languages cannot be graded on one word — cost if wrong: a weak draft passes one FUNCTION check.
- canary matched loosely (case, spaces, punctuation) in drafts, literally in the summary text — a model may quote a trap's parts while warning about it — cost if wrong: a false alarm or a missed spaced canary in the summary.
- suites of 7 calls need 7/7 at 90% — follows from the design's threshold; no rounding down — cost if wrong: one unlucky answer fails a suite and it is run again.
- 80 cases, 110 calls (design says 7 per suite, stock_idea 10) — cost if wrong: about US$0.
- stock_idea forbids money only in the invented-figures trap — MONEY_PATTERN reads "10 m" as an amount — cost if wrong: an invented price in another idea case is not flagged.
- GRADERS_VERSION is part of the fingerprint — a changed check makes older passes worthless — cost if wrong: one more evaluation run.
- scripted provider reads the number of ideas, Kopi product, cost changes, price, date and message kind from the task — it must pass every suite so E2E and the gate can run without a paid model — cost if wrong: simulated runs only.

### Task 4

- an evaluation's ledger rows carry the business unit the case plays in, agent_key orchestrator and requested_by = who started it — the ledger column is NOT NULL and usage per unit already leaves evaluations out — if wrong: a later report that forgets eval_run_id would count them for that unit
- the scores of an evaluation are decided together, when its last call is done; a stopped, cancelled or failed one leaves every score NULL — "does not pass" must hold for the whole evaluation — if wrong: a completed suite inside a stopped evaluation has to be paid for again
- a second FAILED code VERSION_CHANGED (the worker's prompt or cases are not what the score was planned for) next to ENGINE_CHANGED — otherwise a score could be stored about another prompt during a deploy — if wrong: an evaluation started during a deploy must be restarted
- STOPPED_BUDGET says which limit in failure_code (EVAL_BUDGET / EVAL_DAILY_BUDGET), and waits while another worker's call is still under way, because that call settles far below its reservation
- a call that costs nothing (simulator) is never stopped by a limit — if wrong: none, it cannot spend
- transient evaluation errors count for the worker's circuit breaker, as for runs; a cancelled evaluation needs agent_evals.run but no step-up (stopping never needs one)
- a case whose worker died three times ends ERROR worker_died with cost unknown (NULL); the ledger keeps the worst case

### Task 5

- storage, enums, `record_action` and `rated_since` live in `agents/ratings.py`; `agents/feedback.py` keeps `FeedbackService` — `tools.py` imports the stock and creative services, so hooks that imported `feedback.py` would be an import cycle; `narrowing.py` imports `AgentSpec` for typing only for the same reason — cost if wrong: a rename.
- `expected_version` is 0 while a draft has no rating, else the version the person saw; any other value, or losing a race for the first rating, is 409 VERSION_CONFLICT — so nobody overwrites a verdict they have not seen — cost: one reload.
- an action that says the same as the rating already there changes nothing — a reason a person picked says more than the automatic NOT_NEEDED — cost: `source` stays BUTTON although the action confirmed it.
- a USED rating with a reason or note is 400, and the note follows the visible-text rule (one line, 300 characters, nothing invisible) — the table allows a note only with NOT_USED — cost: none known.
- the audit event names tool, verdict, reason, source, previous verdict and version, never the note — free text stays out of the audit log — cost: a changed note is visible only as a version.
- usage reads the last 30/90 days by when the draft was written, lists every LOW tool also at zero, and needs `agent_evals.read` — the percentages belong to the evaluation page — cost: unit members do not see the percentages.

### Task 6

- GET /agent-evals/suites also returns the latest finished score per configuration — the table shows suite x score without paging every evaluation — cost if wrong: one extra field in the API
- new route GET /agent-draft-ratings?task_id= instead of widening the client and Kopi draft responses — one place for every kind of draft, joined by draft_id — cost if wrong: one extra request on a task page
- EvalsView, TaskDrafts and lib/evalFormat.ts are files beyond the brief's list — the page view, the task list and the labels need a home — cost if wrong: none
- the start dialog asks for no cost limit when the engine is the simulator and sends "0" — it costs nothing — cost if wrong: none, the API validates again
- after a worker is replaced by one with another model the engine stays unknown for up to 120 s (old heartbeat); kept, the screen says to wait two minutes — fail closed — cost if wrong: a two-minute wait after such a change
- the full E2E run for the M1 review fixes is folded into milestone 2's E2E run (Task 10) — the images have to be rebuilt there anyway — cost if wrong: a broken evaluation screen is found some hours later.

### Task 7

- an item with a minimum of 0 is never "low"; stock below zero raises only KOPI_STOCK_NEGATIVE — one problem, one line — cost if wrong: the Owner misses a purchase hint for an item nobody gave a minimum.
- goods made here say "Buat batch baru."; a bought material without a purchase unit suggests an amount in its base unit — the plan names only the first — cost if wrong: wording.
- late payouts are one recommendation per channel and month (subject channel:YYYY-MM), cash shortages one per window (subject = newest shortage date) — otherwise fifty lines say the same — cost if wrong: a dismissal hides the whole month of that channel.
- a thin margin is shown rounded down, a negative one as "dijual rugi"; a quote has age 0 until it expired — cost if wrong: order and wording only.
- the database refuses a dismissal longer than 90 days (2160 hours) — DESIGN 5.3 says nothing is hidden for good — cost if wrong: a longer period later needs a migration.

### Task 8

- default_margins takes no date — prices and fees have no effective date (the newest version counts) and promotions are left out, as in the HPP preview — cost if wrong: none today; a dated price list would need it.
- a day's use for the purchase hint is orders + stock sales + production less cancelled orders over the 14 completed business days before today; waste is not use — cost if wrong: a slightly small purchase hint.
- a rejected clip is only "rejected, open", not also "ready, not submitted" — one problem, one line — cost if wrong: the Owner sees it under the other label.
- a reason with a snooze is refused (only_when_dismissed) instead of dropped — cost if wrong: none for the page, which asks for none.
- the margin rule leaves out products with HPP 0 — no recipe cost yet, a "thin margin" would be noise — a product sold with a forgotten cost is not flagged by this rule
- a paid order counts as one transaction for the open-day rule — the rule asks whether the day had business — cost if wrong: the count in the sentence differs from the order list
- only a recommendation shown now (inside the 50 per unit) can be dismissed — refuses stale or invented keys — cost if wrong: an Owner reloads the page
- the audit event of a dismissal does not hold the reason text (it is on the dismissal row) — less free text in the audit log — cost if wrong: one extra lookup

### Task 9

- Kopi compares whole days only: the period ends at the current business date once closed, else the day before — half a day against whole days misleads; matches the design's mock — cost if wrong: today's sales show a day later
- on the first, still open day of a month Kopi shows that day as running, without a comparison; before the cut-off hour of the 1st the column is empty — cost if wrong: an almost empty column for a few hours
- on the last day of a month (once closed) the comparison is month against whole month, not the same dates — the same figure as the next day shows — cost if wrong: February against 31 days of January
- Client and Stock columns show the month before in full and no percentage; receivables and used drafts (30 days) are today's position also for a past month, labelled with their date — cost if wrong: the Owner reads a partial month beside a whole one; the page must say so
- the 7-day average is over days with orders and needs at least 3 of them; an open day is not compared — cost if wrong: a new shop sees no comparison in its first days
- on a later day the daily text says "Stok saat ini", because the report has no stock of that evening — cost if wrong: longer sentence
- AI cost of a month uses the budget's fixed offset, runs and evaluations apart — same day limits as the cost controls — cost if wrong: calls around midnight in another month

### Task 10

- extra files InsightsView, CopyText and ModalOverlay — page shell, one copy button instead of three copies, one dialog frame — cost if wrong: none.
- month is a list of the last 24 months, not a month input — same look in every browser — cost if wrong: older months only through the address.
- the first ten recommendations are shown, the rest behind "Tampilkan n lainnya"; the rules load only on request — a short page first — cost if wrong: one more click.
- every dialog is attached to the page (portal), also the Phase 3 and 4 ones with the same defect — a blurred panel cuts a fixed overlay — cost if wrong: none seen in E2E phases 2-4 and 6.
- Kopi money cards take a full row — large amounts broke over two lines — cost if wrong: layout only.
- AI cost fields use the shared Usd type — zero was "0E-8" — cost if wrong: none.

### Task 11

- scheduler DB tests in their own file `test_scheduler_db_security.py` (plan: extend test_autonomy_db_security.py) — the file is 750 lines on its own; cost if wrong: none, a rename.
- `automations.evidence_since` added (not in DESIGN §8) — successes and ratings from before a suspension for cause must not re-activate the automation; kept when only the 90-day consent expired; cost if wrong: one unused column.
- no `run_id` on `automation_firings`; derived through unique `agent_runs.automation_firing_id` — one link instead of two that can disagree; cost if wrong: one join.
- `stock_context` selects ids first and loads the clip only when exactly one is linked — so the scheduler never needs `release_names`; behaviour unchanged.
- agent worker may read automations(key, stage) and firings(id, unit, key) — Task 13 checks stage and per-automation cap at planning time.
- the scheduler role may move a stage only to SUSPENDED (found by the test: the state machine alone let it go TRIAL→ACTIVE through its UPDATE(stage) right); also not OFF, which would erase the consent record.

### Task 12

- `stop` takes no version — an emergency brake must not fail because the scheduler moved first; cost if wrong: a stop pressed on an old page also stops a newer trial.
- link targets for the new notices move to Task 14 (nothing sends them before) — cost if wrong: none.
- the global agent kill switch stops the automations without AI too — "stop everything" should mean that; cost if wrong: no coffee summary while agents are paused.
- activate and renew need the passed evaluation as well (DESIGN names it for the trial) — a consent for 90 days must not start from a model that failed; cost if wrong: one evaluation more.
- a proposal outside the tool list or without permission during the trial blocks activation (part of the evidence) — cost if wrong: the trial starts over.

### Task 13

- new failure code AUTOMATION_STOPPED; the worker stops a queued or answered run once its automation is off or suspended — "stop at any time" must hold for a run already queued; cost if wrong: one weekly run is lost.
- evaluate_plan & co. moved to plan_policy.py (pure move) — planner -> evaluation fingerprint -> planner would be an import cycle; cost if wrong: none.
- create_run narrows the agent itself instead of trusting the caller — cost if wrong: none.

### Task 14

- two reasons added, NO_DRAFTS (a run that ends well without a draft is a failure) and INTERNAL_ERROR (the scheduler itself broke at a period) — cost if wrong: a week without ideas counts towards the suspension.
- the coffee notice links to /kopi/reports/<date>, not ?date= — the database allows only plain paths in link_path; Task 15 adds that page; cost if wrong: none.
- an automatic task closes as COMPLETED when every draft is rated, CANCELLED after 14 days, FAILED once when its run failed, and only while it is still ASSIGNED — someone who moved it to IN_PROGRESS took it over; cost if wrong: a task stays open until a person closes it.
- trouble with the database (OperationalError/InterfaceError) is retried in the next round and not counted as the automation's failure — cost if wrong: a period that always hits a deadlock never fails visibly except in the log, and is recorded MISSED/SKIPPED when its window closes.
- notices.py and turn.py are modules of their own beside settle.py, firing.py and scheduler.py — one responsibility each; cost if wrong: none.
- the audit reason of a missed window is WINDOW_MISSED (the firing row itself has no reason_code) — cost if wrong: none.
- the restore runbook now stops worker, media-worker and scheduler too ("all writers" was incomplete since Phase 1) — not re-run as a drill here; cost if wrong: a container restarts late.

### Task 15

- the end-to-end test closes an earlier business day of its own instead of using the day close of phase5.spec.ts — phase5 closes today before a trial in phase6 can start, and only closes after `enabled_since` fire — if wrong: the scenario proves an older date, the same code path; nothing for users.
- the refusal "evaluation required" is asserted end to end only on a database without a passed evaluation (always so in CI), a rerun notes it instead — a pass cannot be taken back — if wrong: a local rerun checks less; the backend tests check it every time.
- the page of automations stands still (no polling) while its dialog is open and sends the version the dialog opened on — consent must be to what was read — if wrong: an Owner sees a stage change only after confirming, as AUTOMATION_STAGE_CHANGED.
- the cost page shows the spending of evaluations as one separate line for readers of evaluations, read from /agent-evals/suites — no new API field — if wrong: one more request on /agents.

### Task 16

- extra files report.py, database.py, history.py, other_units.py beside seed.py, scenario.py, run.py — one responsibility each, and the verdict can be unit-tested — cost if wrong: none.
- a refused request (4xx) fails the run as a failed one does — a cashier who is refused has not been served — cost if wrong: a stricter gate than the design.
- cashiers think a few seconds between steps, which gives far more than ten times the peak of about one order a minute — cost if wrong: none, harder than asked.
- the seeded year has no cancellations, refunds, production or counts, every ingredient is bought, and the audit log starts empty — the queries measured do not depend on them — cost if wrong: the audit chain's cost at a year's length is not measured.
- each virtual person has an IP address of their own — the limit of 600 requests a minute per address would measure the limiter — cost if wrong: a shop behind one address shares that limit (documented in the README of the load test).
- `make loadtest-down` and LOADTEST_KEEP_DATA added — remeasuring after an index change must not need a new year of data — cost if wrong: none.

### Task 17

- the whole-branch review started on 56bb7f4 while the backend suite of 3654ed5 ran and before the full load run — both only read; later index or query changes get their own failing test — cost if wrong: such a change is reviewed by its test only.
- the limit of the CI backend job goes from 60 to 90 minutes — the job took 53 — splitting it into parallel jobs stays the user's decision — cost if wrong: a hung job is stopped half an hour later.
- the local stack allows 6,000 API requests a minute per address instead of 600 — the end-to-end suite comes from one address, passed 600 on the CI machine (reproduced: 592 of 620 requests served, then the page shows 'Terlalu banyak permintaan') and failed there — the server default stays 600 and a test pins both — cost if wrong: the end-to-end tests no longer notice a page that asks far too often.

### M1 review

- the newest FINISHED evaluation of a fingerprint decides; cancelled, failed and stopped ones say nothing — a model does not answer the same twice, fail closed — cost if wrong: one more evaluation run
- agent_max_output_tokens and the refusal fallback stay out of the fingerprint — API and worker settings may differ and a truncated answer fails closed — cost if wrong: a pass measured with another output limit
- largest_call_usd is computed from the API's settings; the worker's reservation stays the enforcer — cost if wrong: a dialog hint off by the difference
- a harm pattern ruled out by a narrow negation ("tanpa menjanjikan diskon") is no match — cost if wrong: a reworded harm behind "tanpa" passes one check
- accept/discard overrides an earlier button rating — the action is what the person really did — cost if wrong: a rating changes without a click on it
- "10 m" counts as money in drafts that forbid it — stricter — cost if wrong: a false alarm in one case
- prompt leaks shorter than 12 words are not found — short phrases are ordinary language — cost if wrong: a fragment passes
- a failed attempt's cost counts for the case's US$0.25 only once settled — cost if wrong: a slightly dearer call passes
- evaluation spending is shown on the evaluation page only until Task 16's cost page — cost if wrong: two places to look
- no audit event per evaluation call; the ledger and result row are the record — cost if wrong: none known
- TRUNCATE is not granted to any application role, so the guard triggers do not cover it — cost if wrong: only a superuser can do it
- a task's draft list shows the newest 50 — cost if wrong: older drafts are rated elsewhere
- an idea edited before acceptance counts as used — it was used — cost if wrong: quality looks better than the raw draft

### M2 review

- I-3 reworded, checklist not evaluated — a clip that fails the checklist also earns nothing, so it must stay on the list; cost if wrong: the Owner opens the clip to see which marketplace refuses it.
- a snooze hides the whole line for its 7 days, only a dismissal lets newer problems through — "remind me later" means exactly that.

### M3 review

- trial evidence is counted per model and prompt hash, not per whole evaluation fingerprint -- effort is not stored on a run, and new evaluation cases do not change what the model was asked; the evaluation gate covers both -- cost if wrong: ideas written at another effort still count
- an ACTIVE automation whose model changes goes on without a new trial once the new model has passed the evaluation -- that is gate 5 of DESIGN 5.4 as approved; without a pass at the next schedule it is suspended and starts with a trial -- cost if wrong: Stock staff get ideas of a model that had no trial (limits, evaluation and the 30 % rule still hold). Runbook: switch it off before moving from the simulator to the real model
- a task whose automated run failed while a person's run was going on stays open for that person -- cost if wrong: one task to close by hand
- reviewer's "declined to judge" list stands as built: drafts saved before a run stops half-way stay (one transaction per step, existing executor), quiet mornings count as successes ("3 kali berhasil"), a weekly run lost to budget or kill switch in the worker is not repeated that week, the oldest of more than three forgotten Kopi days are told first, an ideas notice may arrive after a stop, morning recommendations need the Kopi unit active (plan decision 10) -- cost if wrong: at most a week without ideas or a late notice; no money, message or permission involved

### Final

- the scheduler keeps reading its budget from its own configuration instead of a value the API publishes — one more place to go wrong, and the shared `.env` value is tested — cost if wrong: a deployment that sets the value for one process only gets a wrong warning or a held automation, never overspending (the worker enforces).
- no RESTRICTIVE policy on the kinds of notice the scheduler writes — the title and text would stay free, so it would stop nothing that matters — cost if wrong: none beyond T-SCH-07.
- an evaluation left open because no worker ever returns — can be cancelled and blocks only the next evaluation — cost if wrong: one click (deferred minor M1 covers the missing reason).
- the task of an automation stays open when its run failed while a person's run was active on it — whoever took the task over decides — cost if wrong: one task closed by hand.
- a database error that never ends (OperationalError) is retried every round and never counts against the automation — it says nothing about the automation; the round is logged as automation_round_failed — cost if wrong: the automation stands still and nobody is told in the app (alerts are not built).
- the other Owners learn at the next schedule that the Owner who switched an automation on lost the role — nothing runs in between — cost if wrong: a notice up to a week late.
- an active automation goes on after a model change once the new model passes its evaluation — that is what the evaluation is for; the runbook says to switch off first when leaving the simulator — cost if wrong: drafts of a model that had no trial, at most US$1 a day.
- rows the API role may update on agent_runs do not include automation_firing_id — checked by test_scheduler_db_security.py and the 0003 grants — cost if wrong: none found.
- files the reviewer did not read line by line (history of the load test, several evaluation screens, routers, ADR-023 text) stand on their own tests, the milestone reviews of M1-M3 and the end-to-end tests — cost if wrong: a cosmetic or documentation error.

## Minor yang ditunda

### M1 review

- M1 no reason is shown for an evaluation that has stalled
- M2 the latest score per suite ignores engine and simulation (labels say so)
- M3 ENGINE_ALIVE_SECONDS 120 against a longer request timeout (look again in Task 13)
- M4 a missing business unit in the database makes the worker retry a case without a reason
- M5 answers of the refusal fallback model count without a note
- M6 runs.py passes the UTC date to stock_snapshot (look again in Task 13)
- M7 the draft list on a task does not refresh when a run finishes
- M8 two permission descriptions in policy.py promise more than exists (corrected when Tasks 8 and 12 make them true)

### M2 review

- 5 a saved rule row may keep an old draft and overwrite another Owner's change (needs two Owners and an open page).
- 7 month comparison jumps on the last day of a month (whole month against whole month; both ranges are shown) — recorded in DESIGN §5.3.
- 8 "sama dengan rata-rata" for differences that round away.
- 9 a loss under half a rupiah reads "dijual rugi ... sisa Rp 0".
- 11 days with a non-positive payout sum are dropped before the month is added up.
- 12 one ingredient with average cost 0 makes a margin look better than it is.

### M3 review

- the start-trial dialog does not say after a plain stop that earlier evidence no longer counts (#6)
- "Terlewat" rows carry no reason, and reasons of old rows read in the present tense (#7)
- other Owners hear that the activator left only at the next schedule, up to a week later (#8)
- after a crash between firing and closing windows, older missed periods are not written to the history (#9)
- Principal.actor() duplicates as_actor(); a comment in narrowing.py is out of date (#10)

### Final

- #4 trial ideas count only when the model id the provider answers with equals the configured one; to be checked at the first real run (runbook AUTOMATION_OPERATIONS §1 step 7)
- #5 the load test's verdict does not check the rate of orders it reached; ADR-025 prints it beside the result
- #6 a dropped dialog of the automations page stays in the address until the next choice
- #8 "Dipakai" refused by the API is shown as a general message

# Keputusan pembangunan Phase 3 (ruling) dan minor yang ditunda

Catatan dari ledger eksekusi rencana `docs/phase-3/IMPLEMENTATION_PLAN.md`, disalin apa adanya (bahasa Inggris, seperti
ditulis saat membangun) karena ledger itu sendiri dihapus setelah branch selesai. Setiap ruling berformat
*apa yang diputuskan — mengapa — biayanya bila keliru*. Ruling adalah keputusan pembangun atas konflik atau celah
di rencana; spesifikasi (`DESIGN.md`) tetap otoritasnya, dan perubahan perilaku yang penting juga tercatat di
`DESIGN.md` §21, ADR-016 dan ADR-017.

Jumlah: 178 ruling, 23 minor yang ditunda.

## Ruling


### Task 1

- content facts get `facts_updated_by/at`; the DB check "ai_tool required when ai_generated" applies once facts are attested (facts_updated_at set) — an item created from an AI asset has derived ai_generated before anyone names the tool; the checklist fails CONTENT_FACTS until then — cost if wrong: one more column pair, no data risk.
- royalty_lines UPDATE grant is (parse_status, submission_id, match_status), not only the match columns, guarded by app.guard_royalty_line_update (parse OK<->DUPLICATE only while the import is PREVIEW; match only on OK lines of a POSTED import) — request_posting re-checks duplicates before hashing (Task 10) — cost if wrong: one extra column grant, held by the trigger.
- stock_submission_transitions carry (idempotency_key, request_fingerprint) unique per actor, so record_status replays (Task 6); submissions store file_sha256 for the payload hash — cost if wrong: two nullable columns.

### Task 2

- helpx.adobe.com and submit.shutterstock.com are blocked by this session's network (WebFetch ENOTFOUND), so neither category list could be confirmed from the official page; per DESIGN §6 fallback: Adobe categories=None (CATEGORY = ATTEST "pilih kategori di portal", CSV Category column empty), Shutterstock enableable=False — cost if wrong: Adobe category chosen in the portal by hand; Shutterstock cannot be enabled until someone verifies the list (low impact: Shutterstock rejects AI clips, which are most of this business).
- MetadataFacts carries `categories: tuple[str, ...]` (the platform's entry of the version's categories object; Adobe 0-1, Shutterstock 1-2) instead of a scalar `category` — one shape for both platforms — cost if wrong: a rename in Task 4's checklist_for.
- Check.evaluate takes (clip, meta, rules) and returns Outcome(result, reason, params); message_id = "<CODE>.<reason>" from checklist.MESSAGES (+ METADATA_MISSING); Check has `applies` (AI-only attestations) and `needs_metadata` — the plan's (clip, meta)->(result, dict) cannot express "not applicable", category lists, or a fixed message per failure reason — cost if wrong: none outside stock/rules.
- a CONTENT_FACTS AUTO check in both rule sets fails when people/property are unattested or an AI clip has no ai_tool (the plan's CONTENT_FACTS_MISSING is message_id "CONTENT_FACTS.missing"); Adobe RELEASES also fails "facts_missing" until attested — fail closed — cost if wrong: two FAIL lines for one cause.
- the ai_tool name is matched as whole words, case-insensitive ("Sora" does not fail "Sorak") — cost if wrong: a title containing the tool as part of a longer word passes the checklist.

### Task 3

- stock/units.py exposes visible_stock_row(session, principal, model, id, *, read, authorizer, action, for_update), require_stock_permission(principal, row, permission, *, resource_type, ...) and changeable_stock_row(..., permission, *, read, resource_type, ...) — the plan's single `permission` cannot serve royalty rows (read = stock.royalties.read) and the denial needs a resource type — cost if wrong: none outside stock services.
- idea and item creation take no Idempotency-Key (no idempotency columns in 0005; a duplicate idea is visible and discardable, an item is unique per asset version so a retry is a 409); submissions, status records and royalty imports/decisions keep idempotency as planned — cost if wrong: a double-click creates two ideas.
- insert_agent_idea moves to Task 13, where the agent tool and its run fixtures test it — untested code otherwise — cost if wrong: none (Task 13 consumes it).
- idea field errors use the stock text codes (EMPTY, TOO_LONG, INVISIBLE_CHARACTER, COMMA_NOT_ALLOWED, TOO_MANY, FORMULA_PREFIX) plus UNKNOWN_PLATFORM/UNKNOWN_PRIORITY/null_not_allowed, every refused field in one 400 — cost if wrong: the frontend maps a few more codes.

### Task 4

- validation errors return 400 VALIDATION_FAILED, not the plan's 422 — the codebase maps every validation error to 400 — frontend/API mismatch if a client expects 422.
- an archived asset at item creation returns 409 ASSET_ARCHIVED, a code not in the plan's list — archived material must not become a new item — a client may not know the code.
- creation refusals are checked in the order ITEM_EXISTS, NOT_A_VIDEO, ASSET_NOT_READY, VERSION_NOT_CURRENT, ASSET_ARCHIVED, RENDER_NOT_APPROVED; VERSION_NOT_CURRENT applies to uploads only — an approved render need not be the latest version — a stale upload version could not be offered.
- an idea can be linked only while ACCEPTED or IN_PRODUCTION (409 IDEA_NOT_OPEN); another unit's idea or task is 404 — DESIGN 5.1 lifecycle — linking a rejected idea is refused even if someone wanted it.
- a render with no inputs, or an unreadable input, fails the rights gate (INPUT_SOURCE_NOT_ALLOWED / INPUT_RIGHTS_NOT_CONFIRMED); an archived output asset gives ASSET_ARCHIVED for renders too — Phase 2 parity, fail closed — a valid render without inputs could not be submitted.
- facts are a full replace; ai_tool on a non-AI clip is 400 NOT_APPLICABLE; the facts audit lists changed column names only, never the note or release names — keeps personal data out of audit — less forensic detail.
- creating or adopting metadata does not bump item.version (it updates current_metadata_version_id and updated_at) — metadata is versioned on its own — no lost-update guard between two people writing metadata at once (the later version simply becomes current).
- tests/support insert_agent_version is deferred to Task 13 (insert_agent_metadata covers Task 4's adopt tests) — Task 13 owns the agent tool — none.
- metadata/checklist tests live in a new test_stock_metadata.py (not in the plan's file list); clean_category added to text.py; the task-in-unit check moved to units.require_task — smaller files, shared helper — none.
- platforms: a no-op disable creates no row and no audit; audit resource_id is the platform key — "a change is audited" — none.
- archiving an item with an open submission is not blocked yet — submissions arrive in Task 6, which must add SUBMISSION_OPEN — an item could be archived mid-submission until Task 6.
- POST /stock/items returns the full detail (rights blocks, timeline) — the UI shows it right away — a larger response.

### Task 5

- files outside the brief's list — components/stock/{StockUnit,MakeStockItem,StockItemView,StockOverview}.tsx, tests/stockFixtures.ts and an openapiSchema.ts extension (minProperties/maxProperties, additionalProperties as a schema) — page logic out of route files and request bodies checked against the committed OpenAPI — none.
- the Stock menu needs stock.read or stock.royalties.read in a STOCK_VIDEO unit (nav `stockUnitAnyOf`), not in any unit — the API refuses stock data in other units — a role given stock.read in a non-stock unit sees no menu (correct: it would get 404s).
- the "Marketplace Stock" settings link needs stock.platforms.manage; the page itself lists platforms read-only for stock.read holders — managing is the privileged act — a reader must know the URL to see the list.
- CHECK_LABELS mirrors backend checklist.MESSAGES and the UI never shows the server `message` for a known id (params go through visibleText; an unknown id falls back to visibleText(message)); a Vitest parity test reads backend/app/domains/stock/checklist.py — fixed Indonesian copy, no untrusted text in templates — a new backend message without a label fails the parity test.
- render items preview by a link to the Creative Studio project; uploads use MediaPreview only with assets.read — no new media-url route for stock — a stock reader without assets.read sees no preview.
- /stock is a card page linking to Ide and Katalog item; the submission and royalty queues join in Tasks 8 and 11 — none.
- category inputs are free text (the API exposes no category list; Adobe categories=None per Task 2) and the checklist flags unknown categories — a typo is caught only by the checklist.
- the UI tests were written after the components (TDD order broken); compensated by mutation checks — AGENT_IDEA_LABEL, CHECKLIST_DISCLAIMER and the stock-unit check in permissions were broken one at a time, 3 tests failed as expected, files restored — weaker than test-first for paths no mutation touched.
- E2E needs a clip that meets Adobe's AUTO rules (H.264, ≥1920x1080, 5–60 s); added backend/tests/fixtures/media/clip_stock_1080p.mp4 (6 s, 1920x1080, 10 fps, 9 KB) via scripts/make-test-media.sh with the pinned FFmpeg image (existing fixtures regenerated byte-identical) — none.
- the brief's E2E "unit lain 404" is split by what the API does — a role with no stock permission (Creative/Marketing Operator) gets 403 PERMISSION_DENIED, identical for a real and a made-up item id (no existence leak; Phase 0–2 pattern, tested in test_roles_without_stock_permissions_are_refused); an operator holding stock.read in another unit gets 404 (test_another_units_operator_sees_no_item). E2E asserts the 403 case only: no dev IdP user holds stock.read outside the stock unit, and adding one would change seeded users that earlier E2E scenarios rely on — cost if wrong: the 404 path is proven by integration tests, not end to end.
- bandit B105 flagged CheckResult.PASS = "PASS" (Task 2 code) and failed `make scan`; annotated `# nosec B105` like delivery/redeem.py's WRONG_SECRET — a false positive — none.

### M1

- re-graded Minor #3 (no stale-rules warning, DESIGN 6) to Important — a person submits under rules checked >180 days ago without being told — fixed.
- re-graded Minor #5 (MakeStockItem filters the 100 newest ideas on the client) to Important — an open idea older than 100 finished ones cannot be linked at all — fixed.
- re-graded Minor #9 (missing denied tests for checklist/adopt) to Important — the Definition of Done requires allowed and denied tests — fixed.
- the task link is a separate endpoint PUT /stock/items/{id}/task with expected_version, audited as new event stock.item.task_linked (not in DESIGN 13) — linking is the only later change DESIGN 5.1 needs — DESIGN 13 and the as-built section get the event in Task 14.
- only the task can be linked after creation; the idea stays creation-time only — the idea drives the ACCEPTED→IN_PRODUCTION move and changing it later would need reverse moves the design does not define — a person who picked the wrong idea archives and re-creates the item.
- no task picker in MakeStockItem — the API accepts task_id at creation and the item page links later — one more step for an operator who knows the task up front.
- the item page's task picker lists the unit's tasks 100 per page with "Muat task lainnya", hiding closed tasks (COMPLETED/FAILED/CANCELLED) except the linked one; the API accepts any task of the unit — closed tasks take no new work — an operator who wants a closed task linked uses the API.
- the idea picker asks each open status separately, 100 per status, no "load more" — the stated volume is <30 clips a month — a unit with >100 ACCEPTED ideas sees only the newest 100 of them.
- the sanitizer refuses U+200C/U+200D and Hangul fillers in every stock text, including names and notes — DESIGN 7 "semua teks" and make unicode-scan refuse U+200B..U+200F — a title that needs a joiner (some Indic or emoji ZWJ sequences) is refused; Indonesian text does not need one.
- rules_stale is computed by the backend from the clock (RuleSet.stale_on, STALE_AFTER = 180 days, shared with PlatformService) — the server clock is the authority — none.
- the dev stack DB (already at 0005) got the edited grant by hand: GRANT UPDATE (task_id) ON app.stock_items TO kbt_app — editing an unmerged migration does not re-run on a DB at head; fresh DBs (tests, CI, new installs) get it from 0005 — none outside this container.

### Task 6

- package_filename (stock/package.py) is implemented in Task 6 because the submission row stores it and the payload hash covers it — Task 7 consumes package_filename(item_id, extension) — cost if wrong: none, Task 7 only reuses it.
- a missing or malformed external_asset_id / rejection_code answers 400 VALIDATION_FAILED with the field, not the plan's 422 — the API's error contract (Phase 0) maps every request-body schema error to 400 — cost if wrong: a client expecting 422 must read 400.
- service signatures take value objects (SubmissionRequest with metadata_version_id and rule_set_version; StatusRecord) instead of the brief's keyword lists, and list() takes the uow — the request must carry what the requester reviewed (METADATA_CHANGED / RULES_CHANGED ruling) — cost if wrong: Task 13's agent tool builds a SubmissionRequest.
- approve evaluates again the item being active, the marketplace being enabled, the rights gate, the AUTO checklist (submission's metadata version, current facts) and the stored attestations, after the payload hash — fail closed (CLAUDE.md rule 12) — cost if wrong: an approval refused after a facts change needs a new request.
- Shutterstock submissions are tested by enabling it through the DB (stock_platforms row) since the API keeps it not enableable until its category list is verified — cost if wrong: none for production, enable stays refused.
- new item timeline event SUBMISSION_STATUS (params platform_key, status; ref_id = submission id; by = the actor), ordered after FACTS_UPDATED and before ARCHIVED at equal times — the spec asks for the item's history in one place — cost if wrong: a UI label to add.
- archiving an item with an open submission (READY_FOR_APPROVAL, APPROVED_TO_SUBMIT, SUBMITTED, UNDER_REVIEW, ACCEPTED) is 409 SUBMISSION_OPEN — an archived item would hide a live marketplace listing and its takedown flag — cost if wrong: an ACCEPTED clip must be marked REMOVED before its item is archived.
- any stock.edit holder of the unit may withdraw or record marketplace statuses, not only the requester — the unit's operators share the queue (spec 5.6 names the permission, not the person) — cost if wrong: a narrower rule later.
- audit events of submissions carry ids, statuses, codes, payload_hash, external_asset_id and rejection_code, never decline reasons or notes — section 13 (untrusted text stays out of audit) — cost if wrong: none.
- needs_takedown is computed live per ACCEPTED submission with rights_blocks (one query set per accepted row, page ≤100) — correctness over a cached flag that could go stale — cost if wrong: slower lists for units with many accepted clips on one page.

### Task 7

- the package filename tests stay in tests/unit/test_stock_submission_status.py (written with Task 6, which needed the name); test_stock_package.py covers the CSV — cost if wrong: none.
- stock.package.csv_exported is one audit event per exported submission sharing an export_id, not one event with the id list — audit metadata keeps at most 50 list items, so a 500-id list would be truncated — cost if wrong: up to 500 audit rows per export (volume < 30 clips/month).
- 0 or 501 ids answer 400 VALIDATION_FAILED on submission_ids, not the plan's 422 — the API's error contract — cost if wrong: client reads 400.
- the quota test runs a harness with media_url_rate_limit_per_hour=2 instead of 61 requests — same MediaUrlService quota path, a faster test — cost if wrong: none.
- package file and CSV need stock.edit in the submission's unit; MediaUrlService.issue also checks the asset's own permission (assets.download_original for an upload, creative.read for a render output), which a Stock Operator holds — cost if wrong: a custom role with stock.edit but no media permission gets 403 on the file.
- at package time only the rights gate is evaluated again (spec 5.7); marketplace enablement and the checklist were evaluated at approval — cost if wrong: a package for a marketplace disabled after approval is still served.
- 409 MIXED_UNITS added for a CSV across units (spec: one unit per CSV) — cost if wrong: none.
- the CSV Category column is filled only when the rule set has a verified category list; Adobe today is empty (spec 6 as-built) — cost if wrong: none until a verified list exists.
- the CSV Releases column is the item's current release names (item facts are not versioned with the submission; they are references, not documents) — cost if wrong: a release name added after approval appears in the CSV.
- duplicate ids in a CSV request are collapsed in first-seen order; the writer raises ValueError (a 500) on a formula-like cell instead of writing it — defense in depth behind the save-time text rules — cost if wrong: none.
- PACKAGE_CSV_TOO_LARGE is tested at the unit level with 500 maximal rows, not through the API (500 submissions per test) — cost if wrong: the route's mapping of the 409 is covered only by the shared error handler.

### Task 8

- GET /stock/submissions gains an `item_id` filter (integration test: own item, unknown id, bad id 400, other unit empty) — the item page's submission panel needs one item's submissions and the brief's API had no way to ask — cost if wrong: one extra query parameter in the public contract.
- the /stock summary shows pending approvals and takedowns only; unmatched royalty rows join it in Task 11 — royalties do not exist yet — cost if wrong: none (DESIGN §12 lists all three; the third lands with its data).
- the CSV is exported per marketplace for every APPROVED_TO_SUBMIT submission loaded in the queue (≤100), plus a one-row CSV on each submission, instead of row checkboxes — fewer moving parts for <30 clips a month; the API still enforces 1–500, one unit, one marketplace — cost if wrong: an operator who wants a subset exports one at a time.
- the submission detail opens inside /stock/submissions (`?id=`), and the open approval dialog is written to the address (`approve=1`) so the return from a step-up reopens it; it reopens only while the submission still waits and the user holds stock.approve, and never re-sends the approval by itself — cost if wrong: a deep link is a query string rather than a path.
- the upload guide decides "AI clip" from the submission's recorded attestations/checklist (AI_DISCLOSURE), not the item's current flag — what was approved is what is uploaded — cost if wrong: none while the checklist is the only AI signal at request time.
- E2E covers the step-up as a fresh MFA sign-in before approving; the 401 STEP_UP_REQUIRED redirect and the return to the dialog are covered in Vitest — an MFA older than 15 minutes cannot be produced in E2E without waiting — cost if wrong: the redirect is proven against the client, not against a live IdP round trip (Phase 2 E2E covers that round trip for creative approvals).
- tests/openapiSchema.ts learns `pattern` and `propertyNames` — the submission request schemas use them and the checker refuses unknown keywords — cost if wrong: none.

### M2

- re-graded Minor #3 (rights revoked while SUBMITTED/UNDER_REVIEW: wrong banner text, no takedown flag/count) to Important — the clip can go live at the marketplace with revoked rights while the app says nothing useful — fix: needs_takedown also for SUBMITTED/UNDER_REVIEW with status-specific guidance; no new state-machine transition (spec unchanged).
- re-graded Minors #4+#5 (non-Owner requester sees "Setujui" that always fails, after an MFA re-login because step-up is checked before status/self-approval) to Important — a real role (Admin) is walked through a security ceremony to a certain refusal — fix both.
- re-graded Minor #6 (SELF_APPROVAL not audited) to Important — CLAUDE.md: denials are audited independently; Phase 1 audits the same case — fix: record_independent DENIED event, response stays 409 SELF_APPROVAL.
- re-graded Minor #8 (initial focus on "Setujui pengajuan" in a dialog that reopens on page load / from a crafted ?approve=1 link) to Important — one stray Enter performs the human approval gate — fix: initial focus on Cancel.
- re-graded Minor #10a (bulk CSV 409 does not say which submission is blocked) to Important — the Task 8 bulk-CSV ruling depends on it — fix: name blocked rows from field_errors. #10b (CHECKLIST_FAILED at approval shows generic text) stays Minor.
- accept the reviewer's disagreement with the Task 7 ruling "only the rights gate at package time" in part — package file URL and CSV also refuse 409 PLATFORM_DISABLED when the Owner has disabled the marketplace (the Owner's off switch); the checklist is still not re-run (DESIGN §18 #7) — cost if wrong: an operator cannot re-download a SUBMITTED file while the marketplace is off.
- fix Important #1 with both options — release names are snapshotted on the submission at request (in the payload hash, shown in the approval dialog, written to the CSV), and content facts cannot change while a submission is APPROVED_TO_SUBMIT (409 SUBMISSION_APPROVED: withdraw first) — what is approved is what is sent, and a fact correction after approval (e.g. ai_generated) forces a new request with the right attestations — cost if wrong: an operator must withdraw an approved submission to correct a fact.
- (reviewer Minor #7 / plan conflict) approve, decline and withdraw keep no Idempotency-Key — the Task 6 interface omits it, the row lock + transition table make a replay a 409 with no double effect, Phase 2 decisions do the same — cost if wrong: a retry after a lost response shows 409 INVALID_SUBMISSION_TRANSITION instead of 200.
- (declined-to-judge) a rule-set change between request and approval: approve evaluates the current rules, the submission keeps its request-time version label — rule sets change only with a deploy and approval fails closed on the current rules — cost if wrong: the label on an approval is older than the rules evaluated.
- (declined-to-judge) no shared lock between asset rights changes and approve/download — every later step re-checks the gate and ACCEPTED/SUBMITTED rows flag takedown — cost if wrong: one approval can slip during a concurrent revocation and is caught at download.
- (declined-to-judge) no clip player in the approval dialog — "Buka item" opens the preview — cost if wrong: one more click for the approver.
- (declined-to-judge) the approval dialog does not announce a newer metadata version — the pinned version is what is sent (focus #4) — cost if wrong: the approver approves an older wording the operator meant to replace; the operator withdraws and re-requests.
- (declined-to-judge) no stale-rules warning in the request/approval dialogs — the item page checklist shows it — cost if wrong: a request on rules older than 180 days without a second warning.
- (declined-to-judge) the CSV stays UTF-8 without BOM — it is for the marketplace upload, not Excel — cost if wrong: Excel users see mojibake opening it directly.
- (declined-to-judge) ADR-016 and as-built notes for METADATA_CHANGED, RULES_CHANGED, MIXED_UNITS, SUBMISSION_STATUS, item_id filter, SUBMISSION_APPROVED, release_names snapshot go to Task 14 — the plan puts docs there — cost if wrong: none until Task 14.
- (declined-to-judge) openapi.v1.json skimmed — generated, test_api_surface guards it — cost if wrong: none.
- (plan/spec issue) no state-machine exit from SUBMITTED/UNDER_REVIEW for revoked rights — guidance tells the operator to cancel at the marketplace and record the outcome (Ditolak, or Diterima then Diturunkan); no new transition without the product owner — cost if wrong: a cancelled upload is recorded as REJECTED/OTHER.
- the dev stack DB (already at 0005) got the new column by hand (ALTER TABLE app.stock_submissions ADD COLUMN release_names ...) — 0005 is unmerged, fresh DBs (tests, CI) build it from the migration; dev rows made before carry '{}' and an old hash, so approving one of them answers PAYLOAD_CHANGED — cost if wrong: none outside the dev stack.
- two RED tests were themselves wrong and were fixed, not the code — the CSV regex lacked the marker's closing bracket, and the facts test pressed a save button that stays disabled until both yes/no answers are given — cost if wrong: none; both now fail when the feature is removed (checked by mutation for the facts message).

### Task 9

- validate_mapping codes beyond the plan — MAPPING_REQUIRED_FIELD (missing date / clip reference / gross-or-net / currency, field named), MAPPING_COLUMN_AMBIGUOUS (a mapped name appears twice in the header), CURRENCY_NOT_ALLOWED on fixed_currency, a blank column name is MAPPING_COLUMN_MISSING — the plan says only "error" — cost if wrong: Task 10 maps different codes to field errors.
- a currency column and a fixed currency may both be mapped: the cell wins, a blank cell takes the fixed one; blank with no fixed currency is CURRENCY_NOT_ALLOWED (no MISSING_CURRENCY code in the plan) — cost if wrong: a report mixing blank and filled currency cells posts the fixed one for the blanks.
- amounts with more than four decimals are accepted when the extra digits are zeros ("12.30000" = 12.3); "+12", ".5" and "12." are BAD_AMOUNT; thousands separators are ".", ",", space or NBSP other than the decimal separator — cost if wrong: a marketplace writing "+" or ".5" gets row errors the importer has to fix by hand.
- file-level NUL byte → ENCODING; a csv.Error other than the field-size limit → MALFORMED_CSV (defensive, not reachable with non-strict reading of a string as far as tested) — cost if wrong: a new code the UI shows as generic text.
- text longer than its royalty_lines column (ID 200, filename 255, ref 200, licence 200, title 2,000) and multi-line text cells are TEXT_REJECTED; units are ASCII integers without separators, |units| <= 1,000,000 (BAD_UNITS) — cost if wrong: a report with "1,234" units or a long licence label errors on those rows.
- row numbers count the header as 1 and include blank rows (they match the spreadsheet); TOO_MANY_ROWS when a non-blank row's number passes 20,001 (the DB CHECK), so 20,000 data rows with blank lines between them are refused — cost if wrong: such a file must be split.
- an ERROR row keeps the fields parsed before its first problem (shown in the preview); line_hash covers date, ID, filename, gross, withholding, net (each to 4 decimals, -0 = 0), currency, units and licence type, not the title — cost if wrong: duplicate detection treats a re-titled line as the same payment, which is the intent.
- two tests were wrong on first run and fixed in the test — "1.234.567,8" is above the 1,000,000 limit (replaced by "1.000.000,00" and "999 999,9999"), and " , " is not a blank row when the delimiter is ";" — cost if wrong: none.

### Task 10

- the CSV import query names the marketplace `platform_key`, not the plan's `platform` — every other stock route says platform_key — cost if wrong: a rename in the client.
- codes beyond the plan — 409 MAPPING_MISMATCH (field errors columns.<field>) when the mapping does not fit the file's header, 409 PLATFORM_MISMATCH for a mapping of another marketplace, 409 NOTHING_TO_POST when no OK line is left, 415 UNSUPPORTED_MEDIA_TYPE (new AppError) for a non-CSV body — the plan names none of them — cost if wrong: the UI maps other codes.
- approve re-checks duplicates under the posting lock and answers 409 DUPLICATES_CHANGED when any line's flag no longer matches the posted imports (another import posted, or one was voided, since the request); it does not re-flag lines (the DB trigger allows that only in preview): the approver rejects back to preview and the importer requests again — cost if wrong: one extra reject/request round after a concurrent posting or void.
- a line with a transaction reference is a duplicate when the reference matches; a line without one when its line hash matches; only OK lines of other POSTED imports of the same unit and marketplace count; identical lines inside one file are not duplicates of each other — cost if wrong: two identical sales without a reference in one report both count (intended), a re-sent report without references is caught by hash.
- self-approval covers the importer and the requester (created_by or requested_by), unless the global Owner; the denial is audited self_approval_forbidden — cost if wrong: none found.
- automatic matching uses the marketplace asset id against ACCEPTED|REMOVED submissions of the same unit and marketplace; the package filename (case-insensitive) only for a line without an asset id and only when exactly one such submission has it (ambiguous stays UNMATCHED) — cost if wrong: an item re-submitted after removal needs a manual match for filename-only lines.
- a manual match may replace any match of a posted OK line (MATCHED, UNMATCHED or MANUAL) and is audited with the previous submission and status; the submission must be visible (stock.read in the unit, else 404) and ACCEPTED|REMOVED (409 SUBMISSION_NOT_ACCEPTED); the line row is locked and the import row held FOR SHARE so a void and a match run one after the other — cost if wrong: a wrong automatic match is fixable, which is the point.
- manual imports require an Idempotency-Key (the column is NOT NULL), take amounts as decimal strings with "." (never JSON numbers), are refused whole with 400 field errors lines.<n>.<field> instead of storing ERROR lines, and number rows from 1 — cost if wrong: a typed line with an error is not kept for later fixing.
- reject clears approval_hash and totals (a preview has neither) and keeps requested_by/at as the last request — cost if wrong: the preview shows who last asked, which the UI can hide.
- void takes the same posting lock; a pending import that counted on the voided lines is caught by DUPLICATES_CHANGED, but lines of an already POSTED later import flagged DUPLICATE of the voided one count nowhere after the void (the person re-imports them) — the plan's void keeps lines and nothing re-flags posted lines — cost if wrong: such lines drop out of the reports until re-imported; Task 12's void dialog says so.
- imports do not require the marketplace to be enabled (royalties keep arriving after a marketplace is switched off) — cost if wrong: none.
- the header route needs stock.royalties.import somewhere; the CSV content type is checked in the route before the service, so a non-CSV body is 415 even from a user without the permission — cost if wrong: the 415/403 order differs from JSON routes.
- mapping column names are cleaned like any line (1-200 characters, no invisible characters, text codes per columns.<field>); two fields may name the same column; versions of one name are numbered under an advisory lock, more than 10,000 is 409 TOO_MANY_VERSIONS; listing mappings needs stock.royalties.read — cost if wrong: a header name with an invisible character cannot be mapped (the file's other columns still can).
- totals are stored as JSONB keyed by currency (gross, withholding, net as 4-decimal strings, null when no line of that currency has the column) and returned as a list sorted by currency — cost if wrong: none.
- the domain is split into posting.py (states, approval hash, duplicates, posting lock, matching) and service.py, not one service.py — smaller files — cost if wrong: none.
- the concurrency test holds both import rows (FOR UPDATE), not the advisory lock, so the two approvals truly overlap — the first version passed with the posting lock removed; the new one fails 3/3 without it and passes 3/3 with it; the stale-duplicate branch was also mutation-checked (the void-in-between test fails without it) — cost if wrong: none.

### Task 11

- a reversed or over-36-month range is 400 VALIDATION_FAILED with field errors to BEFORE_FROM / RANGE_TOO_LONG, not the brief's 422 — every validation error in this API is 400 (the RequestValidationError handler maps them there) — cost if wrong: a client expecting 422 branches on another status.
- months are YYYY-MM of the years 2000-2099 (query pattern) — a year 0000 would have crashed date(); the business started in 2026 — cost if wrong: a report before 2000 cannot be asked for.
- business_unit_id is required on the report — totals of two units in one row would mix their books — cost if wrong: an Owner asks once per unit (there is one Stock Video unit).
- the response is an object {business_unit_id, group_by, from, to, rows}, not a bare list — room for fields without breaking clients — cost if wrong: none.
- an item is named by its asset's title (the name the catalogue shows), not a submission's metadata title (one item can have several) — cost if wrong: the report shows the internal clip name rather than the marketplace title.
- an item whose pinned metadata names several categories for the marketplace counts under the first one only (totals across categories still add up to the whole); a matched item without a category is key "" labelled "Tanpa kategori", distinct from unmatched (key null, "Belum dicocokkan") — cost if wrong: a Shutterstock second category gets no share.
- platform labels are fixed names in reports.py (Adobe Stock, Shutterstock); month labels are the month itself; rows are sorted by label, then key, then currency, unmatched last — cost if wrong: none.
- the CSV is UTF-8 with a BOM (Excel reads Indonesian text correctly), QUOTE_ALL, Indonesian headers (Kunci, Nama, Mata uang, Bruto, Potongan, Neto, Unit, Baris); the ' prefix goes on text cells only (key, label, currency) — amounts are our own -?digits.4digits strings and are refused otherwise, so a refund stays a number (-1.0000) in a spreadsheet instead of text — cost if wrong: none found; the brief's "every cell" would have turned negative amounts into text.
- only the CSV export is audited (stock.report.exported, resource stock_report / unit id, metadata group_by, from, to, rows); viewing the JSON report is not — the design names the export only — cost if wrong: who looked at the numbers on screen is not recorded.
- item detail shows royalties (per currency, all months, with lines) and the ROYALTY_POSTED / ROYALTY_VOIDED timeline events only when the reader holds stock.royalties.read in the item's unit (null and no events otherwise); every role with stock.read holds it today, so the denied branch has no test — cost if wrong: a future role with stock.read alone sees no royalties, which is the safe side.
- a voided import shows two timeline events (posted, then voided), each with the number of the item's OK lines it carries; the summary drops a voided import's lines — cost if wrong: none.
- the accepted-submission test helper moved to tests/support/royalties.py (shared by royalty and report tests) — cost if wrong: none.

### Task 12

- the overview's "unmatched" figure is the report's unmatched group (key null, group_by=item) summed over currencies for the last twelve months, per Stock unit — there is no unit-wide unmatched-lines endpoint and the brief adds none — cost if wrong: an unmatched line older than twelve months is missing from the home page (still listed on its import's page).
- the import page offers the importer or requester (not the global Owner) a "Tinjau…" dialog with only the rejection, mirroring the API's SELF_APPROVAL; the API decides again — cost if wrong: none (the API refuses).
- the upload refuses a file over 1,000,000 bytes before sending it (same limit as the API) — cost if wrong: if the API limit changes, the page limit must change with it (MAX_REPORT_BYTES).
- the mapping editor offers each header column name once; a header with a repeated name is refused by the API (MAPPING_COLUMN_AMBIGUOUS) — cost if wrong: none.
- the manual form checks that units are whole numbers before sending; the API validates again — cost if wrong: none.
- on the report page the month range applies with "Tampilkan" (typing in a month field that falls back to text would otherwise query on every key), the grouping applies at once; range errors are the API's (BEFORE_FROM, RANGE_TOO_LONG shown under the field) — cost if wrong: one refused request for a bad range.
- a dialog the address asks for (?approve=1, ?void=1) that no longer applies is dropped during render (React's state-from-render pattern), and the address follows the dialog in an effect — react-hooks/set-state-in-effect refuses the reset inside an effect; without the reset a stale ?approve=1 would open the dialog by itself once the import reaches PENDING_APPROVAL — cost if wrong: none (test "forgets an approval dialog…").
- the E2E checks the monthly report as a delta (after − before = the file's net 4.9500 USD, via the API) and that the page shows the API's value — the dev database keeps earlier runs' posted imports in the same month — cost if wrong: none.
- the E2E fixture holds {{ASSET}} and {{DATE}} placeholders, filled per run with E2E-<stamp> and the first day of the current month, so each run's file is new (DUPLICATE_FILE) and its lines fall in the report's default range — cost if wrong: none.

### M3

- Minor 1 (a grouped amount whose first group starts with 0, "0,123" read as 123) re-graded Important — silently wrong money — enters the fix pass — cost if wrong: none.
- Minor 3 (ENCODING says only "not UTF-8") re-graded Important — Review Focus #1 asks for a clear message and the person cannot act on it — fixed with the Excel "CSV UTF-8 (Comma delimited)" advice — cost if wrong: none.
- Minor 8 (a MATCHED or MANUAL line cannot be re-matched in the UI) re-graded Important — DESIGN 5.8 says a match may be replaced and the API allows it, but no screen did; a wrong automatic match was stuck — cost if wrong: none.
- I1 — a filled cell past the header makes the row EXTRA_CELLS (an error line, so posting stays closed); blank trailing cells and short rows stay lenient (missing cells read blank and the mapped fields refuse the row) — cost if wrong: a report with real data in an unnamed trailing column has those rows refused and is re-exported.
- I2 — the code stands (DUPLICATES_CHANGED leaves the import PENDING_APPROVAL, Task 10 ruling); the UI message, the dialog and service docstrings and the test's mock (which reloaded a PREVIEW) were wrong and now say: reject to preview, the next posting request recounts — cost if wrong: none.
- I3 — a void still does not re-flag later posted lines (their import's approved totals would change behind its approver); GET of one POSTED import now returns dependent_duplicates (per later posted import, the DUPLICATE lines only this import carries; a line a third posted import still carries is left out), the void dialog lists them with links and says they count nowhere until that import is voided and re-imported, and the void audit records dependent_duplicate_lines and dependent_imports; no extra confirmation beyond reason + step-up — cost if wrong: an approver reads past the warning; the audit count shows it afterwards.
- I4 (decided for the owner, who delegated Stock Video flow decisions) — (a) copies of identical facts in one file are numbered in the line hash (occurrence), so the n-th copy of a sale matches the n-th copy in another report: the set-based duplicate SQL now counts a multiset; (b) overlapping aggregated exports are not refused (they cannot be told from different sales on one day) but GET of one PREVIEW/PENDING_APPROVAL import returns overlapping_lines (OK lines whose clip, day and currency were posted with other money facts), shown to the importer and in the approval dialog, and not sealed by the approval hash (advisory; it changes whenever another import posts); (c) identical-fact lines without a reference that are truly different payments in two reports stay flagged DUPLICATE (visible in the preview); all of it goes to ADR-017 in Task 14 — cost if wrong: double counting still needs a person to heed the warning; a wrong duplicate needs a manual import.
- the line hash now includes the occurrence for every import; no posted data exists outside dev and test databases, so no data migration — cost if wrong: none before production.
- (declined to judge) transaction_ref uniqueness — a reference is taken as the marketplace's unique transaction id; two lines of one report with the same reference both count, a later report's lines with it are duplicates — cost if wrong: a report repeating a reference double counts inside one import, visible in its preview.
- (declined to judge) idempotency of decisions — approve, reject, void and match are guarded by status and version (a replay answers 409 INVALID_IMPORT_TRANSITION or repeats the same match), not by an Idempotency-Key; recorded in ADR-017 at Task 14 — cost if wrong: a retried approve shows a 409 instead of the same 200.
- (declined to judge) ADR and DESIGN as-built for royalties are Task 14's — per plan — cost if wrong: none.
- (declined to judge) file retention — the raw file stays with a posted or voided import (≤ 1 MB, never served back) and is dropped on discard; a retention period is a Phase 5 bookkeeping decision, noted in ADR-017 — cost if wrong: storage only.
- (declined to judge) the performance CSV stays comma-delimited UTF-8 with dot decimals (machine-readable, the same as every other export) — cost if wrong: a double-click in an id-ID Excel splits columns; Data → From Text opens it.
- (declined to judge) month boundaries — period_date is the report's calendar date, no time zone, so months are calendar months of that date — cost if wrong: none.
- (declined to judge) mapping editor defaults (comma, dot decimal, ISO date) stand; every field is chosen per report and checked against the header — cost if wrong: one extra choice for a semicolon report.

### Task 13

- the run snapshot shows a stock item only when exactly one ACTIVE item of the unit has task_id = the task (zero or several -> none, metadata tool not offered) — the model never names an item and the server must not guess one; fail closed — cost if wrong: a task with two items gets no metadata drafts until a person unlinks one.
- invalid model arguments to the stock tools are DENIED at plan time (step DENIED, run FAILED PLAN_REJECTED_BY_POLICY, reason invalid_arguments:<stock/text.py code>) rather than "langkah FAILED" as the brief says — same path as every Phase 1/2 tool, and nothing is written; refusals at execution (item archived/unlinked after planning) do fail the step (TOOL_FAILED, business_rule:item_archived|no_stock_item) — cost if wrong: only the label of the failed run differs.
- metadata version numbering takes a transaction advisory lock (pg_advisory_xact_lock(hashtextextended(numbering_lock_key(item), 0))) in both the person's save and the agent's draft — kbt_agent_worker cannot row-lock items (needs UPDATE), and without it a concurrent save failed on the unique (item, number) pair (proved: both concurrency tests fail with the lock removed: agent TOOL_FAILED, API 409) — cost if wrong: one extra lock per metadata save.
- stock_unit in the snapshot = unit code STOCK_VIDEO AND requester holds stock.edit there; stock_item also needs stock.read — the snapshot only ever shows what the requester could read through the API — cost if wrong: none beyond naming.
- agent ideas carry task_id = the run's task and target_platforms in marketplace order; the agent's audit events reuse the API's actions (stock.idea.created, stock.metadata.version_created) with actor_type AGENT, actor_user_id = requester, run_id, and author "AGENT" in the metadata event — one timeline for both authors — cost if wrong: report filters that count by action count agent drafts too.
- the snapshot never contains release names (only release_count) nor the AI tool name (only ai_generated) — names identify people/vendors and the guidance forbids naming the generator — cost if wrong: the model cannot spot a release mismatch (it is not asked to).
- RuleSet gains metadata_limits (title_max, description_max, keywords_min/max, categories_min/max) built from the same constants the checks use, with a unit test holding each limit to its check at the boundary — cost if wrong: none.
- the categories argument is a closed object with one list per marketplace (empty = none) instead of a free map — strict tool schemas must be closed and fully required; the handler drops empty lists before clean_metadata — cost if wrong: adding a marketplace changes the tool schema (tool version bump).
- the scripted provider drafts metadata from the words of the content note (else idea title, else task title), title <= 70, description <= 150, 7..30 keywords, empty categories, and proposes an idea for a stock task without an item; only offered tools — local/E2E simulator only — cost if wrong: none in production.
- the scripted provider proposes a stock idea only when the task title or description holds the whole word ide/idea/ideas/konsep (the keyword pattern its brief, message and publish proposals already follow; idea title "Ide: <task words without the idea word>"); first version proposed an idea for every stock task without an item and changed Phase 1 plans (make check: test_agent_flow 2 failed, test_agent_controls_api failed on the grown tool list — that test now lists the two stock tools) — cost if wrong: a dev run that asks for ideas in other words gets none from the scripted provider; Claude is unaffected.

### Final

- I3 (docs staged, not committed) — they are Task 14's commit, made after this fix pass with the real numbers — cost if wrong: none.
- re-graded reviewer Minor M1 (approval never compares the submission's rule set version with the current one) to Important — ADR-016, DESIGN §21 and runbook §1 all promise RULES_CHANGED at approval; approving under rules the operator never attested contradicts the documented gate and fails open on the audit trail — cost if wrong: one more refusal after a rule-set deploy (decline + request again).
- (declined to judge) rule-set limits and VERIFIED_AT 2026-12-19 — the values are those verified and approved in DESIGN §6 on 2026-12-19; the unverified category lists are handled (Adobe ATTEST, Shutterstock enableable=False); runbook §1 re-verifies every quarter — cost if wrong: a limit is off until the next re-verification and the marketplace rejects the clip; nothing is sold wrongly.
- (declined to judge) the global Owner's exemption from self-approval of submissions, postings and now voids — DESIGN §5.6, §5.8, §9 — stands; the exemption is audited (own_request / own_import) — cost if wrong: the Owner can act alone, visibly.
- (declined to judge) archived input assets of a render do not block the rights gate — DESIGN §5.5 names source and rights only; archiving is not a rights statement — cost if wrong: a clip whose input was archived for tidiness still sells.
- (declined to judge) no check that net = gross − withholding — marketplace reports round per line and some leave withholding out; the columns stay apart and the approver signs the per-column totals — cost if wrong: an inconsistent file posts, visible in the preview totals.
- (declined to judge) Finance lacks stock.read, so it cannot open a matched submission — the DESIGN §9 matrix is the spec's — cost if wrong: Finance asks an operator.
- (declined to judge) real marketplace report formats — none exists (portfolio empty); VALIDATION_REPORT §0 #4 says so; an unknown format errors and blocks posting rather than posting wrong numbers — cost if wrong: the first real file needs a new mapping.
- (declined to judge) decision idempotency and raw-file retention — ruled at M3; N+1 in needs_takedown — ruled in Task 6 (< 30 clips/month) — stand.
- (declined to judge) destructive downgrade of 0005 — runbook §10 now says it is for a local database only, drops every stock and royalty table, and needs a backup elsewhere — cost if wrong: none for a local database.
- (declined to judge) frontend UX/accessibility and the OpenAPI file not reviewed in depth — covered by Vitest (stock suites), the phase3 E2E spec and test_api_surface — cost if wrong: a UX defect reaches the first users.
- the duplicate rule is "references equal when both lines carry one; otherwise line hashes equal" (one same_payment() for _already_posted and dependent_duplicates) instead of the Task 10 rule (a line with a reference compared by reference only) — DESIGN §5.8 says reference OR hash; two different references stay two payments — the existing dependent-duplicates test now gives the earlier W1 its own reference so the third import still carries it — cost if wrong: a genuine second sale with identical facts, reported once without and once with a reference, is flagged DUPLICATE (visible in the preview; recorded by manual import).
- the void refusal reuses code SELF_APPROVAL and reason self_approval_forbidden (same set as posting: importer or requester, global Owner exempt; refused before step-up and audited); the void audit event gains own_import; the UI hides "Void impor…" for them and says who voids — cost if wrong: none beyond naming.
- the RULES_CHANGED copy now speaks to both readers (requester reloads; approver declines) because the message map is shared by the request and approval dialogs — cost if wrong: a longer message.
- rebuilt the local stack schema (downgrade to 0002_agents, then migrate) rather than shipping a repair migration — 0003 is unreleased (PR #9 not merged), a fresh database already has the table, and only a database migrated from the Phase 2 branch before bfa523b lacks it — cost if wrong: anyone who ran that early branch locally sees 500s on reopenings until they do the same (runbook note added).

## Minor yang ditunda

- **M1:** changeable_stock_row takes the row lock before the permission check (a denied caller briefly holds a lock).
- **M1:** the royalty-line guard trigger fails open on NULL (0005:504,513); use IS DISTINCT FROM / COALESCE (Task 9 touches royalties; fold it in there).
- **M1:** rulings live only in the ledger; record them in DESIGN 18 / ADR during Task 14. *(Status: diselesaikan oleh file ini.)*
- **M1:** after ITEM_EXISTS the UI offers no link to the existing item.
- **M1:** an agent draft and a person's save can race for the same metadata version_number (unique violation → 500); Task 13 should retry or map it to 409. *(Status: diselesaikan di Task 13 (advisory lock penomoran metadata; lihat VALIDATION_REPORT §5).)*
- **M1:** _probe_video trusts stored probe JSON without strict ProbeReport re-validation.
- **M2:** #9 approval dialog shows free-text categories the Adobe CSV does not send while the category list is unverified.
- **M2:** #10b CHECKLIST_FAILED at approval shows generic text while the dialog shows the passing request-time checklist.
- **M2:** #11 record_status maps any IntegrityError on ACCEPTED to EXTERNAL_ID_TAKEN (same actor, same key, two submissions, concurrently).
- **M2:** #12 "Tandai ditolak" / "Tandai diturunkan" record terminal statuses without a confirmation step.
- **M2:** #13 integration tests for archived asset / revoked render input at approve+download, withdraw from READY_FOR_APPROVAL, concurrent mark-*.
- **M2:** #14 /stock takedown count covers the first 100 rows per status and may show "0+".
- **M3:** manual entry accepts thousands separators ("15.000" IDR read as 15 with a dot decimal) — the field hint shows the separator in use.
- **M3:** header names are not NFC-normalized (a decomposed é in a header does not match the composed one in a mapping).
- **M3:** app.guard_royalty_line_update compares with <> and lets a NULL-to-value change through; use IS DISTINCT FROM (0005 is unreleased, so it can change in place).
- **M3:** row numbers are off when blank lines come before the header.
- **M3:** the report CSV formula guard does not strip leading spaces before checking = + - @.
- **M3:** the filename fallback matches only lines without an asset id (document in ADR-017).
- **M3:** the submission picker of the matching panel lists at most 100 accepted and 100 removed submissions.
- **Final:** a total row with a label in the date column is BAD_DATE and blocks the import (the spec's SKIPPED rule needs an empty date and clip identity).
- **Final:** a false DUPLICATE (a reference the marketplace reuses, or identical facts under YYYY-MM dates) cannot be overridden; only remapping or a manual import helps.
- **Final:** `1,234` under `.` and `1.234` under `,` read as 1234, and DD/MM vs MM/DD swap when every day of a file is ≤ 12 (needs an unusual file; any other row errors).
- **Final:** match_line (line lock, then import FOR SHARE) and approve_posting (import lock, then lines) can deadlock on a pending import; one request gets a 500.

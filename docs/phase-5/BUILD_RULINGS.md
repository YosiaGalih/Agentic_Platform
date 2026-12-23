# Keputusan pembangunan Phase 5 (ruling) dan minor yang ditunda

Catatan dari ledger eksekusi rencana `docs/phase-5/IMPLEMENTATION_PLAN.md`, disalin apa adanya (bahasa Inggris, seperti
ditulis saat membangun) karena ledger itu sendiri dihapus setelah branch selesai. Setiap ruling berformat
*apa yang diputuskan — mengapa — biayanya bila keliru*. Ruling adalah keputusan pembangun atas konflik atau celah
di rencana; spesifikasi (`DESIGN.md`) tetap otoritasnya, dan perubahan perilaku yang penting juga tercatat di
`DESIGN.md` §21, ADR-021, ADR-022 dan addendum #4 ADR-008. Ruling yang kemudian direvisi tetap tercantum; revisinya
muncul belakangan di bagian yang sama atau di bagian review.

Jumlah: 240 ruling, 38 minor yang ditunda.

## Ruling

### Pre-flight

- T12 wires `ensure_open` into the earlier writers; before T12 no day can be closed, so nothing is lost — cost if
- `tests/support/kopi.seed_balance` sets `kopi_stock_balances` directly through `admin_db` until T5, then posts a

### Task 1

- versioned rows use `version_number`, not the plan's `version` — `version` is the optimistic-lock column on every mutable table (as in Phase 4) — cost if wrong: a rename in 0007 before it ships.
- runtime grants are least privilege (insert-only for movements, records and published versions; column-level UPDATE elsewhere), not "SELECT, INSERT, UPDATE on all part-1 tables" — the brief's own guard list says those rows are only inserted; grants are the first wall, triggers the second — cost if wrong: a later service needs one more column grant, added in 0007 while it is unshipped.
- recipe content (lines, groups, options, deltas) is replaced by DELETE + INSERT while the recipe is DRAFT; the API has no UPDATE grant on it — one way to change content keeps the guard and the services simple — cost if wrong: an UPDATE path needs a grant and a test.
- the 0007 migration was written before its DB tests (the session was compacted between them); the tests were proved to bite by a mutation run (append-only triggers and insert policies removed → 11 failures) — cost if wrong: none beyond the order.
- `make check` runs once per milestone (after T7, T11, T14 and in T16) and for Task 1; other tasks run ruff, mypy and their named tests plus the affected integration suites — ~22 minutes per run × 16 tasks is ~6 hours of mostly identical checks — cost if wrong: an unrelated check (bundle canary, unicode, audit) fails late and is fixed in that milestone.
- `sync-rbac` is proved by the test fixtures (conftest syncs every test database; test_sync_rbac_is_idempotent) and by the stack's migrate service at the next `make up`, not by a manual run against a dev database that is down — cost if wrong: none; the compose migrate step runs it.
- the dev IdP gains `dev-kasir` and the seed-dev count test moves 8 → 9; LOCAL_DEVELOPMENT.md lists the user — the brief named only cli.py, but sign-in needs the IdP entry — cost if wrong: none.

### Task 2

- needs_discount_approval takes a required keyword `discount`; a PERSEN discount is compared as entered (value > max), a RUPIAH one as amount*100 > max*(subtotal-promo) — ROUND_HALF_UP of e.g. 10 % of 18985 = 1899 would otherwise need approval under a 10 % policy — cost if wrong: a percent discount at the limit passes with < 1 rupiah over.
- the property-test valuation bound accumulates per step (0.0001 + on_hand_after*0.000001) — the plan's bound (0.0001*n + final on_hand*0.000001) is violable after issues — cost if wrong: none (test-only).
- price_order refuses a subtotal above 1e11 with 400 ORDER_TOO_LARGE (CostingRejected), the DB money bound — new error code for T16's runbook and error list — cost if wrong: one extra code.
- MAX_UNIT_PRICE = 110,000,000 inside price_order (price 10,000,000 + 10 add-ons) — the plan names no line bound — cost if wrong: a looser bound than the API's own.
- clean_reference takes `field`, clean_name takes `max_length`; CodeReserved carries field-error code "reserved", malformed codes "invalid_code" — the plan names the error codes only — cost if wrong: frontend maps two field codes.

### Task 3

- channels, fees, promos and the discount policy live in `kopi/channels.py` (plus shared audit/unique-insert helpers in `kopi/records.py`) besides the planned settings/catalog/prices modules — one responsibility per file — cost if wrong: none (imports only).
- updates take `changes: Mapping` from the fields present in the PATCH body (the Phase 4 pattern), not `ItemPatch`/`ProductPatch` dataclasses — the same meaning, one fewer type per record — cost if wrong: none.
- settings changes take no expected_version; they serialise on the advisory lock `kopi-settings:<unit>`, saving the same hour records nothing, and the audit metadata is {"day_cutoff_hour": {"old", "new"}} as strings — one field, last writer wins visibly in the audit — cost if wrong: a lost concurrent edit of one hour, visible in the audit.
- ending an ENDED promo answers 200 with the promo and records nothing — idempotent for a retried click — cost if wrong: none.
- CODE_TAKEN comes from the unique constraint inside a savepoint (no pre-check race); the constraint name is read from asyncpg's error, the cause of SQLAlchemy's DB-API error (`records.violated_constraint`) — cost if wrong: a concurrent duplicate answers the generic 409 CONFLICT.
- the item list carries no balances (stock views are T5's); malformed codes answer field code `invalid_code` with 400, item purchase unit needs both name and factor (field codes `required_with_purchase_unit`/`required_with_purchase_factor`) — cost if wrong: frontend maps the field codes.
- the plan's `kopi@` Marketing user is role `marketing_operator` (the policy's role code) — cost if wrong: none.

### Task 4

- `details.problems` entries are strings `CODE group=G option=O item=I` (keys only where they apply), not objects — ErrorResponse.details is dict[str, list[str]] and the frontend's sanitizeDetails keeps only strings — cost if wrong: the T7 screen splits one string per problem.
- a duplicate option code is refused when the draft is saved (400 field `duplicate`), because kopi_options is UNIQUE (recipe_id, code); DUPLICATE_OPTION_CODE can therefore never reach activation and is not produced — cost if wrong: none.
- ITEM_INACTIVE and ITEM_KIND_NOT_ALLOWED also apply to items in option deltas (with group= and option=), not only to recipe lines — an option that takes an archived cup would otherwise sell — cost if wrong: one more problem shown.
- wrong owners and production rules are 400 VALIDATION_FAILED field codes, no new error codes: `product_id`/`not_made_to_order` (STOK product), `item_id`/`not_produced` (BAHAN/KEMASAN), `standard_yield`/`required` (production) or `not_allowed` (sale), `waste_percent`/`not_for_production`, `groups[i].max_select`/`must_be_one` (PILIH_SATU), plus `out_of_range`, `duplicate`, `unknown`, `invalid_code`; groups on a production recipe stay 400 OPTIONS_NOT_ALLOWED as planned — cost if wrong: frontend maps field codes.
- RecipeCost also carries `standard_unit_cost` (batch cost / standard yield, 6 decimals) for a production recipe and null for a sale recipe — the Resep page (T7) shows HPP per unit for produced items too — cost if wrong: one unused field.
- the cost of a draft whose default options would take an item below zero answers 409 OPTION_USAGE_NEGATIVE (an existing code); activation would refuse such a draft anyway — cost if wrong: none.
- activating a recipe that is not a draft answers 409 RECIPE_LOCKED (no idempotent success); replacing checks the status before expected_version — cost if wrong: a retried click shows "locked" instead of success.
- option deltas have no position column, so they are listed in the order of their item's recipe line, items outside the base after, by item code — cost if wrong: display order only.
- content is inserted table by table (lines, groups, options, deltas) with a flush each, since the ORM models declare no foreign keys and the unit of work would not order the inserts; a replace deletes deltas, options, groups and lines first — cost if wrong: none.
- version numbers and activation serialise per product or item on the advisory lock `kopi-recipes:<owner id>`; a version number taken anyway answers 409 VERSION_CONFLICT through the unique constraint — cost if wrong: a rare retry.
- group and option codes use the item code rule (`clean_code`), so a PJ_ prefix there is 400 CODE_RESERVED too — cost if wrong: an owner picks another code.
- a draft may hold archived or PRODUK_JADI items (activation problems); an unknown item or one of another unit is 400 `unknown` at save — cost if wrong: none.
- audit metadata — kopi.recipe.created {version_number, purpose}, kopi.recipe.updated {version}, kopi.recipe.activated {version_number, retired_recipe_id|null} on resource_type `kopi_recipe` — cost if wrong: none.

### Task 5

- quantities at the API keep the established 3-decimal format ("12.000", "250.000") from T3/T4, not bare integers — consistency with existing catalog/recipe responses — cost if wrong: frontend formatting only.
- new receipt and stock schemas carry a Kopi prefix (KopiReceiptOut, KopiStockRowOut, ...) because a bare ReceiptOut collided with Phase 4's and would have renamed an existing OpenAPI component — cost if wrong: naming only.
- a KAS_LACI receipt also needs kopi.cash.record in the unit (audited 403 otherwise), since it writes the drawer's KAS_KELUAR — the brief names the cash-out but not its permission; DESIGN §9 gives cash.record to the people who move the drawer — cost if wrong: one more 403 for a role that records stock but not cash (none today).
- a receipt line for the same item twice is refused (lines[i].item_id duplicate) — one PENERIMAAN per item per receipt keeps the fingerprint and the card unambiguous — cost if wrong: a supplier note with a repeated item must be summed by hand.
- receipt/waste lists are newest first, capped at 200 with `truncated`, no default period, PERIOD_TOO_LONG only when both from and to are given; the stock card defaults to the 31 business days ending today and pages by seq (limit 1–1000, default 500) — the brief leaves list bounds open — cost if wrong: an older receipt needs a period filter to be seen.
- waste entries are insert-only (migration 0007), so the value is computed from the balance locked FOR UPDATE before the insert and checked equal to the posted movement's value — cost if wrong: none (the lock makes them equal).
- the waste route answers 404 to an item outside the caller's catalog.read scope before checking inventory.record (audited 403) — same visible-then-act order as catalog and recipes — cost if wrong: none.
- check_move (kind/sign/source/unit cost) raises ValueError as a programming error (500), never a 400 — no person's input reaches it unchecked — cost if wrong: a service bug surfaces as 500 rather than a corrupt movement.
- kopi-verify-stock reads as the runtime role inside RLS for every KOPI_RETAIL unit and exits 1 on any mismatch (sum of quantities, or newest on_hand_after ≠ on_hand) — cost if wrong: none.
- the brief's `make check` is deferred to the M1 milestone run (T7), per the T1 ruling; this task ran ruff, format, mypy and the kopi/surface/route/isolation/db-security/unit suites (2921 passed) — cost if wrong: a cross-suite regression would surface at T7 instead.

### Task 6

- the brief's SIRUP_GULA_AREN is the menu fixture's SIRUP_AREN (the item the Kopi Susu recipe already uses) — the name only — none.
- production batches are listed with kopi.inventory.record, like receipts and waste (T5); consumed value and unit cost only with kopi.costs.read — Finance sees production through the T13 reports — Finance cannot browse batches before T13.
- production locks the recipe row (FOR NO KEY UPDATE) so activating a newer version waits; RECIPE_NOT_ACTIVE is checked after the replay so a retry after retirement still returns the batch — a production on a just-retired recipe is refused, not queued.
- recipe lines that round to 0.000 at the batch count are skipped (no zero movement); a standard yield total that rounds to 0 is 400 batch_count out_of_range — a sub-0.0005 ingredient is not consumed.
- the PRODUKSI_HASIL value is actual_yield x unit_cost at 4 places and may differ from consumed_value by rounding (30000.0006 vs 30000.0000) — inherent to 6-place unit costs — sub-rupiah valuation drift per batch.
- an item waits in at most one PENDING count (409 ITEM_IN_PENDING_COUNT with item_ids and count_ids), serialised by locking the items' balance rows — the spec is silent; two counts of one item would adjust the same stock twice — a forgotten pending count blocks counting that item until Finance/Owner rejects it.
- counts are read with kopi.inventory.record or kopi.inventory.approve (holding neither: audited 403; another unit: 404); values only with kopi.costs.read — Marketing/Viewer cannot see counts.
- rejecting a count also needs another person and step-up (DESIGN 5.2 "penyetuju (orang lain, step-up) menyetujui atau menolak"; the DB CHECK needs step_up_at on every decision) — a rejection costs an MFA prompt.
- approve takes no body (no expected_version): the count row is locked and must be PENDING — a stale screen approves the current lines, which never change after submission.
- count lines are shown and audited in item code order (the table has no line number) — the order the cashier typed is not kept.
- the approval audit lists non-zero differences up to the audit store's 50-item list limit with differences_truncated; every difference stays in the count lines and the append-only movements — an auditor reading only audit logs misses differences beyond 50 adjusted items in one count.
- counted_at is taken after the balance lock, so every movement already applied is older than the count; the approval recomputes from movements with created_at <= counted_at — a movement that waited on the count's lock with an earlier timestamp is treated as before the count.
- make check deferred to the M1 run at T7 (as T5); this task ran ruff, format, mypy (238 files) and 2949 tests on the isolated DB — a check-only failure surfaces at T7.

### Task 7

- orders, finance and reports stay live in the nav without an href during M1 (their pages arrive in M2/M3) — a user sees the module as "being built" a little longer.
- Pengaturan Kopi lives at /kopi/settings under the Kopi module, not under the global Settings module (the brief lists it as a Kopi child) — someone looking under Settings will not find it.
- Stock Opname is visible with kopi.inventory.record or kopi.inventory.approve (Task 6 read rule), so Finance sees it without Pembelian/Produksi/Waste — none.
- describeKopiError appends " (ID permintaan: <id>)" to every API error, as the Phase 4 pages do — slightly longer banners.
- the product page finds its product in GET /kopi/products (no single-product GET exists); the id is UUID-checked first — a unit with thousands of products loads them all on one page.
- while a draft exists the active recipe is shown read-only and only the draft is editable; "Aktifkan resep" is disabled while the draft has unsaved changes, and "Buat versi baru" copies the active content — a manager must save before activating.
- the stock card defaults to the last 30 days with 200 rows per page ("Muat lebih banyak" uses after_seq); later pages are tied to the first page they extend instead of being cleared in an effect — none.
- four codes the UI can meet got Indonesian messages (FEE_NOT_ALLOWED, UNKNOWN_OPTION_CODE, CODE_RESERVED, OPTIONS_NOT_ALLOWED) — other new codes fall back to the generic text.
- the receipt form sends the very body it previewed; any edit drops the preview, and "Simpan" opens a second confirmation listing every line's cost per base unit (with the cost_jump warning repeated) before POST with one Idempotency-Key per receipt (Review Focus 1) — every receipt takes two extra clicks.
- the stock count form does not show the system balance (blind count); the approver sees counted, balance at submission and difference — a counter cannot spot their own typo against the system figure.
- StockCountReview hides approve/reject on the requester's own count unless they are the global Owner (the API refuses with SELF_APPROVAL anyway) and says "Pengajuan Anda sendiri harus disetujui orang lain." — none.
- invalid percent input in settings (promo, discount limit) is refused in the browser as a local field error "Nilai tidak valid." instead of sending a sentinel to the API — the API still validates every value.
- channel success lines are shown by the channel panel, because a fee or archive reloads the list and remounts the row (found by the settings Vitest) — none.
- the inventory pages live in one module (InventoryPages.tsx: ReceiptPage, ProductionPage, WastePage, StockCountPage) beside the brief's form components; the Kopi start page (KopiHome) adds stock alerts — one more file than the brief lists.
- KopiSettings, the pages and the per-role nav test were written before their tests; the tests were then shown to bite by mutation (nav stock-counts requirement, the discount guard: 3 failures) and restored — weaker evidence than a true RED.
- the E2E creates the first item, the channels, the cutoff, the recipe activation, the price, the receipt, the batches, the count and its approval through the pages, and the other eight items, two products and three recipe bodies through the API (as Phase 4's E2E); every code carries a per-run suffix because the dev database persists — the bulk creation forms are covered by Vitest only.

### Task 8

- brief BASE c7f73fb predates the M1 fix commit b933392; the task range is cut from b933392 instead — the fix commit belongs to M1, not Task 8 — cost if wrong: the Task 8 range would show M1 fixes as its own.
- an order's customer may change while the order is a draft (DRAFT/MENUNGGU_DISKON), not only on DIKONFIRMASI -> SELESAI as the brief says — the cashier picks the customer while building the order; the brief's rule is kept for confirmed orders — cost if wrong: none for confirmed orders; drafts are unpriced.
- customer phone numbers use the Phase 4 client rule (^[0-9+() -]{6,30}$, clients/text.clean_phone, code invalid_phone) — one phone rule for the whole office — cost if wrong: a number with letters or dots is refused.
- POST /kopi/customers/{id}/archive takes no body and is idempotent (an archived customer is returned unchanged and nothing is audited) — archiving has no conflicting state to guard with a version — cost if wrong: a double click records no second event.
- the API may insert an order already in MENUNGGU_DISKON (insert policy: DRAFT or MENUNGGU_DISKON, no number, no confirmation, not pay later) — Task 9 can create a draft with a discount above the policy in one step — cost if wrong: none; both are unpriced drafts.
- kopi_discount_approvals carries step_up_at (not in the brief) — Phase 4 approvals record the step-up time and the decider must have one — cost if wrong: one extra column.
- no unique constraint on confirm_idempotency_key across orders — confirming is per order (the key replays a confirmation of that order); Task 9 compares key and fingerprint on the row it locks — cost if wrong: the same key on two orders is two confirmations, as two requests are.
- kopi_order_transitions has a CHECK listing the legal pairs (plus NULL -> DRAFT/MENUNGGU_DISKON) besides the append-only trigger — history cannot record an impossible move — cost if wrong: none.
- the order guard exempts the superuser only from the status-pair check (so an operator can repair a stuck status); snapshot, number, delete, pay-later and fixed-column rules apply to every role — cost if wrong: a superuser can move a status off the machine, as in Phase 4.
- brief's "make check" at the end of Task 8 is replaced by ruff, mypy and the affected suites, per the Task 1 ruling (make check per milestone) — cost if wrong: a failure outside the affected suites surfaces at the M2 make check.

### Task 9

- no `assert` anywhere under app/ (bandit B101 is a make check gate); impossible states raise ValueError — cost if wrong: none beyond style.
- the client names every PILIH_SATU choice; the server never fills a default option — cost if wrong: a kasir UI that forgets a group gets PILIH_SATU_MISSING instead of a silent default (Task 11 preselects defaults on screen).
- every selected option needs an add-on row in the product's current price version (0 is an add-on), else 409 OPTION_PRICE_MISSING with details.option_codes sorted — cost if wrong: a price list that leaves out a free option blocks that option until republished.
- validation order — duplicate option ids (lines[i].option_ids duplicate), discount value (discount.value not_allowed/out_of_range), channel (unknown/not_active), customer (unknown/archived), product in unit (lines[i].product_id unknown), PRODUCT_NOT_SELLABLE, OPTION_SELECTION_INVALID (canonical problem order; >10 ids → only TOO_MANY_OPTIONS; STOK with options → only OPTIONS_ON_STOK; also field errors lines[i].option_ids <lowercase code>), OPTION_PRICE_MISSING, OPTION_USAGE_NEGATIVE, merge, ORDER_TOO_LARGE/DISCOUNT_TOO_LARGE — cost if wrong: a request with several faults reports the earlier one only.
- identical lines merge in first-appearance order; a merged quantity over 999 is 400 lines[<first index>].quantity out_of_range — cost if wrong: none (the per-line limit already applies).
- payload_hash covers channel, customer, lines (product, quantity, sorted option ids), discount kind/value and the five money totals; the note is not in it, so editing only the note keeps an approval — cost if wrong: an approver did not see a note change (notes carry no money).
- a draft that can no longer be priced (price removed, product archived, customer archived) is still returned on GET with pricing_error = the refusal code, money and totals null, payload_hash null, no warnings; it can be changed or cancelled but not confirmed — cost if wrong: none.
- draft lines show current product/option names and add-ons; confirmed lines show the snapshot only — cost if wrong: none.
- discount_decision on a draft is the latest decision bound to the current hash (so a change hides a lapsed approval); after drafting it is the latest decision taken (history) — cost if wrong: a rejected-then-changed draft shows no decision until decided again.
- self-approval is judged against order.created_by; decisions are serialized by the order row lock (no unique index on order+hash), and one hash is decided once (DISCOUNT_ALREADY_DECIDED) — cost if wrong: a person who changed (not created) the order could approve it if they held kopi.discounts.approve (today only the Owner does).
- pay_later is refused on a MARKETPLACE order (400 pay_later not_for_marketplace): the platform pays out — cost if wrong: none.
- until Task 10 the amount received is 0, so every LANGSUNG order without pay_later is UNPAID_ORDER at fulfil — cost if wrong: none; Task 10 replaces it with verified payments.
- replaying confirm with the same key and total returns the order as it is now (it may have been finished or cancelled since) — cost if wrong: a late retry sees the later status, not a copy of the first answer.
- BELUM_DIBUAT reversal movements carry today's business date (when the stock came back), not the order's — cost if wrong: a cancellation after the cut-off counts in the next day's stock card, which is when it happened.
- the menu admits kopi.orders.manage or kopi.catalog.read in the unit (outside the scope SCOPE_DENIED, no kopi permission PERMISSION_DENIED); the channel is checked like an order's (400 channel_id unknown/not_active) — cost if wrong: none.
- (test) finance in CLIENT_SERVICES holds kopi.catalog.read and kopi.orders.read there, so the outsider gets SCOPE_DENIED on the menu and 404 on a Kopi order (not PERMISSION_DENIED); a creative_operator in KOPI_RETAIL (no kopi permission) proves the menu's PERMISSION_DENIED — cost if wrong: none.
- (test) tests.support.assets.field_errors() requires code VALIDATION_FAILED, so the OPTION_SELECTION_INVALID field errors are read from the JSON directly — cost if wrong: none.
- the OpenAPI refresh adds 21 schemas and 7 paths and changes nothing else (checked key by key; git's default diff misaligns sorted schemas and shows ~23k changed lines, histogram shows 1780 insertions) — cost if wrong: none.
- brief's "make check" replaced by ruff, mypy, bandit on kopi and the affected suites (all kopi + route inventory + API surface + migrations + policy, 601 passed), per the Task 1 ruling; the range 852ce1a..caf893b also holds 5ddbe7f (the M1 assert fix) — cost if wrong: a failure elsewhere surfaces at the M2 make check.

### Task 10

- recording and reversing a payment need kopi.orders.manage (the counter's permission), reading payments kopi.orders.read — the design names Sales/CS as the recorder and Finance only reads at the counter — if wrong, Finance cannot correct a payment without the Owner.
- POST payment (201) and POST reverse (200) return the whole order view (money + payments), not a payment — the kasir screen needs the new money status at once — if wrong, clients read one more field than needed.
- the order's money carries remaining (total − received, confirmed/finished orders only) and refundable (received − requested/approved/completed refunds) beyond the brief's received/refunded/status — the kasir and refund dialogs need both and they are derived in the same SQL — if wrong, two extra fields in the contract.
- a reference is required for QRIS and TRANSFER payments, optional for TUNAI and MARKETPLACE; a refund needs a reference only when a TRANSFER refund is completed; a QRIS refund is allowed (paid back by any means the method names) — DESIGN 5.4/5.5 name the transfer reference only for refunds — if wrong, a QRIS refund payout has no reference on record.
- a payment reversal that would leave received below the order's reserved refunds (requested + approved + completed) is a 409 PAYMENT_NOT_REVERSIBLE (details.reason REFUNDS) — otherwise a refund could exceed the money kept — if wrong, a mistaken payment backing a refund needs its refund cancelled first.
- a reversal stays dated on the payment's own business date (no reversal date column); Task 12 counts reversed payments out of that date — DESIGN says a payment is reversed before its day closes — if wrong, a reversal after the close needs a correction in Task 12.
- payment and refund rows refuse DELETE for every role including the migration owner (guards raise; superuser exempt only from the status-move check) — CLAUDE.md "amounts never change, correct with a new entry" — if wrong, an admin cleanup needs a migration.
- refund lists (queue and per order) are oldest first, capped at 200 — a queue is worked in arrival order — if wrong, a busy unit's newest requests fall off the queue past 200.
- the idempotency replay runs after the order lock and input checks (key → order → input → replay → business checks) — the lock serialises same-key retries so both return the one row — if wrong, a replay of a request for an order the person can no longer act on is refused instead of replayed.
- SELF_APPROVAL for refunds is implemented but tested only through the Owner own_request path, since no non-Owner role holds kopi.refunds.approve — the policy gives approve to the Owner only — if wrong, a future role with approve has an untested path.
- DB security tests for the money tables were added beyond the brief (append-only, guards, CHECKs, same-unit FKs, insert policies) — CLAUDE.md requires RLS and isolation tests for every business-unit table — if wrong, only extra test time.
- Kopi money schemas are named KopiPayment*/KopiRefund* — PaymentOut/RefundOut already exist in Phase 4 and FastAPI renamed both modules' schemas to module-qualified names, changing the Phase 4 contract — if wrong, only naming.
- error details stay lists of strings ({"remaining": ["51000"]}) as the shared envelope defines; the tests I wrote first expected scalars and denial reasons in upper case, and were corrected — the envelope is the contract — if wrong, none.

### Task 11

- the Kopi refunds nav link is "Refund Kopi", not "Refund" — the Owner's sidebar already has the Client Services "Refund" link and two identical names are ambiguous — if wrong, only a label.
- the kasir creates a server draft (POST) at the first line and PUTs every later change with expected_version, one request at a time (only the latest content is sent); every amount, line total and stock warning shown is the API's answer to the cart as it stands, and none is shown while a sync is pending — DESIGN §12 says the screen computes nothing — if wrong, one extra request per tap.
- an emptied cart sends nothing (the API needs ≥ 1 line); the draft keeps its last lines on the server and the screen says "Batal" cancels it — the API refuses an empty order — if wrong, a stale draft stays until cancelled.
- the channel select locks once the cart or a draft exists — the channel decides the prices, promo and payment methods, and switching it mid-order would re-price every line in front of the customer (the API itself would accept a channel change on PUT) — if wrong, a cashier cancels and restarts to switch channel.
- the confirm Idempotency-Key is kept across a failed attempt (network error) and renewed after every successful PUT and after a successful confirm — a retry of a lost answer must number the order once (Review Focus 2), while a changed order is a new intent — if wrong, a retry after an edit would hit IDEMPOTENCY_KEY_REUSED.
- 409 ORDER_TOTAL_CHANGED (and DISCOUNT_ABOVE_POLICY) at confirm shows the message and re-GETs the order so the new total is on screen before the next attempt — Review Focus 4 — if wrong, none.
- a draft waiting for the Owner shows "Menunggu persetujuan diskon Owner", Konfirmasi stays off, "Periksa persetujuan" re-reads the order; an APPROVED decision on the current hash enables Konfirmasi with status still MENUNGGU_DISKON — the API keeps that status after approval (discounts.py) — if wrong, the cashier cannot confirm an approved order.
- the draft's id goes into the address (?order=) with router.replace and the screen resumes a draft or a confirmed order from it; the resume effect skips the id the screen itself just created — a reloaded tablet must not lose the order, and re-reading the own draft would overwrite a newer cart — if wrong, a reload starts an empty screen.
- added "Tunda, pesanan baru" on a draft (parks it on the server, resets the screen) and "Batalkan pesanan" on a confirmed unpaid order in the payment stage — the brief has the cashier move on while a discount waits and cancel a confirmed order "belum dibuat"; without them the cashier would have to cancel the waiting draft or leave the screen — if wrong, two extra buttons.
- E2E scenario 1 orders 2 × Kopi Susu (Besar, Susu oat), not "(Besar, Es, Oat)": the M1 recipe has no SUHU/Es group; the Owner publishes OAT +6000 and the bottle at 85 000 so the total is still Rp 151.000; the Pesan antar promo is 10 % for the business day, published through the API — the brief's example cannot be built on the M1 catalog — if wrong, only the example.
- the HPP column on order detail is shown by permission (kopi.costs.read), and its values are whatever the API sends (null for Sales/CS) — the API is the authority; the UI hides the column to avoid an empty one — if wrong, none.
- refund and discount decision buttons are hidden from the requester unless they are the global Owner, mirroring SELF_APPROVAL; the API re-checks — if wrong, the button shows and the API refuses.
- rejecting a refund asks for a reason in the UI; KopiRefundRejectIn allows null but RefundService._decide refuses a rejection without one — the service is the rule — if wrong, none.
- cancel is offered on order detail only while money.received is 0 — the API refuses ORDER_HAS_PAYMENTS otherwise; the cashier reverses the payment first — if wrong, a hidden button for a case the API refuses anyway.
- the local dev stack had applied the M1 shape of 0007_kopi_retail, so its database was re-migrated with `alembic downgrade 0006 && alembic upgrade head` (then sync-rbac, sync-agents, seed-dev, audit-verify) before the M2 E2E — the plan grows one migration across tasks (plan §"0007 adalah satu-satunya migrasi"), which is only safe before any shared database applies it — if wrong, a developer with an M1 database meets "relation app.kopi_orders does not exist"; Task 16 must say so in the runbook.
- the E2E found the order detail page crashing on a paid order: the refund lists answer {refunds: [...]} (KopiRefundListOut) and the screens and their mocks read {items: [...]}; fixed in OrderDetail and RefundList, with tests/kopiOrderContracts.test.ts checking every milestone 2 fixture and the refund list body against the OpenAPI schemas (RED on KopiRefundListOut, then GREEN) and the tests now building the list through refundListBody — Vitest mocks written by hand can drift from the API; the contract test pins them — if wrong, none.
- the E2E found "Setujui refund" answered 400: POST /refunds/{id}/approve takes a KopiRefundApproveIn body ({}), and the screen sent none (my Vitest test even asserted "no body"); the screen now sends {} and the test checks the body against KopiRefundApproveIn (RED, then GREEN) — every request body in the M2 tests is now validated against its schema — if wrong, none.

### Task 12

- writers take the date's advisory lock shared (ensure_open, and the trigger again) and the close takes it exclusively with no row lock; a writer holding a row lock and queued behind a waiting close can form a soft deadlock that PostgreSQL's deadlock detector resolves by reordering the wait queue after deadlock_timeout — a close never waits on row locks, so it always finishes — if wrong: a rare 1 s stall or a 40P01 retry on one writer during a close.
- the guard trigger reads the date column by name through to_jsonb(NEW)->>TG_ARGV[0], one function for eight tables, NULL dates skipped (refund requests) — if wrong: a renamed column silently stops guarding; the trigger-args DB test names every table and column.
- app.kopi_day_is_closed is SECURITY DEFINER STABLE, EXECUTE only for the runtime roles, so the trigger sees closes regardless of the caller's RLS scope — if wrong: none known; it returns one boolean for a (unit, date).
- drafts (DRAFT/MENUNGGU_DISKON) of a closed date stay drafts forever: update, confirm and cancel are refused with DAY_CLOSED, and they never count in a close or report — if wrong: abandoned drafts show in the order list of that day; the design already said drafts of a passed day are not confirmed (ORDER_DAY_PASSED).
- ensure_open(uow, principal, unit, date, *, action) takes the unit of work so its refusal is audited with record_independent as kopi.day.denied on resource kopi_business_day/<iso date>, reason DAY_CLOSED, metadata {attempted_action, business_date}; it is called after permission and replay, before business checks — if wrong: an extra audit row per refused write.
- unclosed_earlier_dates lists at most 31 dates before the given one that have a payment, a cash entry, a confirmed order or a completed refund and no close, newest first — dates with only drafts or stock movements are not "activity" — if wrong: a day with only waste stays unlisted.
- the cash list needs kopi.cash.record; reversing an entry needs the permission of its kind (owner deposit/drawing: kopi.dayclose.manage); the drawer and day-close list require business_unit_id — if wrong: Finance without cash.record cannot read the drawer (it has it).
- the preview needs kopi.dayclose.manage like the close (a kasir sees the drawer list, not the expected totals), refuses a future date with DAY_NOT_STARTED, and a closed date shows its stored close next to freshly computed parts — if wrong: a kasir cannot see what the drawer should hold before Finance counts it (intended: blind count).
- the close order is key → permission → unit → step-up → note → DAY_NOT_STARTED → exclusive lock → replay → DAY_ALREADY_CLOSED → OPEN_ORDERS → UNPAID_DIRECT_ORDERS → NOTE_REQUIRED (400, ValidationFailed code); a same-key retry after the close returns the close (replay before DAY_ALREADY_CLOSED) — if wrong: none known.
- closed_by_recorder is true when the closer recorded a payment or a cash entry of that date in any status (reversed ones too) — if wrong: a closer who only reversed someone else's entry is not flagged.
- cancelling a confirmed order BELUM_DIBUAT on a later day also checks today's date (its reversal movements are dated today) — if wrong: none; the trigger would refuse it anyway.

### Task 13

- payouts need no step-up and the recorder may also have recorded the payments — a payout is a record of bank money received, not a decision; the audit names who recorded it — if wrong, a single person could record a payout that hides a short marketplace transfer (the difference is still shown).
- one 400 PAYOUT_PERIOD_INVALID covers a backwards period, more than 62 days, and an end after today — the person fixes the same two dates in every case — if wrong, the UI cannot say which of the three it was without reading the message.
- an unknown channel is 400 channel_id unknown; a retired marketplace channel may still get a payout — money for past sales can arrive after a channel is retired — if wrong, payouts could be recorded against a channel no longer used.
- a payout's expected amount is computed live, not stored; the audit keeps expected and difference at record time — a refund completed later changes what the marketplace owed — if wrong, an old payout's difference moves after the fact (the audit shows the original).
- the payout list is capped at 200, needs kopi.payouts.record, and the body names business_unit_id and channel_id — same as other Kopi lists — if wrong, older payouts beyond 200 need the period report.
- sales are DIKONFIRMASI and SELESAI orders by business date; by_product groups by the snapshot (code, name) and by_channel by the channel's current code and name — the snapshot is what was sold — if wrong, a product renamed mid-period shows as two rows.
- waste ORDER_CANCEL = the source ORDER movements of orders cancelled SUDAH_DIBUAT, dated by the movement (the confirmation date); waste and adjustment rows use the item's current name (movements keep no name snapshot); quantities and values are the stored ones — if wrong, an item renamed later shows its new name on old reports.
- unpaid_orders counts TERCATAT payments dated on or before the report date, so paying a pay-later order later does not change the old day (tested in the snapshot test) — if wrong, the report would show money that arrived later as received on the day.
- current_stock is a labelled section (as_of = read time); an item is listed once: negative_stock when below zero, else low_stock when below a minimum — a negative item is also below a zero minimum and would otherwise be listed twice — if wrong, a reader looking only at low_stock misses negatives.
- MARKETPLACE expected = TERCATAT marketplace payments of the date less marketplace refunds completed that date; verified_by_payout is null without marketplace payments, else true only when a payout of the order's channel covers every payment's order date — matches section 5.4 — if wrong, a partial payout shows as unverified for the whole day.
- a daily report for a date after the unit's current business date is 400 business_date in_future, and a period ending after today is 400 to in_future (PERIOD_TOO_LONG for >366 days or backwards) — a future report is always empty and likely a mistake — if wrong, a UI that asks for "this month" before the month ends must clamp to today.
- by_day lists only dates with sales, each final or provisional — a 366-day period would otherwise carry empty rows — if wrong, a chart needs to fill the gaps itself.
- the CSV has one row per date, product and channel (channel name in kanal), HPP rounded to whole rupiah with ROUND_HALF_UP (costing.whole_rupiah), gross profit per row from that row's sums; the JSON keeps HPP to 4 places — if wrong, a spreadsheet sum of the hpp column can differ from the JSON by rounding.
- the cards: net_sales_today, yesterday_closed and gross_profit_yesterday (only once yesterday is closed) for kopi.reports.read; low_stock (below minimum or below zero) for kopi.catalog.read; pending_discounts (MENUNGGU_DISKON), pending_stock_counts (PENDING), pending_refunds (REQUESTED) for the matching approve permissions; today is the unit's current business date — if wrong, Finance sees no pending discount or refund counts (they cannot decide them).
- report tests were written before the code but first run after it; RED was shown by three mutations instead (verified flag, cancel-stock filter, unpaid-as-of-date filter), each made a test fail — TDD order was not followed to the letter for 13B — if wrong, some assertion may be weaker than it looks.

### Task 14

- the day close, reports and payouts pages take the current business date from GET /kopi/cash-movements (the drawer of the day) when the reader holds kopi.cash.record, and otherwise (or when that read fails) use the Jakarta calendar date — the unit's cut-off hour decides the business date, so the browser cannot compute it, and every built-in role with dayclose.manage or reports.read also holds cash.record — if wrong: a custom role without cash.record, between midnight and the cut-off hour, opens on the next calendar date and picks the date by hand.
- across the MFA step-up the counted amounts ride in the address (?date&cash&qris&transfer&close=1) and the note waits in sessionStorage for that unit and date, cleared after the close — return_to is capped at 512 characters and the note may be 500 — if wrong: where storage is refused the note is typed again after the step-up.
- "Tutup hari…" is enabled only when the preview's counted amounts equal the typed ones (no stale differences or note_required), no open or unpaid order waits, and a needed note is written — the API checks all of it again — if wrong: a short wait after typing before the button enables.
- the drawer offers "Balik" only for TERCATAT entries of the current day without a source (receipt cash out is corrected with an Owner deposit) and, for Owner kinds, only to kopi.dayclose.manage — mirrors the API's rules; the API decides — if wrong: a reversal the API would allow is hidden.
- the E2E step "harga susu naik, laporan kemarin tetap" checks the orders already confirmed earlier in the same business day (a receipt at Rp 25 per ml, then the daily report summary is unchanged) — the E2E cannot move the server clock, and the HPP snapshot at confirmation is the same mechanism whatever the date; the cross-date case is in the backend report tests — if wrong: a bug that only shows across a date boundary is caught by integration tests, not E2E.
- the E2E closes today's business day of the dev KOPI_RETAIL unit, which nothing reopens, so phase5.spec runs once per business day per database; its first test checks the day is open and otherwise fails with the reason and the reset pointer (KOPI_OPERATIONS.md, written in Task 16) — CI starts from an empty database; closing an arbitrary past date instead would not test the close of a real day — if wrong: a developer rerunning make e2e the same day resets the dev Kopi data first.
- report HPP and gross profit are shown in whole rupiah (formatValue rounds half up); the API keeps 4 decimals and the CSV keeps what the API gives — the report is read in rupiah — if wrong: a reader comparing the screen with the CSV sees the rounding.
- the Sidebar test no longer expects Sales & Finance to be "being built in Phase 5": the module is live and links to the day close for kopi.dayclose.manage, locked otherwise; a new test checks the Sales & Finance and Reports & Analytics shortcuts — follows plan decision 15 — if wrong: none beyond the test text.

### Task 15

- Finance holds no AGENT_RUNS_CREATE/TASKS_CREATE, so it cannot start a run; the offer test uses the Owner (both tools) and kasir/sales_cs (neither); Finance is tested as the reader of list/fill — adding run rights to Finance would be a silent permission change (CLAUDE.md) — cost if wrong: only the Owner gets Kopi agent drafts until the policy changes.
- Kopi agent-worker grant tests go in test_kopi_db_security.py (it has the agent_db fixture and the Kopi seed); test_workers_read_no_kopi_table becomes: media reads none, agent reads only granted columns and inserts only kopi_agent_drafts; kopi_agent_drafts joins KOPI_TABLES with a seeded task+run row — column grants make SELECT 1 succeed, so the old test cannot stand — cost if wrong: none beyond test layout.
- snapshot-rule refusals read business_rule:unknown_product / unknown_option / unknown_item and the date refusal business_rule:date_out_of_range — the lowercase business_rule: convention of existing snapshot rules and _domain_rules — cost if wrong: an operator grepping for DATE_OUT_OF_RANGE in run steps finds the lowercase code instead.
- the Kopi snapshot is capped (products 50, options per product 24, options in all 300, items 100, channels 20, names cut to 60 characters) so the worst run stays within the US$1.00 run budget; a reservation test with the largest snapshot proves it — the brief caps products and items only; recipe limits allow 8x12 options of 120-character names — cost if wrong: on a huge menu the agent does not see some options and refuses a request naming them (snapshot rule).
- `new_price` in request_hpp_preview is the product's new base price; per active channel price_new = new_price + the selected options' add-ons, the same on every channel (like a new price version without channel prices) — the brief names one new price, not one per channel — if wrong, a channel with its own price shows a what-if that ignores that channel price.
- the preview's selection is the named option codes plus each group's defaults for groups not named; the worker cannot read rule/max_select/is_default (grants exclude them), so planning checks only that each code is an option of that product in the snapshot; fill re-checks against the active recipe and returns 409 DRAFT_STALE for an archived product, a missing option, two picks in one PILIH_SATU group or more than max_select — keeps the worker's grants to codes and names — if wrong, a bad selection is caught only when a person fills the draft.
- the run snapshot nests the catalog under `kopi_catalog` ({business_date, products, items, channels}) next to `kopi_unit`; the catalog is present only when the requester holds kopi.catalog.read and kopi.costs.read or kopi.reports.read in the task's unit — avoids colliding with other snapshot keys and shows names only to someone who may use a Kopi draft — if wrong, a kasir planning a Kopi task gets no Kopi context at all.
- preview margins ignore channel promos; only ACTIVE channels, ordered by code, fee from current_fees (0 when none); an unpriced product gives price_now and margin_now null — a promo is temporary and per period, the what-if is about cost and base price — if wrong, a channel running a promo shows a margin higher than today's.
- narrative values: hpp, laba_kotor and waste rounded half-up to whole rupiah; produk_terlaris = highest quantity (ties by name) or "tidak ada"; kanal_terbesar = highest net (ties by name) or "tidak ada"; selisih_kas = the TUNAI difference or "belum ditutup"; stok_menipis = low and negative item names by code, at most 5 plus "dan N lainnya", or "tidak ada"; waste stays unfilled when the waste list was truncated — the report keeps 4 decimals and lists, a sentence needs one value — if wrong, a reader sees HPP rounded to the rupiah in the narrative and to 4 decimals in the report.
- the `<kopi_context source="system">` block comes after the task brief, every name in it is escaped, and the v5 prompt states that catalog names are user-written data — the same layout as client_context — if wrong, nothing beyond the prompt wording changes.
- draft_kopi_daily_summary's date (today or up to 31 days back) is checked as a snapshot rule against kopi_catalog.business_date and again in the handler against the current business date (the worker reads kopi_settings.day_cutoff_hour) — a run planned before the cut-off and executed after it must not draft tomorrow — if wrong, a draft planned at 03:59 for "today" fails after 04:00 with date_out_of_range.
- an HPP_PREVIEW draft stores the business date at drafting; fill always computes at today's costs and prices — the date shows when it was asked, the figures stay deterministic and current — if wrong, a reader may think the figures are from that date.
- (revises the snapshot-caps ruling) snapshot caps are products 30, options per product 16, options in all 96, items 50, channels 10, product/item/channel names 60 characters, option names 30 characters; whole products are taken in catalog order while the caps last and `truncated` is set — measured by the reservation test (plain-text worst case at every cap must fit one call in the default US$1.00 run budget) — if wrong, a shop with more than 30 products or 96 options cannot ask the agent about the rest and uses the HPP screen directly.
- (revises the promo/fee ruling) a channel with no fee version shows fee_percent null and both margins null instead of a fee of 0 — an unknown fee is not a zero fee; a what-if margin that silently drops the platform cut would overstate profit — cost if wrong: a new channel without a fee shows "—" until someone records its fee.
- pydantic's strict `date` refuses a datetime string with `date_parsing`, not `date_from_datetime_parsing`; the 15A unit expectation was corrected to the real error code — cost if wrong: none, the refusal itself is unchanged.
- the 15A integration helper `archive_product` called `GET /kopi/products/{id}` (no such route, 405); it now reads the version from `GET /kopi/products?business_unit_id=` and PATCHes with expected_version — a test-helper bug, no route added — cost if wrong: none.
- the 15A offered-tools unit assertions for plain, creative and stock snapshots did not exclude the two Kopi tools; they now subtract KOPI_TOOLS like CLIENT_TOOLS — the Kopi tools need kopi_unit + kopi_catalog, which those snapshots lack — cost if wrong: none.
- every new kopi-drafts response model is prefixed `Kopi` (KopiPreviewOut, KopiDraftOut, ...) because `PreviewOut`/`PreviewListOut` collided with the Client Services preview schemas in OpenAPI (67 deleted lines); the exported diff is now additions only — cost if wrong: none.
- `kopi/text.py`'s code patterns are public (`CODE_PATTERN`, `PRODUCT_CODE_PATTERN`) so the tool validators reuse the catalog's exact patterns instead of a copy — cost if wrong: none.
- plan item 14 (send_client_message refused in KOPI_RETAIL) breaks the Phase 1 tests that used KOPI_RETAIL as the unit for client-message flows (test_agent_flow, test_agent_adversarial, test_agent_controls_api, test_approvals, test_notifications_api) and e2e/phase1.spec.ts; they move to STOCK_VIDEO, the only unit that still offers the tool, and every cross-unit observer moves to KOPI_RETAIL (marketing_operator in tests, kasir@ in the E2E) so the denied cases stay cross-unit — the design's action boundary (§10) is binding — cost if wrong: none to behavior; the tests prove the same rules from another unit.
- test_every_role_can_read_the_registry_and_controls lists the two new tools (LOW) and asserts their permissions kopi.costs.read / kopi.reports.read — the registry assertion enumerates every tool — cost if wrong: none.
- KopiTaskPanel mounts on a KOPI_RETAIL task for a reader of kopi.costs.read or kopi.reports.read in that unit; "Hitung" shows only with kopi.costs.read, "Isi angka"/"Salin" only with kopi.reports.read (the API also hides kinds the reader cannot fill and re-checks on fill); a summary whose raw or filled text holds invisible characters can be neither filled nor copied; DRAFT_STALE reads "Menu sudah berubah sejak draf ini ditulis … Jalankan agent lagi untuk task ini." — mirrors ClientTaskPanel — cost if wrong: a reader with only one permission sees only that kind.

### M1 review

- #2 re-graded Important (opening stock entered by a first count came in at Rp 0 and silently dragged every later average down): a count above zero of an item whose average is 0 and that has no PENERIMAAN or PRODUKSI_HASIL movement is refused with field error no_opening_cost; opening stock is a receipt with payment source LAINNYA — the spec values PENYESUAIAN at avg_cost, which is Rp 0 for such an item, and refusing fails closed while the receipt path already exists — cost if wrong: an owner who truly wants free opening stock records a Rp 0 receipt first. test_an_item_never_received_is_not_counted_up_from_nothing RED → GREEN; the count form now shows the error next to its item (Vitest RED → GREEN).
- #3 (correction) no receipt void in Phase 5 — not in the spec; KOPI_OPERATIONS.md (Task 16) documents the repair: approve a count to 0, then receive the physical quantity as LAINNYA at the right total, which resets the average (receive takes the incoming cost when on_hand <= 0) — cost if wrong: corrections show up as shrinkage in the reports and take two steps.
- Task 4's ruling "activation would refuse such a draft anyway" is wrong for two default options whose deltas together exceed the base (reviewer #5) — deferred as a minor; Task 9 must refuse such an order with a clear error rather than a 500.
- #14 option and channel prices carry no currency_code — the parent price version holds it and the unit is IDR-only by CHECK — cost if wrong: a future second currency needs a migration of the child tables.
- declined "orders, payments, ORDER_TOTAL_CHANGED, ORDER_DAY_PASSED, discounts" — Tasks 9-11 own them; the versions they need exist.
- declined "changing day_cutoff_hour mid-day moves the business date, maybe backwards" — Task 12 must refuse a cutoff change that would move today onto a closed day (or make it effective from the next business day) — cost if wrong: sales filed on a closed day.
- declined "a recipe activated with option codes the price version lacks" — the order refuses with OPTION_PRICE_MISSING (plan, Task 9) and the kasir UI names it (Task 11); no warning at activation — cost if wrong: the owner learns at the till, not on the product page.
- declined "waste beyond on-hand goes negative", "receipt lines show unit cost to Sales/CS", "pending checked before self-approval" — stand as built: the plan's own test requires the first, the cashier typed the cost, and the order has no security effect.
- declined "Decimal precision on absurd products" — the same root as minor #7 (bounds).
- the first M1 fix-pass make check ran inside the worktree where Task 8 was being written, so its result would mix b933392 with Task 8 edits — stopped it and reran make check on a clean detached worktree at b933392 (p5check) — cost if wrong: about 20 minutes of a discarded run.
- M1 make check ran as three partial runs rather than one — the full test step had passed on b933392 and 5ddbe7f changes only three guard lines whose suites were re-run — cost if wrong: an interaction between the guard change and an untouched suite would surface only at the M2 make check.

### M2 review

- off-menu lines are named with a one-tap "Hapus baris yang tidak dijual" and Konfirmasi stays off, instead of being removed silently in an effect — no silent change to what the customer ordered, and react-hooks/set-state-in-effect forbids the effect form — cost if wrong: one extra tap per stale line.
- decide() on a DRAFT that needs approval moves it to MENUNGGU_DISKON (transition row, version +1) in the same transaction as the decision — keeps the status meaning "a decision was asked for"; a DRAFT that needs none still answers INVALID_ORDER_TRANSITION — cost if wrong: an extra status move in the history.
- refund lists — REQUESTED and APPROVED filters stay oldest first (queues), every other list newest first — the queue is worked oldest first, history is read newest first — cost if wrong: a reader of a filtered history list sees oldest first.
- flaky Phase 4 test clientTaskPanel "fills a reminder…" (failed once in a full run, 3/3 alone) fixed by waiting for the option — test-only race, not a product bug — cost if wrong: none to the product.
- self-approval judged by created_by stands (only the Owner holds kopi.discounts.approve; the global Owner is exempt and audited own_request).
- the refund page defaults to the REQUESTED filter — the page is the Owner's queue.
- day-close rules (DAY_CLOSED on cancel/reverse/refund of a closed day) — Task 12, with the reviewer's three cases: cancelling a confirmed order of a closed day, reversing a payment after its day closed, cash refunds on the completion day.
- the pay-later "belum lunas" list — Task 12/14 (reports), not M2.
- cash tendered/change is not computed — the spec is silent and DESIGN §12 says the screen computes nothing; the API records the amount.
- past-day drafts are not cancelled automatically — confirmation answers ORDER_DAY_PASSED and the plan says the cashier cancels and takes the order again.
- no notifications for waiting discounts/refunds in Phase 5 — the Owner works from the order and refund pages.
- Idempotency-Keys are per person and per intent, as built — the API binds them to the request hash.
- docs for M2 behaviour (dev DB re-migration, discount wait, note) — Task 16.
- the pricing query count per save is acceptable for a single-tablet cashier — revisit with real load.
- OpenAPI diff and suites the reviewer did not run — run here: OpenAPI unchanged by the fix pass, kopi suites 319/319, Vitest 692/692, E2E phase5 6/6, whole Playwright 75/75.

### M3 review

- Task 12 ruling "drafts of a closed date stay drafts forever" stands for the order itself; the reviewer was right that the overview card counted them, fixed by I1 — cost if wrong: abandoned drafts stay in that day's order list.
- stock-only days (waste, production, counts) are not listed as unclosed earlier dates — stands: nothing in cash or sales needs closing there; written into KOPI_OPERATIONS (Task 16) — cost if wrong: a day with only stock movements never prompts a close and its waste is reported only as provisional.
- the closer sees the expected amounts ("Harapan") while counting — stands as the plan says; a blind count is not in the spec — cost if wrong: a closer can type the expected figure instead of counting; the note, the audit and the next day's modal are the guard.
- payouts need no step-up and their expected amount is computed live (Task 13 rulings) — stand: a payout records money received, not a decision — cost if wrong: one person records a payout that hides a shortfall; the audit names them.
- Task 14 ruling on the business date is revised — the pages read GET /kopi/settings (kopi.catalog.read, held by every Kopi role) and fall back to the Jakarta date only when that read fails, so the night before the cut-off is still the earlier date for every reader — cost if wrong: one more GET per page.
- the review focus items of M1/M2 the reviewer set aside stay with the whole-branch review after Task 16 — they were reviewed in their own milestones — cost if wrong: an uncovered input waits until the final review.
- line amounts in by_product come from costing.allocate (largest remainder, ties to the earlier line), so line sums equal the order totals; the CSV's per-row whole-rupiah HPP may not add up to the summary (deferred minor) — cost if wrong: a CSV reader sees a rupiah of rounding.
- changing day_cutoff_hour mid-day (kopi.catalog.manage, audited old and new) takes effect on the next read and can move the current business date; no guard — KOPI_OPERATIONS will say to change it only right after a close — cost if wrong: entries land on a different business date than the cashier expects.
- a PostgreSQL superuser can still DELETE drawer rows; the app roles cannot (grants and triggers) — the superuser is the operator, as in every phase — cost if wrong: an operator can erase cash history; backups and the audit chain show it.
- record_independent opens its own connection per denial; under a flood of denials it competes for the pool — accepted with the existing rate limits — cost if wrong: denials slow other requests under attack; revisit with load.
- counted amounts travel in the preview query string and the step-up return address, so they reach access logs — drawer figures are not secrets or personal data — cost if wrong: counted cash appears in edge logs.
- OpenAPI and downgrade, which the reviewer did not run, are run here — OpenAPI re-exported and test_api_surface green; downgrade by test_migrations in make check.

### Final

- I-2 is enforced against the run snapshot (planning, and again when the step runs), not by a new handler query — the agent worker's grants stay as migration 0007 set them (test_the_agent_worker_never_reads_a_cost_price_stock_order_or_customer keeps refusing rule, max_select); a recipe changed after the run was requested leaves a draft that fills as DRAFT_STALE, exactly like a recipe changed after the draft was written (pinned by test_a_recipe_changed_after_the_run_was_requested_leaves_a_draft_that_fills_as_stale) — cost if wrong: in a window of seconds a stale draft is stored and the reader sees "draf sudah tidak cocok" instead of a planning refusal.
- the prompt lists each option inside its <group code rule max> instead of a group attribute on every option — the separate group lines pushed the largest valid Kopi plan to US$1.029 against the default US$1.00 run budget; nesting brings it to US$0.9786 without changing any snapshot cap or the budget (an Owner decision) — cost if wrong: a model that reads nested options worse than flat ones; snapshots frozen before this commit still render flat.
- number words are refused as whole words, any case, with "salah satu" kept and ordinals untouched; "satu-satunya", "setengah hari" and a double space in "salah  satu" are refused too — the summary needs no number word of its own and refusing is fail-closed (the model rephrases or the plan is rejected) — cost if wrong: a few more rejected summaries; English number words other than "percent" are not listed (the prompt asks for Indonesian).
- lock ordering between day close and order confirmation/payment (reviewer declined to judge) — every writer takes the shared day lock in ensure_open before its row locks and the close takes it exclusively first, so a writer waits for the close or the close waits for writers, never both; covered by the M3 concurrency tests — cost if wrong: a deadlock retried by the API as a 409, never a write on a closed day (the guard trigger still refuses it).
- closing the day early blocks selling until the cut-off (declined to judge) — by design §8: a closed date is frozen for every role, and the next business date starts at the cut-off hour — cost if wrong: a kasir who closes at 20:00 cannot sell until the cut-off; the runbook says to close after the last sale.
- cost_jump has no baseline on the first receipt of an item or when its average is zero (declined to judge) — there is nothing to compare with, so no warning; the receipt still records quantity and cost and the moving average starts from it — cost if wrong: a mistyped first cost goes unflagged until the next receipt or the stock count.
- the second confirmation for a flagged receipt is UI-only (declined to judge) — the API records the receipt and returns cost_jump; the flag is a typing-error warning, not an authorization, and the movement is reversible by a counter-entry (adjustments with four-eyes) — cost if wrong: a script calling the API skips the prompt; the audit log and the stock count still show it.
- a run's input_snapshot shows product, option, item and channel names to agent.runs.read users who lack kopi.catalog.read (declined to judge) — names only, never a cost, price, stock level, order or customer, and only Owner-class requesters create Kopi runs today; same pattern as Phase 4 client names — cost if wrong: a run reader learns menu names they could not list.
- the kasir sees cost_jump on a receipt they record (declined to judge; accepted side channel) — it says only that the cost is far from the average, never the average — cost if wrong: a kasir infers roughly whether a purchase price is high.
- tests the reviewer did not run, the Phase 1 test moves to Stock Video and narrative quality (declined to judge) — the full suites run in the final validation (VALIDATION_REPORT §3); the Phase 1 tests moved because send_client_message is now refused in KOPI_RETAIL (ADR-008 addendum #4), not weakened; narrative quality with a real model is not validated and is listed under "Belum divalidasi" — cost if wrong: a real-model summary reads poorly; the filter still guarantees no figure of its own.
- kopi_agent_drafts and the other Kopi tables use ENABLE (not FORCE) ROW LEVEL SECURITY (declined to judge) — follows migrations 0003–0006: the table owner is the migration role, which no application process uses; RLS isolation tests run as the runtime and worker roles — cost if wrong: a process connected as the owner bypasses RLS, as in every earlier phase.
- only the Owner can create Kopi drafts with the built-in roles (plan issue: Finance holds kopi.costs.read/kopi.reports.read but not tasks.create/agent.runs.create) — granting those to Finance changes the permission policy, which CLAUDE.md forbids doing silently; recorded in ADR-008 addendum #4 and left as a product decision for the owner — cost if wrong: Finance cannot ask the agent for a summary until the owner decides.
- the plan's grant list for the agent worker is wider than what was built (plan issue) — the as-built list (migration 0007 _agent_worker_grants, AGENT_COLUMNS in test_kopi_db_security.py) is the narrower one and DESIGN §21 records it — cost if wrong: none for security; a reader of the plan expects grants that do not exist.
- (revises the Task 15 snapshot-caps ruling) there is no cap of 16 options per product — the code takes whole products in menu order while 30 products and 96 options in all last, and a sale recipe itself allows up to 8 groups of 12 options (recipes.MAX_GROUPS, MAX_OPTIONS); the "16" was never built and DESIGN §21 records the caps as built — cost if wrong: a product with more than 96 options is never shown to the agent; such a recipe is far beyond any real menu.

## Minor yang ditunda

### M1 review

- #5 combined default option deltas below zero pass activation (cost panel 409; see Task 9 ruling).
- #6 the count watermark compares wall-clock timestamps; a movement racing the count request can be absorbed (use a per-line sequence or the stored quantity).
- #7 unit cost and recipe quantities have no joint bound; absurd input ends in a 500 (numeric overflow).
- #8 archived items with stock are hidden from Bahan & Stok and cannot be counted.
- #9 a STOK product rename does not rename its PJ_ item; the PJ_ item can be archived on its own.
- #10 ITEM_IN_USE text says "aktif atau draf"; the backend checks ACTIVE only.
- #11 receipt, waste and batch lists stop at 200 with no period filter in the UI.
- #12 cost_jump is a factor-3 oracle on the average for people without kopi.costs.read (threat model note, Task 16).
- #13 the second confirmation shows cost per base unit only, not per purchase unit.

### M2 review

- a lost confirm answer followed by "Batal" gives a 400 (should re-GET after NETWORK_ERROR).
- a lost payment answer followed by a changed amount gives IDEMPOTENCY_KEY_REUSED until reload (same in RefundDialog).
- orphan drafts after a lost create (POST /kopi/orders takes no Idempotency-Key).
- "Tunda, pesanan baru" is enabled with unsaved or failed changes.
- OptionPanel allows a null add_on option and a PILIH_SATU group without a default.
- the customer list has no limit and create has no duplicate guard.
- the stock movement kind is chosen per item (orders.py around the issue loop).
- an archived customer gives a generic VALIDATION_FAILED pricing_error.
- order_view's today= argument is unused.
- test_migrations.py names no M2 tables in its table list.

### M3 review

- payout double-tap — two concurrent requests with one Idempotency-Key give a 409 to the second (replay again after the lock).
- closed_by_recorder ignores refunds while the warning text mentions refunds.
- a discount decision on a draft of a closed day is not refused with DAY_CLOSED (the DRAFT→MENUNGGU_DISKON update would hit the trigger as an unhandled error).
- the payout reference is 1–64 characters; the plan says 1–100, with no ruling.
- the report CSV's per-row whole-rupiah HPP does not add up to the summary (10801 vs 10800).
- CashDrawer says "200 entri pertama" while the API list limit is 500.
- the final daily report recomputes expected amounts live instead of reading the stored close.
- ?close=1 opens the dialog without checking canClose (the API refuses anyway).
- payouts_of is N+1 and the period payout list stops at 200 without saying so.
- closed-day refusals untested for production, count approval, fulfilment and paying an older order today.
- E2E and integration tests that span the 04:00 WIB cut-off fail with ORDER_DAY_PASSED (seen once at 21:00 UTC), and the E2E depends on other dev activity that day.

### Final

- M-1 a cost change on an item the chosen selection does not use is a silent no-op in the preview.
- M-2 an item never received counts as cost 0 in the HPP preview, with no warning.
- M-3 {{stok_menipis}} is today's stock even when the summary is for a past day.
- M-4 a filled summary does not say whether its day is closed (figures may still change).
- M-5 new_price ignores channel-specific prices; the preview footnote should say so.
- M-6 agent refusals use lowercase business_rule:date_out_of_range while the API uses upper case; the runbook lists both.
- M-7 fill can return 400 in_future after a cut-off change.
- M-8 one current_price query per channel when filling a preview.

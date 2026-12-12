# Phase 1 — Integrated Office Core Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.
> Eksekusi yang dipakai: **native** (satu sesi), lalu satu reviewer independen untuk seluruh branch.
> **Status (2026-12-11):** semua task selesai. Nama file tes *as-built* berbeda dari daftar di bawah; pemetaan dan
> hasil uji nyata ada di `VALIDATION_REPORT.md`, perbedaan desain di `DESIGN.md` §15.

**Goal:** Owner dapat membuat task, melihat rencana agent, menyetujui/menolak tindakan, memantau run, dan
mengaudit hasilnya — dengan Claude hanya sebagai pengusul dan backend sebagai satu-satunya otoritas.

**Architecture:** Plan-then-execute (ADR-008). API membuat run + job di satu transaksi; worker mengklaim job
dari PostgreSQL (ADR-009), memanggil provider model untuk rencana, memvalidasi usulan tool terhadap
allowlist/permission/skema, membuat approval terikat hash (ADR-010), lalu executor deterministik menjalankan
langkah. Budget di-reservasi di ledger sebelum setiap panggilan model (ADR-011).

**Tech Stack:** FastAPI, SQLAlchemy 2.1 async, Alembic, PostgreSQL 18 (RLS), Redis 8, SDK `anthropic`
2.20, Next.js 16 / React 19, Vitest, Playwright.

**Spec:** `docs/phase-1/DESIGN.md` (+ ADR-008…011)

## Global Constraints

- Semua aturan `CLAUDE.md` (keamanan 1–12, engineering, definition of done) berlaku untuk setiap task.
- Kunci Anthropic hanya dibaca oleh worker dari secret file `anthropic_api_key`; tidak ada di API, bundle,
  log, prompt, error, Git.
- Uang: `NUMERIC(20,8)` USD + `Decimal` di Python; tidak ada float untuk biaya.
- Model: `claude-opus-5-5`, effort `medium`, thinking adaptive, `max_tokens` 8000, timeout 120 s,
  `fallbacks="default"` + beta `server-side-fallback-2026-07-01`, `tool_choice` auto, tool `strict: true`.
- Batas agent `orchestrator`: max_turns 3 (panggilan model), max_tool_calls 8, max_runtime 300 s.
- Budget: `AGENT_DAILY_BUDGET_USD=5.00`, `AGENT_RUN_BUDGET_USD=1.00`, hari WIB (offset 420 menit),
  `AGENT_RUNS_PER_USER_PER_HOUR=20`, TTL approval 86 400 s.
- Job: max_attempts 3, lease 300 s, backoff `min(60, 2^n) × U(0.5, 1.5)` s; breaker 5 kegagalan / 60 s.
- Setiap route baru bergantung pada principal; `api/openapi.v1.json` diregenerasi.
- Setiap tabel ber-`business_unit_id` punya RLS kecuali `agent_jobs` (pengecualian eksplisit) dan tabel
  identitas/audit Phase 0.
- Teks UI dalam Bahasa Indonesia; pesan error API memakai kontrak `{code, message, request_id}`.

## Review Focus

1. Run dibatalkan bersamaan dengan approve → approve 409 atau eksekusi melihat CANCELLED; tidak ada langkah
   yang berjalan (test di Task 5).
2. User peminta kehilangan role setelah approval → langkah ditolak saat eksekusi, run FAILED
   `REQUESTER_NOT_AUTHORIZED` (Task 5).
3. Worker mati setelah panggilan model sebelum commit → percobaan berikut tetap dibatasi ledger
   (`max_turns`), reservasi basi diselesaikan sweeper (Task 4/5).
4. Task ditutup (CANCELLED/COMPLETED) saat run aktif → run aktif ikut CANCELLED (Task 4).
5. Argumen tool berisi karakter kontrol/bidi atau melebihi batas → rencana ditolak, tidak ada efek (Task 3).

---

### Task 1: Policy, konfigurasi, migrasi `0002_agents`, ORM

**Files:** `backend/app/domains/identity/policy.py`, `principal.py`, `backend/app/core/config.py`,
`backend/migrations/versions/0002_agents.py`, `backend/app/infrastructure/models.py`,
`backend/tests/conftest.py`, tests `unit/test_policy.py`, `unit/test_config.py`,
`integration/test_db_security.py`, `integration/test_migrations.py`, `integration/test_rls_coverage.py`.

**Interfaces — Produces:** `Permission.{TASKS_UPDATE, AGENTS_READ, AGENT_RUNS_READ, AGENT_RUNS_CREATE,
APPROVALS_READ, APPROVALS_DECIDE, APPROVALS_DECIDE_HIGH, AGENTS_MANAGE, AGENT_USAGE_READ,
SOCIAL_POSTS_PUBLISH, CLIENT_MESSAGES_SEND}`; `units_with(grants, active_units, permission)`;
`BaseAppSettings` (agent settings), `Settings(BaseAppSettings)`, `WorkerSettings(BaseAppSettings)` dengan
`anthropic_api_key`; ORM `AgentDefinition, AgentControl, AgentRun, AgentEvent, ToolExecution, Approval,
Notification, ModelUsageLedger, AgentJob, WorkerHeartbeat`; SQL `app.current_user_id()`,
`app.model_usage_total(timestamptz, timestamptz)`.

- [x] Test: matriks role→permission baru (operator punya `agent_runs.create`, finance tidak; marketing punya
  `social_posts.publish`, sales_cs punya `client_messages.send`; `approvals.decide_high` hanya Owner/Admin).
- [x] Test: `WorkerSettings` dengan provider `anthropic` tanpa kunci → masalah konfigurasi; provider
  `scripted` di production → masalah; `agent_run_budget_usd > agent_daily_budget_usd` → masalah.
- [x] Test: setiap tabel `app` ber-kolom `business_unit_id` memiliki RLS aktif, kecuali
  `{audit_logs, user_roles, agent_jobs}`; notifikasi orang lain tidak terlihat walau unit sama.
- [x] Test: role runtime tidak bisa `UPDATE agent_definitions SET allowed_tools`, `DELETE approvals`,
  `UPDATE agent_events`, `UPDATE model_usage_ledger SET business_unit_id`, `UPDATE approvals SET payload`.
- [x] Implementasi lalu jalankan `pytest tests/unit/test_policy.py tests/unit/test_config.py
  tests/integration/test_db_security.py tests/integration/test_migrations.py tests/integration/test_rls_coverage.py`.

### Task 2: Registry agent, tool, prompt, pricing, provider

**Files:** `backend/app/domains/agents/{registry,tools,prompts,pricing,canonical}.py`,
`backend/app/domains/agents/providers/{base,scripted,anthropic}.py`, CLI `sync-agents`, tests
`unit/test_agent_tools.py`, `unit/test_prompts.py`, `unit/test_pricing.py`, `unit/test_providers.py`.

**Interfaces — Produces:** `AGENTS["orchestrator"]: AgentDefinition`; `TOOLS[name]: ToolDefinition`
(`risk`, `requires_approval`, `permission`, `args_model`, `input_schema`, `handler`);
`canonical_json(obj) -> str`, `payload_hash(obj) -> str`; `build_plan_request(snapshot) -> PlanRequest`;
`ModelProvider.plan(PlanRequest) -> PlanResponse`; `ProviderError(code, transient)`;
`estimate_reservation(request, settings) -> Decimal`; `cost_of(usage, model_id) -> Decimal`.

- [x] Test: skema tool `strict` tanpa `maxLength/minimum`; `additionalProperties: false` di semua objek;
  Pydantic menolak argumen ekstra, `business_unit_id`, karakter bidi, caption > 2200.
- [x] Test: brief dengan `</task_brief>` dan `<system>` ter-escape; prompt berversi dan hash stabil.
- [x] Test: reservasi = batas atas harga utama/fallback; usage aktual Opus 5.5 → biaya Decimal tepat.
- [x] Test: `AnthropicProvider` dengan transport `httpx2.MockTransport`: request memuat model, effort,
  thinking adaptive, beta fallback, `strict`; 429/529/timeout → `ProviderError(transient=True)`; 400/401 →
  permanen; `refusal` dan `max_tokens` dipetakan; kunci tidak muncul di pesan error/log.

### Task 3: Antrean job, budget ledger, event

**Files:** `backend/app/domains/agents/{jobs,budget,events}.py`, tests `integration/test_agent_jobs.py`,
`integration/test_agent_budget.py`.

**Interfaces — Produces:** `JobQueue.enqueue(session, run_id, bu_id, kind)`, `claim(worker_id) -> ClaimedJob|None`,
`complete`, `retry(transient)`, `dead`; `BudgetService.reserve(...) -> ReservationId` (raises
`BudgetExceeded`), `settle`, `run_spend`, `day_spend`; `record_event(session, run, type, trust, payload)`.

- [x] Test: dua worker bersamaan tidak mengklaim job yang sama; lease habis → bisa diklaim ulang;
  `max_attempts` → DEAD; backoff dalam rentang jitter.
- [x] Test: reservasi ditolak saat total hari ini + reservasi > budget; reservasi run kedua ditolak saat
  total run > $1; settle menurunkan total ke biaya aktual; hari dihitung di WIB.

### Task 4: Task engine & layanan run (API)

**Files:** `backend/app/domains/tasks/service.py` (update + transisi), `backend/app/domains/agents/runs.py`,
`backend/app/api/v1/{tasks,agent_runs}.py`, schemas, tests `integration/test_task_update.py`,
`integration/test_agent_runs_api.py`.

- [x] Test: PATCH dengan versi basi → 409; transisi terlarang (COMPLETED→DRAFT) → 400; task di unit lain → 404;
  user tanpa `tasks.update` → 403; task CANCELLED membatalkan run aktif.
- [x] Test: POST run tanpa `Idempotency-Key` → 400; key sama + body sama → run sama; key sama + body beda → 409;
  user lain dengan key sama → run berbeda; run kedua untuk task yang sama saat run aktif → 409;
  budget habis → 409 `BUDGET_EXHAUSTED`; kill switch → 409 `AGENTS_PAUSED`; finance → 403.

### Task 5: Planner, executor, approval, notifikasi, sweeper, worker

**Files:** `backend/app/domains/agents/{planner,executor,approvals,notifications,controls,sweeper,activity,usage}.py`,
`backend/app/worker.py`, `backend/app/api/v1/{approvals,agents,notifications,office}.py`, tests
`integration/test_agent_flow.py`, `integration/test_agent_adversarial.py`, `integration/test_approvals.py`.

- [x] Test (alur): PLAN_ONLY → COMPLETED dengan langkah PROPOSED, tanpa efek; PLAN_AND_EXECUTE dengan langkah
  MEDIUM+HIGH → WAITING_APPROVAL → approve MEDIUM (operator) + HIGH (Owner, step-up) → executor membuat subtask
  dan output simulasi → COMPLETED; audit berantai valid; notifikasi untuk pemutus dan peminta.
- [x] Test (adversarial): tool tak dikenal, tool terlarang (`run_sql`), argumen ekstra `business_unit_id`,
  9 usulan, teks bidi, tool yang tidak boleh untuk peminta → run FAILED `PLAN_REJECTED_BY_POLICY`, tidak
  ada task baru, audit `agent.tool.denied`.
- [x] Test (approval): hash salah → 409; keputusan ganda → 409; HIGH tanpa step-up → 401 `STEP_UP_REQUIRED`;
  HIGH oleh Admin untuk run miliknya → 403; operator unit lain → 404; kedaluwarsa → EXPIRED; reject →
  run REJECTED dan approval lain CANCELLED; role peminta dicabut sebelum eksekusi → FAILED.
- [x] Test (kontrol): kill switch → run FAILED tanpa panggilan model; agent disabled → idem; enable butuh
  step-up; budget habis → FAILED `BUDGET_EXCEEDED` tanpa panggilan model; error transien → retry lalu sukses;
  permanen → FAILED; refusal → `MODEL_REFUSED`.

### Task 6: Worker runtime, compose, CI

**Files:** `backend/app/worker.py`, `docker-compose.yml`, `docker-compose.anthropic.yml`, `Makefile`,
`.github/workflows/ci.yml`, `scripts/` (secret lokal tidak membuat kunci Anthropic), `api/openapi.v1.json`.

- [x] Worker: SIGTERM berhenti setelah job berjalan selesai; heartbeat; healthcheck file.
- [x] Compose: service `worker` (jaringan `data`, provider `scripted`); override menambah egress + secret
  `anthropic_api_key` hanya ke worker. `make up` lalu `make e2e` lulus.

### Task 7: Frontend

**Files:** `frontend/src/lib/{api,types,nav,permissions,hooks}.ts`, `frontend/src/components/{office,agents,
approvals,notifications,tasks}/…`, pages `/agents`, `/agents/runs/[id]`, `/approvals`, `/notifications`,
`/tasks/[id]`, tests `frontend/tests/*.test.tsx`, `frontend/e2e/phase1.spec.ts`.

- [x] Vitest: status agent diturunkan dari data (bukan acak); payload approval dirender sebagai teks;
  approve mengirim `payload_hash`; nav menampilkan modul Phase 1 sebagai aktif.
- [x] E2E: Owner membuat task → jalankan agent (PLAN_AND_EXECUTE) → lihat rencana → approve (step-up) →
  run COMPLETED → audit memuat `approval.approve` dan `agent.tool.executed`.

### Task 8: Dokumentasi & validasi

**Files:** `security/THREAT_MODEL_PHASE1.md`, `security/PHASE1_EVIDENCE.md`,
`docs/runbooks/AGENT_OPERATIONS.md`, `docs/phase-1/VALIDATION_REPORT.md`, `README.md`, `CLAUDE.md` (peta repo).

- [x] `make check` dan `make e2e` dijalankan; hasil nyata dicatat (tidak ada klaim tanpa eksekusi).

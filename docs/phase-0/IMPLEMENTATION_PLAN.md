# Phase 0 — Foundation & Security Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (dieksekusi native di sesi ini;
> frontend dikerjakan paralel oleh satu subagent karena kontrak API sudah dikunci di DESIGN §10).
> Langkah memakai checkbox (`- [ ]`).

**Goal:** Fondasi keamanan yang dapat dijalankan lokal (Docker) dan lulus uji otomatis sebelum AI agent dibangun.

**Architecture:** Modular monolith FastAPI (BFF + sesi server-side + OIDC) di belakang Next.js same-origin;
PostgreSQL dengan RLS per business unit dan audit append-only berantai HMAC; Redis untuk state OIDC & rate limit.

**Tech Stack:** Python 3.13, FastAPI 0.167, SQLAlchemy 2.1 (asyncpg), Alembic 1.20, Pydantic 2.14,
PyJWT 2.15, redis-py 8.2, structlog 26; Next.js 16.5 / React 19.3 / TS 6.0 / Tailwind 4.3; PostgreSQL 18.7,
Redis 8.12; Docker Compose; pytest 9 / Vitest 5 / Playwright 1.66.

**Spec:** `docs/phase-0/DESIGN.md` (+ `docs/architecture/ARCHITECTURE_REVIEW.md`).

## Global Constraints

- API base path `/api/v1`; error shape `{code, message, request_id, field_errors?}`.
- Cookie sesi `__Host-session` (Secure, HttpOnly, SameSite=Lax, Path=/); cookie transaksi `__Host-oidc_tx`.
- Idle timeout 30 menit, absolute 12 jam, touch maksimal tiap 60 detik, step-up 15 menit.
- Rate limit login/callback 20/menit/IP (fail closed); API umum 600/menit/IP (fail open + log).
- Role DB: `kbt_migrator` (pemilik schema `app`), `kbt_app` (runtime, NOBYPASSRLS); nama role runtime
  dapat dikonfigurasi lewat `DB_RUNTIME_ROLE` untuk test.
- Semua uang/waktu: UTC; tidak ada secret di Git/frontend/log/error.
- Image: `postgres:18.7-alpine`, `redis:8.12.2-alpine`, `python:3.13.18-slim`, `node:24.24.0-alpine`.

## Review Focus

1. `return_to` varian open redirect (`//evil.com`, `/\evil.com`, `https://evil.com`, karakter kontrol, >512) → `/`. Tes: Task 8.
2. Penulisan audit bersamaan (paralel) → rantai tetap valid. Tes: Task 7.
3. Undangan dengan `email_verified=false`, issuer berbeda, atau email beda huruf besar/kecil. Tes: Task 8.
4. NUL/karakter kontrol & field terlalu panjang di input task → 400, bukan 500. Tes: Task 10.
5. Cookie sesi rusak/terlalu panjang dan UUID path tidak valid → 401/400, bukan 500. Tes: Task 8 & 10.

---

### Task 1: Repo & tooling backend
**Files:** `.gitignore`, `.editorconfig`, `.env.example`, `backend/pyproject.toml`, `backend/uv.lock`, `backend/.python-version`
- [ ] `uv init`-style project; dependensi runtime + dev (pytest, pytest-asyncio, respx, ruff, mypy, bandit, pip-audit).
- [ ] Konfigurasi ruff (lint+format), mypy strict untuk `app/`, pytest (`asyncio_mode=auto`).
- [ ] Verifikasi: `uv sync && uv run ruff check && uv run mypy app` lulus pada paket kosong.

### Task 2: Config, secret, logging, error, middleware
**Files:** `app/core/{config,secrets,logging,errors,middleware,clock,request_context}.py`; tes `tests/unit/test_config.py`, `test_redaction.py`
**Produces:** `Settings` (pydantic-settings, `secrets_dir` dari `KBT_SECRETS_DIR`), `Settings.validate_for_environment()`, `AppError` + subclass per kode error, `redact(obj)`, `configure_logging(settings)`.
- [ ] Tes: produksi menolak http base URL, issuer localhost/`dev-idp`, DSN tanpa TLS, `redis://`, placeholder (`changeme`, `managed-secret-reference`), kunci audit < 32 byte, `ALLOWED_HOSTS=*`, docs aktif.
- [ ] Tes: redaksi kunci (`authorization`, `cookie`, `password`, `token`, `secret`, `code_verifier` …) dan pola nilai (JWT, `Bearer x`, `sk-ant-…`), rekursif dalam dict/list.
- [ ] Implementasi, jalankan tes sampai lulus.

### Task 3: Migrasi & lapisan DB
**Files:** `alembic.ini`, `migrations/env.py`, `migrations/versions/0001_foundation.py`, `app/infrastructure/{db,models}.py`, `tests/conftest.py`, `tests/integration/{test_db_privileges,test_rls}.py`
**Produces:** `Database(settings)` dengan `session(context: RlsContext | None)`; hook `after_begin` men-set `app.business_unit_ids` & `app.user_id`.
- [ ] Fixture sesi-test: buat DB acak + role test via superuser, `alembic upgrade head` sebagai migrator.
- [ ] Tes privilege: runtime tidak bisa DDL, `UPDATE/DELETE/TRUNCATE audit_logs`, `DELETE users`, `INSERT business_units`, `SET row_security=off` lolos filter; atribut role (`NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB`).
- [ ] Tes RLS: tanpa konteks → 0 baris; konteks unit A tidak melihat/menyisipkan unit B; nilai setting rusak → error (fail closed).
- [ ] Tes integritas: grant GLOBAL dengan BU → CHECK gagal; duplikat grant GLOBAL → unique gagal; parent task lintas unit → FK gagal.

### Task 4: Kebijakan otorisasi & Principal
**Files:** `app/domains/identity/{policy,principal}.py`, `app/cli.py` (`sync-rbac`), `tests/unit/test_policy.py`
**Produces:** `Permission`, `RoleCode`, `ROLE_DEFINITIONS`, `Principal.has_global(p)`, `Principal.business_units_with(p) -> frozenset[UUID]`, `Principal.visible_business_units`.
- [ ] Tes: tabel DESIGN §7 persis; permission GLOBAL tidak efektif dari grant BU; grant GLOBAL meluas ke semua unit aktif; grant role MFA diabaikan pada sesi non-MFA; default deny.
- [ ] `sync-rbac` meng-upsert cermin DB; readiness gagal bila cermin berbeda dari kode.

### Task 5: Audit log
**Files:** `app/domains/audit/{service,verify}.py`, `tests/integration/test_audit.py`
**Produces:** `AuditEvent` dataclass, `AuditWriter.record_in(session, event)`, `AuditWriter.record_independent(event)`, `verify_chain(db) -> VerifyResult`.
- [ ] Tes: rantai valid setelah N event; 20 penulisan paralel → valid; manipulasi (superuser nonaktifkan trigger, ubah 1 kolom) → terdeteksi pada `seq` tepat, lalu dipulihkan; rotasi kunci (`k2,k1`) tetap memverifikasi entri lama; metadata diredaksi.

### Task 6: OIDC, login, sesi
**Files:** `app/domains/identity/{oidc,sessions,login}.py`, `app/api/v1/auth.py`, `app/api/deps.py`, `tests/support/fake_oidc.py`, `tests/integration/test_auth_flow.py`, `test_sessions.py`, `tests/unit/test_return_to.py`
**Produces:** `OidcClient(settings, http)`, `SessionService`, `get_principal` dependency, `login_as(client, user, mfa=True)` test helper.
- [ ] Tes positif: login penuh → cookie `__Host-session` dengan atribut benar; `/me` benar; logout mencabut sesi.
- [ ] Tes negatif ID token: signature kunci lain, `alg=none`, HS256, `aud`/`iss` salah, kedaluwarsa, `nonce` salah, `sub` hilang; PKCE verifier salah; state hilang/dipakai ulang; cookie tx tidak cocok; `iss` callback salah.
- [ ] Tes kebijakan: user tak dikenal ditolak; SUSPENDED ditolak; Owner tanpa MFA ditolak; undangan diikat hanya jika `email_verified`; issuer berbeda tidak diikat.
- [ ] Tes sesi: idle & absolute expiry (clock injeksi), rotasi saat login ulang, revoke one/others, cookie rusak/panjang → 401.

### Task 7: CSRF & rate limit
**Files:** `app/core/{csrf,ratelimit}.py`, `tests/integration/test_csrf.py`, `test_rate_limit.py`
- [ ] Tes CSRF: POST tanpa Origin, Origin asing, `Sec-Fetch-Site: cross-site`, token salah/hilang → 403 `CSRF_FAILED`; benar → lolos.
- [ ] Tes rate limit: login ke-21 dalam satu menit → 429 + `Retry-After`; Redis mati → login 503, API umum tetap jalan.

### Task 8: Endpoint bisnis & isolasi unit
**Files:** `app/domains/{business_units,tasks}/service.py`, `app/api/v1/{me,business_units,office,tasks}.py`, `tests/integration/test_bu_isolation.py`
- [ ] Tes: operator STOCK tidak melihat task KOPI di list (dengan/ tanpa filter), GET by id → 404, POST ke KOPI → 403 `SCOPE_DENIED`, filter BU terlarang → 403; Owner melihat semua; mass assignment (`status`, `requested_by`) → 400; NUL/kontrol/terlalu panjang → 400; UUID rusak → 400.

### Task 9: Manajemen sesi, user, role (step-up & anti-eskalasi)
**Files:** `app/domains/identity/admin.py`, `app/api/v1/{sessions,users,roles}.py`, `tests/integration/test_users_roles.py`
- [ ] Tes: admin tidak bisa grant `owner`/`administrator`; tidak bisa mengubah role sendiri; tidak bisa revoke/suspend Owner terakhir; grant role mencabut sesi target (sesi lama → 401); step-up kedaluwarsa → 401 `STEP_UP_REQUIRED`; suspend → sesi target mati.

### Task 10: Audit read, inventory, kontrak, header, error
**Files:** `app/api/v1/audit.py`, `app/main.py`, `tests/integration/{test_route_inventory,test_openapi_contract,test_security_headers,test_errors}.py`, `api/openapi.v1.json`
- [ ] Tes: setiap route non-allowlist butuh principal; OpenAPI tergenerate = file ter-commit; header keamanan & `Cache-Control: no-store`; 500 tidak membocorkan stack/secret; body > 1 MiB → 413; preflight CORS tidak mendapat `Access-Control-Allow-Origin`; docs nonaktif di produksi.

### Task 11: Dev IdP
**Files:** `tools/dev-idp/{pyproject.toml,uv.lock,dev_idp/app.py,users.json,Dockerfile,tests/test_dev_idp.py}`
- [ ] Tes: menolak start bila `APP_ENV` bukan local/test; `redirect_uri` tidak terdaftar ditolak; PKCE S256 wajib; code sekali pakai; klaim `amr` mengikuti pilihan MFA.

### Task 12: Docker & lingkungan lokal
**Files:** `backend/Dockerfile`, `docker-compose.yml`, `infra/postgres/initdb/10-roles.sh`, `infra/redis/start.sh`, `scripts/dev-secrets.sh`, `Makefile`
- [ ] `make up` → semua service healthy; container non-root, read-only, `cap_drop: ALL`, `no-new-privileges`; hanya port 127.0.0.1 yang dipublikasi.

### Task 13: Frontend (subagent) + E2E
- [ ] Frontend sesuai DESIGN §11 (lint, typecheck, unit, build, canary, docker build).
- [ ] E2E Playwright terhadap stack Compose: login MFA, task, audit, isolasi, logout, MFA-required, outsider.

### Task 14: CI, dokumentasi, validasi
**Files:** `.github/workflows/ci.yml`, `.github/dependabot.yml`, `.gitleaks.toml`, `adr/ADR-002..006`, `security/THREAT_MODEL_PHASE0.md`, `security/PHASE0_EVIDENCE.md`, `docs/runbooks/*`, `README.md`, `CLAUDE.md`, `docs/phase-0/VALIDATION_REPORT.md`
- [ ] Jalankan semua gate lokal (lint, type, test, scan, compose, e2e, backup/restore drill) dan catat hasil apa adanya.

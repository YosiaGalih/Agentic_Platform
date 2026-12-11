# Security Checklist — bukti Phase 0

- **Tanggal:** 2026-12-11 · **Sumber:** `security/SECURITY_CHECKLIST.md` (item disalin apa adanya)
- **Aturan penandaan:** checklist hanya boleh dicentang bila buktinya ada. Status yang dipakai:
  - **Selesai** — ada bukti otomatis atau pemeriksaan yang tercatat;
  - **Sebagian** — sebagian item terbukti, sisanya disebut;
  - **Belum** — termasuk lingkup Phase 0 atau go-live tetapi belum dikerjakan;
  - **Fase berikutnya** — fiturnya belum ada di Phase 0, sehingga belum bisa diuji.
- Bukti rinci (perintah dan output): `docs/phase-0/VALIDATION_REPORT.md`. Ancaman dan sisa risiko:
  `security/THREAT_MODEL_PHASE0.md`.
- **CI:** pipeline lulus di runner GitHub pada PR #7 (`claude/vibrant-wozniak-5rf6hg` → `main`, run `48737127359`).
  Sebelumnya pipeline yang sama juga lulus lewat PR Dependabot berbasis `a3c1142` (VALIDATION_REPORT §1).
- CI **belum menjadi gate wajib**: `main` belum menjadi branch default dan belum diproteksi.
- "Selesai" di bawah berarti lulus lokal; untuk tes otomatis, lulus juga di CI.

## Identity and access

| Item | Status | Bukti / catatan |
|---|---|---|
| OIDC authentication configured; MFA required for Owner/Admin. | Sebagian | Code + PKCE + state + nonce dan MFA wajib untuk Owner/Admin teruji (`test_auth_flow.py`, `test_oidc_validation.py`, E2E MFA). Dijalankan terhadap dev IdP dan IdP palsu; **IdP produksi belum dipilih**. |
| Secure, HttpOnly, SameSite session cookies; CSRF defense tested. | Selesai | `test_successful_login_sets_a_hardened_session_cookie`, E2E atribut cookie, `test_csrf*`, E2E CSRF dari origin lain di site yang sama (terbukti tidak vakum). |
| Session expiry, rotation, revocation, and sign-out verified. | Selesai | `test_sessions.py` (idle, absolut, logout, revoke sendiri/lainnya), `test_login_rotates_the_previous_session`, pencabutan saat suspend/ganti role (`test_admin.py`). |
| RBAC + ABAC enforced server-side on every endpoint and agent tool. | Sebagian | Endpoint: `test_route_inventory.py`, `test_policy.py`, `test_admin.py`, `test_business_unit_isolation.py`. Agent tool belum ada (Phase 1). |
| Business-unit boundaries tested for cross-unit IDOR. | Selesai | `test_business_unit_isolation.py`, tes RLS di `test_db_security.py`, E2E operator Stock vs task KOPI. |
| Privileged actions require step-up authentication where appropriate. | Selesai | `test_changes_require_recent_mfa`, `test_step_up_forces_reauthentication`. |
| Default-deny policy; no shared admin credentials for agents/workers. | Sebagian | Default deny: `test_policy.py`, `test_users_without_unit_roles_have_no_task_access`. Role DB runtime dan migrator dipisah. Agent/worker belum ada. |

## Claude API and agent security

| Item | Status | Bukti / catatan |
|---|---|---|
| Anthropic API key is in server-side secret manager only. | Fase berikutnya | Belum ada key. Persiapan: `make bundle-check` membangun frontend dengan canary `ANTHROPIC_API_KEY` dan membuktikan nilainya tidak masuk bundle. |
| Model aliases and prompt versions are configuration-controlled and reviewed. | Fase berikutnya | — |
| Agent tool registry is allowlisted; no generic shell, SQL, filesystem, or arbitrary URL tool. | Fase berikutnya | — |
| Tool input uses strict schema validation plus domain validation. | Fase berikutnya | Pola sudah ada untuk endpoint (`extra="forbid"` + validasi service). |
| Tool authorization is checked at execution time, not inferred from model output. | Fase berikutnya | — |
| Prompt injection tests cover briefs, uploads, knowledge docs, web content, and tool results. | Fase berikutnya | — |
| External/retrieved content is treated as untrusted data. | Fase berikutnya | — |
| Max turns, tool calls, runtime, token/cost budget, and concurrency are enforced. | Fase berikutnya | — |
| Agent delegation depth and loops are bounded. | Fase berikutnya | — |
| Kill switch tested for individual agent, tool family, integration, and all AI runs. | Fase berikutnya | — |
| Sensitive data and secrets are excluded/redacted from prompts and telemetry. | Fase berikutnya | Redaksi log sudah ada dan teruji (`test_logging_redaction.py`); prompt belum ada. |

## Human approval and external actions

| Item | Status | Bukti / catatan |
|---|---|---|
| Publishing and scheduling require approval by default. | Fase berikutnya | Phase 0 tidak punya aksi eksternal. Task baru selalu berstatus draf (`test_created_task_is_a_draft_owned_by_the_caller`). |
| Marketplace submissions require approval by default. | Fase berikutnya | — |
| Paid ads/spend changes require approval and configured caps. | Fase berikutnya | — |
| Refunds, payments, discounts, finance posting, deletion, and credential changes require approval. | Fase berikutnya | Perubahan role/user Phase 0 dilindungi step-up + anti-eskalasi, belum approval dua orang. |
| Approval binds to exact payload hash, target account, amount, and expiry. | Fase berikutnya | — |
| Payload changes invalidate earlier approval. | Fase berikutnya | — |
| Duplicate requests are blocked by idempotency controls. | Fase berikutnya | Belum ada idempotency key; grant ganda ditolak oleh constraint (`test_duplicate_grant_conflicts`). |

## Application and API

| Item | Status | Bukti / catatan |
|---|---|---|
| HTTPS enforced; HSTS configured in production. | Sebagian | Validasi konfigurasi menolak base URL/issuer non-https di staging/produksi (`test_hardened_environment_rejects_unsafe_values`). HSTS hanya di lingkungan hardened (`test_hsts_only_in_hardened_environments`). **Terminasi TLS belum ada** (lokal HTTP). |
| Strict CORS allowlist and CSP configured. | Selesai | Tanpa CORS sama sekali (`test_no_cors_for_foreign_origins`). CSP nonce + `frame-ancestors 'none'` teruji E2E melalui edge. |
| CSRF, XSS, injection, SSRF, IDOR, and mass-assignment tests executed. | Sebagian | CSRF, IDOR, mass assignment: selesai. XSS: CSP diuji E2E (skrip inline tanpa nonce diblokir); belum ada tes payload XSS per komponen. Injection: tes privilege DB + bandit, tanpa fuzzing. SSRF: belum relevan (tidak ada fetch URL dari input user). |
| Parameterized SQL/ORM only; no string-concatenated SQL from model output. | Selesai | ORM/bound parameter; bandit lulus; belum ada output model. |
| Rate limits for login, API, upload, agent runs, and webhooks. | Sebagian | Login (fail closed) dan API (fail open) teruji. Upload, agent, webhook: fase berikutnya. Belum ada rate limit di edge. |
| Safe error handling; no stack trace, prompt, secret, or token in response. | Selesai | `test_unhandled_errors_are_generic_and_logged_redacted`, `test_unknown_routes_and_methods_use_the_error_contract`, `test_problems_never_contain_secret_values`. |
| OpenAPI/internal docs access controlled. | Sebagian | Docs ditolak oleh validasi di staging/produksi (`test_docs_disabled_by_default_in_production`). `/readyz` tidak dirutekan edge. **Di stack lokal `/api/docs` dan `/api/openapi.json` terbuka tanpa login** (disengaja untuk pengembangan). |

## Secrets and integrations

| Item | Status | Bukti / catatan |
|---|---|---|
| All keys/tokens/passwords in secret manager; `.env` ignored by Git. | Sebagian | Lokal: Docker secret per file; `.env*` dan `.secrets/` di-gitignore; gitleaks seluruh riwayat bersih; rotasi keenam secret lokal tervalidasi (`SECRET_MANAGEMENT.md`). **Secret manager produksi belum ada.** |
| OAuth uses minimum scopes and secure callback/state handling. | Selesai (login) | Scope `openid email profile`; state/nonce/PKCE/`iss` teruji. OAuth integrasi: fase berikutnya. |
| Tokens encrypted at rest or stored by secret reference; no plaintext in DB/logs. | Selesai (Phase 0) | Token sesi hanya disimpan sebagai SHA-256; token IdP tidak disimpan dan tidak di-log (`test_idp_tokens_are_not_logged`). Token integrasi: fase berikutnya. |
| Token expiry, revocation, rotation, and reconnect path tested. | Sebagian | Untuk sesi: teruji. Untuk token integrasi: fase berikutnya. |
| Webhook signatures, timestamp, replay protection, and idempotency verified. | Fase berikutnya | — |
| Only official and authorized provider APIs are used. | Fase berikutnya | — |
| Provider permissions and app review status documented. | Fase berikutnya | — |

## Data, media, and workers

| Item | Status | Bukti / catatan |
|---|---|---|
| Database/app roles use least privilege. | Selesai | `test_runtime_role_is_not_privileged`, `test_runtime_role_cannot` (DDL, RLS, trigger, audit, user/role/sesi), `test_schema_owner_cannot_rewrite_audit_history`; ACL Redis (`test_redis_acl.py`). |
| Business-unit scoping enforced in every query/service. | Selesai (Phase 0) | Service + RLS untuk `tasks` dan office overview. Setiap tabel unit yang baru wajib menambah RLS + tes. |
| Backups encrypted; restore drill completed. | Sebagian | Restore drill dan restore in-place lokal tervalidasi (`BACKUP_RESTORE.md`). **Dump lokal tidak dienkripsi**; backup produksi belum ada. |
| Private object storage; no public bucket by default. | Fase berikutnya | — |
| Upload size/type/magic-byte checks and malware scanning/quarantine configured. | Fase berikutnya | Batas body 1 MiB sudah ada di edge dan API. |
| Signed URLs are short-lived and scoped. | Fase berikutnya | — |
| Media workers run non-root, isolated, resource-limited, and without host/Docker socket access. | Fase berikutnya | Fondasi untuk container Phase 0: non-root, read-only, `cap_drop: ALL`, tanpa socket Docker. Belum ada batas memori/CPU. |
| Egress restrictions prevent arbitrary network access and SSRF. | Sebagian | Lokal: `api`, `web`, `postgres`, `redis` di jaringan internal; diuji bahwa `api` dan `web` tidak bisa menjangkau internet. Desain egress produksi belum ada. |
| FFmpeg/media dependencies are pinned and scanned. | Fase berikutnya | — |

## Finance integrity

| Item | Status | Bukti / catatan |
|---|---|---|
| HPP, margin, fees, and profit computed by deterministic backend services. | Fase berikutnya | — |
| Money uses NUMERIC/Decimal and explicit currency. | Fase berikutnya | Belum ada kolom uang; `business_units.currency_code` sudah ada. |
| Historical HPP inputs are snapshotted. | Fase berikutnya | — |
| Inventory changes are append-only movements. | Fase berikutnya | — |
| Posted journals are immutable and balanced. | Fase berikutnya | Pola append-only + trigger sudah dipakai di audit log. |
| Corrections use reversals/adjustments. | Fase berikutnya | — |
| Payment status comes from verified provider events or documented reconciliation. | Fase berikutnya | — |

## Observability and release

| Item | Status | Bukti / catatan |
|---|---|---|
| Audit logs cover login/security changes, approvals, tool execution, external actions, and finance posting. | Sebagian | Login, logout, sesi, penolakan, user, role, task, bootstrap: teruji dan berantai HMAC. Approval, tool, aksi eksternal, keuangan: fase berikutnya. |
| Logs redact credentials, PII, and sensitive prompt content. | Sebagian | Kredensial dan token: teruji. Log berisi `client_ip`, `user_id` (UUID), dan path tanpa query string; tanpa email/nama. Retensi log belum ditetapkan. Prompt: fase berikutnya. |
| Alerts cover unusual denial patterns, queue buildup, runaway cost, integration failure, and reconciliation anomalies. | Belum | Tidak ada alerting. |
| Dependency, secret, SAST, and container scans pass. | Sebagian | pip-audit, npm audit, gitleaks, bandit, ruff: lulus lokal. **Scan CVE image belum dijalankan** (Trivy tidak bisa diunduh di lingkungan ini). |
| Authorization and negative security tests pass in CI. | Sebagian | Lulus lokal dan di CI GitHub pada PR #7 (run `48737127359`). **Belum menjadi gate wajib**: `main` belum menjadi branch default dan belum ada branch protection. |
| Production runbooks and incident contacts exist. | Sebagian | Runbook lokal + rancangan produksi ada (`docs/runbooks/`). **Kontak insiden belum ada.** |
| Staging smoke tests and backup/restore evidence approved. | Belum | Belum ada staging. |

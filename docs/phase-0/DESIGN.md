# Phase 0 — Foundation & Security: Design

- **Status:** Diimplementasikan (lihat `VALIDATION_REPORT.md` untuk bukti uji)
- **Tanggal:** 2026-12-11
- **Dasar:** `docs/END_TO_END_DESIGN.md` §13 Phase 0, `CLAUDE.md`, `security/SECURITY_CHECKLIST.md`,
  `docs/architecture/ARCHITECTURE_REVIEW.md`

## 1. Tujuan dan alasan

Membangun fondasi yang **dapat dijalankan dan diuji otomatis** sebelum satu baris kode AI agent ditulis:
autentikasi, otorisasi, isolasi business unit, audit, manajemen secret, dan lingkungan lokal. Alasannya:
setiap agent di fase berikutnya bertindak *atas nama user dalam scope unit tertentu*; bila fondasi ini
bocor, seluruh guardrail agent ikut bocor.

**Exit criteria (dari blueprint):** authentication, authorization, business-unit scoping, audit, secrets,
backup, dan CI security gates lulus.

## 2. Goals / Non-goals / Anti-goals

**Goals**
- Login OIDC (Authorization Code + PKCE + state + nonce) dengan pola BFF; MFA wajib untuk Owner/Administrator.
- Sesi server-side: cookie `__Host-session` (Secure, HttpOnly, SameSite=Lax), idle + absolute timeout,
  rotasi saat login, revocation (logout, per-sesi, semua sesi lain, oleh admin, otomatis saat role berubah).
- RBAC + ABAC deny-by-default; permission didefinisikan di kode; grant ber-scope `GLOBAL`/`BUSINESS_UNIT`.
- Isolasi unit dua lapis: filter di service layer **dan** PostgreSQL Row Level Security.
- Audit log append-only + rantai HMAC untuk deteksi manipulasi.
- Secret hanya dari secret store (Docker secrets lokal / secret manager produksi); validasi fail-closed.
- CSRF, rate limit, security headers, error aman, redaksi log, request ID.
- Docker Compose lokal: PostgreSQL, Redis, API, web, dev IdP — satu perintah.
- Test otomatis untuk semua kontrol di atas, termasuk kasus *denied*.

**Non-goals (Phase 0)**
- AI agent, Claude adapter, tool registry, approval center, worker/queue (Celery) — Phase 1.
- Modul bisnis (creative, stock, client, kopi, finance). Satu-satunya resource bisnis adalah **`tasks`
  minimal** (create/list/get) sebagai *wahana uji isolasi unit*.
- 3D office, client portal, integrasi eksternal, upload aset.

**Anti-goals (gagal walau "berfungsi")**
- Dashboard yang menampilkan angka/aktivitas fabrikasi.
- Dev IdP yang bisa aktif di produksi.
- Secret di Git, di bundle frontend, di log, atau di pesan error.
- Endpoint baru yang otomatis publik karena lupa menambahkan dependency auth.

## 3. Pendekatan yang dipertimbangkan

| Area | Opsi | Trade-off | Dipilih |
|---|---|---|---|
| Autentikasi | (a) BFF + sesi server-side + OIDC; (b) SPA memegang access token; (c) password + TOTP buatan sendiri | (b) token terekspos ke JS/XSS; (c) menambah permukaan serangan & beban kepatuhan | **(a)** — sesuai blueprint §9.3 |
| Isolasi unit | (a) filter di aplikasi saja; (b) aplikasi + RLS via setting transaksi; (c) schema/DB terpisah per unit | (a) satu bug = bocor; (c) mematikan laporan konsolidasi | **(b)** — pertahanan berlapis |
| IdP lokal | (a) dev IdP minimal buatan sendiri; (b) Keycloak; (c) mock-oauth2-server (JVM) | (b) berat (~1 GB), setup MFA merepotkan; (c) image eksternal, user tidak deterministik | **(a)** — ringan, deterministik, simulasi MFA; dijaga agar tidak bisa jalan di produksi |
| Integritas audit | (a) append-only via privilege + trigger; (b) (a) + rantai HMAC; (c) layanan log WORM eksternal | (b) menambah serialisasi tulis audit; (c) butuh infrastruktur | **(b)** sekarang, (c) saat produksi |
| Sumber role→permission | (a) tabel DB yang bisa diedit; (b) kode + cermin DB read-only | (a) eskalasi lewat data tanpa review | **(b)** |

Keputusan rinci dan konsekuensinya: ADR-002 s.d. ADR-007 di `adr/`.

## 4. Arsitektur komponen

```
Browser ──HTTP(S)──> edge (nginx, :3000 lokal) ──/api/*──> api (FastAPI, :8000) ──> PostgreSQL (schema `app`, RLS)
   │                                          └──/*─────> web (Next.js, :3000)     └──> Redis (OIDC tx state, rate limit)
   │                                                                                └──> IdP back-channel: discovery, token, JWKS
   └──(redirect login)──> IdP (dev-idp :9000 lokal / IdP prod)
```

- Browser **hanya** berbicara dengan origin edge (satu origin untuk halaman dan `/api/*`); API tidak diekspos
  langsung dan **tidak** mengaktifkan CORS. Container `web` tidak punya rute jaringan ke `api`: rewrite `/api/*` di
  `next.config.ts` hanya dipakai pada `npm run dev` tanpa Compose.
- Edge menimpa `X-Forwarded-For` dengan alamat peer dan membuang header forwarding lain dari klien; API hanya
  mempercayai header forwarding dari IP tetap edge. Host selain `localhost` dijawab `421`. Rincian: ADR-007.
- API terhubung ke PostgreSQL sebagai role **`kbt_app`** (tanpa DDL, tanpa BYPASSRLS). Migrasi dan sinkronisasi
  RBAC berjalan sebagai **`kbt_migrator`** (pemilik schema) di container `migrate` sekali-jalan.

### 4.1 Struktur backend (`backend/app/`)

| Paket | Tanggung jawab |
|---|---|
| `core/` | config + validasi fail-closed, secret, logging + redaksi, error, middleware (request id, header keamanan, batas body, CSRF, rate limit IP), clock |
| `infrastructure/` | engine SQLAlchemy async, hook RLS per transaksi, Redis |
| `domains/identity/` | katalog permission & role, `Principal`, klien OIDC, sesi, login, manajemen user/role |
| `domains/audit/` | penulis audit (rantai HMAC), verifikasi |
| `domains/business_units/`, `domains/tasks/` | unit bisnis, task minimal (wahana isolasi) |
| `api/v1/` | router tipis: validasi bentuk request, resolve principal, panggil service, map error |

## 5. Model data (migrasi `0001_foundation`)

Semua tabel di schema `app`. Perbedaan dari `db/001_initial_schema.sql` disengaja (lihat Architecture Review §3).

| Tabel | Catatan penting | Privilege `kbt_app` |
|---|---|---|
| `business_units` | 3 kode tetap; seed di migrasi | `SELECT` |
| `users` | `status IN (INVITED, ACTIVE, SUSPENDED)`; identitas `(identity_issuer, identity_subject)` unik; email unik case-insensitive | `SELECT, INSERT, UPDATE` |
| `roles`, `permissions`, `role_permissions` | cermin read-only dari kode (PK = kode string) | `SELECT` |
| `user_roles` | `scope_type` + `business_unit_id` dengan CHECK; `UNIQUE NULLS NOT DISTINCT` | `SELECT, INSERT, DELETE` |
| `user_sessions` | `token_hash` (SHA-256), idle/absolute expiry, `auth_time`, `mfa_authenticated`, `amr`, alasan revoke | `SELECT, INSERT, UPDATE` |
| `audit_logs` | tanpa FK; `seq` identity; `prev_hash`, `entry_hash` (HMAC-SHA256), `hmac_key_id`; trigger blokir UPDATE/DELETE/TRUNCATE | `SELECT, INSERT` |
| `tasks` | RLS aktif; composite FK parent dalam unit yang sama | `SELECT, INSERT, UPDATE` |

**RLS:** policy `business_unit_id = ANY ((SELECT app.current_business_unit_ids()))`, di mana fungsi membaca
setting transaksi `app.business_unit_ids`. Setting di-*set* oleh hook `after_begin` SQLAlchemy di **setiap**
transaksi request; nilai kosong/tidak ada → array kosong → nol baris (fail closed). Batasan yang diterima:
RLS berbasis setting melindungi dari bug logika aplikasi, **bukan** dari SQL injection (attacker dengan SQLi
bisa memanggil `set_config`); pertahanan SQLi = query terparameterisasi (ADR-003).

## 6. Autentikasi & sesi

**Login** `GET /api/v1/auth/login?return_to=/path[&step_up=1]`
1. Rate limit per IP (20/menit). *Fail closed*: bila Redis (atau IdP) tidak terjangkau → redirect 303
   `/login?error=unavailable`; melewati batas → `/login?error=rate_limited`.
2. `return_to` disanitasi: harus path relatif diawali `/`, bukan `//`, tanpa `\`, tanpa karakter kontrol,
   ≤ 512 karakter; selain itu → `/`.
3. Bangkitkan `state`, `nonce` (32 byte), `code_verifier` (64 byte); `code_challenge = S256`.
4. Simpan di Redis `oidc:tx:<sha256(state)>` (TTL 600 dtk): nonce, verifier, return_to, step_up, waktu, dan
   `sha256(tx_id)`; `tx_id` dikirim sebagai cookie `__Host-oidc_tx` (HttpOnly, Secure, Lax, 600 dtk) untuk
   mengikat transaksi ke browser (mencegah *login CSRF*).
5. Redirect 302 ke `authorization_endpoint`. Step-up menambah `prompt=login&max_age=0`.

**Callback** `GET /api/v1/auth/callback?code&state[&iss][&error]`
1. `GETDEL` transaksi (sekali pakai); cookie `__Host-oidc_tx` harus cocok; `iss` (RFC 9207) bila ada harus = issuer.
2. Tukar code (client_secret_basic + `code_verifier`) — timeout 10 dtk.
3. Validasi ID token: algoritma ∈ allowlist (default `RS256`, `ES256`; `none`/HS* ditolak), signature via JWKS
   (refresh sekali bila `kid` tak dikenal), `iss`, `aud` (+`azp` bila multi-aud), `exp`, `iat`, `nonce`, `sub`.
4. MFA = `amr ∩ OIDC_MFA_AMR_VALUES ≠ ∅` atau `acr ∈ OIDC_MFA_ACR_VALUES`.
5. Resolusi user: cari `(issuer, sub)`; jika tidak ada, cari undangan `INVITED` dengan email sama
   (case-insensitive), subject kosong, issuer sama, **dan** `email_verified = true` → ikat. Selain itu ditolak.
6. Tolak jika `SUSPENDED`; tolak jika user memegang role yang mewajibkan MFA tetapi login tanpa MFA;
   step-up mewajibkan MFA dan `auth_time` segar.
7. Buat sesi baru (token acak 32 byte; DB menyimpan SHA-256); sesi lama di browser yang sama dicabut
   (`SESSION_ROTATED`). Audit `auth.login`.
8. Set cookie `__Host-session` (Secure, HttpOnly, SameSite=Lax, Path=/), hapus `__Host-oidc_tx`, redirect 303
   ke `return_to`. Kegagalan → redirect `/login?error=<kode>` (kode: `invalid_state`, `idp_error`,
   `login_failed`, `access_denied`, `mfa_required`, `rate_limited`, `unavailable`).

**Setiap request terautentikasi:** lookup sesi via hash token → cek revoked, idle (default 30 mnt), absolute
(default 12 jam), status user `ACTIVE`; perpanjang idle paling sering tiap 60 dtk; muat grant. Grant untuk role
yang mewajibkan MFA diabaikan bila sesi tanpa MFA (fail closed).

**Perubahan role/suspend** → semua sesi target dicabut dalam transaksi yang sama (`ROLE_CHANGED`/`USER_SUSPENDED`).

**Step-up:** aksi privileged (kelola user/role, cabut sesi orang lain) mewajibkan sesi MFA dengan
`auth_time` ≤ 15 menit; jika tidak → `401 STEP_UP_REQUIRED`.

**CSRF:** untuk `POST/PUT/PATCH/DELETE` di `/api/`: (1) `Origin` (atau `Referer`) wajib dan harus sama dengan
origin `APP_BASE_URL`; (2) `Sec-Fetch-Site`, bila ada, harus `same-origin`; (3) bila ada cookie sesi, header
`X-CSRF-Token` wajib sama dengan `base64url(SHA-256("kbt-csrf-v1\0" ‖ session_token))` (dibandingkan
constant-time). Token didapat dari `GET /api/v1/me`. Diterapkan sebagai middleware → endpoint baru otomatis
terlindungi.

## 7. Otorisasi

**Permission (kode = sumber kebenaran, `app/domains/identity/policy.py`)**

| Permission | Scope | Owner | Admin | Operator* | Finance | Viewer/Auditor |
|---|---|:-:|:-:|:-:|:-:|:-:|
| `users.read` | GLOBAL | ✓ | ✓ | | | |
| `users.manage` | GLOBAL | ✓ | ✓ | | | |
| `roles.assign` | GLOBAL | ✓ | ✓ | | | |
| `roles.assign_privileged` | GLOBAL | ✓ | | | | |
| `audit.read` | GLOBAL | ✓ | ✓ | | | ✓ |
| `office.overview.read` | BUSINESS_UNIT | ✓ | ✓ | ✓ | ✓ | ✓ |
| `tasks.read` | BUSINESS_UNIT | ✓ | ✓ | ✓ | ✓ | ✓ |
| `tasks.create` | BUSINESS_UNIT | ✓ | ✓ | ✓ | | |

\*Operator = `creative_operator`, `stock_operator`, `marketing_operator`, `sales_cs`.
Role yang mewajibkan MFA: `owner`, `administrator`. `owner` hanya boleh di-grant `GLOBAL`.

**Aturan efektif**
- Permission ber-scope GLOBAL hanya efektif dari grant `GLOBAL` (auditor yang di-scope ke satu unit **tidak**
  mendapat `audit.read`).
- Grant `GLOBAL` → permission BU berlaku untuk semua unit aktif (daftar eksplisit, bukan wildcard).
- **Phase 0 simplification:** manajemen user/role hanya lewat grant GLOBAL.
- Grant/revoke `owner`/`administrator` butuh `roles.assign_privileged`; tidak boleh mengubah role diri sendiri;
  tidak boleh menghapus/suspend Owner global aktif terakhir. Semua perubahan user/role (dan `bootstrap-owner`)
  diserialisasi dengan `pg_advisory_xact_lock`, sehingga dua Owner yang saling men-suspend bersamaan tetap
  menyisakan satu Owner; konflik serialisasi/deadlock PostgreSQL (40001/40P01) → `409 CONFLICT`.
- Semantik respons: permintaan eksplisit ke unit terlarang/tidak dikenal → `403 SCOPE_DENIED`; resource by-id di
  luar scope → `404 NOT_FOUND`. Setiap penolakan permission diaudit (`authz.denied`).
- **Route inventory test** gagal bila ada route di luar allowlist publik (`/healthz`, `/readyz`,
  `/api/v1/auth/login`, `/api/v1/auth/callback`) yang tidak memerlukan principal.

## 8. Audit log

- Ditulis di transaksi yang sama dengan perubahan bisnis (atomik), di-*flush* tepat sebelum commit.
- Event penolakan/kegagalan (yang transaksinya di-rollback) ditulis di transaksi independen.
- Rantai: `entry_hash = HMAC-SHA256(key[hmac_key_id], prev_hash ‖ canonical_json(entry))`; entri pertama
  `prev_hash = 0x00…00`. Penulisan diserialisasi dengan `pg_advisory_xact_lock`. Verifikasi:
  `python -m app.cli audit-verify`. Kunci dari secret `AUDIT_HMAC_KEYS` (`kid:base64`, kunci pertama aktif →
  rotasi tanpa memutus verifikasi entri lama).
- `safe_metadata` melewati redaksi yang sama dengan log.
- Event Phase 0: `auth.login` (SUCCESS/DENIED/FAILED + `reason_code`), `auth.logout`, `auth.session.revoke`,
  `authz.denied`, `user.invite`, `user.activate` (undangan terikat saat login pertama), `user.suspend`,
  `user.reactivate`, `rbac.role.grant`, `rbac.role.revoke`, `task.create`, `system.bootstrap_owner`,
  `system.seed_dev_user` (lokal/test saja). Callback dengan state tidak valid hanya di-log, tidak diaudit, supaya
  pihak anonim tidak bisa membanjiri rantai audit.
- Batasan yang diterima: pemotongan ekor rantai tidak terdeteksi tanpa jangkar eksternal (runbook mencatat
  kepala rantai setiap rotasi kunci); pembacaan data belum diaudit.

## 9. Secret management

- Sumber: file di `KBT_SECRETS_DIR` (Docker secrets `/run/secrets/<nama>`) atau variabel lingkungan dari secret
  manager. Tidak ada `.env` yang dibaca aplikasi; `.secrets/` dan `.env*` di-gitignore.
- Secret Phase 0: `database_url`, `migration_database_url`, `redis_url`, `oidc_client_secret`, `audit_hmac_keys`
  (+ `postgres_password`, `db_migrator_password`, `db_app_password`, `redis_password` khusus Compose lokal).
  Rotasi tiap secret: `docs/runbooks/SECRET_MANAGEMENT.md`.
- Validasi startup **fail closed** di `staging`/`production`: `APP_BASE_URL` & issuer https; issuer bukan
  localhost/dev-idp; DSN DB mewajibkan TLS; Redis `rediss://`; secret bukan placeholder dan cukup panjang;
  `ALLOWED_HOSTS` eksplisit; dokumentasi OpenAPI nonaktif.
- Redaksi log selalu aktif (tidak bisa dimatikan): kunci sensitif dan pola token (JWT, `Bearer`, `sk-ant-…`).
- Frontend tidak menerima secret apa pun; CI membangun frontend dengan nilai *canary* dan memastikan canary
  tidak muncul di bundle.
- CI: gitleaks (secret scan seluruh riwayat), pip-audit `--strict`, npm audit, bandit, ruff, mypy, tsc, eslint,
  tes, canary bundle, dan E2E terhadap stack Compose. **Belum ada** scan CVE image (Trivy direncanakan tetapi
  belum dipasang; lihat `VALIDATION_REPORT.md`).

## 10. Kontrak API Phase 0 (`/api/v1`)

Error: `{"code": str, "message": str, "request_id": str, "field_errors"?: [{"field": str, "code": str}]}`. `field` is the dotted path of the offending field without its location (`title`, `cursor`, `items.0.name`; `body` = the whole body); `code` is a stable machine code (`too_long`, `control_characters`, `invalid_cursor`, ...). Rejected input is never echoed.
Kode: `VALIDATION_FAILED`(400), `AUTH_REQUIRED`/`SESSION_EXPIRED`/`STEP_UP_REQUIRED`(401),
`PERMISSION_DENIED`/`SCOPE_DENIED`/`CSRF_FAILED`(403), `NOT_FOUND`(404), `CONFLICT`(409),
`PAYLOAD_TOO_LARGE`(413), `RATE_LIMITED`(429), `INTERNAL_ERROR`(500), `SERVICE_UNAVAILABLE`(503).

| Method & path | Permission | Respons sukses |
|---|---|---|
| `GET /auth/login`, `GET /auth/callback` | publik (navigasi browser) | 302/303 |
| `POST /auth/logout` | sesi | 204 |
| `GET /me` | sesi | `{user, session, csrf_token, roles[], global_permissions[], business_units[{id,code,name,permissions[]}]}` |
| `GET /business-units` | sesi | `{items:[{id,code,name,currency_code}]}` (unit yang terlihat) |
| `GET /office/overview?business_unit_id=` | `office.overview.read` | `{generated_at, business_units:[{id,code,name,task_counts:{STATUS:n},open_task_count}], totals:{task_counts,open_task_count}, agents:{enabled:false, phase:1}}` |
| `GET /tasks?business_unit_id=&status=&limit=&cursor=` | `tasks.read` | `{items:[Task], next_cursor}` |
| `POST /tasks` | `tasks.create` di unit tujuan | 201 `Task`; body `{business_unit_id,title,description?,task_type:"GENERAL",priority:1-5,due_at?}`, field lain ditolak |
| `GET /tasks/{id}` | `tasks.read` | `Task` / 404 |
| `GET /sessions` | sesi | `{items:[{id,created_at,last_seen_at,expires_at,mfa_authenticated,ip_address,user_agent,current}]}` |
| `POST /sessions/{id}/revoke` | sesi (milik sendiri) | 204 |
| `POST /sessions/revoke-others` | sesi | `{revoked:n}` |
| `GET /roles` | `users.read` | `{items:[{code,name,description,requires_mfa,global_only,permissions[]}]}` |
| `GET /users` | `users.read` | `{items:[User]}`; `User={id,email,display_name,status,last_login_at,created_at,roles:[RoleGrant]}` |
| `POST /users` | `users.manage` + step-up | 201 `User` (status `INVITED`) |
| `POST /users/{id}/suspend`, `/reactivate` | `users.manage` + step-up | `User` |
| `POST /users/{id}/sessions/revoke` | `users.manage` + step-up | `{revoked:n}` |
| `POST /users/{id}/roles` | `roles.assign` (+`roles.assign_privileged`) + step-up | 201 `RoleGrant` |
| `DELETE /users/{id}/roles/{grant_id}` | sama | 204 |
| `GET /audit-logs?action=&outcome=&actor_user_id=&business_unit_id=&limit=&cursor=` | `audit.read` | `{items:[{id,seq,occurred_at,actor_type,actor_user_id,business_unit_id,action,resource_type,resource_id,outcome,reason_code,request_id,metadata}], next_cursor}` |

`Task = {id,business_unit_id,title,description,task_type,status,priority,requested_by:{id,display_name},due_at,created_at,updated_at}`.
`RoleGrant = {grant_id,role,role_name,scope_type,business_unit_id}`. Health (di luar `/api`): `GET /healthz`, `GET /readyz`.

Kontrak lengkap yang dihasilkan otomatis: `api/openapi.v1.json` (dijaga oleh contract test).

## 11. Frontend Phase 0

Next.js (App Router, TypeScript, Tailwind), bahasa UI Indonesia, tema gelap sesuai blueprint §3.2.
Halaman: `/login`, Office (`/`), Tasks, Sessions, Users & Roles, Audit Log. Navigasi menampilkan 14 modul
blueprint; modul yang belum dibangun nonaktif dengan label fase. **Tidak ada angka fabrikasi:** panel agent
menampilkan "AI agents belum aktif (Phase 1)". Header keamanan: CSP berbasis nonce, `frame-ancestors 'none'`,
`nosniff`, `Referrer-Policy`. Proteksi halaman di frontend hanya UX; otorisasi tetap di API.

## 12. Strategi pengujian

- **Unit:** kebijakan permission, sanitasi `return_to`, validasi config, redaksi, kanonikalisasi audit, validasi ID token.
- **Integrasi (PostgreSQL & Redis nyata, IdP palsu in-process):** alur login lengkap + negatif (state, nonce,
  signature, `alg`, `aud`, `iss`, kedaluwarsa, PKCE), MFA, sesi (idle/absolute/revoke/rotasi), CSRF, isolasi
  unit (IDOR list/get/create), RLS langsung di DB, privilege DB, append-only & tamper detection audit, eskalasi
  privilege, rate limit, header, error aman, route inventory, contract OpenAPI.
- **Redis ACL:** aturan ACL diambil langsung dari `infra/redis/start.sh`, lalu login dan rate limit sungguhan
  dijalankan di bawahnya, plus perintah terlarang (`test_redis_acl.py`).
- **Frontend:** unit (Vitest) untuk API client & navigasi berbasis permission; build + canary secret.
- **E2E (Playwright, stack Docker nyata lewat edge):** redirect ke login; login Owner dengan MFA; atribut cookie
  sesi; CSRF dari origin lain di site yang sama (cookie terkirim, ditolak 403); `X-Forwarded-For` palsu diabaikan;
  CSP ber-nonce dan header anti-framing di semua halaman; buat task + audit + logout; isolasi operator Stock;
  Owner tanpa MFA ditolak; user tak dikenal ditolak. Tes CSRF, XFF, dan CSP masing-masing dibuktikan **tidak
  vakum** dengan mematikan kontrolnya lalu memastikan tes gagal.
- **Operasional:** restore drill (`make restore-drill`), rotasi secret, dan restore in-place dijalankan dan dicatat
  di runbook.

## 13. Keputusan yang masih terbuka (untuk Owner)

1. IdP produksi + metode MFA (Google Workspace / Entra ID / Keycloak / Zitadel / Auth0).
2. Hosting, region, managed PostgreSQL (PITR) & Redis (TLS).
3. Target retensi audit log, sesi, dan data pribadi (UU PDP).
4. Apakah Administrator perlu scope per-unit untuk manajemen user (saat ini GLOBAL saja).
5. Kontak insiden, jalur eskalasi, dan kewajiban notifikasi kebocoran data (`docs/runbooks/INCIDENT_RESPONSE.md`).
6. Interval rotasi secret dan pemiliknya; RPO/RTO backup (`SECRET_MANAGEMENT.md`, `BACKUP_RESTORE.md`).

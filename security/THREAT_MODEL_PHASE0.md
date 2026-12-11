# Threat Model — Phase 0 (Security Foundation)

- **Tanggal:** 2026-12-11 · **Metode:** STRIDE per batas kepercayaan dan titik masuk
- **Lingkup:** kode di repo ini pada Phase 0: login OIDC/BFF, sesi, RBAC/ABAC, isolasi unit (aplikasi + RLS),
  audit berantai, secret, stack Docker lokal, CI. **Di luar lingkup:** AI agent, tool, upload, integrasi,
  keuangan (§6 mencatat ancaman yang harus dimodelkan sebelum Phase 1).
- **Terkait:** `docs/phase-0/DESIGN.md`, ADR-002…ADR-007, `security/PHASE0_EVIDENCE.md`,
  `docs/phase-0/VALIDATION_REPORT.md`.

## 1. Aset

| Aset | Mengapa penting |
|---|---|
| Token sesi (`__Host-session`) | pemegangnya bertindak sebagai user sampai sesi dicabut atau kedaluwarsa |
| Authorization code dan state OIDC | pertukaran code yang dicuri atau diinjeksi berujung pada pengambilalihan akun |
| `oidc_client_secret`, `audit_hmac_keys`, kredensial DB/Redis | kompromi melemahkan autentikasi, integritas audit, atau isolasi data |
| Data per business unit (`tasks` di Phase 0, nanti seluruh modul bisnis) | kebocoran lintas unit melanggar model bisnis dan privasi |
| Integritas dan kelengkapan audit log | dasar akuntabilitas serta investigasi insiden |
| Data pribadi (email, nama, IP, user-agent sesi) | UU PDP |
| Ketersediaan login | login gagal tertutup, sehingga ketersediaan Redis dan IdP memengaruhi semua user |

## 2. Aktor ancaman

- **A1** penyerang anonim dari internet;
- **A2** user sah unit X yang mencoba mengakses unit Y (insider/IDOR);
- **A3** situs berbahaya di browser yang sama (CSRF, clickjacking), termasuk origin lain di *site* yang sama;
- **A4** skrip yang berhasil disuntikkan ke origin aplikasi (XSS);
- **A5** Administrator yang mencoba menaikkan hak sendiri;
- **A6** penyerang dengan pijakan di jaringan container;
- **A7** pihak dengan akses superuser DB atau host (insider/operator cloud);
- **A8** penyerang rantai pasok (dependensi, image, action CI).

## 3. Batas kepercayaan dan titik masuk

| ID | Batas | Titik masuk |
|---|---|---|
| B1 | browser ↔ edge | halaman web; `/api/v1/*` (login, callback, logout, me, business-units, office, tasks, sessions, roles, users, audit-logs) |
| B2 | edge ↔ api/web | jaringan internal `edge_api`/`edge_web`; header forwarding |
| B3 | api ↔ IdP; browser ↔ IdP | discovery, JWKS, token endpoint (back-channel); halaman authorize (front-channel) |
| B4 | api ↔ PostgreSQL | role `kbt_app` + RLS; role `kbt_migrator` hanya di container `migrate` |
| B5 | api ↔ Redis | user ACL `kbt_api` |
| B6 | build/CI ↔ registry dan dependensi | PyPI, npm, Docker Hub, GitHub Actions |
| B7 | operator ↔ secret, CLI, DB | `.secrets/`, `python -m app.cli …`, psql superuser |

## 4. Ancaman, kontrol, dan bukti

Kolom **Bukti** merujuk ke tes otomatis (`backend/tests/…`, `frontend/e2e/phase0.spec.ts`) atau ke pemeriksaan
manual yang tercatat di `VALIDATION_REPORT.md`. **Sisa risiko** adalah yang belum ditutup.

### 4.1 Spoofing

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T01 | Pencurian/pembajakan token sesi (A1, A4) | token acak 32 byte opaque; DB hanya menyimpan SHA-256; cookie `__Host-` Secure, HttpOnly, SameSite=Lax; idle 30 menit, absolut 12 jam; rotasi saat login; revoke | `test_successful_login_sets_a_hardened_session_cookie`, `test_session_absolute_lifetime_matches_cookie`, `test_idle_timeout_and_sliding_renewal`, `test_absolute_timeout_cannot_be_extended_by_activity`, `test_login_rotates_the_previous_session`, `test_logout_revokes_the_session`; E2E "session cookie is host-only…" | XSS (A4) tetap bisa bertindak *di dalam* sesi selama halaman terbuka, walau tidak bisa membaca cookie; tidak ada pengikatan sesi ke perangkat; lokal tanpa TLS |
| T02 | Login CSRF / session fixation (A3) | `state` 32 byte, transaksi di Redis sekali pakai (`GETDEL`, TTL 10 menit) dan diikat ke browser lewat cookie `__Host-oidc_tx`; sesi baru tiap login | `test_state_is_single_use_and_bound_to_the_browser`, `test_replayed_callback_is_rejected`, `test_callback_without_valid_state`, `test_tampered_browser_binding_cookie`, `test_transaction_state_expires` | — |
| T03 | ID token palsu, substitusi token, atau *mix-up* IdP (A1) | allowlist algoritma (RS256/ES256; `none`/HS* ditolak), signature via JWKS, `iss` dibandingkan byte-per-byte, `aud`/`azp`, `exp`/`iat`, `nonce`, `sub`, `auth_time` wajib; PKCE S256 wajib di discovery; `iss` callback (RFC 9207) | `tests/unit/test_oidc_validation.py` (10 tes), `test_hostile_token_responses_fail_the_login`, `test_issuer_mix_up_is_rejected`, `test_pkce_verifier_must_match`, `test_discovery_requires_pkce_s256` | kepercayaan penuh pada IdP; di lokal JWKS diambil lewat http (produksi wajib https) |
| T04 | Pengambilalihan akun lewat undangan (email belum terverifikasi, issuer lain) (A1) | undangan hanya diikat bila `email_verified=true`, issuer sama, subject kosong; identitas yang sudah terikat tidak bisa mengklaim undangan lain; identitas tak dikenal ditolak | `test_invitation_is_bound_on_first_login`, `test_invitation_requires_a_verified_email`, `test_invitation_for_another_issuer_is_not_claimable`, `test_identity_bound_to_one_user_cannot_claim_another_invitation`, `test_unknown_identity_is_denied`; E2E "user unknown to the application…" | bergantung pada kejujuran verifikasi email oleh IdP |
| T05 | Login Owner/Admin tanpa MFA (A1) | MFA wajib saat login untuk role ber-MFA; grant role ber-MFA diabaikan pada sesi non-MFA; nilai `amr`/`acr` yang dianggap MFA dikonfigurasi eksplisit | `test_mfa_is_mandatory_for_privileged_roles`, `test_mfa_roles_are_dropped_without_mfa`, `test_password_only_login_is_not_mfa`, `test_trusting_the_idp_mfa_policy_is_explicit`; E2E "Owner without MFA…" | MFA adalah klaim IdP; dev IdP hanya mensimulasikannya |
| T06 | Pemalsuan IP klien lewat `X-Forwarded-For` (A1) | edge menimpa XFF dengan alamat peer dan membuang header forwarding lain; API hanya mempercayai header forwarding dari IP tetap edge | E2E "client-supplied X-Forwarded-For is not trusted" (terbukti gagal bila edge meneruskan header klien); manual: container di jaringan `data` yang memalsukan XFF tidak dipercaya | rantai proxy produksi (CDN/LB → edge) harus dikonfigurasi ulang |
| T07 | Host header / DNS rebinding (A1) | edge menjawab `421` untuk Host selain `localhost`; API memakai `ALLOWED_HOSTS`; redirect dibangun dari `APP_BASE_URL`, bukan dari Host | `test_untrusted_host_header_is_rejected`; manual: `Host: evil.example` dan `127.0.0.1:3000` → 421 | perilaku 421 di edge belum diuji otomatis |
| T08 | Dev IdP aktif di luar lokal (A1) | konfigurasi menolak issuer lokal/dev di luar `local`/`test`; dev IdP menolak start di luar `APP_ENV=local|test`; `seed-dev` juga dibatasi | `test_dev_identity_provider_rejected_outside_local_and_test`, `test_hardened_environment_rejects_unsafe_values`, `test_seed_dev_only_in_local_or_test`, dev-idp `test_refuses_to_start_outside_local_and_test` | pihak yang menguasai semua env var deployment tetap bisa memaksakannya (kontrol infrastruktur) |

### 4.2 Tampering

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T09 | CSRF pada endpoint pengubah state (A3), termasuk dari origin lain di site yang sama, yang **tetap mengirim** cookie SameSite=Lax | middleware untuk semua `POST/PUT/PATCH/DELETE` di `/api/`: `Origin`/`Referer` harus sama dengan origin aplikasi; `Sec-Fetch-Site` bila ada harus `same-origin`; `X-CSRF-Token` terikat sesi | `tests/unit/test_csrf.py`, `test_state_changing_requests_need_origin_and_token`, `test_missing_origin_and_referer_is_rejected`; E2E "page on another origin of the same site cannot use the session" (cookie terbukti terkirim, respons 403; tes gagal bila middleware dilepas) | `GET` harus tetap bebas efek samping (konvensi, tidak diuji otomatis) |
| T10 | SQL injection (A1, A2) | hanya query ORM/terparameterisasi; role runtime tanpa DDL dan tidak bisa mematikan RLS | bandit; `test_runtime_role_cannot` (DDL, UPDATE/DELETE audit, dan lain-lain), `test_runtime_role_cannot_switch_row_security_off` | belum ada fuzzing/SAST khusus selain bandit. RLS berbasis setting **tidak** menahan SQLi (`set_config` bisa dipanggil); pertahanannya adalah query terparameterisasi |
| T11 | Mass assignment / input jahat (karakter kontrol, NUL, terlalu panjang) (A2) | model Pydantic ketat (`extra=forbid`), validasi teks satu/multi baris, batas panjang; input yang ditolak tidak dipantulkan | `test_task_input_is_strictly_validated`, `test_invite_input_is_validated`, `test_role_grant_validation`, `test_invalid_queries_are_rejected`, `tests/unit/test_text.py`, `test_malformed_json_is_a_validation_error` | — |
| T12 | Manipulasi audit log (A7) | `kbt_app` hanya SELECT/INSERT; trigger memblokir UPDATE/DELETE/TRUNCATE, termasuk untuk pemilik schema; rantai HMAC-SHA256 dengan keyring; audit di transaksi yang sama dengan perubahan bisnis | `test_schema_owner_cannot_rewrite_audit_history`, `test_modified_entry_is_detected`, `test_deleted_entry_is_detected`, `test_concurrent_writers_form_one_verifiable_chain`, `test_key_rotation_keeps_history_verifiable`, `test_failed_business_transaction_leaves_no_audit_entry`; `audit-verify` di restore drill | **pemotongan ekor rantai tidak terdeteksi** tanpa jangkar eksternal (prosedur manual di runbook); pemegang kunci HMAC yang **juga** superuser DB bisa menulis ulang rantai; kunci belum di KMS/HSM |
| T13 | Container compromise → perubahan file atau lateral movement (A6) | user non-root, rootfs read-only, `cap_drop: ALL`, `no-new-privileges`, `pids_limit`; jaringan internal tanpa egress; `web` tidak bisa menjangkau `api`; hanya port `127.0.0.1` | manual: `docker inspect` (semua container), uji segmentasi (`web→api` gagal resolve, `web→internet` diblokir) | pemeriksaan ini manual, bukan tes CI; tanpa profil seccomp/AppArmor khusus; tanpa batas memori/CPU |
| T14 | Rantai pasok (A8) | lockfile (`uv.lock`, `package-lock.json`), `uv sync --frozen`, `npm ci --ignore-scripts`, uv dipasang dengan hash; pip-audit `--strict`, `npm audit`; Dependabot mingguan; tag image dipin; gitleaks dipin + sha256 | konfigurasi CI; hasil scan lokal di `VALIDATION_REPORT.md` | action GitHub dipin per tag, bukan SHA; image dasar belum dipin per digest; **belum ada scan CVE image** (Trivy tidak bisa diunduh di lingkungan ini); belum ada SBOM/signing |

### 4.3 Repudiation

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T15 | User menyangkal tindakan privileged atau penolakan akses | audit `auth.*`, `authz.denied`, `user.*`, `rbac.role.*`, `task.create`, `system.*` dengan `request_id`; penolakan dicatat di transaksi independen | `test_explicit_requests_for_foreign_units_are_denied_and_audited`, `test_audit_verify_cli`; E2E "Owner creates a task… sees it audited" | **pembacaan** data (termasuk audit log) belum diaudit; kegagalan menulis audit penolakan hanya di-log (`audit_write_failed`); tindakan SQL superuser tidak teraudit |

### 4.4 Information disclosure

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T16 | IDOR / akses lintas business unit (A2) | filter scope di service **dan** RLS PostgreSQL (setting per transaksi, kosong = nol baris); unit asing eksplisit → `403 SCOPE_DENIED`, by-id di luar scope → `404` | `tests/integration/test_business_unit_isolation.py` (9 tes), `test_rls_shows_only_the_units_in_context`, `test_rls_blocks_writes_outside_the_context`, `test_rls_rejects_malformed_context`, `test_rls_context_is_transaction_local`, `test_pooled_connections_do_not_leak_context`, `test_parent_task_must_live_in_the_same_unit`; E2E "Stock operator cannot see or open the KOPI task" | RLS baru ada di `tasks`; **setiap tabel milik unit yang baru wajib RLS + tes** |
| T17 | Kebocoran secret (Git, bundle, log, error, image) (A1, A8) | secret hanya sebagai file; `.gitignore`; gitleaks seluruh riwayat; canary di build frontend; redaksi log yang selalu aktif; error generik; konfigurasi tidak pernah mencetak nilai | `test_rendered_logs_contain_no_secrets`, `test_records_seen_by_other_handlers_are_already_redacted`, `test_idp_tokens_are_not_logged`, `test_problems_never_contain_secret_values`, `test_unhandled_errors_are_generic_and_logged_redacted`, `test_keyring_repr_hides_key_material`, `test_openapi_contract_has_no_secret_defaults`; `make bundle-check`; gitleaks; manual: tidak ada nilai secret di metadata container | secret lokal berupa file teks (0644 di folder 0700); env var dengan nama sama menimpa file |
| T18 | Pengungkapan informasi lewat error/endpoint diagnostik (A1) | kontrak error seragam dengan `request_id`, tanpa stack trace dan tanpa memantulkan input; docs API mati di produksi; `/readyz` tidak dirutekan edge; uvicorn tanpa header `Server`/`Date`; edge `server_tokens off` | `test_unknown_routes_and_methods_use_the_error_contract`, `test_api_docs_can_be_disabled`, `test_docs_disabled_by_default_in_production`, `test_security_headers_on_every_response`; manual `/readyz` via edge → 404 | docs OpenAPI aktif di lokal (disengaja); edge masih mengirim `Server: nginx` (tanpa versi) |
| T19 | CORS terbuka (A3) | tidak ada middleware CORS; origin asing tidak mendapat `Access-Control-Allow-Origin` | `test_no_cors_for_foreign_origins` | — |
| T20 | Open redirect setelah login (A1) | `return_to` hanya path relatif yang tersanitasi | `tests/unit/test_return_to.py`, `test_open_redirects_are_neutralised`; Vitest `returnTo`, `loginPage` | — |
| T21 | Clickjacking dan XSS di halaman (A3, A4) | CSP berbasis nonce per respons (`strict-dynamic`, tanpa `unsafe-inline`/`unsafe-eval`), `frame-ancestors 'none'`, `X-Frame-Options: DENY`, `nosniff`; React melakukan output encoding | E2E "Pages carry a per-response nonce CSP…" (gagal bila edge membuang CSP; skrip inline tanpa nonce terbukti diblokir) | `style-src` tanpa `unsafe-inline` belum diuji di semua komponen di luar halaman Phase 0 |
| T22 | Penyalahgunaan Redis (A6) | user `default` mati; `kbt_api` hanya `oidc:tx:*`/`rl:*` dan perintah yang dipakai; tanpa persistensi; jaringan internal | `tests/integration/test_redis_acl.py` (aturan diambil dari `infra/redis/start.sh`, termasuk login + rate limit nyata di bawah ACL, 12 perintah terlarang) | Redis lokal tanpa TLS (produksi wajib `rediss://`) |

### 4.5 Denial of service

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T23 | Brute force login / banjir request (A1) | rate limit login/callback 20/menit/IP (fail closed), API 600/menit/IP (fail open); body ≤ 1 MiB di edge dan API; timeout; Redis `maxmemory` + `noeviction`; koneksi `kbt_app` ≤ 50; `pids_limit` | `test_login_rate_limit_fails_closed`, `test_login_fails_closed_without_redis`, `test_api_rate_limit`, `test_api_rate_limit_fails_open_without_redis`, `test_body_size_limits` | belum ada rate limit di edge maupun WAF; fixed window (lonjakan di batas jendela); per IP (user di balik NAT berbagi kuota); Redis mati = tidak bisa login (disengaja) |
| T24 | Banjir audit oleh pihak anonim (A1) | callback palsu sebelum transaksi valid hanya di-log, tidak diaudit | review kode (`login.py`) | — |

### 4.6 Elevation of privilege

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T25 | Administrator menaikkan hak sendiri atau orang lain ke Owner/Admin (A5) | `roles.assign_privileged` hanya Owner; tidak bisa mengubah role sendiri; Owner aktif terakhir dilindungi; administrasi user diserialisasi (advisory lock), konflik → 409; katalog role/permission dari kode | `test_administrator_cannot_escalate`, `test_owner_grants_privileged_roles_and_target_sessions_are_revoked`, `test_last_active_owner_is_protected_against_stale_principals`, `test_owners_suspending_each_other_concurrently_leave_one_owner`, `test_role_permission_matrix_matches_design`, `test_not_ready_when_rbac_mirror_drifts` | Owner berkuasa penuh; belum ada persetujuan dua orang untuk grant privileged (approval center Phase 1) |
| T26 | Aksi privileged dari sesi lama atau sesi tanpa MFA (A1, A5) | step-up: MFA dengan `auth_time` ≤ 15 menit untuk kelola user/role dan cabut sesi orang lain | `test_changes_require_recent_mfa`, `test_changes_require_permission_before_step_up`, `test_step_up_forces_reauthentication` | — |
| T27 | Sesi tetap berlaku setelah role dicabut atau user di-suspend (A2) | semua sesi target dicabut di transaksi yang sama; status user dicek setiap request | `test_suspension_takes_effect_on_existing_sessions`, `test_admin_revokes_all_sessions_of_a_user`, `test_unit_grant_takes_effect_after_new_login` | — |
| T28 | Endpoint baru lupa diberi autentikasi | route inventory: semua route di luar allowlist publik wajib bergantung pada principal | `tests/integration/test_route_inventory.py` | — |
| T29 | Restore backup menghidupkan kembali sesi yang sudah dicabut | runbook: cabut semua sesi aktif setelah restore | `BACKUP_RESTORE.md` §4 (tervalidasi) | manual dan tidak teraudit |

## 5. Asumsi

- **[Kemungkinan Besar]** Produksi akan berjalan di balik TLS dengan IdP yang memverifikasi email dan
  menerbitkan `amr`/`acr` yang jujur. Validasi konfigurasi memaksa https, tetapi IdP-nya belum dipilih.
- **[Pasti]** Phase 0 belum memproses input yang dibuat model, unggahan, atau konten eksternal. Ancaman di
  §6 belum relevan untuk kode saat ini.
- **[Menebak]** Volume pengguna awal kecil (puluhan user internal), sehingga rate limit per IP dan fixed window
  dianggap memadai sampai ada data trafik.

## 6. Ancaman yang wajib dimodelkan sebelum/selama Phase 1 (belum ada kontrolnya)

| Ancaman | Kontrol yang diharapkan (CLAUDE.md, checklist) |
|---|---|
| Prompt injection dari brief, unggahan, dokumen, konten web, hasil tool | input diperlakukan sebagai data; tool allowlist per tipe agent; tes injeksi per sumber |
| Agent menjalankan kode/SQL/URL hasil model | dilarang: hanya tool bisnis bertipe dan tervalidasi skema |
| *Excessive agency* / token agent universal | izin agent = irisan izin tipe agent dan izin user peminta; tanpa token admin |
| Pemborosan biaya / loop agent | batas giliran, tool call, token, waktu, kedalaman delegasi, kuota per user; kill switch |
| Bypass persetujuan atau payload ditukar setelah disetujui | persetujuan terikat hash payload, target, jumlah, kedaluwarsa; idempotency key |
| SSRF lewat tool yang mengambil URL | egress allowlist, tanpa akses jaringan bebas |
| Pencurian token OAuth integrasi | token terenkripsi atau berupa referensi secret; scope minimum; rotasi |
| Webhook palsu atau replay | signature, timestamp, proteksi replay, idempotensi |
| Unggahan berbahaya (polyglot, malware, zip bomb) | validasi tipe/ukuran/magic byte, scan, karantina, worker terisolasi |
| Manipulasi angka keuangan oleh LLM | perhitungan deterministik di backend; jurnal immutable dan seimbang |
| Data sensitif masuk prompt/telemetri | redaksi sebelum prompt; kebijakan retensi |

# Laporan Validasi — Phase 0 (Foundation & Security)

- **Tanggal:** 2026-12-11.
- **Kode yang divalidasi:** commit `a3c1142`. Commit setelahnya tidak mengubah kode aplikasi. Yang berubah hanya
  dokumentasi (`.md`), `.github/dependabot.yml`, dan regex target `help` di `Makefile` (§6 butir 13).
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan
  disebut di §7. Label keyakinan: **[Pasti]** berarti ada output perintah, **[Kemungkinan Besar]** berarti
  inferensi kuat, **[Menebak]** berarti asumsi.

## 1. Ringkasan

| Area | Hasil |
|---|---|
| Backend: lint, tipe, SAST, audit dependensi | lulus (lokal dan CI) |
| Backend: 343 tes unit + integrasi terhadap PostgreSQL 18 dan Redis 8 | 343 lulus, branch coverage 90% (CI mensyaratkan ≥ 85%) |
| Dev IdP: lint, tipe, 36 tes | lulus (lokal dan CI) |
| Frontend: lint, tipe, 82 tes unit, build canary, audit dependensi | lulus (lokal dan CI) |
| E2E: 10 skenario Playwright terhadap stack Compose | 10 lulus (lokal dan CI) |
| Secret scan (gitleaks, seluruh riwayat) | tidak ada temuan (lokal dan CI) |
| Backup, restore drill, restore in-place, rotasi keenam secret, latihan break-glass | lulus (lokal) |
| Hardening container dan segmentasi jaringan | sesuai desain (pemeriksaan manual) |
| Scan CVE image (Trivy) | **belum dijalankan** |

**Status CI [Pasti].** Workflow `ci` hanya terpicu oleh `push` ke `main` dan oleh `pull_request`. Saat validasi
lokal, repo ini belum punya branch `main`, jadi push ke branch kerja tidak menjalankan CI.

Sesudahnya, `main` dibuat dari `fe11539` (impor paket dokumen asli), lalu PR #7 (`claude/vibrant-wozniak-5rf6hg` →
`main`) dibuka sebagai draft. **CI pada PR #7 hijau di kelima job** untuk head `e1287ef` (run `48737127359`):

- backend: `343 passed`, coverage 90%;
- Playwright: `10 passed`;
- `audit-verify`: `"ok": true`.

Dua hal belum: `main` belum menjadi branch default, dan belum ada branch protection yang mewajibkan CI. Keduanya
setting repository yang hanya bisa diubah pemiliknya (§7).

Sebelum PR #7 ada, CI sudah berjalan enam kali lewat PR Dependabot #1–#6. Keenam PR itu berbasis `a3c1142` dan masing-masing menambah
satu bump dependensi:

- Lima run hijau di kelima job: secret scan, backend, dev IdP, frontend, dan E2E (build image, stack Compose,
  Playwright, lalu `audit-verify`). Pada PR #2 (`actions/checkout` 4→7) kode yang diuji identik dengan `a3c1142`.
  Artinya, seluruh pipeline lulus di runner GitHub `ubuntu-24.04` untuk kode ini.
- Satu run merah, pada PR #4 (TypeScript 6.0.3→7.0.2). `npm run lint` berhenti dengan pesan `typescript-eslint
  does not support TS 7.0`. Penyebabnya bump tersebut, bukan kode Phase 0 (rincian di §8).

Run CI yang dipakai sebagai bukti adalah `48714525262` (PR #2). Hasilnya:

- gitleaks: `no leaks found`.
- Vitest: 82 lulus (7 file); `npm audit`: 0 vulnerabilities.
- ruff: `All checks passed!`; mypy: `Success: no issues found in 51 source files`; pip-audit: `No known
  vulnerabilities found`.
- pytest backend: `343 passed`, coverage `TOTAL … 90%`.
- Dev IdP: `36 passed`.
- Playwright: `10 passed`; `audit-verify` setelah skenario: `"ok": true`.

## 2. Lingkungan uji lokal

| Komponen | Versi |
|---|---|
| Docker / Compose | 29.9.3 / v5.7.1 |
| Python / uv | 3.13.18 / 0.11.32 |
| Node.js / npm | v22.23.5 / 10.9.9. Image dan CI memakai Node 24; `engines` mensyaratkan `>=22.12.0`. |
| Image stack | `postgres:18.7-alpine`, `redis:8.12.2-alpine`, `nginx:1.30.9-alpine`, `python:3.13.18-slim` |
| Browser E2E | Chromium bawaan Playwright 1.66 |
| gitleaks | 8.30.0 |

Lokasinya container Linux di sesi cloud. Belum diuji di macOS atau Windows, dan belum di mesin pengembang.

## 3. Gate otomatis (lokal)

### 3.1 Backend

| Perintah (di `backend/`) | Hasil |
|---|---|
| `uv run --frozen ruff check .` | `All checks passed!` (exit 0) |
| `uv run --frozen ruff format --check .` | `82 files already formatted` |
| `uv run --frozen mypy` (strict) | `Success: no issues found in 51 source files` |
| `uv run --frozen bandit -q -r app -c pyproject.toml` | exit 0 |
| `uv run --frozen pip-audit --strict` | `No known vulnerabilities found` |
| `uv run --frozen pytest --cov` | `343 passed in 69.24s`; `TOTAL 2852 stmts, 245 miss, 478 branches, 60 partial → 90%` |

Jumlah tes per file (unit 126, integrasi 217):

| Integrasi | Tes | Unit | Tes |
|---|---|---|---|
| `test_auth_flow.py` | 41 | `test_oidc_validation.py` | 26 |
| `test_db_security.py` | 35 | `test_config.py` | 23 |
| `test_admin.py` | 27 | `test_return_to.py` | 19 |
| `test_business_unit_isolation.py` | 26 | `test_logging_redaction.py` | 15 |
| `test_audit_api.py` | 18 | `test_secrets.py` | 13 |
| `test_redis_acl.py` | 14 | `test_csrf.py` | 11 |
| `test_sessions.py` | 13 | `test_text.py` | 9 |
| `test_api_surface.py` | 11 | `test_policy.py` | 7 |
| `test_csrf_and_rate_limits.py` | 9 | `test_audit_canonical.py` | 3 |
| `test_audit_chain.py`, `test_health_and_cli.py` | 8 + 8 | | |
| `test_route_inventory.py`, `test_migrations.py` | 5 + 2 | | |

**Coverage terendah [Pasti]:**

- `app/cli.py` 21%. Angka ini artefak pengukuran: tes CLI (`check-config`, `sync-rbac`, `bootstrap-owner`,
  `seed-dev`) menjalankannya sebagai subprocess, seperti di produksi, dan coverage tidak melacak subprocess.
- `identity/oidc.py` 86%, `core/errors.py` 88%, `core/config.py` 90%, `tasks/service.py` 90%. Baris yang belum
  tersentuh umumnya cabang error jaringan atau validasi yang langka.

### 3.2 Dev IdP dan frontend

| Perintah | Hasil |
|---|---|
| `tools/dev-idp`: ruff, `ruff format --check`, mypy, pytest | exit 0 ×3; `36 passed` |
| `frontend`: `npm run lint`, `npm run typecheck` | exit 0, exit 0 |
| `frontend`: `npm test` (Vitest) | 82 lulus (7 file) |
| `frontend`: `npm audit` | `found 0 vulnerabilities` |
| `make bundle-check` | exit 0: 1473 file build dipindai untuk 4 canary (secret OIDC, password DB, kunci HMAC audit, API key Anthropic; bentuk mentah, URL-encoded, dan base64) tanpa temuan; 30 file sumber tanpa referensi `NEXT_PUBLIC_*` di luar allowlist |

### 3.3 End-to-end (stack Compose yang berjalan, `npx playwright test`)

`10 passed (12.2s)`:

1. Kunjungan tanpa login ke `/` berakhir di `/login`.
2. Owner login dengan MFA dan melihat kantor.
3. Cookie sesi bersifat `__Host-`, host-only, HttpOnly, Secure, SameSite=Lax, dan tidak terlihat oleh
   `document.cookie`.
4. Halaman di origin lain pada site yang sama tidak bisa memakai sesi (CSRF): jawabannya 403 dan sesi tetap
   hidup.
5. `X-Forwarded-For` dari klien tidak dipercaya sebagai alamat klien.
6. CSP dengan nonce baru di setiap respons, ditambah header anti-framing. Semua halaman Phase 0 berjalan tanpa
   pelanggaran CSP.
7. Owner membuat task di KOPI BUKA TUTUP, melihatnya di audit, lalu logout.
8. Stock operator tidak bisa melihat atau membuka task KOPI.
9. Owner tanpa MFA ditolak (`mfa_required`).
10. User yang tidak dikenal aplikasi ditolak (`access_denied`).

Setelah E2E, `make audit-verify` menghasilkan `{"entries_checked": 61, "first_bad_seq": null, "ok": true}`.

### 3.4 Secret dan karakter tersembunyi

- `gitleaks git --redact --config .gitleaks.toml .` atas seluruh riwayat: `no leaks found`. Dijalankan sebelum
  dan sesudah commit laporan ini. `gitleaks dir` atas file yang belum di-commit juga bersih.
- Pemindaian karakter bidi dan zero-width (U+202A–202E, U+2066–2069, U+200B–200F, U+FEFF) di 190 file repo
  (ter-track dan baru, kecuali yang di-ignore): 0 temuan. Kontrol positif (satu file uji berisi U+202E) terdeteksi,
  jadi pemindaian ini tidak vakum.

## 4. Pemeriksaan operasional (manual, tercatat)

### 4.1 Hardening container (`docker inspect`, keenam service yang berjalan)

| Service | User | Rootfs read-only | CapDrop | no-new-privileges | pids | Privileged |
|---|---|---|---|---|---|---|
| api | 10001 | ya | ALL | ya | 256 | tidak |
| dev-idp | 10001 | ya | ALL | ya | 256 | tidak |
| edge | 101 | ya | ALL | ya | 256 | tidak |
| postgres | 70 | ya | ALL | ya | 512 | tidak |
| redis | 999 | ya | ALL | ya | 256 | tidak |
| web | node | ya | ALL | ya | 256 | tidak |

- Port yang terbuka ke host hanya `127.0.0.1:3000` (edge) dan `127.0.0.1:9000` (dev IdP).
- Tidak ada mount `docker.sock`.
- **Batas memori dan CPU belum ada** (`Memory=0`).

### 4.2 Segmentasi jaringan dan egress

| Uji | Hasil |
|---|---|
| `web` → nama `api` | gagal resolve (`EAI_AGAIN`): web tidak punya rute ke API |
| `web` → internet (`example.com`) | gagal resolve (`EAI_AGAIN`) |
| `api` → `pypi.org`, `example.com` | gagal resolve (`gaierror -3`): API tanpa egress |

### 4.3 Edge

| Uji | Hasil |
|---|---|
| `Host: localhost:3000` | 200 |
| `Host: 127.0.0.1:3000`, `Host: evil.example` | 421 (penjaga DNS rebinding) |
| `/api/v1/me` tanpa sesi | 401 |
| `/api/docs`, `/api/openapi.json` | 200: **terbuka di lokal** (`ENABLE_API_DOCS`). `check-config` menolaknya di staging/produksi (`test_config.py`). |

- Header respons: edge mengirim `Server: nginx` tanpa versi (`server_tokens off`).
- Field log API: `client_ip, duration_ms, event, level, logger, method, path, request_id, status, timestamp,
  user_id`.
- Field log edge: `bytes_sent, host, method, path, remote_addr, request_id, request_time, status, time,
  upstream_status`. Path dicatat tanpa query string.

### 4.4 Log tidak membocorkan secret

Yang diperiksa adalah `docker compose logs` seluruh service, 602 baris dari umur container saat ini. Container
dibuat ulang saat uji rotasi, jadi log yang lebih lama tidak tercakup.

| Dicari | Jumlah |
|---|---|
| Nilai secret lokal (10 nilai dari 9 file `.secrets/`) | 0 |
| Alamat email (`@kbt.test`) | 0 |
| Token `Bearer` / JWT (`eyJ…`) | 0 |
| Nilai cookie `__Host-session` | 0 |

### 4.5 Backup dan restore

- **Restore drill:** `make backup` lalu `make restore-drill`. Backup `kbt-20261211T044543Z.dump` (48.892 byte)
  dipulihkan ke database sementara dan hasilnya sama dengan database live:
  - 10 tabel, RLS aktif, 1 policy di `app.tasks`;
  - 2 trigger append-only di `app.audit_logs`;
  - 0 tabel milik `kbt_app`;
  - 7 user, 5 task, 61 entri audit.

  Dump membawa `REVOKE CONNECT,TEMPORARY ON DATABASE kbt FROM PUBLIC` dan `GRANT CONNECT` untuk `kbt_migrator`
  dan `kbt_app`. `audit-verify` pada salinan, dijalankan sebagai role runtime, menghasilkan `ok` (61). Database
  sementara kemudian dihapus.
- **Kontrol negatif:** setelah `GRANT CONNECT, TEMPORARY ON DATABASE kbt TO PUBLIC`, drill gagal (`make` exit 2).
  Grant dicabut kembali, `datacl` kembali `{postgres=CTc,kbt_migrator=c,kbt_app=c}`, dan dump yang buruk dihapus.
- **Restore in-place** (`docs/runbooks/BACKUP_RESTORE.md`):
  1. backup;
  2. hentikan edge, web, dan api;
  3. `DROP DATABASE kbt WITH (FORCE)`;
  4. `pg_restore --create`;
  5. cabut sesi yang hidup kembali (18 sesi);
  6. `up --force-recreate`.

  Hasilnya: ACL database identik, jumlah baris 7/3/45, migrate exit 0, `audit-verify` ok, dan skenario E2E "Owner
  membuat task" serta "Stock operator tidak bisa…" lulus.

### 4.6 Rotasi secret (`docs/runbooks/SECRET_MANAGEMENT.md` §3.1–3.6)

| Secret | Bukti nilai baru dipakai | Bukti nilai lama ditolak |
|---|---|---|
| `audit_hmac_keys` (kunci baru di depan) | entri baru ditandatangani kid baru; `audit-verify` ok | verifikasi **hanya** dengan kunci baru → `first_bad_seq: 1`, exit 2. Artinya kunci lama memang harus disimpan. |
| `db_app_password` | `/readyz` ready | `password authentication failed`; kedua password tidak muncul di log container |
| `db_migrator_password` | migrate exit 0 | ditolak |
| `redis_password` | `PONG` | `WRONGPASS` |
| `oidc_client_secret` | login E2E ok; token endpoint → `400 invalid_grant` (klien terautentikasi) | `401 invalid_client` |
| `postgres_password` | `make backup` ok | ditolak |

### 4.7 Latihan break-glass (salinan restore `kbt_breakglass`)

1. Suspend Owner dan cabut 15 sesinya.
2. `bootstrap-owner` dengan email yang sama ditolak (`e-mail already registered`).
3. `bootstrap-owner` dengan email baru diterima: status `INVITED`, teraudit `system.bootstrap_owner`.
4. Percobaan berikutnya ditolak (`an owner already exists`).
5. `audit-verify` ok (46). Database salinan dihapus.

`check-config` di container migrate menghasilkan `ok` (env `local`).

## 5. Bukti bahwa tes bisa gagal (non-vakum)

Tes yang belum pernah terlihat gagal tidak dianggap bukti. Kontrol yang dijalankan:

| Tes / pemeriksaan | Cara dirusak | Hasil |
|---|---|---|
| E2E CSRF | API tanpa middleware CSRF | logout palsu `204`, tes gagal (`Expected: 403`) |
| E2E `X-Forwarded-For` | edge meneruskan header klien | tes gagal (`Expected: not "203.0.113.9"`) |
| E2E CSP | edge membuang header CSP | tes gagal (`Received string: ""`) |
| CSP sungguhan | skrip inline tanpa nonce disisipkan ke respons `/login` asli | diblokir browser; pesan konsol cocok dengan listener tes |
| Tes kebocoran log | (temuan) handler log terikat ke stdout sebelum `capsys` memasang patch, sehingga tes tidak melihat output apa pun | diperbaiki; tes sekarang membaca output yang sebenarnya |
| Restore drill (ACL DB) | `GRANT … TO PUBLIC` sebelum dump | drill gagal |
| Allowlist gitleaks | canary + sufiks; API key acak di baris yang sama | keduanya tetap dilaporkan (exit 1) |
| Rantai audit | verifikasi tanpa kunci lama | `first_bad_seq: 1`, exit 2 |
| Tes drift skema | kolom tambahan dan perubahan tipe pada model | tes gagal, lalu model dipulihkan |

## 6. Temuan selama implementasi dan validasi (sudah diperbaiki)

1. **ACL Redis memblokir login.** ACL awal mengizinkan `incr`, padahal redis-py mengirim `INCRBY`. Akibatnya
   limiter login gagal tertutup (login mati) dan limiter API gagal terbuka. Ditemukan oleh E2E pertama.
   Perbaikan: ACL diperbaiki, dan `test_redis_acl.py` kini menjalankan login dan rate limiter sungguhan dengan
   aturan yang dibaca dari `infra/redis/start.sh`.
2. **Tes kebocoran log vakum** (lihat §5). Diperbaiki.
3. **Tes integritas DB yang direncanakan belum ditulis.** Ditambahkan di `7c1b69a`:
   - scope grant GLOBAL vs unit;
   - grant GLOBAL ganda;
   - parent task harus satu unit;
   - `SET row_security = off` tidak membuka RLS.
4. **Bundle check selalu exit 2 di CI dan Makefile.** Skrip menolak berjalan tanpa `BUNDLE_CANARIES`, yang memang
   perilaku fail-closed. CI dan `make bundle-check` sekarang build dengan nilai canary.
5. **gitleaks menandai string canary** (4 temuan `generic-api-key`). Diatasi dengan allowlist yang mencocokkan
   bentuk persisnya `^canary-[a-z0-9-]+-[0-9a-f]{6}$` pada nilai secret saja. Kontrol negatif ada di §5.
6. **Restore drill tidak melihat ACL tingkat database** (restore tanpa `--create`). Pemeriksaan isi dump
   ditambahkan, berikut kontrol negatifnya.
7. **Konflik serialisasi/deadlock di administrasi user menjadi 503.** Sekarang dipetakan ke `409 CONFLICT`, dan
   administrasi user diserialkan dengan `pg_advisory_xact_lock`.
8. **ruff belum pernah dijalankan untuk `tests/`.** Ada 42 temuan, sudah dirapikan.
9. **Draf runbook rotasi password superuser salah.** `cat /run/secrets/…` di container yang belum dibuat ulang
   membaca inode lama, sehingga password lama di-set ulang. Ditulis ulang (buat ulang container dulu, password
   lama lewat env) dan divalidasi.
10. **Komentar `dev-secrets.sh` menyarankan `make reset` untuk rotasi**, padahal itu destruktif. Diganti dengan
    `ALTER ROLE` dan membuat ulang container.
11. **Pemindaian karakter tersembunyi pertama vakum.** `grep -P` gagal diam-diam untuk code point di atas 0xFF
    tanpa locale UTF-8. Diulang dengan `LC_ALL=C.UTF-8` dan kontrol positif.
12. **Dokumen yang tidak akurat dikoreksi:**
    - DESIGN §6: login gagal = redirect, bukan 503;
    - rencana Task 7: login ke-21 = redirect `rate_limited`, bukan 429;
    - nama secret di DESIGN §9 dan klaim Trivy;
    - klaim header `Server` di threat model T18;
    - catatan versi Node di Makefile;
    - dua baris troubleshooting.
13. **`make help` tidak menampilkan `make e2e`.** Regex-nya hanya menerima huruf dan tanda hubung, padahal
    README dan CLAUDE.md merujuk ke `make help`. Diperbaiki: regex sekarang juga menerima angka.
14. **Bump TypeScript 7 dari Dependabot merusak lint.** `.github/dependabot.yml` kini mengabaikan bump major
    `typescript` sampai typescript-eslint mendukung TS 7. `@types/node` juga ditahan di major yang sesuai
    `engines` (Node 22), supaya type checker tidak menerima API yang tidak ada di runtime minimum.

## 7. Belum divalidasi atau belum dikerjakan

| Item | Status | Dampak / langkah berikutnya |
|---|---|---|
| Scan CVE image (Trivy atau sejenisnya) | belum: binary tidak bisa diunduh di lingkungan ini | CVE di image dasar tidak terdeteksi. Tambahkan job scan di CI. |
| CI sebagai gate wajib | belum: `main` belum menjadi branch default dan belum diproteksi | Setting repository yang hanya bisa diubah pemilik. Wajibkan kelima job CI lulus sebelum merge. |
| Action GitHub dipin per SHA | belum: masih per tag mayor | risiko rantai pasok (A8) |
| Image dasar dipin per digest | belum: per tag versi | risiko rantai pasok |
| Batas memori/CPU container, rate limit di edge | belum | risiko DoS di lingkungan bersama |
| Pembacaan audit ikut diaudit | belum | siapa membaca audit tidak tercatat |
| Pemotongan ekor rantai audit | tidak terdeteksi tanpa jangkar eksternal | prosedur manual ada di runbook |
| IdP produksi, MFA produksi, TLS, secret manager/KMS | belum dipilih (keputusan terbuka) | blocker go-live |
| Backup terenkripsi, staging, retensi | belum | backup lokal tidak terenkripsi |
| Alerting, kontak insiden | belum | insiden hanya terlihat bila ada yang membaca log |
| CLI teraudit untuk pencabutan sesi massal / break-glass | belum: masih SQL manual (runbook) | langkah darurat tidak tercatat di rantai audit |
| Browser selain Chromium, uji aksesibilitas, uji beban | belum | — |
| Lingkungan pengembang di macOS/Windows | belum | hanya Linux yang teruji |

## 8. Status GitHub

Semua PR di bawah dibuka otomatis oleh Dependabot setelah `.github/dependabot.yml` masuk ke branch default, dan
semuanya menargetkan `claude/vibrant-wozniak-5rf6hg`.

| PR | Perubahan | CI | Rekomendasi |
|---|---|---|---|
| #1 | `actions/setup-python` 5→7 | hijau | tinjau; sebaiknya sekalian pin SHA |
| #2 | `actions/checkout` 4→7 | hijau | tinjau; sebaiknya sekalian pin SHA |
| #3 | `actions/setup-node` 4→7 | hijau | tinjau; sebaiknya sekalian pin SHA |
| #4 | `typescript` 6.0.3→7.0.2 | **merah** (lint) | ditutup otomatis oleh Dependabot setelah aturan ignore masuk (`5c668dd`) |
| #5 | `@types/node` 22→26 | hijau | ditutup otomatis oleh Dependabot setelah aturan ignore masuk. Alasannya: tipe Node 26 melebihi runtime minimum 22. |
| #6 | `eslint` 9→10 | hijau | tinjau changelog sebelum merge |

PR-PR ini menargetkan branch kerja, bukan `main`. Sebaiknya jangan di-merge selama PR #7 ditinjau, agar riwayat
branch kerja tidak berubah di tengah review. Setelah PR #7 masuk dan `main` menjadi branch default, Dependabot akan
membuka PR baru ke `main`. [Kemungkinan Besar]

## 9. Cara mengulang validasi

```bash
make secrets && make up          # stack di http://localhost:3000
make test-services               # PostgreSQL/Redis sementara untuk tes backend
make check                       # lint, tipe, tes, scan, bundle canary, gitleaks
make e2e                         # Playwright terhadap stack yang berjalan
make audit-verify
make backup && make restore-drill
```

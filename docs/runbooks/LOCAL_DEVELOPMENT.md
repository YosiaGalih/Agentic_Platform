# Runbook — Menjalankan dan menguji secara lokal

- **Lingkup:** stack pengembangan lokal (Docker Compose). **Bukan** konfigurasi produksi: dev IdP, HTTP tanpa
  TLS, dan secret acak per mesin hanya untuk laptop developer.
- **Terkait:** ADR-007 (topologi), `SECRET_MANAGEMENT.md`, `BACKUP_RESTORE.md`, `INCIDENT_RESPONSE.md`.

## 1. Prasyarat

| Alat | Versi yang dipakai saat validasi | Catatan |
|---|---|---|
| Docker Engine + Compose v2 | Docker 29.9.3, Compose 5.7.1 | Harus mendukung `docker compose up --wait` |
| GNU Make | 4.3 | |
| uv | 0.11.32 | Untuk test/lint backend dan dev IdP (Python 3.13, dipasang otomatis oleh uv) |
| Node.js | 22.23.5 (lokal), 24 (image & CI) | `package.json` mensyaratkan `>=22.12.0` |

Port `127.0.0.1:3000` (aplikasi) dan `127.0.0.1:9000` (dev IdP) harus kosong. Keduanya bisa diganti lewat
`.env` (salin dari `.env.example`; file ini hanya untuk substitusi variabel Compose, **tidak** dibaca aplikasi
dan tidak boleh berisi secret).

Memori (diukur 2026-12-12, stack idle): seluruh stack memakai ±1,5 GiB RAM, dan ±0,95 GiB di antaranya adalah
clamd (batas container 3 GiB). Container tes backend (`make test-services`) menambah ±1,1 GiB karena menjalankan
clamd kedua.

### 1.1 Docker Desktop (Windows dan macOS)

Belum diuji di Docker Desktop sungguhan: validasi dan CI berjalan di Linux.

**Windows** memakai WSL2; `make` dan skrip repo butuh shell Linux.

1. PowerShell sebagai administrator: `wsl --install -d Ubuntu`, lalu restart dan buat user Ubuntu.
2. Docker Desktop, Settings > Resources > WSL integration: nyalakan **Ubuntu**, lalu "Apply & restart".
3. Semua perintah berikutnya dijalankan di terminal **Ubuntu**, dan repo di-clone ke folder home Ubuntu (`~`), bukan
   `/mnt/c/...`: izin file `.secrets/` tidak berlaku di sana dan aksesnya lambat.

```bash
sudo apt update && sudo apt install -y git make
git clone https://github.com/YosiaGalih/Agentic_Platform.git ~/Agentic_Platform
cd ~/Agentic_Platform
make up
```

**macOS:** pasang Docker Desktop dan alat baris perintah Xcode (`xcode-select --install`), lalu perintah yang sama tanpa
`apt`. Semua image tersedia untuk amd64 dan arm64, jadi Mac Apple Silicon tidak memakai emulasi.

Beri Docker minimal 8 GB memori: stack idle memakai ±1,5 GiB, tetapi build dan render butuh lebih. Untuk menjalankan
aplikasi saja, uv dan Node.js tidak diperlukan.

| Gejala | Tindakan |
|---|---|
| `make up` berhenti karena batas tunggu 240 detik | jalankan `make up` lagi; `clamav` memuat signature sampai ±3 menit |
| `set: Illegal option -` atau `no such file or directory` pada file `.sh` | file ter-checkout dengan CRLF: hapus clone, lalu clone ulang dari terminal Ubuntu |
| `no matching manifest for linux/arm64` | versi lama memakai image `clamav` tanpa arm64: `git pull`, lalu nyalakan lagi |
| port 3000 atau 9000 sudah terpakai | salin `.env.example` ke `.env`, ganti `KBT_HTTP_PORT` atau `KBT_IDP_PORT` sebelum start pertama yang berhasil |
| semua user ditolak (`access_denied`) setelah `KBT_IDP_PORT` diganti | user terikat ke alamat IdP saat dibuat: kembalikan port lama, atau `make reset` (menghapus semua data lokal) |
| halaman menjawab 421 | buka `http://localhost:3000`, bukan `127.0.0.1` |

## 2. Menjalankan

```bash
make up
```

`make up` = `make secrets` (buat secret acak di `./.secrets` bila belum ada) → `make build` (4 image: api,
dev-idp, web, storage) → `docker compose up -d --wait`. Urutan start yang dijaga Compose:

1. `postgres`, lalu `db-roles` (sekali jalan) — `infra/postgres/roles.sh` membuat role yang belum ada dan
   menerapkan ulang atribut serta password-nya: `kbt_migrator` (pemilik schema `app`), `kbt_app` (runtime API,
   limit 50 koneksi), `kbt_agent_worker` (worker agent), `kbt_media` (media worker, Phase 2) dan `kbt_scheduler`
   (penjadwal otomatisasi, Phase 6, limit 5 koneksi); keempat role
   runtime `NOBYPASSRLS` dan tidak memiliki objek apa pun. Saat volume masih kosong, initdb menjalankan skrip
   yang sama; volume lama mendapat role baru tanpa `make reset`.
2. `redis` — `infra/redis/start.sh` menulis konfigurasi ACL (user `default` mati; `kbt_api` hanya boleh
   `oidc:tx:*` dan `rl:*` dengan perintah yang dipakai aplikasi).
3. `dev-idp` — IdP OpenID Connect lokal (ADR-006).
4. `migrate` (sekali jalan, setelah `db-roles`) — `alembic upgrade head` → `sync-rbac` → `sync-agents` →
   `seed-dev` → `audit-verify`. Bila salah satu gagal, `api` dan `worker` tidak start.
5. `storage` (VersityGW, image `kbt-storage:dev`, uid 10001) — object storage privat. Port S3 7070 dan admin
   7071 hanya ada di jaringan internal `storage`; objek, metadata, dan akun disimpan di volume `storagedata`
   (direktori 0700, file 0600). Lalu `storage-init` (sekali jalan, image `kbt-api:dev`) membuat atau
   memperbarui akun `api` dan `media`, bucket `kbt-incoming`, `kbt-media`, `kbt-quarantine`, dan bucket
   policy-nya. Bila `storage-init` gagal, `api` tidak start.
6. `clamav` (clamd 1.5.5) — hanya di jaringan internal `scan`. Signature berasal dari image (freshclam mati,
   tanpa internet), jadi umur signature sama dengan umur image. Container baru healthy setelah signature dimuat
   (`start_period` 180 detik).
7. `api` (setelah `migrate` dan `storage-init`), `worker` (setelah `migrate`), `web`, lalu `edge` (nginx, setelah
   `api`, `web`, dan `storage`), yang menjadi satu-satunya pintu masuk aplikasi.

Buka **http://localhost:3000** (harus `localhost`; Host lain, termasuk `127.0.0.1`, dijawab `421` oleh edge),
klik **Masuk dengan SSO**, pilih user di form dev IdP, centang/kosongkan **Simulasikan MFA berhasil**, lalu
**Masuk**.

### User demo

| Email | Role | Scope | Wajib MFA |
|---|---|---|---|
| `owner@kbt.test` | Owner | GLOBAL | ya |
| `admin@kbt.test` | Administrator | GLOBAL | ya |
| `stock@kbt.test` | Stock operator | `STOCK_VIDEO` | tidak |
| `client@kbt.test` | Creative operator | `CLIENT_SERVICES` | tidak |
| `sales@kbt.test` | Sales/CS | `CLIENT_SERVICES` | tidak |
| `kopi@kbt.test` | Marketing operator | `KOPI_RETAIL` | tidak |
| `kasir@kbt.test` | Sales/CS (kasir) | `KOPI_RETAIL` | tidak |
| `finance@kbt.test` | Finance | GLOBAL | tidak |
| `auditor@kbt.test` | Viewer/Auditor | GLOBAL | tidak |
| `outsider@kbt.test` | — (dikenal dev IdP, tidak dikenal aplikasi) | — | — |

User aplikasi dibuat oleh `python -m app.cli seed-dev`, yang menolak berjalan di luar `APP_ENV=local|test`.
Owner tanpa MFA ditolak (`mfa_required`); `outsider` ditolak (`access_denied`).

## 3. Topologi

```
browser ──> edge (nginx, 127.0.0.1:3000) ──/api/*──────────> api:8000 ──> postgres, redis  (jaringan data, internal)
                                         ├──/kbt-incoming/─> storage:7070  (PUT saja)      (storage, internal)
                                         ├──/kbt-media/────> storage:7070  (GET/HEAD saja) (storage, internal)
                                         └──/*─────────────> web:3000                      (edge_web, internal)
browser ──> dev-idp (127.0.0.1:9000)  <── back-channel api (jaringan idp, internal)
worker ──> postgres                                                                        (data, internal)
scheduler ──> postgres (tanpa port, tanpa internet, tanpa kunci AI)                        (data, internal)
db-roles, migrate (sekali jalan) ──> postgres
storage-init (sekali jalan) ──> storage:7070 (S3) dan storage:7071 (admin)                 (storage, internal)
clamav:3310 — belum ada pemakai sampai media worker (Phase 2)                              (scan, internal)
```

- Hanya `edge` dan `dev-idp` yang mem-publish port, dan hanya di `127.0.0.1`. Jaringan `edge_web`, `edge_api`,
  `data`, `idp`, `storage`, dan `scan` adalah `internal: true` (tanpa akses internet).
- `api` **tidak** ada di jaringan `storage`. API hanya menandatangani URL untuk `APP_BASE_URL` dan tidak pernah
  terhubung ke storage. Browser mengunggah dan mengunduh lewat edge.
- Edge hanya meneruskan dua prefix ke storage. `/kbt-incoming/` menerima `PUT` saja (maks 2 GiB, body di-stream
  tanpa buffer). `/kbt-media/` menerima `GET`/`HEAD` saja. Metode lain dijawab `405`. Bucket `kbt-quarantine`,
  admin API, dan path lain tidak bisa dicapai dari luar (`404`). `Host` diteruskan apa adanya karena tanda tangan
  SigV4 mengikat host. Cookie dan semua header forwarding dibuang. Respons storage diberi `nosniff`, CSP
  `default-src 'none'; sandbox`, `Cross-Origin-Resource-Policy: same-origin`, `Cache-Control: private, no-store`,
  dan `Referrer-Policy: no-referrer`.
- `web` tidak punya rute ke `api` (rewrite `/api/*` di `next.config.ts` hanya terpakai pada `npm run dev` tanpa
  Compose). Browser memanggil `/api/*` di origin yang sama, dan edge yang meneruskannya ke `api`.
- Edge menimpa `X-Forwarded-For` dengan alamat peer, membuang `Forwarded`/`X-Forwarded-Host`/`X-Real-IP`/
  `X-Request-ID` dari klien, dan `api` hanya mempercayai header forwarding dari IP tetap edge
  (`KBT_EDGE_NET_PREFIX.2`, default `10.213.47.2`).
- Semua container: user non-root, root filesystem read-only, `cap_drop: ALL`, `no-new-privileges`, `pids_limit`,
  rotasi log json-file. Belum ada batas memori/CPU kecuali `clamav` (3 GiB); lihat
  `security/THREAT_MODEL_PHASE0.md`.

## 4. Perintah harian

| Perintah | Fungsi |
|---|---|
| `make ps` / `make logs` | status / ikuti log semua service (log API berupa JSON terstruktur dengan `request_id`) |
| `make down` | hentikan stack, data tetap ada |
| `make reset` | **destruktif**: hentikan stack dan hapus semua volume lokal (database, object storage, spool media) |
| `make scheduler-logs` | ikuti log penjadwal otomatisasi (`AUTOMATION_OPERATIONS.md`) |
| `make audit-verify` | verifikasi rantai hash audit database lokal |
| `make backup` / `make restore-drill` | lihat `BACKUP_RESTORE.md` |
| `make help` | daftar semua target |

Setelah mengubah file di `.secrets/`, container yang memakainya **harus dibuat ulang** — lihat
`SECRET_MANAGEMENT.md` §3.

Selama PR Phase 2 belum di-merge, migrasi `0003_creative_studio` masih boleh berubah. Alembic tidak menjalankan
ulang migrasi yang sudah tercatat, jadi database lokal yang dimigrasikan dengan isi `0003` yang lebih lama tidak
mendapat tabel atau kolom barunya. Gejalanya: API menjawab 500 dan log-nya berisi `column … does not exist`.
Jalankan `make reset` lalu `make up` (semua data lokal hilang).

Hal yang sama berlaku untuk migrasi terbaru sampai PR-nya di-merge; pada Phase 6 itu `0008_controlled_autonomy`.

## 5. Pengujian

| Perintah | Isi |
|---|---|
| `make test-backend` | menyalakan container tes sekali pakai (`make test-services`): PostgreSQL `127.0.0.1:55432`, Redis `127.0.0.1:56379`, VersityGW `127.0.0.1:57070` (S3) dan `127.0.0.1:57071` (admin), clamd `127.0.0.1:53310`. Lalu pytest unit + integrasi dengan coverage cabang. Start pertama clamd bisa memakan waktu sampai 3 menit (memuat signature) |
| `make test-idp` | tes dev IdP |
| `make test-frontend` | Vitest |
| `make e2e` | Playwright terhadap stack yang sedang jalan (`make up` dulu); `E2E_BASE_URL` default `http://localhost:3000`. Bila browser Playwright tidak bisa diunduh tetapi Chromium sudah terpasang: `PW_CHROMIUM_PATH=/path/chromium make e2e`. Seluruh tes datang dari satu alamat, jadi stack lokal memakai batas 6.000 permintaan per menit; server tetap 600 |
| `make lint` / `make typecheck` | ruff + eslint / mypy strict + tsc |
| `make scan` | bandit, pip-audit `--strict`, `npm audit --omit=dev` |
| `make bundle-check` | build frontend dengan nilai *canary* di posisi secret server, lalu buktikan tidak ada canary di output build |
| `make secret-scan` | gitleaks atas seluruh riwayat git (perlu gitleaks ≥ 8.25) |
| `make check` | semua di atas kecuali E2E (setara job CI non-E2E) |
| `make loadtest` / `make loadtest-down` | uji beban Kopi di database sekali pakai miliknya sendiri, ±15-20 menit, bukan bagian `make check` atau CI (`backend/loadtest/README.md`, ADR-025) / hapus wadahnya |
| `make test-services-down` | hapus container tes backend |

Tes backend memakai database acak per sesi di container tes, bukan database stack Compose. Object storage tes
memakai image VersityGW upstream yang sama dengan flag yang sama seperti `infra/storage/start.sh`, dengan data
di tmpfs. Fixture sesi pytest menjalankan provisioning yang sama dengan `storage-init`.

## 6. Troubleshooting

| Gejala | Kemungkinan penyebab | Tindakan |
|---|---|---|
| `/login?error=unavailable` | Redis atau dev IdP tidak terjangkau (login sengaja *fail closed*) | `make ps`; `docker compose logs api \| grep login_` |
| `/login?error=rate_limited` | > 20 percobaan login/menit dari IP yang sama | tunggu 1 menit |
| `421 Misdirected Request` | aplikasi dibuka bukan lewat `http://localhost:<port>` | pakai `localhost` |
| `api` tidak start, `migrate` exit ≠ 0 | migrasi/`audit-verify` gagal | `docker compose logs migrate`; bila `audit-verify` gagal ikuti `INCIDENT_RESPONSE.md` §4 |
| `api` tidak start, `storage-init` exit ≠ 0 | kredensial storage tidak valid, root key berbeda dari yang dipakai `storage`, atau storage tidak healthy | `docker compose logs storage-init` (hanya mencetak nama field atau status HTTP, tanpa secret); untuk rotasi ikuti `SECRET_MANAGEMENT.md` §3.7 |
| `make up` lama menunggu `clamav` | clamd sedang memuat signature (`start_period` 180 detik) | tunggu; `docker compose logs clamav` |
| Upload/unduhan lewat edge `403` | URL bertanda tangan kedaluwarsa, diubah, atau dibuat dengan secret lama setelah rotasi | minta URL baru dari API |
| Build image gagal karena TLS (proxy perusahaan), termasuk `make test-services` atau `make check` yang gagal di `pip install` saat membangun image sandbox | CA proxy tidak dipercaya | tambahkan `EXTRA_CA_FILE=/path/ca.crt` ke `make build`, `make up`, `make test-services`, atau `make check` (dipasang via BuildKit secret, tidak masuk layer image) |
| Pull image dari Docker Hub diblokir | kebijakan jaringan | tarik tag yang sama dari mirror resmi yang diizinkan, bandingkan digest-nya dengan Docker Hub, lalu `docker tag` ke nama aslinya |
| Login berhasil tetapi langsung keluar lagi | browser tidak menyimpan cookie `Secure`/`__Host-` di `http://localhost` | hanya Chromium (Playwright) yang sudah diuji; pakai Chromium/Chrome |

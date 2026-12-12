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

## 2. Menjalankan

```bash
make up
```

`make up` = `make secrets` (buat secret acak di `./.secrets` bila belum ada) → `make build` (3 image) →
`docker compose up -d --wait`. Urutan start yang dijaga Compose:

1. `postgres`, lalu `db-roles` (sekali jalan) — `infra/postgres/roles.sh` membuat role yang belum ada dan
   menerapkan ulang atribut serta password-nya: `kbt_migrator` (pemilik schema `app`), `kbt_app` (runtime API,
   limit 50 koneksi), `kbt_agent_worker` (worker agent) dan `kbt_media` (media worker, Phase 2); ketiga role
   runtime `NOBYPASSRLS` dan tidak memiliki objek apa pun. Saat volume masih kosong, initdb menjalankan skrip
   yang sama; volume lama mendapat role baru tanpa `make reset`.
2. `redis` — `infra/redis/start.sh` menulis konfigurasi ACL (user `default` mati; `kbt_api` hanya boleh
   `oidc:tx:*` dan `rl:*` dengan perintah yang dipakai aplikasi).
3. `dev-idp` — IdP OpenID Connect lokal (ADR-006).
4. `migrate` (sekali jalan, setelah `db-roles`) — `alembic upgrade head` → `sync-rbac` → `sync-agents` →
   `seed-dev` → `audit-verify`. Bila salah satu gagal, `api` dan `worker` tidak start.
5. `api`, `web`, lalu `edge` (nginx) yang menjadi satu-satunya pintu masuk aplikasi.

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
| `kopi@kbt.test` | Marketing operator | `KOPI_RETAIL` | tidak |
| `finance@kbt.test` | Finance | GLOBAL | tidak |
| `auditor@kbt.test` | Viewer/Auditor | GLOBAL | tidak |
| `outsider@kbt.test` | — (dikenal dev IdP, tidak dikenal aplikasi) | — | — |

User aplikasi dibuat oleh `python -m app.cli seed-dev`, yang menolak berjalan di luar `APP_ENV=local|test`.
Owner tanpa MFA ditolak (`mfa_required`); `outsider` ditolak (`access_denied`).

## 3. Topologi

```
browser ──> edge (nginx, 127.0.0.1:3000) ──/api/*──> api:8000 ──> postgres, redis   (jaringan data, internal)
                                         └──/*─────> web:3000                       (edge_web, internal)
browser ──> dev-idp (127.0.0.1:9000)  <── back-channel api (jaringan idp, internal)
migrate (sekali jalan) ──> postgres
```

- Hanya `edge` dan `dev-idp` yang mem-publish port, dan hanya di `127.0.0.1`. Jaringan `edge_web`, `edge_api`,
  `data`, `idp` adalah `internal: true` (tanpa akses internet).
- `web` tidak punya rute ke `api` (rewrite `/api/*` di `next.config.ts` hanya terpakai pada `npm run dev` tanpa
  Compose). Browser memanggil `/api/*` di origin yang sama, dan edge yang meneruskannya ke `api`.
- Edge menimpa `X-Forwarded-For` dengan alamat peer, membuang `Forwarded`/`X-Forwarded-Host`/`X-Real-IP`/
  `X-Request-ID` dari klien, dan `api` hanya mempercayai header forwarding dari IP tetap edge
  (`KBT_EDGE_NET_PREFIX.2`, default `10.213.47.2`).
- Semua container: user non-root, root filesystem read-only, `cap_drop: ALL`, `no-new-privileges`, `pids_limit`,
  rotasi log json-file. Belum ada batas memori/CPU (lihat `security/THREAT_MODEL_PHASE0.md`).

## 4. Perintah harian

| Perintah | Fungsi |
|---|---|
| `make ps` / `make logs` | status / ikuti log semua service (log API berupa JSON terstruktur dengan `request_id`) |
| `make down` | hentikan stack, data tetap ada |
| `make reset` | **destruktif**: hentikan stack dan hapus volume database lokal |
| `make audit-verify` | verifikasi rantai hash audit database lokal |
| `make backup` / `make restore-drill` | lihat `BACKUP_RESTORE.md` |
| `make help` | daftar semua target |

Setelah mengubah file di `.secrets/`, container yang memakainya **harus dibuat ulang** — lihat
`SECRET_MANAGEMENT.md` §3.

## 5. Pengujian

| Perintah | Isi |
|---|---|
| `make test-backend` | menyalakan PostgreSQL/Redis sekali pakai (`127.0.0.1:55432`, `127.0.0.1:56379`), lalu pytest unit + integrasi dengan coverage cabang |
| `make test-idp` | tes dev IdP |
| `make test-frontend` | Vitest |
| `make e2e` | Playwright terhadap stack yang sedang jalan (`make up` dulu); `E2E_BASE_URL` default `http://localhost:3000` |
| `make lint` / `make typecheck` | ruff + eslint / mypy strict + tsc |
| `make scan` | bandit, pip-audit `--strict`, `npm audit --omit=dev` |
| `make bundle-check` | build frontend dengan nilai *canary* di posisi secret server, lalu buktikan tidak ada canary di output build |
| `make secret-scan` | gitleaks atas seluruh riwayat git (perlu gitleaks ≥ 8.25) |
| `make check` | semua di atas kecuali E2E (setara job CI non-E2E) |
| `make test-services-down` | hapus container tes backend |

Tes backend memakai database acak per sesi di container tes, bukan database stack Compose.

## 6. Troubleshooting

| Gejala | Kemungkinan penyebab | Tindakan |
|---|---|---|
| `/login?error=unavailable` | Redis atau dev IdP tidak terjangkau (login sengaja *fail closed*) | `make ps`; `docker compose logs api \| grep login_` |
| `/login?error=rate_limited` | > 20 percobaan login/menit dari IP yang sama | tunggu 1 menit |
| `421 Misdirected Request` | aplikasi dibuka bukan lewat `http://localhost:<port>` | pakai `localhost` |
| `api` tidak start, `migrate` exit ≠ 0 | migrasi/`audit-verify` gagal | `docker compose logs migrate`; bila `audit-verify` gagal ikuti `INCIDENT_RESPONSE.md` §4 |
| Build image gagal karena TLS (proxy perusahaan) | CA proxy tidak dipercaya | `make build EXTRA_CA_FILE=/path/ca.crt` (dipasang via BuildKit secret, tidak masuk layer image) |
| Pull image dari Docker Hub diblokir | kebijakan jaringan | tarik tag yang sama dari mirror resmi yang diizinkan, bandingkan digest-nya dengan Docker Hub, lalu `docker tag` ke nama aslinya |
| Login berhasil tetapi langsung keluar lagi | browser tidak menyimpan cookie `Secure`/`__Host-` di `http://localhost` | hanya Chromium (Playwright) yang sudah diuji; pakai Chromium/Chrome |

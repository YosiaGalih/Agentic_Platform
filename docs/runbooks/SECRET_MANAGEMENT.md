# Runbook — Manajemen dan rotasi secret

- **Terkait:** ADR-004, CLAUDE.md aturan #1 dan #10, `INCIDENT_RESPONSE.md` §3, `LOCAL_DEVELOPMENT.md`.
- **Status validasi:** keenam prosedur di §3 dijalankan di stack lokal pada 2026-12-11, dan hasilnya dicatat di
  setiap bagian. Belum ada lingkungan produksi, jadi §4 adalah rancangan dan **belum** pernah diuji.

## 1. Inventaris secret

| Secret (nama file = nama field) | Dipakai oleh (Compose) | Format | Catatan |
|---|---|---|---|
| `database_url` | `migrate`, `api` | `postgresql://kbt_app:<pw>@host:5432/kbt` | turunan dari `db_app_password` |
| `agent_worker_database_url` | `worker` (dipasang sebagai `database_url`) | DSN role `kbt_agent_worker` | turunan dari `db_agent_worker_password` (Phase 2) |
| `migration_database_url` | `migrate` | DSN role `kbt_migrator` | turunan dari `db_migrator_password` |
| `redis_url` | `migrate`, `api` | `redis://kbt_api:<pw>@redis:6379/0` | turunan dari `redis_password` |
| `oidc_client_secret` | `dev-idp`, `migrate`, `api` | string acak 48 karakter | produksi: diterbitkan IdP |
| `audit_hmac_keys` | `migrate`, `api`, `worker` | `kid:<base64url ≥ 32 byte>[,kid:…]`; kunci pertama aktif | `kid` = `[A-Za-z0-9_-]{1,40}` |
| `postgres_password` | `postgres` (initdb), `db-roles`, `make backup`, `make restore-drill` | acak 40 karakter | superuser, hanya lokal |
| `db_migrator_password`, `db_app_password`, `db_media_password`, `db_agent_worker_password` | `postgres` (initdb), `db-roles` | acak 40 karakter | `db-roles` (`infra/postgres/roles.sh`) membuat role yang belum ada dan menerapkan ulang password setiap `make up` |
| `redis_password` | `redis` (hash ACL dibuat setiap start) | acak 40 karakter | |

Di repo **tidak ada** API key Anthropic, token OAuth integrasi, atau secret pembayaran. Ketiganya baru
muncul di Phase 1+ dan wajib mengikuti aturan yang sama.

## 2. Aturan dan cara aplikasi membaca secret

- Aplikasi membaca secret lewat pydantic-settings dengan `secrets_dir = KBT_SECRETS_DIR` (Compose:
  `/run/secrets`). Satu secret = satu file. **Variabel lingkungan dengan nama yang sama menang atas file**,
  jadi jangan pernah men-set `DATABASE_URL`, `AUDIT_HMAC_KEYS`, dan seterusnya sebagai env var di samping file
  secret.
- Compose memasang secret sebagai file read-only. Tidak ada secret di `environment:`, di image (lihat
  `.dockerignore`; CA perusahaan masuk lewat BuildKit secret), di Git (`.secrets/` dan `.env*` di-gitignore;
  gitleaks di CI), atau di bundle frontend (`make bundle-check`).
- Log dan metadata audit selalu diredaksi (kunci sensitif dan pola token). Error API tidak pernah memuat nilai
  secret.
- `python -m app.cli check-config` memvalidasi konfigurasi tanpa mencetak nilai. Di `staging`/`production`,
  validasi gagal tertutup bila: base URL/issuer bukan https, issuer adalah host lokal/dev, DSN database tanpa
  TLS, Redis bukan `rediss://`, password/secret < 16 karakter atau berupa placeholder, `ALLOWED_HOSTS` kosong
  atau `*`, atau dokumentasi API aktif.
- `scripts/dev-secrets.sh` (`make secrets`) hanya membuat file yang belum ada dan **selalu** menurunkan ulang
  keempat URL. Penulisan memakai `mv` (inode baru), sehingga container yang sedang jalan tetap melihat nilai
  lama sampai **dibuat ulang** (`--force-recreate`). `docker compose restart` saja tidak cukup untuk dijadikan
  pegangan.

## 3. Rotasi di stack lokal

Lakukan dari root repo dengan stack berjalan. Setiap langkah `--force-recreate` menyebut **semua** container
yang memasang secret tersebut (tabel §1).

### 3.1 Kunci HMAC audit (`audit_hmac_keys`) — tervalidasi

Kunci lama **tidak boleh dihapus**: entri lama tetap diverifikasi dengan `hmac_key_id`-nya sendiri.

```bash
# 1. Catat kepala rantai saat ini di luar sistem (tiket/catatan rotasi): jangkar terhadap pemotongan ekor.
docker compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql --host=127.0.0.1 --username=postgres --dbname=kbt -At' <<'SQL'
SELECT seq, hmac_key_id, encode(entry_hash, 'hex'), now() FROM app.audit_logs ORDER BY seq DESC LIMIT 1;
SQL
```

```bash
# 2. Taruh kunci baru di DEPAN keyring (kunci pertama = aktif).
new_kid="local-$(date -u +%Y%m%dT%H%M)"
new_key="$(head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=\n')"
( umask 077 && printf '%s:%s,%s' "$new_kid" "$new_key" "$(cat .secrets/audit_hmac_keys)" > .secrets/.audit_hmac_keys.tmp )
chmod 0644 .secrets/.audit_hmac_keys.tmp && mv -f .secrets/.audit_hmac_keys.tmp .secrets/audit_hmac_keys
unset new_key
```

```bash
# 3. Muat ulang pemakai kunci, lalu verifikasi.
docker compose up -d --no-build --force-recreate --wait migrate api
make audit-verify
```

Hasil validasi 2026-12-11: `migrate` (yang menjalankan `audit-verify`) keluar 0. Entri berikutnya (seq 43)
ditandatangani dengan `kid` baru, dan `audit-verify` memeriksa 43 entri lintas dua kunci dengan hasil `ok`.
Uji negatif: verifikasi dengan **hanya** kunci baru menghasilkan `first_bad_seq: 1`,
`unknown hmac key id 'local-20261211'`, kode keluar 2.

### 3.2 Password role runtime database (`db_app_password`, `db_agent_worker_password`, `db_media_password`)

Sejak Phase 2 service sekali jalan `db-roles` (`infra/postgres/roles.sh`) menerapkan ulang password keempat role
aplikasi dari file secret setiap `make up`, sebelum `migrate`; volume lama tidak perlu di-reset. Rotasi cukup:

```bash
rm .secrets/db_app_password                    # atau db_agent_worker_password
make secrets                                   # password baru + URL turunannya
docker compose up -d --no-build --force-recreate --wait db-roles migrate api worker
```

Container yang memasang URL turunan dibuat ulang bersama `db-roles`: `api` dan `migrate` untuk
`db_app_password`, `worker` untuk `db_agent_worker_password` (tabel §1). Password tidak pernah menjadi argumen
proses atau variabel lingkungan: psql membaca file secret di dalam container, dan password superuser masuk ke
file pgpass sementara di tmpfs.

Hasil validasi 2026-12-12 (stack lokal, volume dari Phase 1): `make up` membuat `kbt_media` dan
`kbt_agent_worker` lewat `db-roles` tanpa reset, `migrate` naik ke `0003_creative_studio`, dan worker terhubung
sebagai `kbt_agent_worker`. Rotasi `db_agent_worker_password` dengan perintah di atas: worker kembali healthy
dengan password baru, password lama ditolak (`password authentication failed for user "kbt_agent_worker"`), dan
tidak satu pun password role atau superuser muncul di log container. Di cluster kosong, initdb dan dua kali
`db-roles` berturut-turut juga keluar 0 dengan hasil yang sama (idempoten). Prosedur manual Phase 0 (`ALTER ROLE`
lewat `docker compose exec`) tervalidasi 2026-12-11 dan masih berlaku bila `db-roles` tidak dipakai.

**Perhatian:** bila `ALTER ROLE … PASSWORD` *gagal*, PostgreSQL menulis teks statement (berisi password) ke log
server (`log_min_error_statement = error`). Bila `db-roles` keluar dengan error, anggap password bocor ke log
lokal: hapus log container (`docker compose up -d --force-recreate postgres`) lalu ulangi rotasi. Di produksi
pakai mekanisme rotasi layanan database terkelola.

### 3.3 Password Redis (`redis_password`) — tervalidasi

```bash
rm .secrets/redis_password
make secrets
docker compose up -d --no-build --force-recreate --wait redis migrate api
```

Dampak: transaksi login yang sedang berjalan dan penghitung rate limit hilang (Redis lokal tanpa persistensi);
user yang sedang di halaman IdP cukup login ulang. Hasil validasi: password lama → `WRONGPASS`, password baru →
`PONG`, login E2E berhasil.

### 3.4 Client secret OIDC (`oidc_client_secret`, dev IdP) — tervalidasi

```bash
rm .secrets/oidc_client_secret
make secrets
docker compose up -d --no-build --force-recreate --wait dev-idp migrate api
```

Hasil validasi: login E2E berhasil dengan secret baru. Token endpoint dev IdP menolak secret lama
(`401 invalid_client`); dengan secret baru, autentikasi klien lolos (`400 invalid_grant` untuk code palsu).

### 3.5 Password migrator (`db_migrator_password`)

Sama dengan §3.2: `db-roles` menerapkan password baru sebelum `migrate` berjalan.

```bash
rm .secrets/db_migrator_password
make secrets
docker compose up -d --no-build --force-recreate --wait db-roles migrate api
```

Riwayat validasi: prosedur manual Phase 0 tervalidasi 2026-12-11 (`migrate` keluar 0, password lama ditolak,
password baru diterima).

### 3.6 Password superuser lokal (`postgres_password`) — tervalidasi

Urutannya berbeda: setelah container dibuat ulang, file di dalamnya sudah berisi password **baru** yang belum
berlaku. Karena itu login memakai password lama, yang dikirim lewat environment (bukan argumen proses).

```bash
old_pw="$(cat .secrets/postgres_password)"
rm .secrets/postgres_password
make secrets
docker compose up -d --no-build --force-recreate --wait postgres
PGPASSWORD="$old_pw" docker compose exec -T -e PGPASSWORD postgres psql --host=127.0.0.1 --username=postgres --dbname=kbt -v ON_ERROR_STOP=1 -q <<'SQL'
\set new_password `cat /run/secrets/postgres_password`
ALTER ROLE postgres PASSWORD :'new_password';
SQL
unset old_pw
```

Hasil validasi: password lama ditolak, dan `make backup` (yang membaca `/run/secrets/postgres_password` di dalam
container) berhasil dengan password baru. Selesaikan langkah ini sebelum `make up` berikutnya: `db-roles` login
sebagai `postgres` dengan file ini, dan sampai `ALTER ROLE` di atas berjalan login itu gagal, sehingga `migrate`
dan `api` tidak start (gagal tertutup). Jangan pakai urutan §3.2 untuk secret ini. Tanpa membuat ulang
container dulu, ``cat /run/secrets/...`` di dalam container masih membaca file lama, sehingga password lama
yang dipasang ulang.

## 4. Produksi (rancangan, belum diuji)

- Sumber secret: secret manager platform hosting (keputusan terbuka di DESIGN §13), disuntikkan sebagai file di
  `KBT_SECRETS_DIR`. Akses baca dibatasi ke identitas workload API/migrator dan dicatat.
- **Database:** rotasi dengan masa tumpang tindih (dua password/role berlaku, atau fitur rotasi layanan
  terkelola), deploy ulang API, baru cabut password lama.
- **Redis:** gunakan fitur ACL multi-password (`>new` ditambah sebelum `<old` dicabut) agar tanpa jeda.
- **Client secret OIDC:** gunakan IdP yang mendukung dua secret aktif selama rotasi; bila tidak, jadwalkan
  jendela singkat.
- **Kunci audit:** idealnya di KMS/HSM. Kunci lama tetap disimpan selama entri yang ditandatanganinya masih
  harus diverifikasi; kepala rantai dicatat di luar sistem setiap rotasi (§3.1 langkah 1).
- Interval rotasi rutin dan pemilik prosedur: **belum ditetapkan** (keputusan Owner).

## 5. Bila secret bocor

Ikuti `INCIDENT_RESPONSE.md` §3. Ringkasnya: rotasi dulu (bagian §3 di atas), lalu cabut sesi bila sesi atau
kunci sesi terdampak, periksa log dan audit untuk penyalahgunaan, dan bila secret sempat masuk Git, anggap
sudah publik walaupun commit-nya dihapus.

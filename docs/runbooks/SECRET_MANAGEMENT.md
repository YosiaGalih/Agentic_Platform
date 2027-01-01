# Runbook — Manajemen dan rotasi secret

- **Terkait:** ADR-004, CLAUDE.md aturan #1 dan #10, `INCIDENT_RESPONSE.md` §3, `LOCAL_DEVELOPMENT.md`.
- **Status validasi:** prosedur §3.1–§3.6 dijalankan di stack lokal pada 2026-12-11 (§3.2 diulang 2026-12-12),
  dan §3.7 pada 2026-12-12. Hasilnya dicatat di setiap bagian. §4 dijalankan pada paket server di mesin latihan pada 2027-01-01.

## 1. Inventaris secret

| Secret (nama file = nama field) | Dipakai oleh (Compose) | Format | Catatan |
|---|---|---|---|
| `database_url` | `migrate`, `api` | `postgresql://kbt_app:<pw>@host:5432/kbt` | turunan dari `db_app_password` |
| `agent_worker_database_url` | `worker` (dipasang sebagai `database_url`) | DSN role `kbt_agent_worker` | turunan dari `db_agent_worker_password` (Phase 2) |
| `scheduler_database_url` | `scheduler` (dipasang sebagai `database_url`) | DSN role `kbt_scheduler` | turunan dari `db_scheduler_password` (Phase 6) |
| `migration_database_url` | `migrate` | DSN role `kbt_migrator` | turunan dari `db_migrator_password` |
| `redis_url` | `migrate`, `api` | `redis://kbt_api:<pw>@redis:6379/0` | turunan dari `redis_password` |
| `oidc_client_secret` | `dev-idp`, `migrate`, `api` | string acak 48 karakter | produksi: diterbitkan IdP |
| `audit_hmac_keys` | `migrate`, `api`, `worker` | `kid:<base64url ≥ 32 byte>[,kid:…]`; kunci pertama aktif | `kid` = `[A-Za-z0-9_-]{1,40}` |
| `postgres_password` | `postgres` (initdb), `db-roles`, `make backup`, `make restore-drill` | acak 40 karakter | superuser, hanya lokal |
| `db_migrator_password`, `db_app_password`, `db_media_password`, `db_agent_worker_password`, `db_scheduler_password` | `postgres` (initdb), `db-roles` | acak 40 karakter | `db-roles` (`infra/postgres/roles.sh`) membuat role yang belum ada dan menerapkan ulang password setiap `make up` |
| `redis_password` | `redis` (hash ACL dibuat setiap start) | acak 40 karakter | |
| `storage_root_credentials` | `storage`, `storage-init` | `kbt-root:<acak 40 karakter>` | akun root VersityGW (admin API dan semua bucket). Tidak dipasang ke service aplikasi mana pun (Phase 2) |
| `storage_api_credentials` | `storage-init`, `api` (dipasang sebagai `storage_credentials`) | `kbt-api:<acak 40 karakter>` | API hanya menandatangani URL dan tidak pernah terhubung ke storage (tidak ada di jaringan `storage`) |
| `storage_media_credentials` | `storage-init`; nanti juga media worker (Phase 2, belum ada) | `kbt-media:<acak 40 karakter>` | |
| `anthropic_api_key` | `worker`, **hanya** dengan override `docker-compose.anthropic.yml` | `sk-ant-…` | dibuat `make anthropic-key`, bukan `make secrets`; lihat `AGENT_OPERATIONS.md` §7 |

Kunci Anthropic hanya ada di mesin yang menjalankan `make anthropic-key`, dan tidak pernah masuk Git, image,
atau container selain `worker`. Token OAuth integrasi dan secret pembayaran belum ada. Saat muncul nanti,
keduanya wajib mengikuti aturan yang sama.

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
- Kredensial object storage berformat `<access_key>:<secret>`. API (saat start) dan `storage-init` menolak format
  lain. Di `staging`/`production` keduanya juga menolak secret < 16 karakter atau berupa placeholder, serta
  endpoint yang bukan https. Pesan error hanya menyebut nama field, bukan nilainya.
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

### 3.2 Password role runtime database (`db_app_password`, `db_agent_worker_password`, `db_media_password`, `db_scheduler_password`)

Sejak Phase 2 service sekali jalan `db-roles` (`infra/postgres/roles.sh`) menerapkan ulang password semua role
aplikasi dari file secret setiap `make up`, sebelum `migrate`; volume lama tidak perlu di-reset. Rotasi cukup:

```bash
rm .secrets/db_app_password                    # atau db_agent_worker_password
make secrets                                   # password baru + URL turunannya
docker compose up -d --no-build --force-recreate --wait db-roles migrate api worker
```

Container yang memasang URL turunan dibuat ulang bersama `db-roles`: `api` dan `migrate` untuk
`db_app_password`, `worker` untuk `db_agent_worker_password`, `media-worker` untuk `db_media_password`, dan
`scheduler` untuk `db_scheduler_password` (tabel §1). Password tidak pernah menjadi argumen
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

### 3.7 Kredensial object storage (`storage_*_credentials`) — tervalidasi

`storage-init` (`python -m app.cli storage-init`, sekali jalan pada setiap `make up`) memakai akun root untuk
membuat atau memperbarui akun `api` dan `media` lewat admin API VersityGW (port 7071, hanya di jaringan internal
`storage`), membuat bucket yang belum ada, dan menerapkan ulang bucket policy. Langkah ini idempoten.

- VersityGW menyimpan **satu** secret per akun, jadi rotasi langsung berlaku tanpa masa tumpang tindih. URL
  bertanda tangan yang sudah diterbitkan dengan secret lama tetapi belum dipakai langsung ditolak (`403`). Klien
  harus meminta URL baru.
- Akun root tidak disimpan di volume. VersityGW membacanya dari secret setiap kali start.
- **Jangan** menghapus volume `storagedata` untuk rotasi: volume itu menyimpan objek serta akun `api` dan `media`.

```bash
# Akun API
rm .secrets/storage_api_credentials
make secrets
docker compose up -d --no-build --force-recreate --wait storage-init api
```

```bash
# Akun media (selama belum ada media worker, hanya storage-init yang memasangnya)
rm .secrets/storage_media_credentials
make secrets
docker compose run --rm --no-deps storage-init
```

```bash
# Akun root: storage dibuat ulang (±10 detik tanpa upload/unduhan), lalu storage-init memakai root baru
rm .secrets/storage_root_credentials
make secrets
docker compose up -d --no-build --force-recreate --wait storage storage-init api
```

**Perhatian `--wait`:** jangan menjalankan `docker compose up --wait` yang hanya menyebut service sekali jalan
(`storage-init`, atau `storage storage-init`). Compose 5.7.1 menganggap container sekali jalan yang keluar 0
sebagai kegagalan bila tidak ada service lain yang menunggunya (`container kbt-office-storage-init-1 exited (0)`,
kode keluar 1). Sertakan `api`, atau pakai `docker compose run --rm storage-init`, yang meneruskan kode keluar
`storage-init` (0 bila berhasil, 1 bila gagal).

Hasil validasi 2026-12-12 (stack lokal):

- **API:** `storage-init` melaporkan `"api": "updated"`. URL PUT yang ditandatangani dengan secret baru, dikirim
  lewat edge, mendapat `200`. Dengan secret lama: `403`. `api` memasang file baru.
- **Media:** `docker compose run` keluar 0. Dengan secret lama: `SignatureDoesNotMatch`. Dengan secret baru,
  permintaan diautentikasi (`NoSuchKey` untuk kunci yang memang tidak ada). Tidak ada container `run` yang
  tertinggal.
- **Root:** dengan root baru, `storage-init` melaporkan kedua akun `updated`. `ListBuckets` dengan root lama:
  `SignatureDoesNotMatch`. Dengan root baru: ketiga bucket terlihat. PUT lewat edge setelah storage dibuat ulang
  mendapat `200`. Perintah tanpa `api` keluar 1 (lihat perhatian di atas); dengan `api` keluar 0 dalam 18 detik.
- **Gagal tertutup:** `storage-init` dengan endpoint tidak valid keluar 1 dan hanya mencetak nama field
  (`STORAGE_ENDPOINT_URL must be an http(s) origin`).
- **Log:** tidak ada satu pun secret storage di log ke-12 service Compose.

## 4. Server (Phase 10)

Semuanya ada di `.secrets/server/` (hanya terbaca pengguna yang mengurus server; folder `0700`), dibuat `scripts/server.sh siapkan`, dan ikut ke dalam cadangan
terenkripsi. Di samping yang ada di §1:

| File | Dipakai oleh | Catatan |
|---|---|---|
| `db_login_password` | Keycloak, `db-roles` | role `kbt_login`, hanya database `keycloak` |
| `login_admin_secret` | `login` (start pertama), `login-init`, `akun`, `reset-akun` | menguasai semua akun; tidak dipasang ke API |
| `internal_ca`, `*_tls_cert`, `*_tls_key` | postgres, redis, storage, login; CA-nya setiap klien | kunci CA-nya tidak disimpan |
| `backup_password` | `cadangkan`, `uji-pulih`, `pulihkan` | **simpan juga di luar server** |
| `anthropic_api_key` | `worker` saja | hanya bila AI dipasang (`kunci-ai`) |
| `settings.env` | Compose | bukan rahasia: alamat dan batas biaya |

### 4.1 Mengganti rahasia dan sertifikat di dalam server

Lakukan setelah toko tutup; kantor berhenti satu sampai dua menit. Hapus yang ingin diganti, lalu `siapkan` membuat yang baru. Yang di bawah ini boleh diganti
sekaligus:

```bash
cd .secrets/server && rm -f db_*_password redis_password oidc_client_secret storage_*_credentials internal_ca && cd ../..
```

```bash
scripts/server.sh siapkan kantor.domainanda.com masuk.domainanda.com anda@domainanda.com
```

```bash
scripts/server.sh hentikan
```

```bash
scripts/server.sh jalankan
```

```bash
scripts/server.sh cadangkan
```

Cadangan di akhir penting: cadangan sebelumnya memuat rahasia yang lama. Menghapus `internal_ca` membuat CA dan semua sertifikat dalam yang baru.

**Dijalankan 2027-01-01** pada paket server: kata sandi PostgreSQL dan Redis yang lama ditolak, seseorang masuk dengan kata sandi dan kode, file yang diunggah sebelumnya
terbaca utuh, dan cadangan baru lolos uji pulih.

### 4.2 Mengganti sandi cadangan

Mengganti sandi tidak melindungi cadangan lama: siapa pun yang punya salinan lama dan sandi lama tetap bisa membukanya. Karena itu buat folder cadangan baru:

```bash
mv backups/server/repo backups/server/repo.lama && rm .secrets/server/backup_password
```

Lalu `siapkan` (seperti di atas) dan `cadangkan`. Simpan sandi yang baru di luar server. Hapus `repo.lama` dan semua salinannya di tempat lain setelah cadangan baru ada di
sana. Dijalankan 2027-01-01.

### 4.3 Kunci audit dan kunci AI

- **Kunci audit:** tambahkan kunci baru **di depan** pada file `audit_hmac_keys` seperti §3.1, lalu `jalankan`. Jangan pernah membuang yang lama.
- **Kunci Anthropic:** cabut di Claude Console, lalu `scripts/server.sh kunci-ai` dengan yang baru, lalu `jalankan`.

### 4.4 Yang tidak punya perintah

`postgres_password` (administrator database) dan `login_admin_secret` hanya dipakai saat pertama kali menyala, jadi menghapus filenya tidak mengganti apa pun, malah
mengunci pemeliharaan. Keduanya hanya terjangkau dari dalam server. Kalau keduanya diduga bocor, servernya sendiri sudah tidak bisa dipercaya: ikuti
`INCIDENT_RESPONSE.md` §9.

Interval penggantian rutin belum ditetapkan (keputusan Owner). Saran: setahun sekali, dan setiap kali orang yang mengurus server berganti.

## 5. Bila secret bocor

Ikuti `INCIDENT_RESPONSE.md` §3. Ringkasnya: rotasi dulu (bagian §3 di atas), lalu cabut sesi bila sesi atau
kunci sesi terdampak, periksa log dan audit untuk penyalahgunaan, dan bila secret sempat masuk Git, anggap
sudah publik walaupun commit-nya dihapus.

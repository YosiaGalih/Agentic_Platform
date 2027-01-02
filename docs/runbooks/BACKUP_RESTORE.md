# Runbook — Backup, restore, dan rollback migrasi

- **Terkait:** `scripts/backup.sh`, `scripts/restore-drill.sh`, `scripts/backup-storage.sh`, migrasi
  `0001_foundation`…`0004_review_after_failed_render`, ADR-012, `SECRET_MANAGEMENT.md`, `INCIDENT_RESPONSE.md`,
  `MEDIA_OPERATIONS.md`.
- **Status validasi:** §2–§4 dijalankan di stack lokal pada 2026-12-11. §7 (object storage) dijalankan di stack
  lokal pada 2026-12-13, termasuk restore in-place. §6 (produksi) adalah rancangan dan belum diuji.

## 1. Apa yang dicadangkan dan apa yang tidak

| Komponen | Dicadangkan? | Catatan |
|---|---|---|
| Database `kbt` (schema `app`, data, privilege objek, RLS, trigger) | ya, `pg_dump` format custom | berisi data pribadi dan audit log |
| Entri `DATABASE kbt` + ACL-nya (`REVOKE … FROM PUBLIC`, `GRANT CONNECT`) | ya, di arsip | **hanya diterapkan oleh `pg_restore --create`** |
| Role cluster (`kbt_migrator`, `kbt_app`, `kbt_agent_worker`, `kbt_media`, `kbt_scheduler`, password) | tidak | dibuat dari secret oleh `infra/postgres/roles.sh` (service `db-roles`); harus ada sebelum restore |
| Object storage: isi bucket `kbt-incoming`, `kbt-media`, `kbt-quarantine` beserta atribut `user.*` (ETag, checksum, content type, policy bucket) | ya, `make backup-storage` (§7) | berisi media klien dan data pribadi; arsip tidak dienkripsi |
| Akun storage (`iam/` di volume storage) | tidak, disengaja | dibuat ulang oleh `storage-init` dari `.secrets/storage_*_credentials` setiap start |
| File lock gateway (`.vgwlocks`) dan upload yang belum selesai (`.sgwtmp`) | tidak, disengaja | sementara; klien mengulang upload |
| Spool media dan volume `clamavtmp` | tidak, disengaja | hanya berkas kerja per job |
| Redis | tidak, disengaja | hanya transaksi OIDC (TTL 10 menit) dan penghitung rate limit, termasuk batas redeem link delivery. Lockout link (`failed_attempts`, `locked_at`) ada di database, jadi ikut dump |
| Secret (`.secrets/`), terutama `audit_hmac_keys` | **tidak** | tanpa keyring yang sama, rantai audit hasil restore **tidak bisa diverifikasi**. Simpan cadangan keyring terpisah dari dump. |

## 2. Backup lokal

```bash
make backup        # -> backups/kbt-<UTC>.dump dan kbt-<UTC>.erased.jsonl, mode 0600, folder di-.gitignore
```

Dump **tidak dienkripsi**. Jangan disalin keluar laptop, jangan di-commit, hapus bila tidak diperlukan. Item
checklist "Backups encrypted" masih terbuka (lihat `security/PHASE0_EVIDENCE.md`).

## 3. Restore drill (tanpa menyentuh database live)

```bash
make restore-drill                         # dump terbaru
scripts/restore-drill.sh backups/kbt-<UTC>.dump   # dump tertentu
```

Drill me-restore ke database sementara `kbt_restore_drill`, lalu memeriksa:

- jumlah tabel di schema `app`;
- RLS aktif dan policy-nya ada di `app.tasks`;
- trigger append-only di `app.audit_logs`;
- tidak ada tabel milik `kbt_app`;
- jumlah user, task, dan audit dibandingkan dengan live (beda hanya wajar bila data berubah setelah dump);
- dump membawa `REVOKE … ON DATABASE kbt FROM PUBLIC` dan `GRANT CONNECT … TO kbt_app`.

Terakhir, drill menjalankan `audit-verify` sebagai role runtime pada salinan, lalu menghapus salinan itu.

Hasil 2026-12-11 (setelah rotasi kunci audit): 10 tabel, RLS `true`, 1 policy, 2 trigger, 0 tabel milik
`kbt_app`, 7 user, 3 task, 45 entri audit. `audit-verify` ok untuk 45 entri yang ditandatangani dua kunci
berbeda. Uji negatif: setelah `GRANT CONNECT, TEMPORARY ON DATABASE kbt TO PUBLIC`, drill atas dump baru
gagal dengan "the dump does not carry the database privileges". Hak tersebut kemudian dicabut kembali.

## 4. Restore in-place (lokal) — tervalidasi

Dipakai bila database lokal rusak atau harus dikembalikan ke titik backup. **Destruktif** bagi data setelah
waktu dump.

```bash
make backup                                   # jaring pengaman: kondisi sekarang
docker compose stop edge web api worker media-worker scheduler   # hentikan semua penulis
docker compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql --host=127.0.0.1 --username=postgres --dbname=postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE kbt WITH (FORCE)"'
docker compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec pg_restore --host=127.0.0.1 --username=postgres --dbname=postgres --create --exit-on-error' < backups/kbt-<UTC>.dump
```

Sesi yang dicabut **setelah** dump dibuat akan hidup kembali (sampai batas 12 jam). Cabut semua sesi aktif
sebelum aplikasi dinyalakan:

```bash
docker compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql --host=127.0.0.1 --username=postgres --dbname=kbt -v ON_ERROR_STOP=1' <<'SQL'
UPDATE app.user_sessions SET revoked_at = now(), revoke_reason = 'ADMIN_REVOKED' WHERE revoked_at IS NULL;
SQL
docker compose up -d --no-build --force-recreate --wait migrate api worker media-worker scheduler web edge   # migrate menjalankan audit-verify
```

Pencabutan massal ini dilakukan lewat SQL superuser, jadi **tidak tercatat di audit log**. Catat waktu, pelaku,
dan alasannya di tiket insiden.

**Hapus lagi orang yang sudah dihapus.** Dump lama masih memuat nama dan nomor mereka. `make backup` menulis daftar tanpa
nama di samping setiap dump (tidak ada pada dump dari database sebelum migrasi `0018`, yang belum mengenal penghapusan). Pakai **semua**
daftar yang ada, bukan hanya yang terbaru: setelah satu kali pemulihan, daftar terbaru dibuat dari database yang lebih tua.

```bash
cat backups/kbt-*.erased.jsonl | docker compose exec -T api python -m app.cli privacy-reapply --list /dev/stdin
```

Jawabannya menghitung `erased`, `already_erased`, `not_in_this_database`, dan `failed_ids`; kode keluar 1 bila ada yang gagal, dengan
sebabnya di log. Satu orang yang gagal tidak menahan yang lain. Penghapusan setelah daftar terbaru ada di log API sebagai
`privacy.person_erased` (jenis dan id saja). Dicoba 2027-01-01 pada stack lokal: cadangan lama dipulihkan, orangnya kembali, lalu hilang
lagi setelah perintah ini; dijalankan dua kali tidak mengubah apa pun.

Hasil validasi 2026-12-11: ACL database setelah restore sama persis dengan sebelumnya
(`{postgres=CTc,kbt_migrator=c,kbt_app=c}`), jumlah baris cocok (7/3/45), 18 sesi aktif dicabut, `migrate`
keluar 0, `audit-verify` ok, dan skenario E2E "Owner membuat task" serta "isolasi operator Stock" lulus.

Tanpa `--create`, misalnya restore ke database yang dibuat manual, hak PUBLIC default (CONNECT, TEMP) kembali
tanpa terlihat.

**Bila volume hilang sama sekali:** `make reset && make up` (initdb membuat ulang role dari secret dan
migrasi membuat schema kosong), lalu jalankan prosedur di atas. Keyring `audit_hmac_keys` harus sama dengan saat
backup dibuat.

**Rantai audit dan restore:** entri setelah waktu dump hilang. Rantai yang dipotong di ujung tetap valid, jadi
bandingkan `max(seq)`/`entry_hash` hasil restore dengan jangkar terakhir yang dicatat di luar sistem
(`SECRET_MANAGEMENT.md` §3.1), lalu catat rentang `seq` yang hilang.

## 5. Rencana rollback migrasi

- `0001_foundation.downgrade` menghapus semua objek Phase 0, termasuk audit trail. Hanya untuk database
  lokal/test. Round-trip `upgrade → downgrade → upgrade` diuji di `tests/integration/test_migrations.py`
  (`test_migrations_round_trip`, sampai `base` lewat `0004`, `0003`, dan `0002`).
- `0003_creative_studio.downgrade` menghapus semua tabel dan fungsi Phase 2 serta mencabut semua privilege role
  `kbt_media` dan `kbt_agent_worker` (role-nya tetap ada karena dibuat oleh `roles.sh`). Downgrade **tidak
  menyentuh object storage**: objek di ketiga bucket tertinggal tanpa baris yang menunjuknya. Rencana rollback
  tertulis di docstring migrasi itu.
- `0004_review_after_failed_render.downgrade` mengembalikan fungsi `app.guard_project_update()` persis seperti
  0003 (diuji `test_0004_rolls_back_to_the_0003_project_guard`) dan mencabut `SELECT` kolom `review_decisions`
  dari role media. Tidak ada data yang berubah. Hentikan media worker dulu: worker versi baru di atas guard lama
  gagal mencatat render gagal yang diminta saat `REVIEW` (job diulang lalu `RENDER_ERROR`). Proyek yang sudah
  kembali ke `REVIEW` tetap di sana; kode lama juga mengizinkan status itu.
- `0008_controlled_autonomy.downgrade` menghapus semua tabel dan fungsi Phase 6 beserta isinya: evaluasi, penilaian draf,
  riwayat otomatisasi, ambang dan daftar yang diabaikan, baris biaya milik evaluasi, dan pemberitahuan jenis baru. Run dan
  biayanya tetap, termasuk run otomatis.
  Hentikan `scheduler` dan `worker` dulu. Diuji di `tests/integration/test_migrations.py`.
- **Staging/produksi: jangan pernah downgrade revisi `0003`.** Rollback = restore dari backup (§4 / §6) ke titik
  sebelum migrasi, lalu deploy ulang versi aplikasi sebelumnya.
- Migrasi berikutnya wajib punya `downgrade` yang aman atau rencana rollback tertulis di docstring-nya
  (aturan CLAUDE.md).

## 6. Server (Phase 10) — tervalidasi dalam latihan

Perintah dan langkahnya ada di `PRODUCTION.md` §6 dan §10; keputusannya di ADR-034. Yang perlu diketahui orang teknis:

- `scripts/server-backup.sh` menyimpan satu snapshot restic sehari di `backups/server/repo`: `kbt.dump`, `keycloak.dump`, `dihapus.jsonl`, volume storage, dan
  seluruh `.secrets/server`. Database dibuang lebih dulu, baru file, supaya setiap file yang disebut database ada.
- Terenkripsi dengan `.secrets/server/backup_password`. Yang disimpan: 14 hari dan 8 minggu.
- **RPO satu hari** (cadangan pukul 02.17). **RTO**: latihannya beberapa menit untuk data kosong; dengan video berpuluh GB ditentukan oleh penyalinan filenya. Yang
  lama adalah mendapat server baru dan mengarahkan domain.
- Uji pulih mingguan memakai §3 untuk database dan membandingkan setiap file dengan yang sedang dipakai. Bila disknya tidak cukup untuk salinan kedua, filenya dibaca
  seluruhnya dan dicocokkan dengan sidik jarinya sendiri (`restic check --read-data`), dan perintahnya mengatakan itu.
- **Penanda `backups/server/.belum-selesai`** ditulis sebelum pemulihan menyentuh apa pun dan dihapus paling akhir. Selama ada, `jalankan`, `cadangkan`, dan perintah
  akun menolak. Isinya menyebut perintah mana yang harus diulang. Jangan menghapusnya dengan tangan: itu membuka kantor dengan data separuh.
- **Kunci restic** yang tertinggal dibuang di awal setiap perintah, bersama container yang memegangnya. Itu aman karena `flock` menjamin hanya satu perintah yang berjalan.
- `mundur` memakai cadangan yang sama di server yang berisi: keadaan sekarang disimpan dulu sebagai snapshot `sebelum-mundur`, lalu kode, kedua database, dan file yang
  hilang dikembalikan. File yang lebih baru dari cadangannya tertinggal di storage tanpa baris yang menunjuknya.
- Pemulihan penuh hanya ke server kosong. Sesi lama dicabut lewat SQL administrator, jadi pencabutannya tidak ada di audit log.
- Dijalankan 2027-01-01 dengan `scripts/rehearse-server.sh`: server dibuang seluruhnya, dipulihkan dari salinan folder, dan kedua orang masuk lagi dengan kata sandi dan
  kode yang sama; videonya sama byte demi byte; `audit-verify` ok. Juga: cadangan yang terputus, pemulihan yang dimatikan di tengah, dan pembaruan yang dibatalkan.
- Belum ada: pemulihan ke titik waktu tertentu (PITR), dan salinan otomatis ke tempat lain.

## 7. Object storage lokal (Phase 2) — tervalidasi

Volume `kbt-office_storagedata` berisi `buckets/` (objek) dan `iam/` (akun storage). VersityGW menyimpan ETag,
checksum, dan content type tiap objek, serta policy tiap bucket, sebagai extended attribute `user.*`. Salinan
tanpa atribut itu menghasilkan objek tanpa metadata. Karena itu semua langkah di bawah memakai GNU tar
`--xattrs` di container sekali pakai dari image `kbt-api:dev` (dibuat oleh `make build`): tanpa jaringan, root
filesystem read-only, dan hanya capability yang diperlukan. File gateway bermode 0600/0700 milik user gateway,
jadi membacanya pun butuh `CAP_DAC_READ_SEARCH`.

### 7.1 Urutan: database dulu, lalu storage

```bash
make backup            # 1. dump database
make backup-storage    # 2. -> backups/kbt-storage-<UTC>.tar, mode 0600, milik user yang menjalankan
```

Worker media selalu menyimpan objek sebelum meng-commit baris yang menyatakan objek itu ada (ingest dan render:
`_process` lalu `_record`). Arsip yang diambil **setelah** dump karena itu memuat semua objek yang dirujuk dump,
kecuali objek yang dihapus retensi di antara keduanya (§7.4). Urutan sebaliknya bisa meninggalkan baris yang
menunjuk objek yang tidak ada di arsip.

Yang diarsipkan hanya `buckets/`, tanpa file lock gateway (`.vgwlocks`) dan upload yang belum selesai
(`.sgwtmp`). `iam/` tidak diarsipkan karena `storage-init` membuat ulang akun dari `.secrets/` setiap start.
Bila GNU tar melapor ada objek yang berubah atau terhapus saat dibaca (exit 1, misalnya retensi sedang berjalan),
arsip tetap disimpan dengan peringatan. Kegagalan lain membatalkan backup tanpa meninggalkan file.

Arsip berisi media klien dan data pribadi dan **tidak dienkripsi**. Perlakukan sama seperti dump (§2).

### 7.2 Drill restore (tanpa menyentuh volume live)

```bash
make storage-restore-drill                                       # arsip terbaru
scripts/backup-storage.sh --drill backups/kbt-storage-<UTC>.tar  # arsip tertentu
```

Drill me-restore arsip ke volume Docker baru `kbt-storage-drill-<UTC>`, membandingkannya dengan data live, lalu
menghapus volume itu. Drill **gagal** bila:

- ada objek hasil restore tanpa atribut ETag;
- ada bucket hasil restore tanpa policy, atau pemilik/mode-nya berbeda dari bucket live;
- objek dengan ETag yang sama seperti objek live berbeda isi (sha256), atribut, pemilik, atau mode;
- arsip tidak berisi objek sama sekali.

Objek yang berubah, dihapus, atau baru disimpan setelah backup hanya dihitung.

Hasil 2026-12-13:

- Backup: arsip 9.809.920 byte, 121 entri, mode 0600, tanpa `.vgwlocks`/`.sgwtmp`, sekitar 0,6 detik.
- Drill: 3 bucket, 63 objek, 63 identik dengan live, 0 berubah, 0 baru. Volume drill terhapus.
- Uji negatif 1: arsip yang dibuat **tanpa** `--xattrs` membuat drill gagal (exit 1) dengan 83 masalah, yaitu
  80 objek tanpa ETag dan 3 bucket tanpa policy (data live saat itu 80 objek).
- Uji negatif 2: satu byte ditambahkan ke satu objek di dalam arsip (ETag tetap). Drill gagal (exit 1) dengan
  "differs from the live object with the same ETag" untuk objek itu; 62 objek lain identik.

### 7.3 Restore in-place (lokal) — tervalidasi

Dipakai bila isi bucket lokal rusak atau hilang. **Destruktif** bagi objek yang disimpan setelah arsip dibuat.
Bila database juga di-restore, jalankan §4 dulu, lalu langkah ini. Dump dan arsip harus berasal dari pasangan backup yang sama (§7.1).

```bash
make backup-storage   # jaring pengaman: kondisi sekarang (gagal bila buckets/ sudah tidak ada)
docker compose stop edge web api worker media-worker scheduler storage
docker run --rm --network none --read-only --user 0 --cap-drop ALL \
  --cap-add DAC_OVERRIDE --cap-add CHOWN --cap-add FOWNER --security-opt no-new-privileges \
  --mount type=volume,source=kbt-office_storagedata,target=/data \
  --mount type=bind,source="$PWD/backups/kbt-storage-<UTC>.tar",target=/backup.tar,readonly \
  --entrypoint sh kbt-api:dev -ec 'rm -rf /data/buckets; tar --extract --file=/backup.tar --xattrs --xattrs-include="user.*" --numeric-owner --preserve-permissions --directory=/data'
docker compose up -d --no-build --wait --wait-timeout 240   # storage-init memasang ulang akun dan policy bucket
scripts/backup-storage.sh --drill backups/kbt-storage-<UTC>.tar   # arsip yang SAMA: hasilnya harus identik semua
```

Drill terakhir harus memakai arsip yang di-restore, bukan `make storage-restore-drill`. Target itu memilih arsip
terbaru, yaitu jaring pengaman dari langkah pertama.

Hasil validasi 2026-12-13: dengan stack dihentikan, `buckets/` dihapus, lalu `head` objek preview lewat gateway
(klien storage worker media) mengembalikan "tidak ada". Setelah langkah di atas: `storage-init` dan `migrate`
keluar 0; drill dengan arsip yang sama menghasilkan 63 dari 63 objek identik, 0 berubah, 0 baru; `head` objek yang
sama mengembalikan 61.366 byte, `video/mp4`; seluruh suite E2E lulus (32 passed, 1,4 menit).

### 7.4 Batasan yang diketahui

- **Objek yatim.** Objek yang disimpan setelah dump tetapi sebelum arsip tidak dirujuk baris mana pun setelah
  restore. API tidak bisa menandatangani URL untuknya, karena URL hanya dibuat dari kunci yang tercatat di
  database. Retensi juga tidak akan menghapusnya, karena retensi berjalan dari baris database. Belum ada alat
  rekonsiliasi. Objek seperti ini tetap data pribadi di luar retensi, jadi hapus manual. Item terbuka.
- **Objek yang sudah dihapus retensi** (incoming 24 jam, karantina 30 hari, sisa versi yang ditolak) di antara
  dump dan arsip tidak ada di arsip, sementara barisnya di dump belum mencatat penghapusan itu. Perilaku worker
  terhadap baris seperti itu setelah restore **belum diuji**.
- **Secret storage.** Restore dengan `.secrets/storage_*_credentials` yang berbeda dari saat backup membuat
  `storage-init` membuat akun baru dan memasang ulang policy. Kombinasi ini **belum diuji**. Simpan `.secrets/`
  bersama pasangan backup, terpisah dari arsip (§1).
- Arsip tar hanya untuk stack lokal. Produksi: §6.

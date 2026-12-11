# Runbook — Backup, restore, dan rollback migrasi

- **Terkait:** `scripts/backup.sh`, `scripts/restore-drill.sh`, migrasi `0001_foundation`, `SECRET_MANAGEMENT.md`,
  `INCIDENT_RESPONSE.md`.
- **Status validasi:** §2–§4 dijalankan di stack lokal pada 2026-12-11. §6 (produksi) adalah rancangan dan belum
  diuji.

## 1. Apa yang dicadangkan dan apa yang tidak

| Komponen | Dicadangkan? | Catatan |
|---|---|---|
| Database `kbt` (schema `app`, data, privilege objek, RLS, trigger) | ya, `pg_dump` format custom | berisi data pribadi dan audit log |
| Entri `DATABASE kbt` + ACL-nya (`REVOKE … FROM PUBLIC`, `GRANT CONNECT`) | ya, di arsip | **hanya diterapkan oleh `pg_restore --create`** |
| Role cluster (`kbt_migrator`, `kbt_app`, password) | tidak | dibuat oleh initdb dari secret; harus ada sebelum restore |
| Redis | tidak, disengaja | hanya transaksi OIDC (TTL 10 menit) dan penghitung rate limit |
| Secret (`.secrets/`), terutama `audit_hmac_keys` | **tidak** | tanpa keyring yang sama, rantai audit hasil restore **tidak bisa diverifikasi**. Simpan cadangan keyring terpisah dari dump. |

## 2. Backup lokal

```bash
make backup        # -> backups/kbt-<UTC>.dump, mode 0600, folder di-.gitignore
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
docker compose stop edge web api              # hentikan semua penulis
docker compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql --host=127.0.0.1 --username=postgres --dbname=postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE kbt WITH (FORCE)"'
docker compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec pg_restore --host=127.0.0.1 --username=postgres --dbname=postgres --create --exit-on-error' < backups/kbt-<UTC>.dump
```

Sesi yang dicabut **setelah** dump dibuat akan hidup kembali (sampai batas 12 jam). Cabut semua sesi aktif
sebelum aplikasi dinyalakan:

```bash
docker compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql --host=127.0.0.1 --username=postgres --dbname=kbt -v ON_ERROR_STOP=1' <<'SQL'
UPDATE app.user_sessions SET revoked_at = now(), revoke_reason = 'ADMIN_REVOKED' WHERE revoked_at IS NULL;
SQL
docker compose up -d --no-build --force-recreate --wait migrate api web edge   # migrate menjalankan audit-verify
```

Pencabutan massal ini dilakukan lewat SQL superuser, jadi **tidak tercatat di audit log**. Catat waktu, pelaku,
dan alasannya di tiket insiden.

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
  lokal/test. Round-trip `upgrade → downgrade → upgrade` diuji di `tests/integration/test_migrations.py`.
- **Staging/produksi: jangan pernah downgrade revisi ini.** Rollback = restore dari backup (§4 / §6) ke titik
  sebelum migrasi, lalu deploy ulang versi aplikasi sebelumnya.
- Migrasi berikutnya wajib punya `downgrade` yang aman atau rencana rollback tertulis di docstring-nya
  (aturan CLAUDE.md).

## 6. Produksi (rancangan, belum diuji)

- PostgreSQL terkelola dengan PITR, enkripsi at-rest, dan salinan backup lintas zona/region. Retensi, RPO, dan
  RTO adalah **keputusan terbuka** (DESIGN §13).
- Restore drill terjadwal (misalnya per kuartal) ke instance terpisah dengan pemeriksaan yang sama seperti §3,
  termasuk `audit-verify` dengan keyring dari secret manager. Bukti disimpan sebagai artefak rilis.
- Akses ke backup dibatasi dan dicatat; backup berisi data pribadi (UU PDP).

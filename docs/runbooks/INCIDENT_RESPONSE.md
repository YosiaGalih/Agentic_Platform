# Runbook — Respons insiden keamanan (Phase 0)

- **Lingkup:** kontrol yang ada di Phase 0 (autentikasi, sesi, otorisasi, isolasi unit, audit, secret).
  Phase 0 belum punya alerting otomatis, SIEM, on-call, maupun kontak insiden resmi. Bagian yang bergantung
  pada hal itu ditandai **[BELUM ADA]**.
- **Terkait:** `SECRET_MANAGEMENT.md`, `BACKUP_RESTORE.md`, ADR-002/003/005, `security/THREAT_MODEL_PHASE0.md`.

## 1. Prinsip

1. **Amankan bukti dulu, baru perbaiki:** `make backup`, simpan output `audit-verify`, dan ekspor log
   (`docker compose logs --no-color > …`) ke lokasi yang hanya bisa dibaca penanggung jawab insiden.
2. **Fail closed:** bila ragu apakah akun, secret, atau komponen sudah disusupi, perlakukan sebagai sudah
   disusupi (cabut sesi, rotasi secret, nonaktifkan akun).
3. Setiap tindakan manual di luar aplikasi (SQL superuser, rotasi file) **tidak tercatat di audit log**. Catat
   waktu (UTC), pelaku, perintah, dan alasannya di tiket insiden.
4. Kontak, eskalasi, dan kewajiban notifikasi (UU PDP) **[BELUM ADA]**: keputusan Owner sebelum produksi.

## 2. Sumber sinyal

| Sumber | Cara membaca | Isi yang relevan |
|---|---|---|
| Audit log | UI *Audit Log* atau `GET /api/v1/audit-logs?action=&outcome=&actor_user_id=&business_unit_id=` (izin `audit.read`) | `auth.login` (SUCCESS/DENIED/FAILED + `reason_code`), `auth.logout`, `auth.session.revoke`, `authz.denied`, `user.*`, `rbac.role.*`, `task.create`, `system.*` |
| Integritas audit | `make audit-verify` (exit 0 = ok, 2 = rantai rusak) | `first_bad_seq`, `reason` |
| Log API (JSON) | `docker compose logs api` | `login_failed`, `login_unknown_identity`, `csrf_rejected`, `rate_limited`, `session_rejected`, `step_up_required`, `audit_write_failed`, `login_rate_limiter_unavailable_fail_closed`, `rate_limiter_unavailable_fail_open`, `unhandled_exception`; semua dengan `request_id` |
| Log edge (JSON) | `docker compose logs edge` | IP klien, status, `upstream_status`, path tanpa query string, `request_id` yang sama dengan API. Error di callback OIDC, `/kbt-incoming/`, dan `/kbt-media/` tidak dicatat di error log edge, karena request line-nya memuat kode OIDC atau tanda tangan: lihat status di access log, lalu log `api` atau `storage` |
| Alerting | **[BELUM ADA]** | pola penolakan tak biasa, lonjakan 429/403, `audit_write_failed` |

Callback login yang dipalsukan (state tidak valid) hanya di-log, tidak diaudit, supaya rantai audit tidak bisa
dibanjiri pihak anonim.

## 3. Secret bocor (Git, log, chat, tangkapan layar)

1. Identifikasi secret dan sejak kapan terekspos. Secret yang pernah masuk Git (termasuk branch yang dihapus,
   fork, atau PR) dianggap **publik**; menulis ulang riwayat tidak membatalkan kebocoran.
2. Rotasi segera sesuai `SECRET_MANAGEMENT.md` §3 (lokal) / §4 (produksi).
3. Dampak per secret:
   - `database_url`/password DB: periksa koneksi tak dikenal (`pg_stat_activity`, log PostgreSQL).
   - `redis_url`: penyerang hanya bisa `oidc:tx:*`/`rl:*` sesuai ACL. Rotasi menghapus transaksi login yang
     sedang berjalan.
   - `oidc_client_secret`: penyerang bisa menukar authorization code yang dicuri. Rotasi di IdP, lalu cabut sesi
     yang dibuat sejak waktu bocor.
   - `audit_hmac_keys`: penyerang **yang juga** punya akses tulis superuser ke DB bisa memalsukan rantai.
     Rotasi kunci, catat jangkar kepala rantai, dan bandingkan dengan jangkar-jangkar sebelumnya.
4. Cari penyalahgunaan di audit log dan log API pada rentang waktu terekspos.
5. Tambahkan pola yang lolos ke `.gitleaks.toml` hanya bila memang *false positive*. Jangan pernah
   meng-allowlist secret asli.

## 4. `audit-verify` gagal

1. **Jangan ubah atau hapus baris audit**, jangan "memperbaiki" rantai, dan jangan jalankan downgrade migrasi.
2. Amankan bukti: `make backup` dan simpan output lengkap `audit-verify` (`first_bad_seq`, `reason`).
3. Interpretasi `reason`:
   - `unknown hmac key id` → keyring tidak lengkap (kunci lama terhapus). Pulihkan keyring dari cadangan
     secret. Ini insiden konfigurasi, belum tentu manipulasi.
   - hash/`prev_hash` tidak cocok pada `seq` tertentu → baris itu atau sebelumnya diubah, disisipkan, atau
     dihapus oleh pihak dengan hak superuser (role aplikasi tidak bisa UPDATE/DELETE/TRUNCATE, dan trigger
     memblokir). Ini **insiden keamanan**.
4. Telusuri siapa yang punya akses superuser/pemilik tabel dalam rentang waktu tersebut (log PostgreSQL, akses
   host/cloud).
5. Bandingkan dengan jangkar kepala rantai yang tercatat di luar sistem (`SECRET_MANAGEMENT.md` §3.1). Pemotongan
   di ujung rantai hanya terdeteksi dengan jangkar ini.
6. Pemulihan: restore dari backup terakhir yang `audit-verify`-nya ok (`BACKUP_RESTORE.md` §4), lalu catat
   rentang `seq` yang hilang. Bila migrasi startup gagal karena `audit-verify`, aplikasi memang sengaja tidak
   start (fail closed).

## 5. Akun atau sesi disusupi

| Situasi | Tindakan (dari aplikasi, teraudit) | Catatan |
|---|---|---|
| Satu sesi dicurigai | user sendiri: *Sesi* → cabut; admin: `POST /api/v1/users/{id}/sessions/revoke` | admin butuh MFA + step-up ≤ 15 menit |
| Akun disusupi | `POST /api/v1/users/{id}/suspend` (mencabut semua sesi di transaksi yang sama) | di produksi juga nonaktifkan akun di IdP: itu kontrol utama |
| Role disalahgunakan | `DELETE /api/v1/users/{id}/roles/{grant_id}` (mencabut sesi target) | grant/revoke `owner`/`administrator` hanya oleh Owner |
| Owner terakhir disusupi | **break-glass** SQL superuser (di bawah) | aturan "Owner aktif terakhir tidak bisa di-suspend" berlaku di aplikasi |

Break-glass (lokal; di produksi lewat akses DB darurat yang tercatat):

```bash
docker compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql --host=127.0.0.1 --username=postgres --dbname=kbt -v ON_ERROR_STOP=1' <<'SQL'
BEGIN;
UPDATE app.users SET status = 'SUSPENDED' WHERE lower(email) = lower('owner@kbt.test');
UPDATE app.user_sessions SET revoked_at = now(), revoke_reason = 'ADMIN_REVOKED'
 WHERE revoked_at IS NULL AND user_id = (SELECT id FROM app.users WHERE lower(email) = lower('owner@kbt.test'));
COMMIT;
SQL
```

Lalu tunjuk Owner pengganti:

```bash
docker compose run --rm --no-deps migrate python -m app.cli bootstrap-owner --email <email-baru> --display-name "<nama>"
```

CLI ini menolak bila masih ada Owner berstatus `ACTIVE`/`INVITED` atau bila email sudah terdaftar, jadi
gunakan email yang berbeda dari akun yang di-suspend. Langkah ini teraudit (`system.bootstrap_owner`), tetapi
tindakan SQL di atasnya **tidak**: catat di tiket. **[BELUM ADA]** perintah CLI teraudit untuk pencabutan
massal dan break-glass (kandidat Phase 1).

Dilatih 2026-12-11 pada salinan database hasil restore (bukan database live). Hasilnya: Owner menjadi
`SUSPENDED` dan 15 sesinya dicabut. `bootstrap-owner` dengan email lama ditolak, dengan email baru berhasil
(`INVITED`, teraudit), dan percobaan kedua ditolak. `audit-verify` ok. Owner pengganti harus login lewat IdP
(email terverifikasi + MFA) untuk menjadi `ACTIVE`; dev IdP lokal hanya mengenal 8 user tetap, jadi langkah
terakhir ini tidak bisa dilatih secara lokal.

Setelah akun aman, telusuri jejaknya: `GET /api/v1/audit-logs?actor_user_id=<id>` dan log API berdasarkan
`request_id`.

## 6. Dugaan akses lintas business unit (IDOR)

1. Cari `authz.denied` dan `403 SCOPE_DENIED`/`404` berulang dari user yang sama (audit + log API).
2. Periksa apakah data unit lain benar-benar terbaca. Lapisan kedua (RLS) membuat query tanpa konteks unit
   mengembalikan nol baris. Kebocoran nyata berarti bug di **kedua** lapisan; perlakukan sebagai insiden kritis.
3. Perbaikan wajib disertai tes regresi negatif di `tests/integration/test_business_unit_isolation.py` atau
   `test_db_security.py`.

## 7. Brute force atau penyalahgunaan

- Login/callback dibatasi 20/menit/IP (fail closed); API 600/menit/IP (fail open + log error). Tanda: `429`,
  `login?error=rate_limited`, event `rate_limited`.
- **[BELUM ADA]** rate limit di edge dan pemblokiran IP otomatis; di produksi gunakan WAF/CDN di depan edge.
- IP yang tercatat adalah alamat peer yang dilihat edge. `X-Forwarded-For` dari klien diabaikan (diuji E2E).

## 8. Komponen pengembangan terdeteksi di lingkungan non-lokal

Konfigurasi menolak start bila `OIDC_ISSUER` menunjuk host lokal/dev di luar `local`/`test`. Dev IdP sendiri
menolak start di luar `APP_ENV=local|test`. Bila tetap ditemukan: hentikan layanan, jalankan
`python -m app.cli check-config` di lingkungan itu, cabut semua sesi, dan anggap semua login dari IdP tersebut
tidak sah.

## 9. Penutupan

- Postmortem tanpa menyalahkan individu, dalam 5 hari kerja: kronologi (UTC), dampak (unit, data, user), akar
  masalah, dan tindakan.
- Setiap celah yang dieksploitasi mendapat **tes regresi otomatis** sebelum insiden ditutup.
- Perbarui runbook ini dan threat model bila ada kontrol baru.

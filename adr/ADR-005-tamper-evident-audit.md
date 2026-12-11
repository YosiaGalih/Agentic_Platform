# ADR-005 — Audit log append-only dengan rantai HMAC

- Status: Accepted (Phase 0)
- Date: 2026-12-11
- Terkait: `docs/phase-0/DESIGN.md` §8, ADR-004, `docs/runbooks/INCIDENT_RESPONSE.md`

## Context
Audit log adalah bukti untuk login, perubahan hak akses, dan (di fase berikut) approval, eksekusi tool, serta
posting keuangan. Starter schema memakai FK `ON DELETE SET NULL` (menghapus user mengubah audit) dan tidak
membatasi privilege. Penyerang dengan akses aplikasi tidak boleh bisa menghapus jejaknya tanpa terdeteksi.

## Decision
1. **Append-only di tiga lapis:** role runtime hanya `SELECT, INSERT`; trigger menolak `UPDATE`, `DELETE`,
   `TRUNCATE` (bahkan untuk pemilik schema); tabel audit tanpa FK (ID disimpan sebagai nilai).
2. **Rantai HMAC:** `entry_hash = HMAC-SHA256(key[hmac_key_id], prev_hash ‖ canonical_json(entry))`, entri
   pertama berangkai dari 32 byte nol. Penulisan diserialisasi dengan `pg_advisory_xact_lock` sehingga
   rantai tetap linear di bawah konkurensi (diuji 20 penulis paralel). Verifikasi:
   `python -m app.cli audit-verify` (exit 0 = valid, 2 = rusak; menyebut `seq` pertama yang rusak).
3. **Keyring** `AUDIT_HMAC_KEYS="kid_baru:b64,kid_lama:b64"`: kunci pertama aktif untuk entri baru; kunci lama
   tetap dipakai untuk memverifikasi entri lama → rotasi tanpa memutus verifikasi. Kunci tidak disimpan di DB.
4. **Atomik dengan perubahan bisnis:** event sukses ditulis dalam transaksi yang sama (rollback = tidak ada
   audit dan tidak ada perubahan). Penolakan/kegagalan ditulis di transaksi independen yang **tidak pernah
   melempar error** — permintaan tetap ditolak; kegagalan tulis audit dicatat `audit_write_failed` di log.
5. **Minimasi data:** metadata melewati redaksi yang sama dengan log; tidak ada email di event sistem
   (`system.bootstrap_owner`); API audit tidak mengembalikan `prev_hash`, `entry_hash`, `hmac_key_id`,
   `client_ip`, atau `actor_session_id`.

## Consequences
- Modifikasi atau penghapusan entri di tengah rantai **terdeteksi** (diuji dengan superuser yang menonaktifkan
  trigger). **Tidak terdeteksi:** pemotongan *ekor* rantai (menghapus N entri terakhir) dan penulisan ulang
  seluruh rantai oleh pihak yang memegang kunci HMAC. Mitigasi produksi: anchor eksternal berkala
  (`seq` + `entry_hash` terakhir dikirim ke penyimpanan WORM/log eksternal) dan kunci di KMS.
- Penulisan audit diserialisasi: throughput tulis audit terbatas oleh satu lock (cukup untuk Phase 0; ukur
  ulang saat agent menulis banyak event).
- Penolakan yang gagal diaudit karena DB/pool penuh hanya tercatat di log aplikasi (pilihan sadar: penolakan
  tidak boleh berubah menjadi 500).
- Pembacaan audit belum diaudit (siapa melihat audit log). Dicatat sebagai backlog.

## Revisit when
- Produksi: tambahkan anchor eksternal + alert bila `audit-verify` gagal (jadwalkan harian).
- Retensi audit (Open Decision #3) dan UU PDP: tentukan masa simpan dan pseudonimisasi `client_ip`.

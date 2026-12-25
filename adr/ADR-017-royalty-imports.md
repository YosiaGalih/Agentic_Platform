# ADR-017 — Impor royalti: pemetaan kolom, preview/posting/void, NUMERIC per mata uang, tanpa kurs

- Status: Accepted (Phase 3)
- Date: 2026-12-20
- Terkait: `backend/app/domains/stock/royalties/{mapping,parser,posting,service}.py`,
  `backend/app/domains/stock/reports.py`, `backend/migrations/versions/0005_stock_video.py`
  (`royalty_mappings`, `royalty_imports`, `royalty_lines`, `app.guard_royalty_line_update`),
  `frontend/src/components/stock/royalties/`, `docs/phase-3/DESIGN.md` §5.8, §5.9, §7, §14, §18 #8;
  CLAUDE.md aturan 5, 6, 10; SECURITY_CHECKLIST baris 31; ADR-005, ADR-016

## Context
Marketplace membayar royalti per penjualan dan mengekspor laporan CSV. Formatnya tidak terdokumentasi stabil,
berbeda antar marketplace, dan bisa berubah. Laporan ini adalah data keuangan: CLAUDE.md aturan 5 mewajibkan
total dihitung oleh layanan backend deterministik, bukan LLM, dan SECURITY_CHECKLIST mewajibkan posting
keuangan disetujui orang lain.

File CSV adalah input tak tepercaya (aturan 6). Ia bisa memuat byte non-UTF-8, sel raksasa, formula
spreadsheet, karakter bidi, atau baris yang sengaja dibuat mirip baris lain. Satu laporan juga bisa diunggah
dua kali, atau dua laporan bisa mencakup penjualan yang sama.

## Decision
1. **Pemetaan kolom berversi, bukan parser per marketplace.**
   - `royalty_mappings` immutable per (unit, marketplace, nama), dinomori di bawah advisory lock. Kolom header
     dipetakan ke `period_date`, `external_asset_id` dan/atau `filename`, `gross_amount` / `withholding_amount` /
     `net_amount` (minimal bruto atau neto), `currency` (atau mata uang tetap), `units`, `transaction_ref`,
     `license_type`, dan `title`. Format tanggal, pemisah desimal, dan delimiter dipilih per laporan.
   - Nama header adalah teks tak tepercaya, dibersihkan seperti sel lain. Pemetaan yang tidak cocok dengan header
     file → `409 MAPPING_MISMATCH`; nama kolom ganda → `MAPPING_COLUMN_AMBIGUOUS`.
2. **Parser ketat yang menolak, tidak menebak** (`parser.py`, modul `csv` standar di API, ≤ 1.000.000 byte).
   - UTF-8 ketat (BOM boleh); byte tak valid atau NUL → `ENCODING`, dengan saran "CSV UTF-8" dari Excel.
   - Batas: ≤ 20.000 baris, ≤ 60 kolom, ≤ 2.000 karakter per sel. Sel terisi di luar header → `EXTRA_CELLS`.
   - Uang dibaca dari teks ke `Decimal` (tanpa float). Skala ≤ 4 (nol di belakang boleh), |nilai| ≤ 1.000.000,
     negatif boleh (refund). `+12`, `.5`, dan grup ribuan yang salah → `BAD_AMOUNT`.
   - Mata uang dari allowlist ISO 4217 (`USD EUR GBP IDR AUD CAD JPY SGD`).
   - Baris yang tanggal dan identitas klipnya kosong → `SKIPPED` (baris total di akhir laporan).
   - Hasilnya impor `PREVIEW` dengan setiap baris `OK`, `ERROR(code)`, `DUPLICATE`, atau `SKIPPED`. Tidak ada yang
     diposting sebelum orang melihatnya.
3. **NUMERIC per mata uang, tanpa kurs.** Kolom `numeric(14,4)` (CHECK |nilai| ≤ 1.000.000) dengan kode mata uang
   per baris. Total dihitung
   SQL per mata uang. Bruto, potongan, dan neto disimpan dan dilaporkan terpisah, tidak pernah dijumlahkan.
   Kolom tanpa nilai tetap `null`, bukan `0`. Konversi kurs adalah keputusan pembukuan Phase 5.
4. **Duplikat dan file ganda.**
   - File dengan SHA-256 sama dengan impor `PREVIEW|PENDING_APPROVAL|POSTED` di unit + marketplace yang sama
     → `409 DUPLICATE_FILE` (indeks unik parsial di DB; impor `DISCARDED` dan `VOIDED` tidak dihitung).
   - Baris adalah `DUPLICATE` bila baris `OK` impor `POSTED` lain (unit dan marketplace sama) adalah pembayaran
     yang sama: bila kedua baris punya `transaction_ref`, pembandingnya referensi (dua referensi berbeda = dua
     pembayaran); bila salah satu tidak punya, pembandingnya `line_hash`. Jadi laporan yang diekspor ulang setelah
     kolom referensi dipetakan tetap menemukan baris yang dulu diposting tanpa referensi (hash tidak memuat
     referensi). `line_hash` memuat tanggal, ID, nama file,
     bruto, potongan, neto (4 desimal, -0 = 0), mata uang, unit, jenis lisensi, **dan urutan kemunculan** fakta
     identik di file itu. Jadi salinan ke-n sebuah penjualan cocok dengan salinan ke-n di laporan lain (multiset,
     bukan set).
   - Laporan agregat yang tumpang tindih tidak ditolak, karena tidak bisa dibedakan dari penjualan berbeda di
     hari yang sama. Impor yang belum diposting menampilkan `overlapping_lines` (klip, hari, dan mata uang sudah
     diposting dengan fakta uang lain) kepada importir dan penyetuju. Angka ini sengaja tidak masuk hash
     persetujuan karena berubah setiap kali impor lain diposting.
   - Baris tanpa referensi yang fakta-faktanya identik dengan baris di laporan lain tetap ditandai `DUPLICATE`,
     walau sebenarnya pembayaran berbeda. Tandanya terlihat di preview; koreksinya lewat impor manual.
5. **Posting butuh persetujuan orang lain, dengan step-up.**
   - Importir (`stock.royalties.import`) mengajukan `PREVIEW → PENDING_APPROVAL` hanya bila 0 baris `ERROR`
     (`IMPORT_HAS_ERRORS`) dan ada baris yang bisa diposting (`NOTHING_TO_POST`).
   - `approval_hash` = SHA-256 JSON kanonik dari id impor, SHA-256 file, jumlah baris per status, dan total per mata
     uang. Penyetuju (`stock.royalties.approve`: Owner, Administrator, Finance) mengirim hash yang ia lihat, dengan
     step-up MFA. Importir maupun peminta tidak boleh menyetujui kecuali Owner global; penolakannya diaudit.
   - Posting satu (unit, marketplace) memegang advisory lock (`posting_lock_key`). Di bawah lock, duplikat
     diperiksa ulang: bila berubah sejak permintaan → `409 DUPLICATES_CHANGED` dan impor tetap
     `PENDING_APPROVAL`; tolak lalu ajukan ulang.
   - Setelah diposting, baris `OK` dicocokkan ke pengajuan `ACCEPTED|REMOVED` (marketplace dan unit sama) lewat
     ID aset marketplace. Baris tanpa ID dicocokkan lewat nama file paket (`kbt_…`, tanpa beda huruf besar-kecil),
     tetapi hanya bila tepat satu pengajuan memakainya. Selain itu `UNMATCHED`. Pencocokan manual boleh mengganti
     pencocokan apa pun, dan diaudit beserta pencocokan sebelumnya.
6. **Tidak ada edit atau hapus baris.** Koreksi = void + impor ulang. Void (`POSTED → VOIDED`) memakai izin yang
   sama, aturan orang lain yang sama (importir atau peminta posting ditolak `SELF_APPROVAL`, kecuali Owner global;
   penolakan diaudit sebelum step-up), step-up, alasan, dan lock yang sama. Baris impor yang di-void tetap tersimpan dan keluar dari laporan.
   - Baris impor `POSTED` lain yang ditandai `DUPLICATE` hanya karena impor yang di-void tidak dibalik menjadi
     `OK`, karena total yang disetujui impor itu akan berubah di belakang penyetujunya.
   - Dialog void menampilkan baris-baris itu (`dependent_duplicates`) dan mengatakan bahwa baris itu tidak
     terhitung di mana pun sampai impornya di-void dan diimpor ulang. Audit void mencatat jumlahnya.
   - Trigger DB `app.guard_royalty_line_update` membatasi kolom yang boleh berubah per status impor.
7. **Impor manual** (≤ 50 baris) memakai alur preview, persetujuan, dan posting yang sama. Jumlah dikirim sebagai
   string desimal dengan titik, tidak pernah angka JSON. Input salah ditolak utuh dengan error per field.
8. **Idempotensi.** Impor CSV dan manual memakai `Idempotency-Key`. Keputusan (approve, reject, void, match) dijaga
   oleh status dan versi: replay menjawab `409 INVALID_IMPORT_TRANSITION` atau mengulang pencocokan yang sama.
9. **Retensi file mentah.** File (≤ 1 MB) disimpan di `royalty_imports.file_bytes` bersama impor `POSTED` atau
   `VOIDED`, tidak pernah disajikan kembali. Impor yang dibuang (`DISCARDED`) langsung kehilangan file mentahnya;
   SHA-256-nya tetap tercatat sebagai jejak, dan file yang sama boleh diimpor ulang. Masa simpan catatan keuangan adalah keputusan Finance/Owner
   (Phase 5).
10. **Ekspor laporan** (`stock.report.exported`, diaudit): UTF-8 dengan BOM untuk Excel, `QUOTE_ALL`. Sel teks yang
    berawalan `= + - @ TAB CR` diberi awalan `'`.

## Alternatives considered
- **Parser khusus per marketplace:** formatnya tidak dijamin stabil; parser yang salah membaca kolom akan diam-diam
  memposting angka salah. Pemetaan yang terlihat dan preview wajib lebih aman untuk < 30 klip per bulan.
- **Float atau satu total gabungan dengan kurs:** float salah membulatkan uang. Kurs adalah keputusan pembukuan
  dengan sumber dan tanggal sendiri. Ditolak untuk Phase 3.
- **Membuang baris salah dan memposting sisanya:** total yang disetujui tidak mencerminkan laporan. Ditolak:
  satu `ERROR` menahan posting.
- **Menolak laporan yang tumpang tindih:** tidak bisa dibedakan dari penjualan sah di hari yang sama. Diganti
  dengan peringatan `overlapping_lines`.
- **Edit baris setelah posting:** merusak jejak audit keuangan. Diganti void + impor ulang.

## Consequences
- (+) Setiap angka berasal dari SQL atas baris tersimpan; penyetuju mengikat jumlah dan total yang ia lihat.
- (+) File ganda dan baris yang sudah diposting tidak terhitung dua kali, termasuk salinan identik dalam satu file.
- (+) Data tak tepercaya tidak pernah dieksekusi; CSV ekspor aman dibuka di spreadsheet.
- (−) Pemetaan pertama untuk setiap marketplace butuh ketelitian manusia; preview adalah satu-satunya pengaman.
- (−) Penghitungan ganda dari laporan agregat yang tumpang tindih hanya dicegah oleh orang yang membaca peringatan.
- (−) Pembayaran berbeda dengan fakta identik tanpa referensi ditandai `DUPLICATE` dan perlu impor manual.
- (−) Void tidak memulihkan baris `DUPLICATE` impor lain; impor itu harus di-void dan diimpor ulang.
- (−) Tanpa kurs, laporan lintas mata uang tidak punya satu angka total.

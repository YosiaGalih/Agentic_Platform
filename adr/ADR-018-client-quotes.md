# ADR-018 - Penawaran klien: rate card berversi, harga pasti, persetujuan terikat hash, PDF, kirim manual

- Status: Accepted (Phase 4)
- Date: 2026-12-21
- Terkait: `docs/phase-4/DESIGN.md` bagian 5.2-5.4, 6, 7, 11 dan 18; IMPLEMENTATION_PLAN Task 2-6;
  `backend/app/domains/clients/` (`rate_card.py`, `profile.py`, `settings.py`, `pricing.py`, `quotes.py`,
  `quote_status.py`, `numbering.py`, `documents.py`, `pdf_store.py`); migrasi `0006_client_services`; ADR-012
  (jaringan storage), ADR-016 (pola persetujuan terikat hash), ADR-019 (invoice dan uang).

## Context

Client Services menjual jasa video ke klien. Penawaran adalah dokumen uang pertama yang sampai ke klien: ia
memuat harga, DP, rekening tujuan, dan syarat. Aturan proyek menuntut tiga hal sekaligus: angka uang dihitung
backend secara pasti, bukan oleh LLM atau browser (CLAUDE.md aturan 5); pesan ke pelanggan butuh persetujuan
manusia (aturan 4); dan integrasi eksternal tidak dibuat tanpa alasan (aturan 8 dan 12). Ancaman yang paling
mahal di sini adalah rekening tujuan yang diganti diam-diam, penawaran yang berubah setelah Owner melihatnya, dan
teks klien yang menyusup ke PDF sebagai markup atau tautan.

## Decision

1. **Rate card dan profil dokumen berversi di database, bukan di konfigurasi.**
   - `client_rate_cards` + `client_rate_card_items` dan `client_document_profiles`, masing-masing berstatus
     `DRAFT`/`ACTIVE`/`RETIRED` dengan tepat satu `ACTIVE` per unit.
   - Owner (`clients.rate_card.manage`) membuat draf, mengganti draf secara utuh (`PUT /client-rate-cards/{id}`),
     dan mengaktifkannya dengan step-up (`POST .../activate`). Aktivasi mempensiunkan versi aktif lama dalam
     transaksi yang sama. Nomor versi dan aktivasi diserialkan dengan
     `pg_advisory_xact_lock(hashtextextended('client-settings:<kind>:<unit>'))`.
   - Versi `ACTIVE`/`RETIRED` tidak pernah berubah: `409 RATE_CARD_LOCKED` (kode yang sama untuk rate card dan
     profil dokumen) dan trigger penjaga di database. Profil dokumen bahkan tidak punya draf yang bisa diedit:
     koreksi adalah draf baru.
   - Item rate card: `ItemKind` `PACKAGE`/`ADDON`, satuan `LineUnit` `PER_PACKAGE`/`PER_ITEM`/`PER_REVISION`/
     `PER_10_SECONDS`. Satu versi berisi 1-50 item dan minimal satu paket (`no_package`). Paket wajib punya durasi
     dasar dan jatah revisi; add-on yang `creates_video` berharga `PER_ITEM` dengan jatah sendiri (bawaan 1).
     Bawaan versi: diskon maksimum 20 %, DP 50 %.
   - Rekening tujuan di profil hanya angka, 6-20 digit (`invalid_bank_account`; pemisah ditolak, tidak dibuang),
     dan juga dijaga CHECK di database. Nomor rekening tidak pernah masuk log atau audit.
   - Rate card dan profil dibaca dengan `clients.read` (Sales/CS dan Finance melihat rekening yang akan tercetak).
   - Audit: `client.rate_card.published` (draf dibuat), `client.rate_card.activated`,
     `client.document_profile.activated`. Edit draf rate card tidak diaudit karena belum berlaku.

2. **Harga dihitung pasti oleh `pricing.py`.**
   - Fungsi murni tanpa model dan tanpa float: `Decimal` rupiah bulat, pembulatan `ROUND_HALF_UP`.
   - Baris penawaran hanya menyebut `item_code` dan kuantitas; harga satuan disalin dari rate card aktif saat
     versi disimpan, tidak pernah diketik.
   - `price_quote`: `line_total = unit_price x quantity`, `subtotal = jumlah line_total`,
     `discount = round_half_up(subtotal x discount_percent / 100)`, `total = subtotal - discount` (harus > 0),
     `dp_amount = round_half_up(total x dp_percent / 100)`, `final_amount = total - dp_amount`. `tax_mode = NONE`
     dan `tax_amount = 0` disimpan agar mode PKP bisa ditambah tanpa mengubah arti data lama.
   - Batas: harga satuan 1 sampai 1.000.000.000 (`MIN_UNIT_PRICE`, `MAX_UNIT_PRICE`), kuantitas 1-100
     (`MAX_QUANTITY`), total paling besar 10.000.000.000 (`MAX_TOTAL`), DP kelipatan 5 (`DP_STEP`), diskon
     0 sampai `max_discount_percent` rate card. Penolakan `PricingRejected` keluar sebagai `400 VALIDATION_FAILED`
     pada field `lines`.
   - Penyimpanan: `numeric(14, 2)` berisi rupiah bulat, `currency_code = 'IDR'`, dengan CHECK `= trunc(...)`.
     API mengirim uang sebagai string desimal `^(0|[1-9][0-9]{0,10})$`, tidak pernah angka JSON.
   - Penawaran tambahan (`ADDITIONAL`) tidak punya DP; baris `PER_REVISION` hanya boleh di penawaran tambahan dan
     wajib menunjuk satu video proyek.

3. **Nomor dokumen tanpa celah.** `PNW/YYYY/NNNN` diberikan sekali, saat penawaran pertama kali diajukan. Nomor
   datang dari satu upsert pada `app.document_counters` (unit, jenis `PNW`/`INV`/`KWT`, tahun) dalam transaksi yang
   sama dengan dokumennya, sehingga rollback tidak meninggalkan celah. Tahun mengikuti tanggal Jakarta
   (`numbering.JAKARTA`, offset tetap UTC+7; WIB tidak punya DST). Trigger penjaga hanya mengizinkan nilai naik.

4. **Status dan versi.**
   - Status yang disimpan: `DRAFT`, `PENDING_APPROVAL`, `APPROVED`, `SENT`, `ACCEPTED`, `DECLINED`, `REJECTED`,
     `WITHDRAWN` (`quote_status.QUOTE_TRANSITIONS`; trigger `0006` mengizinkan langkah yang sama).
   - Versi yang sudah diajukan tidak berubah (trigger `guard_client_quote_version_update`). Perubahan setelah
     pengajuan adalah versi baru: versi lama `SUPERSEDED`, penawaran kembali `DRAFT`. Versi baru boleh dimulai dari
     `PENDING_APPROVAL`, `APPROVED`, `SENT`, `REJECTED`, atau `DECLINED` (`NEW_VERSION_FROM`).
   - Batas isi versi: paling banyak 50 baris, 1-20 video untuk penawaran dasar, jatah revisi 0-10, berlaku sampai
     hari ini..hari ini+365 (bawaan +14), tenggat tidak di masa lalu; judul <= 200 karakter, lingkup <= 4000
     karakter / 80 baris, pengecualian <= 2000 / 40 baris, catatan klien <= 1000 / 20 baris (`clients/text.py`).
     Batas baris menjaga PDF di bawah `MAX_PAGES`.
   - Audit: `client.quote.created`, `client.quote.revised`, `client.quote.submitted`, `client.quote.approved`,
     `client.quote.rejected`, `client.quote.withdrawn`, `client.quote.sent`, `client.quote.accepted`,
     `client.quote.declined`.

5. **Persetujuan terikat `payload_hash`, dengan step-up dan orang lain.**
   - Saat diajukan, backend mensyaratkan rate card versi itu masih `ACTIVE` (`409 RATE_CARD_INACTIVE`) dan ada
     profil dokumen aktif (`409 DOCUMENT_PROFILE_MISSING`), memberi nomor, mengikat profil aktif, dan menyimpan
     `payload_hash` (`app.domains.agents.canonical.payload_hash`) atas: id dan nomor versi, jenis, klien, proyek
     klien, versi rate card, setiap baris (kode, jenis, satuan, harga, kuantitas, total baris, `creates_video`,
     jatah revisi, video tujuan), diskon, total, DP, `tax_mode`, judul, lingkup, pengecualian, catatan, tenggat,
     berlaku sampai, versi profil, nama bank, nomor rekening, dan pemilik rekening.
   - Hanya pemegang `clients.quotes.approve` (Owner) yang menyetujui atau menolak, keduanya dengan step-up
     (MFA <= 15 menit, `step_up_max_age_seconds = 900`). Pembuat yang bukan Owner global tidak menyetujui
     penawarannya sendiri (`409 SELF_APPROVAL`, dicatat independen); Owner global boleh, dan audit mencatat
     `own_request`.
   - Urutan pemeriksaan approve: izin (403) -> status dan masa berlaku (`QUOTE_EXPIRED`) -> orang lain
     (`SELF_APPROVAL`) -> profil dokumen (`DOCUMENT_PROFILE_MISSING`, `DOCUMENT_PROFILE_CHANGED`) -> step-up (401)
     -> hash. Profil yang berubah dan penawaran kedaluwarsa ditolak sebelum step-up karena memuat ulang tidak
     menolong; Owner menolak atau Sales membuat versi baru, dan MFA tidak terbuang.
   - Hash dihitung ulang dari baris di database dan dibandingkan dengan hash yang dikirim penyetuju dan hash yang
     disimpan saat pengajuan; beda sedikit pun -> `409 QUOTE_CHANGED`. Rekening yang berganti di antara pengajuan
     dan persetujuan selalu menjatuhkan persetujuan.

6. **PDF hanya lewat canvas reportlab, dibuat sekali, disimpan di PostgreSQL.**
   - `documents.py` menggambar setiap teks sebagai string biasa (`drawString`) di `Canvas(invariant=1)`, dibungkus
     `simpleSplit` dan dipecah per karakter bila satu kata lebih lebar dari kolomnya. Tanpa `Paragraph`/platypus
     (markup-nya membaca tag dan tautan), tanpa tautan, JavaScript, atau lampiran.
   - Font Noto Sans Regular dan Bold (rilis NotoSans-v2.015, SIL OFL 1.1, `clients/fonts/OFL.txt`) diperiksa
     terhadap SHA-256 yang tercatat (`FONT_SHA256`) sebelum dipakai; font yang berubah membuat render gagal
     (fail closed). Karakter yang tidak ada di font (CJK, emoji) tercetak sebagai glif kosong.
   - Metadata hanya judul dokumen dan nomornya; Author, Creator, Subject, dan Keywords kosong. Dokumen lebih dari
     `MAX_PAGES = 10` halaman ditolak (`409 DOCUMENT_TOO_LONG`, tidak ada yang disimpan). Render diserialkan dengan
     kunci modul dan dijalankan lewat `asyncio.to_thread`.
   - PDF penawaran dibuat sekali saat disetujui dari data versi yang disetujui, mencetak terbilang total, rekening,
     dan kalimat tetap `DP_NON_REFUNDABLE` bila DP > 0. Draf tidak punya PDF.
   - Byte PDF disimpan di `client_document_contents` bersama SHA-256 di `client_document_files` (trigger menolak
     perubahan byte). API tidak berada di jaringan storage (ADR-012), jadi PDF disajikan oleh route terautentikasi
     `GET /client-quotes/{id}/pdf` sebagai attachment, bukan signed URL.
   - Dependensi: `reportlab>=5.1.3,<5.2` (BSD) yang menarik Pillow (MIT-CMU, diimpor tetapi tidak pernah diberi
     gambar); `pypdf` hanya untuk tes. `pip-audit --strict` bersih saat ditambahkan; satu pengecualian sejak
     2026-12-22 (bagian "Pengecualian audit dependensi" di bawah).

7. **Kirim manual, tanpa egress.** Aplikasi tidak mengirim email, WhatsApp, atau apa pun. Orang yang mengirim
   mengunduh PDF, mengirimnya sendiri, lalu menandai `SENT` dengan saluran (`WHATSAPP`/`EMAIL`/`LAINNYA`) dan
   tanggal yang tidak di masa depan. Tidak ada kredensial penyedia pesan di Phase 4.

8. **Kedaluwarsa dan `QUOTE_CHANGED`.**
   - `EXPIRED` dihitung, tidak pernah disimpan: penawaran terbuka (`DRAFT`, `PENDING_APPROVAL`, `APPROVED`, `SENT`)
     yang tanggal Jakarta hari ini melewati `valid_until` tampil `EXPIRED` (`display_status` di samping `status`).
   - Penawaran kedaluwarsa tidak bisa disetujui, dikirim, atau diterima (`409 QUOTE_EXPIRED`), tetapi masih bisa
     ditolak Owner dan masih bisa mendapat versi baru. Tanggal jawaban klien tidak boleh di masa depan, jadi
     tanggal mundur tidak menghidupkan penawaran yang sudah kedaluwarsa.
   - Penawaran yang `SENT` dengan rate card yang sudah pensiun tetap bisa diterima: harganya sudah beku di versi.
     Draf di rate card pensiun ditolak saat diajukan (`RATE_CARD_INACTIVE`) dan harus disimpan ulang agar
     dihargai ulang dari rate card aktif.

9. **Jawaban klien.** Pemegang `clients.quotes.edit` mencatat `ACCEPTED` (dengan `Idempotency-Key`) atau
   `DECLINED` untuk versi `SENT` yang berlaku. File bukti persetujuan opsional; bukti `INFECTED` ditolak
   (`409 PROOF_NOT_CLEAN`), bukti yang masih `SCANNING` boleh ditautkan. Menerima penawaran dasar membuat satu
   proyek klien beserta videonya dalam transaksi yang sama (kode proyek = nomor penawaran dengan `/` diganti `-`,
   video `<kode proyek>-V01` dst., paling banyak 99 video, `TOO_MANY_VIDEOS`); menerima penawaran tambahan menambah
   video ke proyek `OPEN` (`PROJECT_NOT_OPEN` bila tidak).

## Alternatives considered

- **Harga di konfigurasi atau di kode.** Ditolak: Owner harus bisa mengubah harga tanpa deploy, dan dokumen lama
  harus tetap menunjuk harga yang berlaku saat itu. Versi di database dengan status dan trigger memberi keduanya.
- **Menghitung total di browser.** Ditolak (CLAUDE.md aturan 5). UI hanya menampilkan total dari API; form baru
  belum menampilkan total sampai disimpan pertama kali.
- **Persetujuan tanpa hash (cukup status `PENDING_APPROVAL`).** Ditolak: rekening, baris, atau syarat yang berubah
  di antara tampilan dan klik tidak akan terlihat. Pola hash ADR-016 sudah teruji.
- **HTML ke PDF (WeasyPrint, Chromium headless).** Ditolak: mesin HTML/JS membaca markup dan tautan dari teks klien
  dan menambah permukaan serangan besar. Canvas reportlab cukup untuk tata letak tetap.
- **PDF di object storage dengan signed URL (seperti DESIGN bagian 11).** Ditolak saat implementasi: API tidak
  punya akses tulis ke bucket media (ADR-012). Menyimpan PDF kecil di PostgreSQL menjaga nomor, isi, dan PDF dalam
  satu transaksi.
- **Mengirim lewat email/WhatsApp dari aplikasi.** Ditunda: butuh kredensial penyedia, egress, dan persetujuan per
  pesan; volume Phase 4 kecil dan staf sudah memakai saluran mereka sendiri.

## Consequences

- (+) Angka di PDF selalu dari `pricing.py` dan database; tidak ada jalur dari model atau browser ke total.
- (+) Rekening yang diganti setelah pengajuan tidak bisa lolos ke PDF yang disetujui (`DOCUMENT_PROFILE_CHANGED`
  atau `QUOTE_CHANGED`); profil yang sudah aktif tidak bisa diedit.
- (+) PDF deterministik (byte sama untuk isi sama) dan bebas markup aktif.
- (+) Tidak ada kredensial atau egress baru.
- (-) Owner harus mengulang MFA untuk menolak penawaran, bukan hanya untuk menyetujui.
- (-) Nama tampilan klien tidak termasuk `payload_hash` (minor yang ditunda): nama klien yang diedit setelah
  pengajuan tercetak dengan nama baru tanpa `QUOTE_CHANGED`.
- (-) Nama klien berhuruf CJK atau emoji tercetak kosong di PDF.
- (-) Status `SENT` dan jawaban klien dicatat manusia; sistem tidak bisa membuktikan pesan benar-benar terkirim.
- (-) Penawaran yang diterima sehari setelah `valid_until` (zona Jakarta) harus dibuat versi baru; aturan masa
  tenggang adalah keputusan pemilik produk.

## Catatan as-built (beda dari DESIGN.md)

- PDF disajikan lewat `GET /client-quotes/{id}/pdf` (byte dari PostgreSQL), bukan `GET .../pdf-url`.
- Menolak penawaran juga butuh step-up, bukan hanya menyetujui.
- Versi baru boleh dimulai saat `PENDING_APPROVAL` (Sales menemukan salah ketik sebelum Owner memutuskan).
- `EXPIRED` tidak pernah disimpan; respons membawa `display_status`.
- Kode tambahan di luar daftar bagian 11: `DOCUMENT_PROFILE_MISSING`, `DOCUMENT_TOO_LONG`, `RATE_CARD_LOCKED` (juga
  untuk profil dokumen), `CLIENT_ARCHIVED`, `TOO_MANY_VIDEOS`, `VERSION_CONFLICT`.
- Audit tambahan `client.quote.created` dan `client.quote.revised`.
- Baris `PER_REVISION` ditolak di penawaran dasar (`needs_project`).

## Pengecualian audit dependensi (2026-12-22)

- Advisory: GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940), Pillow 13.0.0. `ImageMath` membagi atau me-modulo integer
  `INT32_MIN` dengan `-1` (gambar mode `I`, bisa dari TIFF yang dirakit) dan proses crash. Terbit setelah Phase 4
  lulus `make check` (2026-12-21); semua versi Pillow terdampak dan belum ada rilis perbaikan, jadi bump tidak
  mungkin. Pillow masuk hanya lewat reportlab.
- Keputusan pemilik produk (2026-12-22, "Abaikan dengan penjaga"): `pip-audit --strict --ignore-vuln
  GHSA-rr9w-vmjp-9cg9` di `Makefile` (`make scan`, bagian dari `make check`) dan CI, hanya ID ini. Alternatif
  yang ditolak: mengganti reportlab dengan penulis PDF buatan sendiri (perubahan besar pada dokumen keuangan yang
  sudah lulus review), atau membiarkan CI merah sampai ada rilis perbaikan.
- Mengapa tidak terjangkau: kode `backend/app` tidak mengimpor Pillow; reportlab hanya mengimpor `PIL.Image` dan
  tidak pernah diberi gambar; bukti transfer hanya dicek magic bytes dan di-scan ClamAV, tidak pernah dibuka
  dengan Pillow.
- Penjaga (`backend/tests/unit/test_pillow_exposure.py`): gagal bila modul `app` mana pun mengimpor `PIL`; gagal
  bila mengimpor semua modul `app` lalu membuat PDF penawaran, invoice, dan kwitansi memuat `PIL.ImageMath` atau
  `PIL.TiffImagePlugin`; gagal bila Makefile atau CI mengabaikan ID lain; dan gagal begitu versi Pillow di
  `uv.lock` bukan 13.0.0.
- Berakhir: saat Pillow merilis perbaikan, Dependabot (uv, mingguan) membuka bump; tes terakhir di atas gagal di
  PR itu, lalu `--ignore-vuln`, file tes ini, dan bagian ini dihapus bersama bump. Fitur baru yang memproses
  gambar dengan Pillow juga mengakhiri pengecualian ini (tes pertama gagal) dan harus memakai versi yang
  diperbaiki atau pustaka lain.
- Risiko sisa: penjaga hanya mengawasi modul yang rentan, bukan setiap pemakaian gambar; advisory lain pada
  Pillow 13.0.0 tetap muncul di audit karena hanya ID ini yang diabaikan.

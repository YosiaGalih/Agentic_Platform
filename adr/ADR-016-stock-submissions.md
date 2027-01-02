# ADR-016 — Pengajuan stock: rule set kode berversi, paket + upload manual, tanpa kredensial marketplace

- Status: Accepted (Phase 3)
- Date: 2026-12-20
- Terkait: `backend/app/domains/stock/{rules/,checklist,rights,metadata,submissions,submission_status,package,text}.py`,
  `backend/migrations/versions/0005_stock_video.py`, `frontend/src/components/stock/`,
  `docs/phase-3/DESIGN.md` §5.3–§5.7, §6, §7, §18; CLAUDE.md aturan 2, 4, 6, 11, 12; ADR-010, ADR-012, ADR-015

## Context
Unit STOCK_VIDEO menjual klip (terutama klip AI dan motion graphic, < 30 klip per bulan) di Adobe Stock dan
Shutterstock. Mengirim klip ke marketplace adalah efek samping eksternal yang tidak bisa ditarik diam-diam:
klip berada di portofolio publik atas nama akun kontributor. CLAUDE.md aturan 4 mewajibkan persetujuan
manusia untuk "marketplace submission".

Tiga masalah perlu diputuskan:
- **Aturan marketplace berubah tanpa pemberitahuan** dan dokumentasinya tersebar di beberapa halaman bantuan.
  Halaman kategori kedua marketplace tidak bisa dibuka dari lingkungan pembangunan (DESIGN §6 as-built).
- **Tidak ada API kontributor** yang terbuka untuk pengajuan video di kedua marketplace tanpa perjanjian
  terpisah. Upload resmi lewat portal web, SFTP (Adobe), atau FTPS (Shutterstock).
- **Yang disetujui harus persis yang dikirim:** file, metadata, nama release, atestasi, dan aturan yang
  dievaluasi.

## Decision
1. **Rule set = kode berversi, bukan data yang bisa diubah dari UI.**
   - Setiap marketplace punya `RuleSet` (`backend/app/domains/stock/rules/`) dengan `version`
     (`adobe_stock.video.2026-12-19`), sumber resmi, `verified_at`, daftar `Check` (AUTO / ATTEST / INFO), dan
     `metadata_limits` yang dibangun dari konstanta yang sama dengan check-nya.
   - Mengubah aturan = rule set versi baru lewat deploy, dengan tes batas. Umur verifikasi > 180 hari
     (`STALE_AFTER`) menampilkan peringatan "periksa ulang aturan"; jam server yang menentukan.
   - Daftar kategori yang belum terverifikasi dari halaman resmi tidak ditebak. Adobe: kategori dipilih di
     portal (ATTEST), kolom `Category` CSV kosong. Shutterstock: `enableable=False` sampai rule set baru
     membawa daftar resmi.
   - Marketplace nonaktif secara default; Owner/Administrator (`stock.platforms.manage`) mengaktifkan per unit,
     diaudit.
2. **Paket + upload manual. Sistem tidak memegang kredensial marketplace.**
   - Sistem menyiapkan paket: file asli lewat signed URL 5 menit (`attachment`, nama paket
     `kbt_<12 base32 dari id item>.<mp4|mov>`) dan CSV metadata format marketplace (≤ 500 pengajuan, ≤ 1 MB,
     UTF-8, `QUOTE_ALL`).
   - Operator meng-upload sendiri, lalu mencatat status marketplace (`SUBMITTED`, `UNDER_REVIEW`, `ACCEPTED`
     dengan `external_asset_id`, `REJECTED` dengan kode, `REMOVED`). Status manual tercatat di timeline dan
     audit beserta pencatatnya.
   - Akibatnya tidak ada rahasia marketplace di sistem, tidak ada egress ke marketplace, dan tidak ada agent
     yang bisa mengirim.
3. **State machine dengan persetujuan step-up yang mengikat payload.**
   - `READY_FOR_APPROVAL → APPROVED_TO_SUBMIT` butuh `stock.approve` (Owner dan Administrator) dan step-up MFA.
     Peminta tidak boleh menyetujui pengajuannya sendiri kecuali Owner global; penolakan `SELF_APPROVAL` diaudit
     terpisah (`record_independent`). Izin dan status diperiksa sebelum step-up, jadi peran tanpa hak tidak
     dibawa ke login MFA yang pasti gagal.
   - `payload_hash` = SHA-256 JSON kanonik dari id pengajuan, marketplace, versi rule set, SHA-256 file, id dan
     hash isi versi metadata, nama release (di-snapshot saat permintaan), atestasi, dan nama file paket.
     Penyetuju mengirim hash yang ia lihat; hash ulang yang berbeda → `409 PAYLOAD_CHANGED`.
   - Saat menyetujui, server mengevaluasi ulang: item aktif, marketplace aktif, gerbang hak pakai, checklist AUTO
     dengan versi metadata pengajuan dan fakta konten saat ini, serta atestasi tersimpan (gagal-tertutup).
     Kode: `RULES_CHANGED` (rule set yang berlaku bukan versi yang diminta: operator mengatestasi checklist
     lama), `FACTS_CHANGED`, `CHECKLIST_FAILED`, `RIGHTS_BLOCKED`, `PLATFORM_DISABLED`. Versi metadata
     dipatok oleh pengajuan, jadi versi baru di item tidak mengubah apa yang disetujui.
   - Fakta konten tidak bisa diubah selama ada pengajuan `APPROVED_TO_SUBMIT` (`409 SUBMISSION_APPROVED`):
     koreksi fakta = tarik pengajuan, ajukan ulang dengan atestasi yang benar.
   - Kunci baris (`FOR UPDATE`) + tabel transisi membuat dua keputusan bersamaan menjadi satu keputusan dan
     satu `409`. Permintaan pengajuan dan pencatatan status marketplace memakai `Idempotency-Key`;
     approve/decline/withdraw tidak (replay = `409` tanpa efek ganda).
4. **Hanya metadata buatan manusia yang bisa diajukan.** Draf agent (`draft_stock_metadata`) tidak pernah menjadi
   versi `current`; orang menyimpannya ulang sebagai "versi saya" (`METADATA_NOT_HUMAN` bila tidak).
5. **Teks ditolak, bukan diubah diam-diam** (`stock/text.py`): karakter tak terlihat dan bidi override, awalan
   formula `= + - @ TAB CR`, koma di kata kunci dan nama release, batas panjang. CSV ditulis `QUOTE_ALL`, dan
   penulis CSV menolak sel berawalan formula (pertahanan lapis kedua).
6. **Gerbang hak pakai dievaluasi di setiap langkah:** permintaan, persetujuan, unduh file, dan CSV. Hanya sumber
   `OWN` dan `AI_GENERATED` yang boleh dijual. Hak yang dicabut setelah `SUBMITTED`/`UNDER_REVIEW`/`ACCEPTED`
   menandai `needs_takedown`. State machine tidak punya jalan keluar otomatis: operator membatalkan di
   marketplace dan mencatat hasilnya (runbook `STOCK_OPERATIONS.md`).

## Alternatives considered
- **Integrasi API/SFTP otomatis:** butuh kredensial kontributor di server (rahasia baru, rotasi, egress) dan
  perjanjian API marketplace. Volume < 30 klip per bulan tidak membenarkan risikonya. Ditunda ke integrasi
  terpisah dengan ADR sendiri.
- **Rule set di database, diedit Owner dari UI:** perubahan aturan tanpa review kode dan tanpa tes batas; satu
  salah ketik bisa meloloskan klip yang akan ditolak atau melanggar kebijakan AI marketplace. Ditolak.
- **Persetujuan tanpa hash payload:** penyetuju bisa menyetujui metadata atau nama release yang berubah setelah
  ia membuka dialog. Ditolak.
- **Membersihkan teks otomatis** (memotong judul, membuang koma): mengubah apa yang disetujui manusia tanpa
  sepengetahuannya. Ditolak.

## Consequences
- (+) Tidak ada kredensial marketplace yang bisa bocor atau disalahgunakan agent; tidak ada egress ke marketplace.
- (+) Apa yang disetujui terikat ke byte file, versi metadata, nama release, aturan, dan atestasi.
- (+) Aturan marketplace punya versi, sumber, tanggal verifikasi, dan tes di batasnya.
- (−) Status marketplace dicatat manual: bisa terlambat atau salah. Timeline dan audit memperlihatkan siapa yang
  mencatat.
- (−) Perubahan aturan marketplace butuh deploy. Rule set yang lebih dari 180 hari hanya memberi peringatan.
- (−) Kategori Adobe dipilih di portal dan Shutterstock belum bisa diaktifkan sampai daftar kategorinya
  disalin dari halaman resmi.
- (−) Perubahan rule set setelah persetujuan tidak membatalkan persetujuan itu; pengajuan menyimpan label versi
  saat permintaan, dan unduhan memeriksa ulang hak pakai dan status marketplace.

## Addendum (Phase 7, 2026-12-31): klip buatan aplikasi

- Final dari Video Otomatis (ADR-026, ADR-027) boleh menjadi item stock bila dibuat mesin asli dan kegunaannya Stock. Asalnya
  `GENERATED`; sumber `AI_GENERATED` dan tanda `derived_ai` dihitung dari asal itu. Final simulasi dan final untuk media sosial
  ditolak, juga bila dipotong dulu menjadi render.
- Mengunggah ke Facebook dan TikTok memakai pola yang sama dengan pengajuan marketplace, tetapi alur, tabel, dan izinnya
  terpisah (ADR-028). Persetujuan yang satu tidak pernah berlaku untuk yang lain.

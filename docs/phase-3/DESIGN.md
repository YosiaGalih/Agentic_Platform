# Phase 3 — Stock Video Business: Design

- **Status:** Disetujui pemilik produk (2026-12-19: "Setuju dan lanjutkan"); **dibangun** (2026-12-20). Perbedaan
  antara desain ini dan yang dibangun ada di §21; keputusan rinci ada di ADR-016, ADR-017, dan addendum #2 ADR-008.
  Hasil validasi: `docs/phase-3/VALIDATION_REPORT.md`.
- **Tanggal:** 2026-12-19
- **Dasar:** `docs/END_TO_END_DESIGN.md` §3.4C, §4.1, §4.3, §5 (agent Stock Research / Stock Metadata &
  Compliance / Stock Submission), §6 (tool), §7 (tabel stock), §8 (contoh API), §13 Phase 3, §14 #6/#7;
  `db/001_initial_schema.sql` (`stock_submissions`); `CLAUDE.md`; `security/SECURITY_CHECKLIST.md`;
  `docs/phase-2/DESIGN.md` (Asset Library, hak pakai, versi render, step-up, signed URL); ADR-008…015.
- **Keputusan pemilik produk (2026-12-19):** sketsa alur disetujui ("Sudah sesuai"); detail alur stock video
  diserahkan ke rekomendasi pembangun ("sesuai rekomendasi terbaik anda saja"). Semua keputusan rinci yang
  dibuat pembangun dicatat di §18 agar bisa dikoreksi.
- **Jawaban pemilik produk atas pemeriksaan desain (2026-12-19):** klip stock terutama **klip AI dan motion
  graphic**; **belum ada portofolio** di marketplace; volume **< 30 klip per bulan**; marketplace **bisa mengekspor
  CSV** laporan royalti (§19).

## 1. Tujuan dan alasan

Phase 3 membuat kantor digital **menjalankan bisnis stock video dari ide sampai royalti**: tim mencatat ide,
memproduksi klip (upload atau render Creative Studio), menyusun metadata (dibantu agent), memeriksa syarat
tiap marketplace secara deterministik, meminta persetujuan Owner, mengunduh paket untuk di-upload manual ke
marketplace, mencatat hasil review marketplace, lalu mengimpor laporan royalti dan melihat performa.

**Exit criteria (blueprint §13):** *asset lifecycle is traceable from idea through accepted/rejected status and
royalty record.*

Kenyataan yang membentuk desain ini (riset halaman bantuan resmi, 2026-12-19; tautan di §6):
- **Tidak ada API upload untuk kontributor** di Adobe Stock (portal atau SFTP) [Pasti]. Shutterstock menerima
  footage lewat web atau FTPS [Pasti]. Jadi pengajuan = paket + upload manual oleh operator; sistem tidak
  menyimpan password atau kredensial marketplace.
- **Tidak ada ekspor CSV royalti yang terkonfirmasi** di kedua marketplace [Kemungkinan Besar: tidak ditemukan
  di halaman resmi]. Jadi impor royalti memakai pemetaan kolom yang dipilih manusia, ditambah input manual.
- **Shutterstock tidak menerima konten AI-generated dari kontributor** [Pasti]; Adobe Stock menerimanya dengan
  pengungkapan wajib [Pasti]. Jadi setiap item stock membawa penanda AI, dan checklist memblokir Shutterstock
  untuk item AI.
- **Akibat jawaban pemilik produk:** karena klip utamanya AI, **Adobe Stock adalah jalur utama**; Shutterstock hanya
  untuk motion graphic buatan sendiri tanpa AI. Banyak generator video AI menghasilkan resolusi di bawah
  1920×1080 [Kemungkinan Besar]; klip seperti itu gagal checklist Adobe sampai di-upscale di luar sistem, dan Adobe
  meminta resolusi tidak dinaikkan dengan cara yang menurunkan kualitas [Pasti].
- **Syarat resmi berubah dan kadang saling bertentangan** (Shutterstock: deskripsi 150 vs 2048 karakter, file
  10 GB vs 4 GB) [Pasti]. Jadi aturan marketplace adalah data berversi dengan sumber dan tanggal verifikasi;
  bila sumber bertentangan, dipakai nilai yang lebih ketat.

## 2. Goals / Non-goals / Anti-goals

**Goals**
- **Ide:** backlog ide stock (judul, konsep, catatan shot, kata kunci awal, prioritas, marketplace tujuan); agent
  boleh mengusulkan ide sebagai draf yang harus diterima manusia.
- **Item stock:** satu klip video `CLEAN` di unit STOCK_VIDEO, dari upload atau dari versi render yang sudah
  disetujui, dengan versi file yang dipatok (immutable). Fakta teknis dari probe, fakta konten (orang, properti,
  release, AI) diisi dan diatestasi manusia.
- **Metadata berversi:** judul, deskripsi, kata kunci, kategori per marketplace. Agent menyusun draf; hanya
  versi buatan manusia yang bisa diajukan.
- **Checklist per marketplace:** pemeriksaan otomatis deterministik (durasi, kodek, resolusi, panjang judul,
  jumlah kata kunci, nama file, AI) + butir atestasi manusia (tanpa logo/merek, release tersedia, tidak di-upscale).
- **Gerbang hak pakai:** hanya klip yang seluruh inputnya berhak pakai `CONFIRMED` dengan sumber `OWN` atau
  `AI_GENERATED`; diperiksa ulang saat pengajuan, persetujuan, dan unduhan paket.
- **Pengajuan + persetujuan:** setiap pengajuan ke marketplace butuh persetujuan Owner/Administrator dengan
  step-up MFA yang mengikat payload persis (file, metadata, marketplace, versi aturan, atestasi).
- **Paket:** unduhan file dengan nama aman-marketplace (signed URL, diaudit) + CSV metadata format marketplace;
  operator meng-upload sendiri.
- **Status marketplace dicatat manual:** SUBMITTED → UNDER_REVIEW → ACCEPTED (dengan ID aset marketplace) /
  REJECTED (dengan kategori alasan); REMOVED bila diturunkan. Riwayat transisi tersimpan.
- **Royalti:** impor CSV dengan pemetaan kolom tersimpan dan berversi, preview deterministik (error, duplikat,
  kecocokan), posting dan void yang **disetujui orang lain** (SECURITY_CHECKLIST: "finance posting … require
  approval"; blueprint §9.7), input manual; uang `NUMERIC` + kode mata uang; bruto, potongan, dan neto tidak
  pernah dicampur (blueprint §7.4).
- **Analitik:** total per item / marketplace / kategori / bulan, per mata uang, dihitung SQL; ekspor CSV laporan.
- **Jejak siklus hidup:** halaman item menampilkan timeline ide → item → metadata → pengajuan → status → royalti.

**Non-goals (Phase 3)**
- Upload otomatis ke marketplace, otomasi browser, scraping, atau penyimpanan kredensial marketplace (§14 #7).
- Riset tren dari data pasar nyata (agent tidak bisa browsing; ide agent berlabel "pengetahuan umum model").
- Agent melihat isi video (keyframe/vision). Agent hanya membaca teks dan fakta teknis (§10, §18 #9).
- Konten editorial, foto, ilustrasi, template; hanya video komersial.
- Penyimpanan dokumen release (model/property release berisi data pribadi); hanya nama referensi release.
- Konversi kurs, pajak, atau pembukuan; total ditampilkan per mata uang apa adanya.
- Generasi video AI oleh penyedia eksternal (§14 #6 tetap terbuka); item AI hanya dari upload bersumber
  `AI_GENERATED`.
- Batch produksi / shoot list sebagai objek tersendiri; ide cukup dihubungkan ke item.
- Grafik; laporan berupa tabel (grafik bisa ditambah tanpa mengubah API).

**Anti-goals (gagal walau "berfungsi")**
- Klip dengan input berhak pakai belum dikonfirmasi, dicabut, berlisensi pihak ketiga, atau milik klien bisa
  dipaketkan untuk marketplace.
- Konten AI dikirim ke Shutterstock, atau dikirim ke Adobe Stock tanpa pengingat pengungkapan AI.
- Metadata buatan model sampai ke marketplace tanpa disimpan ulang oleh manusia.
- Pengajuan disetujui untuk payload yang berbeda dari yang dilihat penyetuju.
- CSV yang diunduh operator memicu formula di spreadsheet, atau nama file paket ditolak marketplace.
- Angka royalti dihitung atau dijumlahkan oleh LLM, memakai float, atau mencampur mata uang dalam satu total.
- Laporan royalti yang sama terhitung dua kali.
- Data stock unit lain terbaca, atau materi merek KOPI BUKA TUTUP masuk marketplace tanpa atestasi.
- Sistem menyiratkan bahwa checklist lulus = pasti diterima marketplace.

## 3. Pendekatan yang dipertimbangkan

| Area | Opsi | Trade-off | Dipilih |
|---|---|---|---|
| Pengiriman ke marketplace | (a) paket + upload manual; (b) SFTP/FTPS otomatis dari server; (c) otomasi browser | (b) menyimpan kredensial kontributor, egress ke host marketplace, dan tetap butuh langkah manual (Adobe: pengungkapan AI di portal); (c) dilarang CLAUDE.md aturan 8 | **(a)** |
| Aturan marketplace | (a) kode berversi (seperti registry agent) + flag aktif di DB; (b) tabel yang bisa diedit di UI | (b) aturan bisa diubah tanpa review/test; (a) perubahan aturan = perubahan kode yang dites | **(a)** |
| Isi paket | (a) signed URL file dengan nama aman + CSV dibuat API; (b) ZIP berisi file + CSV dibuat worker | (b) menyalin file sampai 2 GiB, butuh job media baru dan storage tambahan | **(a)** — tanpa job media baru |
| Format royalti | (a) pemetaan kolom generik yang dipilih manusia + input manual; (b) parser khusus per marketplace | (b) format laporan tidak terdokumentasi resmi; parser tebakan akan salah diam-diam | **(a)**; preset per marketplace ditambah bila ada contoh laporan asli |
| Parsing CSV royalti | (a) di API, modul `csv` Python dengan batas ketat (≤ 1 MiB); (b) di sandbox media | CSV bukan media dan tidak dieksekusi; (b) menambah protokol spool untuk risiko kecil | **(a)**; file mentah disimpan (bytea) untuk jejak, tidak pernah disajikan kembali |
| Agent | (a) tool draf di agent `orchestrator`, plan-then-execute (ADR-008); (b) tiga agent baru + loop observasi | tidak ada tool yang butuh membaca hasil tool lain; riset tanpa sumber data tidak butuh loop | **(a)**; ADR-008 addendum #2 |
| Keputusan pengajuan | (a) alur persetujuan stock sendiri (step-up, payload hash); (b) memakai approval agent ADR-010 | (b) terikat run/tool agent; pengajuan dibuat manusia | **(a)**, meniru aturan ADR-010 HIGH |

## 4. Arsitektur

Tidak ada proses atau container baru. Modul baru di monolit:

```
backend/app/domains/stock/
  rules/            # rule set per marketplace (kode berversi): adobe_stock.py, shutterstock.py, registry.py
  text.py           # normalisasi + validasi teks metadata (NFC, karakter tak terlihat, awalan formula)
  ideas.py          # IdeaService
  items.py          # StockItemService, rights gate, fakta konten
  metadata.py       # MetadataService (versi)
  checklist.py      # evaluate(item, metadata, rule_set) -> ChecklistResult (murni, tanpa I/O)
  submissions.py    # SubmissionService (state machine, persetujuan, status marketplace)
  package.py        # nama file paket, URL file, CSV per marketplace
  royalties/
    mapping.py      # pemetaan kolom berversi
    parser.py       # parse_csv(bytes, mapping) -> ParsedImport (murni)
    service.py      # preview, post, void, manual, matching
  reports.py        # agregasi SQL
backend/app/api/v1/stock.py   # router tipis
frontend/src/app/stock/...    # halaman §12
```

Batas modul: `stock` membaca `assets`/`creative` lewat service mereka (versi aset, hak pakai, `version_inputs`,
keputusan review); tidak menulis ke tabel modul lain. URL file paket memakai `MediaUrlService` yang ada
(nama file attachment sudah didukung).

## 5. Alur

### 5.1 Ide
- Status: `PROPOSED` → `ACCEPTED` → `IN_PRODUCTION` → `DONE`; `PROPOSED|ACCEPTED|IN_PRODUCTION` → `DISCARDED`.
- Ide buatan manusia mulai `ACCEPTED`; ide dari agent mulai `PROPOSED` dan harus diterima atau dibuang manusia.
- Menghubungkan item pertama ke ide `ACCEPTED` memindahkannya ke `IN_PRODUCTION`. `DONE` diset manual.
- Ide agent menampilkan label tetap: "Usulan agent dari pengetahuan umum model — bukan data pasar."

### 5.2 Item stock
- Dibuat dari:
  - **upload:** aset `VIDEO` unit STOCK_VIDEO, versi terkini `CLEAN`, tidak diarsipkan; atau
  - **render:** versi output proyek kreatif unit STOCK_VIDEO yang keputusan review terakhirnya `APPROVE`.
- Item mematok `asset_version_id`. Versi baru aset tidak mengubah item; satu versi file = paling banyak satu item.
- Fakta teknis dibaca dari probe versi itu: durasi, lebar/tinggi tampilan, fps, kodek video, audio, HDR.
- **Fakta konten** (diisi manusia, diaudit; `NULL` = belum diatestasi → checklist gagal):
  - `has_identifiable_people`, `has_identifiable_property` (termasuk logo/merek, termasuk merek KOPI BUKA TUTUP);
  - `release_names` (≤ 10 nama referensi release yang sudah di-upload operator ke marketplace; tanpa dokumen);
  - `content_note` (≤ 1000 karakter: apa yang terlihat di klip; input utama agent metadata);
  - `ai_generated`: diturunkan sistem `true` bila sumber aset atau input render mana pun `AI_GENERATED`; manusia
    boleh menyalakannya (mis. klip diolah AI), tidak boleh mematikan nilai turunan;
  - `ai_tool` (wajib bila `ai_generated`, 1–60 karakter: nama generator, mis. untuk provenance dan pemeriksaan
    syarat lisensinya; tidak pernah dikirim ke marketplace).
- Item hanya ada di unit berkode `STOCK_VIDEO` (dicek service, dites). Status `ACTIVE` / `ARCHIVED`.

### 5.3 Metadata berversi
- Versi immutable: `title` (1–200), `description` (1–200), `keywords` (1–50 entri, masing-masing 1–50 karakter,
  huruf kecil, unik, tanpa koma), `categories` (objek `{platform_key: nilai}`, divalidasi terhadap daftar rule set
  saat checklist). Batas di sini longgar; batas marketplace ditegakkan checklist.
- Penulis tepat satu: user (`created_by`) atau run agent (`created_by_run_id`).
- `current_metadata_version_id` item hanya menunjuk versi manusia. Versi agent tampil sebagai "Draf agent —
  belum ditinjau" dengan aksi **Simpan sebagai versi saya** (salin ke versi manusia baru, boleh diedit dulu).
- Teks melewati `stock/text.py` (§7).

### 5.4 Checklist
`evaluate(item, metadata_version, rule_set)` murni dan deterministik; hasil:
`[{code, kind: AUTO|ATTEST|INFO, result: PASS|FAIL|ATTEST_REQUIRED|INFO, message_id, params}]` + `passed: bool`.
- `AUTO`: dihitung dari probe/metadata/fakta konten.
- `ATTEST`: dicentang operator saat meminta persetujuan; centang disimpan di pengajuan.
- `INFO`: pengingat (mis. "upload dalam 21 hari").
- Teks pesan tetap (Bahasa Indonesia) berdasarkan `message_id`; nilai metadata tidak pernah disisipkan sebagai markup.
- Selalu ditampilkan: "Checklist lulus tidak menjamin diterima marketplace."

### 5.5 Gerbang hak pakai (deterministik)
Lulus bila semua benar:
- upload: `source ∈ {OWN, AI_GENERATED}`, `rights_status = CONFIRMED`, aset tidak diarsipkan;
- render: keputusan review terakhir versi = `APPROVE`; setiap `version_inputs` menunjuk aset dengan
  `source ∈ {OWN, AI_GENERATED}` dan `rights_status = CONFIRMED`;
- `LICENSED` dan `CLIENT_PROVIDED` selalu ditolak (lisensi pihak ketiga umumnya melarang dijual ulang sebagai
  stock; materi klien milik klien).

Diperiksa saat: membuat pengajuan, menyetujui, mengunduh file/CSV paket. Untuk pengajuan `ACCEPTED`, kegagalan
gerbang dihitung saat baca (`needs_takedown = true`): UI meminta operator menurunkan klip di marketplace lalu
menandai `REMOVED`.

### 5.6 Pengajuan dan persetujuan
State machine (`stock_submissions.status`):

| Dari | Ke | Siapa | Syarat |
|---|---|---|---|
| — | `READY_FOR_APPROVAL` | `stock.edit` | marketplace aktif; gerbang hak pakai lulus; metadata versi manusia; semua `AUTO` lulus; semua `ATTEST` dicentang; tidak ada pengajuan terbuka lain untuk (item, marketplace) |
| `READY_FOR_APPROVAL` | `APPROVED_TO_SUBMIT` | `stock.approve` + step-up | `payload_hash` yang dikirim = hash ulang dari data tersimpan; gerbang hak pakai dan `AUTO` dievaluasi ulang lulus; peminta ≠ penyetuju kecuali penyetuju Owner global |
| `READY_FOR_APPROVAL` | `DECLINED` | `stock.approve` | alasan 1–500 karakter |
| `READY_FOR_APPROVAL`, `APPROVED_TO_SUBMIT` | `WITHDRAWN` | `stock.edit` | alasan opsional |
| `APPROVED_TO_SUBMIT` | `SUBMITTED` | `stock.edit` | `submitted_at` ≥ `approved_at` dan ≤ sekarang |
| `SUBMITTED` | `UNDER_REVIEW` | `stock.edit` | — |
| `SUBMITTED`, `UNDER_REVIEW` | `ACCEPTED` | `stock.edit` | `external_asset_id` (1–64, `[A-Za-z0-9_-]`, unik per unit+marketplace) |
| `SUBMITTED`, `UNDER_REVIEW` | `REJECTED` | `stock.edit` | `rejection_code` + catatan ≤ 1000 (teks tak tepercaya) |
| `ACCEPTED` | `REMOVED` | `stock.edit` | catatan ≤ 500 |

- `payload_hash` = SHA-256 JSON kanonik: id pengajuan, `platform_key`, `rule_set_version`, SHA-256 file, id + hash
  konten versi metadata, atestasi, nama file paket.
- `rejection_code`: `TECHNICAL_QUALITY`, `METADATA`, `SIMILAR_CONTENT`, `RELEASE_MISSING`, `IP_TRADEMARK`,
  `AI_POLICY`, `OTHER`.
- Setelah `DECLINED`, `WITHDRAWN`, `REJECTED`, atau `REMOVED`, pengajuan baru untuk (item, marketplace) boleh
  dibuat (revisi = metadata baru + pengajuan baru + persetujuan baru).
- Setiap transisi ditulis ke `stock_submission_transitions` dan audit dalam satu transaksi; perintah memakai
  idempotency key; kunci baris pengajuan (`FOR UPDATE`) mencegah dua keputusan bersamaan.
- Perubahan versi rule set setelah persetujuan tidak membatalkan persetujuan (tercatat; §18 #7).

### 5.7 Paket dan upload manual
- Nama file paket: `kbt_` + 12 karakter base32 huruf kecil dari id item + ekstensi asli (`.mp4`/`.mov`) →
  20 karakter, hanya `[a-z0-9_.]`: memenuhi Adobe (≤ 30) dan Shutterstock (`[A-Za-z0-9_]`).
- **Unduh file:** status `APPROVED_TO_SUBMIT` atau `SUBMITTED`; gerbang hak pakai diperiksa ulang; signed URL
  5 menit dengan `Content-Disposition: attachment; filename=<nama paket>`; rate limit pola Phase 2; audit
  `stock.package.file_url_issued`.
- **Unduh CSV:** operator memilih ≤ 500 pengajuan `APPROVED_TO_SUBMIT` untuk satu marketplace; API membuat CSV
  format marketplace (§6), UTF-8, `QUOTE_ALL`, `text/csv`, `attachment`, `nosniff`; audit
  `stock.package.csv_exported` dengan daftar id.
- Panduan di UI per marketplace: langkah upload (portal/SFTP untuk Adobe; web/FTPS untuk Shutterstock), lalu
  "Tandai sudah dikirim".

### 5.8 Royalti
- **Pemetaan** (`royalty_mappings`, versi immutable per unit + marketplace): kolom → field `period_date`,
  `external_asset_id` dan/atau `filename`, `gross_amount` / `withholding_amount` / `net_amount` (minimal satu dari
  bruto atau neto), `currency` (atau mata uang tetap), `units`, `transaction_ref`, `license_type`, `title` (semua
  opsional kecuali yang disebut); `date_format` (`YYYY-MM-DD`, `MM/DD/YYYY`, `DD/MM/YYYY`, `YYYY-MM`),
  `decimal_separator` (`.` atau `,`), `delimiter` (`,` `;` tab). Dibuat dari header file pertama; nama header
  adalah teks tak tepercaya.
- **Baris ringkasan:** baris yang kolom tanggal dan identitas klipnya (ID dan nama file) kosong menjadi
  `SKIPPED` (ditampilkan, tidak diposting, bukan error) — untuk baris total di akhir laporan.
- **Impor CSV:** body `text/csv` ≤ 1.000.000 byte, UTF-8 (BOM boleh) → `parse_csv` (≤ 20.000 baris, ≤ 60 kolom,
  ≤ 2.000 karakter per sel) → impor `PREVIEW` dengan baris ter-parse: `OK` / `ERROR(code)` / `DUPLICATE`.
  File yang SHA-256-nya sama dengan impor `PREVIEW|POSTED` di unit+marketplace yang sama ditolak.
- **Uang:** `Decimal` dari teks sesuai pemetaan (tanpa float), skala ≤ 4, |nilai| ≤ 1.000.000, negatif boleh
  (refund/chargeback); mata uang dari allowlist ISO 4217 (`USD EUR GBP IDR AUD CAD JPY SGD`).
- **Duplikat baris:** `transaction_ref` sama (bila dipetakan) atau `line_hash` sama (tanggal, ID aset, jumlah,
  mata uang, unit, jenis lisensi) dengan baris impor `POSTED` lain → `DUPLICATE`, tidak diposting, ditampilkan.
- **Ajukan posting:** importir (`stock.royalties.import`) memindahkan `PREVIEW → PENDING_APPROVAL`, hanya bila 0
  baris `ERROR`. `approval_hash` = SHA-256 JSON kanonik: id impor, SHA-256 file, jumlah baris per status, total
  bruto/potongan/neto per mata uang (dihitung SQL).
- **Setujui posting:** `stock.royalties.approve` + step-up; `approval_hash` yang dikirim harus sama dengan hash
  ulang; penyetuju ≠ importir kecuali Owner global → `POSTED`. Saat itu baris dicocokkan ke pengajuan
  `ACCEPTED|REMOVED` dengan (marketplace, `external_asset_id`) sama, atau bila laporan hanya punya nama file,
  dengan nama file paket (`kbt_…`) → `MATCHED`; selain itu `UNMATCHED`. Tolak → kembali `PREVIEW` dengan alasan.
- **Void:** `POSTED → VOIDED` oleh `stock.royalties.approve` + step-up + alasan; baris tetap tersimpan, keluar dari
  analitik. Tidak ada edit atau hapus baris; koreksi = void + impor ulang.
- **Manual:** formulir ≤ 50 baris → impor `kind = MANUAL`, alur preview/persetujuan/posting yang sama.
- **Cocokkan manual:** baris `UNMATCHED` dihubungkan ke pengajuan marketplace yang sama → `MANUAL` (diaudit;
  boleh diganti, diaudit).

### 5.9 Analitik
`GET /stock/reports/performance?from=YYYY-MM&to=YYYY-MM&group_by=item|platform|category|month` → baris
`{key, currency, gross, withholding, net (string desimal; kosong bila laporan tidak memuatnya), units, lines}`;
hanya baris impor `POSTED` berstatus `OK`. Bruto dan neto selalu kolom terpisah, tidak pernah dijumlahkan. Kategori = kategori
marketplace di versi metadata yang dipatok pengajuan. Baris belum dicocokkan dikelompokkan "Belum dicocokkan".
Ekspor CSV laporan menetralkan sel berawalan `= + - @ TAB CR` dengan awalan `'`.

## 6. Rule set marketplace (kode berversi; nilai diverifikasi 2026-12-19)

Setiap rule set: `platform_key`, `version` (mis. `adobe_stock.video.2026-12-19`), `sources` (URL),
`verified_at`. UI menampilkan tanggal verifikasi; > 180 hari → peringatan "periksa ulang aturan". Marketplace
**nonaktif secara default**; Owner/Administrator mengaktifkan per unit (diaudit).

**Adobe Stock (video)** — [tech](https://helpx.adobe.com/stock/contributor/submit-your-content/submit-videos/technical-requirements-for-video-submissions.html),
[CSV](https://helpx.adobe.com/stock/contributor/submit-your-content/csv-requirements-content.html),
[gen AI](https://helpx.adobe.com/stock/contributor/submit-your-content/submit-generative-ai-content/generative-ai-content-guidelines.html),
[judul & kata kunci](https://helpx.adobe.com/stock/contributor/content-policies-guidelines/metadata/tips-effective-titles-keywords.html)

| Kode | Jenis | Aturan |
|---|---|---|
| `DURATION` | AUTO | 5–60 detik |
| `CODEC` | AUTO | video `h264` atau `prores` (HEVC gagal) |
| `RESOLUTION` | AUTO | lanskap ≥ 1920×1080 dan ≤ 4096×2304; vertikal ≥ 1080×1920 |
| `TITLE` | AUTO | 1–70 karakter, tanpa koma; tidak memuat "generative ai", "ai generated", "ai-generated", parameter prompt (token berawalan `--`), atau nilai `ai_tool` |
| `KEYWORDS` | AUTO | 5–49 (halaman gen AI: "up to 49"; nilai lebih ketat); aturan teks judul juga berlaku per kata kunci |
| `FILENAME` | AUTO | ≤ 30 karakter (selalu lulus untuk nama paket) |
| `RELEASES` | AUTO | bila orang/properti teridentifikasi dan bukan AI → ≥ 1 nama release |
| `CATEGORY` | AUTO | kosong atau anggota daftar rule set (lihat catatan) |
| `NOT_UPSCALED`, `NO_UNRELEASED_MARKS` | ATTEST | tidak di-upscale; tanpa logo/merek tanpa release |
| `AI_DISCLOSURE` | ATTEST (bila AI) | centang "Created using generative AI tools" di portal; bila ada orang/properti, centang "People and Property are fictional" |
| `AI_NO_THIRD_PARTY_NAMES` | ATTEST (bila AI) | judul, kata kunci, dan prompt tidak menyebut seniman, orang nyata, tokoh fiksi, karya berhak cipta, lembaga pemerintah, atau IP pihak ketiga |
| `AI_QUALITY` | ATTEST (bila AI) | tanpa kesalahan anatomi manusia/hewan; resolusi tidak dinaikkan dengan cara yang menurunkan kualitas |
| `AI_TOOL_TERMS` | ATTEST (bila AI) | syarat layanan `ai_tool` mengizinkan konten dilisensikan komersial |
| `TOP10_TITLE_TERMS` | INFO | kata dari judul sebaiknya ada di 10 kata kunci pertama (ditampilkan lulus/tidak, tidak memblokir) |
| `HANDLES` | INFO | sisakan 1–5 detik di awal/akhir |

CSV: header `Filename,Title,Keywords,Category,Releases`; ≤ 5.000 baris dan ≤ 1 MB; pilihan ≤ 500 pengajuan, dan CSV > 1 MB ditolak (`PACKAGE_CSV_TOO_LARGE`, pilih lebih sedikit).

**Shutterstock (footage)** — [tech](https://submit.shutterstock.com/help/en/articles/10594637-what-are-the-technical-requirements-for-video),
[CSV](https://submit.shutterstock.com/help/en/articles/10617486-how-do-i-include-existing-metadata-with-my-content-submission),
[FTPS](https://submit.shutterstock.com/help/en/articles/10617392-how-do-i-upload-content-via-ftps),
[AI](https://submit.shutterstock.com/help/en/articles/10594622-content-policy-updates-ai-generated-content),
[kategori](https://submit.shutterstock.com/help/en/articles/10617427-content-publishing-standards-contextual-metadata)

| Kode | Jenis | Aturan |
|---|---|---|
| `AI_NOT_ACCEPTED` | AUTO | `ai_generated = true` → gagal (tidak bisa diatestasi) |
| `DURATION` | AUTO | 5–60 detik |
| `FILE_SIZE` | AUTO | ≤ 4 GB (nilai lebih ketat dari dua halaman resmi) |
| `DESCRIPTION` | AUTO | 1–150 karakter (nilai lebih ketat) |
| `KEYWORDS` | AUTO | 7–50 |
| `CATEGORIES` | AUTO | 1–2 anggota daftar rule set |
| `RELEASES`, `NOT_UPSCALED`, `NO_UNRELEASED_MARKS` | ATTEST | release tersedia di akun; tidak di-upscale; tanpa merek tanpa release |
| `SUBMIT_WINDOW` | INFO | file yang di-upload harus diajukan dalam 21 hari |

CSV: kolom `Filename,Description,Keywords,Categories,Illustration,Mature Content,Editorial` (tiga terakhir `no`).

**Catatan verifikasi (wajib saat implementasi):**
- Daftar kategori kedua marketplace **belum terverifikasi lengkap** dari halaman resmi [Pasti]. Adobe: daftar
  21 kategori bernomor hanya ditemukan di halaman lama [Kemungkinan Besar masih berlaku]. Shutterstock: halaman
  definisi kategori ada, isinya belum terbaca lengkap.
- Pembangun menyalin daftar dari halaman resmi saat Task rule set dan mencatat tanggalnya. Bila daftar Adobe tidak
  bisa dikonfirmasi, kolom `Category` CSV Adobe dikosongkan (header opsional) dan butir `CATEGORY` menjadi ATTEST
  "pilih kategori di portal". Shutterstock wajib punya daftar (kolom wajib); tanpa daftar terverifikasi,
  Shutterstock tidak bisa diaktifkan.
- Resolusi minimum Shutterstock dan rentang fps kedua marketplace tidak ditemukan → tidak diperiksa (INFO).

**As-built (2026-12-20, Task 2):** halaman kategori kedua marketplace tidak bisa dibuka dari lingkungan
pembangunan (jaringan sesi menolak `helpx.adobe.com` dan `submit.shutterstock.com`), jadi fallback di atas
berlaku [Pasti]:
- Adobe `adobe_stock.video.2026-12-19`: `categories=None`; `CATEGORY` = ATTEST "Pilih kategori di portal
  marketplace saat upload"; kolom `Category` CSV dikosongkan. Marketplace tetap bisa diaktifkan.
- Shutterstock `shutterstock.video.2026-12-19`: `categories=None`, `enableable=False`; `CATEGORIES` selalu
  FAIL `list_unverified`. Mengaktifkannya butuh rule set versi baru dengan daftar yang disalin dari halaman resmi.
- `CONTENT_FACTS` (AUTO, kedua rule set) gagal bila orang/properti belum diatestasi atau klip AI belum punya
  `ai_tool`; `METADATA_MISSING` dipakai untuk butir yang butuh metadata saat item belum punya versi.

## 7. Validasi teks dan keamanan CSV
- Semua teks metadata, ide, catatan, dan alasan: NFC; buang/ tolak karakter kontrol, tak terlihat, dan bidi
  override (pola `make unicode-scan`); satu baris untuk judul/deskripsi/kata kunci.
- **Pertahanan formula CSV:** judul, deskripsi, kata kunci, nama release tidak boleh berawalan `= + - @ TAB CR`
  (ditolak saat simpan, bukan diubah diam-diam); CSV ditulis `QUOTE_ALL`. Ekspor laporan memakai awalan `'`.
- Koma ditolak di judul (Adobe), kata kunci, dan nama release (pemisah daftar di CSV).
- CSV royalti: decoding UTF-8 ketat (byte tak valid → impor ditolak `ENCODING`), batas §5.8, sel diperlakukan
  sebagai teks tak tepercaya; ditampilkan lewat `safeText.ts`; file mentah tidak pernah disajikan kembali.
- Semua teks dari marketplace (alasan penolakan, judul di laporan) dirender sebagai teks.

## 8. Data (migrasi `0005_stock_video`)

Semua tabel: `business_unit_id` + RLS unit + FK komposit "unit sama" (pola `0002`/`0003`); timestamp UTC.
- `stock_platforms` — (unit, `platform_key`) `is_enabled`, diubah oleh/at. Rule set sendiri ada di kode.
- `stock_ideas` — judul, konsep, catatan shot, `keywords_seed text[]`, `target_platforms text[]`, prioritas
  (`LOW/MEDIUM/HIGH`), status (§5.1), `source` (`HUMAN/AGENT`), `rationale`, `created_by` xor `created_by_run_id`,
  `task_id` opsional.
- `stock_items` — `asset_id`, `asset_version_id` (unik per unit), `origin` (`UPLOAD/RENDER`), `project_id`
  (render), `idea_id`, `task_id`, fakta konten (§5.2), `ai_generated`, `ai_generated_derived`, status,
  `current_metadata_version_id`, `version` (optimistic).
- `stock_metadata_versions` — item, nomor versi, field §5.3, `content_hash`, penulis (xor).
- `stock_submissions` — item, `platform_key`, versi metadata, `rule_set_version`, `checklist` JSONB,
  `attestations` JSONB, `package_filename`, `payload_hash`, status (§5.6), peminta, penyetuju + `approved_at` +
  `step_up_at`, `decline_reason`, `submitted_at`, `external_asset_id`, `rejection_code`, `status_note`,
  idempotency key + sidik request. Index unik parsial: satu pengajuan terbuka per (item, marketplace); unik
  (unit, marketplace, `external_asset_id`).
- `stock_submission_transitions` — pengajuan, dari, ke, pelaku, waktu, catatan.
- `royalty_mappings` — §5.8, versi immutable.
- `royalty_imports` — marketplace, `kind` (`CSV/MANUAL`), pemetaan + versi, `file_sha256`, `file_bytes bytea`
  (≤ 1.000.000), nama file asli (disanitasi ≤ 100), status (`PREVIEW/PENDING_APPROVAL/POSTED/VOIDED/DISCARDED`),
  jumlah baris, `totals` JSONB per mata uang, `approval_hash`, pembuat, pengaju, penyetuju + `approved_at` +
  `step_up_at`, alasan tolak terakhir, void (oleh/at/step-up/alasan), idempotency key.
- `royalty_lines` — impor, nomor baris, `period_date date`, `external_asset_id`, `filename`, `gross_amount`,
  `withholding_amount`, `net_amount` (masing-masing `NUMERIC(14,4)` nullable, CHECK bruto atau neto terisi untuk
  baris `OK`), `currency CHAR(3)`, `units int`, `transaction_ref`, `license_type`, `title_text`, `parse_status`
  (`OK/ERROR/DUPLICATE/SKIPPED`), `error_code`, `line_hash`, `submission_id`, `match_status`
  (`MATCHED/UNMATCHED/MANUAL`).

Grant role:
- `kbt_app`: CRUD sesuai service; **tanpa** `UPDATE/DELETE` pada `stock_metadata_versions`,
  `stock_submission_transitions`, `royalty_lines` (kecuali kolom pencocokan), `royalty_mappings`.
- `kbt_agent_worker`: `SELECT` kolom terbatas pada `stock_items`, `stock_ideas`, `stock_metadata_versions`;
  `INSERT` pada `stock_ideas` dan `stock_metadata_versions` dengan policy *restrictive*: hanya baris run
  (`created_by_run_id` terisi, `created_by` kosong), ide berstatus `PROPOSED` + `source = AGENT`. Tanpa
  `UPDATE`, tanpa akses pengajuan dan royalti.
- `kbt_media`: tidak ada akses.

Downgrade: drop tabel dan policy; tidak ada objek storage baru.

## 9. Permission dan role (perubahan kebijakan — disetujui bersama dokumen ini)

| Permission (scope unit) | Untuk | Owner | Admin¹ | Stock Op | Finance | Viewer/Auditor |
|---|---|---|---|---|---|---|
| `stock.read` | ide, item, metadata, checklist, pengajuan | ✓ | ✓ | ✓ | — | ✓ |
| `stock.edit` | ide, item, fakta konten, metadata, minta persetujuan, unduh paket, catat status marketplace | ✓ | ✓ | ✓ | — | — |
| `stock.approve` | setujui/tolak pengajuan (+ step-up) | ✓ | ✓ | — | — | — |
| `stock.platforms.manage` | aktif/nonaktifkan marketplace | ✓ | ✓ | — | — | — |
| `stock.royalties.read` | impor, baris, laporan, ekspor laporan | ✓ | ✓ | ✓ | ✓ | ✓ |
| `stock.royalties.import` | pemetaan, impor, input manual, ajukan posting, cocokkan | ✓ | ✓ | ✓ | — | — |
| `stock.royalties.approve` | setujui/tolak posting, void (+ step-up; bukan impor sendiri kecuali Owner) | ✓ | ✓ | — | ✓ | — |

¹ Administrator mendapat semua permission kecuali `roles.assign_privileged` (pola Phase 0). Creative Operator dan
Marketing Operator tidak mendapat permission stock. Sumber kebenaran: `policy.py` → `sync-rbac`; matrix test.

## 10. Agent

**Tool baru** di `tools.py`, di-grant ke `orchestrator`:

| Tool | Risiko | Permission | Efek |
|---|---|---|---|
| `create_stock_idea_draft` | LOW | `stock.edit` | membuat ide `PROPOSED` (`source = AGENT`) di unit run |
| `draft_stock_metadata` | LOW | `stock.edit` + `stock.read` | membuat versi metadata draf agent untuk item task |

- `create_stock_idea_draft` hanya ditawarkan bila unit task berkode `STOCK_VIDEO`. `draft_stock_metadata` hanya
  bila task terhubung ke item stock (`stock_items.task_id`); item ditentukan server dari task, **bukan model**.
- Input model (blok data berlabel tak tepercaya): fakta teknis item, fakta konten, `content_note`, ide terkait,
  metadata manusia terakhir, ringkasan batas marketplace aktif dan daftar kategorinya. Model tidak melihat media.
- Skema tool ketat; output divalidasi `stock/text.py` dan batas §5.3; pelanggaran → langkah gagal, tidak dipotong
  diam-diam. Tidak ada approval (aturan B): hasilnya draf yang harus disimpan ulang manusia.
- `request_stock_submission_approval` dari blueprint **tidak** menjadi tool agent: pengajuan dibuat manusia (§18 #3).
- ADR-008 tetap (plan-then-execute). Addendum #2: tidak ada tool stock yang membutuhkan hasil tool lain dalam
  run yang sama, dan riset tanpa sumber data tidak mendapat manfaat dari loop.

## 11. API (`/api/v1/stock`, sesi + CSRF untuk perintah; tidak ada route publik baru)
- `ideas`: `GET/POST`, `GET/PATCH /{id}`, `POST /{id}/accept|discard|done`.
- `items`: `GET/POST` (dari `asset_version_id`), `GET /{id}` (fakta, gerbang hak pakai, timeline), `PATCH /{id}/facts`,
  `POST /{id}/archive`, `GET/POST /{id}/metadata-versions`, `POST /{id}/metadata-versions/{vid}/adopt` (salin
  draf agent ke versi manusia), `GET /{id}/checklist?platform=`.
- `submissions`: `GET` (filter status/marketplace), `POST` (minta persetujuan), `GET /{id}`, `POST /{id}/approve`
  (step-up + `payload_hash`), `/decline`, `/withdraw`, `/mark-submitted`, `/mark-under-review`, `/mark-accepted`,
  `/mark-rejected`, `/mark-removed`, `POST /{id}/package/file-url`, `POST /package/csv` (daftar id).
- `platforms`: `GET`, `PUT /{platform_key}` (aktif/nonaktif).
- `royalties`: `GET/POST mappings`, `POST imports` (body `text/csv`; query `platform`, `mapping_id`),
  `POST imports/manual`, `GET imports`, `GET imports/{id}` (+ baris berhalaman), `POST imports/{id}/request-posting|discard`, `POST imports/{id}/approve` (step-up + `approval_hash`), `POST imports/{id}/reject|void` (void: step-up),
  `POST lines/{id}/match`.
- `reports/performance` (+ `format=csv`).
- `api/openapi.v1.json` dan route inventory diperbarui.

## 12. Frontend
Menu **Stock** (hanya untuk pemegang `stock.read` atau `stock.royalties.read`):
- `/stock`: ringkasan — pengajuan menunggu persetujuan, butuh takedown, baris royalti belum dicocokkan.
- `/stock/ideas`: backlog, filter status, buat/edit, terima/buang (ide agent berlabel).
- `/stock/items` + `/stock/items/[id]`: preview (player yang ada), fakta teknis, formulir fakta konten, editor
  metadata dengan riwayat versi, checklist per marketplace, pengajuan, timeline siklus hidup, royalti item.
- Tombol "Jadikan item stock" di detail aset (unit STOCK_VIDEO, video) dan di versi render yang disetujui.
- `/stock/submissions`: antrean per status; dialog setujui (step-up) menampilkan file, metadata, atestasi,
  checklist persis; unduh file/CSV; formulir status marketplace.
- `/stock/royalties`: daftar impor, unggah + editor pemetaan dari header, tabel preview (error/duplikat/cocok),
  posting, void, input manual, cocokkan baris.
- `/stock/reports`: tabel per bulan/marketplace/item/kategori, per mata uang; ekspor CSV.
- Pengaturan marketplace (Owner/Admin): aktif/nonaktif + tanggal verifikasi aturan.
Semua teks tak tepercaya lewat `safeText.ts`; frontend tidak membuat keputusan otorisasi.

## 13. Audit (dalam transaksi yang sama; penolakan lewat `record_independent`)
`stock.idea.created|updated|status_changed`, `stock.item.created|facts_updated|archived`,
`stock.metadata.version_created|adopted`, `stock.submission.requested|approved|declined|withdrawn|status_recorded`,
`stock.package.file_url_issued|csv_exported`, `stock.platform.enabled|disabled`,
`stock.royalty.mapping_created|import_previewed|posting_requested|posting_approved|posting_rejected|import_discarded|import_voided|line_matched`,
`stock.report.exported`. Penolakan otorisasi dan step-up dicatat seperti Phase 2. Payload audit tanpa isi CSV.

## 14. Retensi
Ide, item, metadata, pengajuan, transisi, impor, dan baris royalti disimpan tanpa batas di Phase 3 (catatan
keuangan dan jejak siklus hidup). File CSV mentah disimpan bersama impornya; impor `DISCARDED` langsung dihapus
file mentahnya (SHA-256 tetap untuk deteksi file ganda). Kebijakan retensi keuangan final = keputusan Finance/Owner.

## 15. ADR yang ditulis bersama implementasi
- ADR-016 — Pengajuan stock: rule set kode berversi, paket + upload manual, tanpa kredensial marketplace.
- ADR-017 — Impor royalti: pemetaan kolom, preview/posting/void, `NUMERIC` per mata uang, tanpa kurs.
- ADR-008 addendum #2 — tetap plan-then-execute untuk tool stock.

## 16. Pengujian
- **Unit:** checklist per rule set (batas tepat: 4,999/5,000/60,000/60,001 detik; 70/71 karakter; 4/5, 6/7,
  49/50 (Adobe), 50/51 (Shutterstock) kata kunci; HEVC; vertikal; 1280×720 klip AI gagal; judul memuat
  `--ar` atau nama `ai_tool` gagal); nama paket; penulis CSV (koma, kutip, awalan formula ditolak, Unicode);
  parser royalti (BOM, `;`/tab, desimal koma, ribuan, negatif, skala > 4, tanggal tak valid, mata uang asing,
  sel > 2.000, baris > 20.000, UTF-8 rusak, header hilang, kolom kurang); `payload_hash` kanonik.
- **Integrasi:** state machine (setiap transisi sah dan tidak sah), step-up, payload hash salah, self-approval,
  idempotency, keputusan bersamaan, gerbang hak pakai (`LICENSED`, `CLIENT_PROVIDED`, `UNCONFIRMED`, dicabut setelah
  persetujuan → unduhan ditolak, setelah ACCEPTED → `needs_takedown`), AI → Shutterstock gagal, posting dengan
  error ditolak, file sama ditolak, baris duplikat, baris ringkasan `SKIPPED`, persetujuan posting (hash salah,
  importir menyetujui sendiri ditolak, Finance boleh, tanpa step-up ditolak), void dengan step-up, pencocokan
  via ID dan via nama file paket, laporan per mata uang dengan bruto/neto terpisah.
- **Otorisasi:** matrix permission (allowed + denied) untuk setiap route; isolasi unit (RLS) allowed + denied
  untuk setiap tabel baru; unit non-STOCK_VIDEO ditolak; grant role worker (agent tidak bisa menulis pengajuan,
  royalti, ide non-`PROPOSED`, atau versi atas nama user).
- **Agent + adversarial:** tool ditawarkan hanya bila syarat terpenuhi; model menyebut item lain → ditolak;
  `content_note`/judul berisi instruksi injeksi → tetap hanya draf; output berisi awalan formula, karakter bidi,
  koma di kata kunci → langkah gagal.
- **E2E (Playwright):** ide → item dari upload → fakta konten → draf metadata → simpan versi saya → checklist
  → minta persetujuan → Owner setujui (step-up) → unduh file + CSV → tandai dikirim → ACCEPTED → impor CSV
  royalti → posting → laporan; plus Stock Operator tidak bisa menyetujui, Creative Operator tidak melihat Stock,
  unit lain 404.

## 17. Milestone (satu PR draft, commit bertahap; setiap milestone lulus `make check` + E2E)
- **M1 — Katalog:** migrasi `0005` + RBAC; ide; item + gerbang hak pakai + fakta konten; metadata berversi;
  rule set + checklist; UI ide/item/metadata/checklist.
- **M2 — Pengajuan:** state machine, persetujuan step-up, paket (file + CSV), status marketplace, takedown,
  pengaturan marketplace, UI antrean; E2E pengajuan.
- **M3 — Royalti & analitik:** pemetaan, parser, preview/posting/void/manual, pencocokan, laporan + ekspor; UI; E2E.
- **M4 — Agent & dokumen:** dua tool + snapshot run + test adversarial; ADR-016/017 + addendum; threat model
  Phase 3; runbook `STOCK_OPERATIONS.md`; laporan validasi.

## 18. Keputusan yang diambil pembangun (dapat dikoreksi)
1. Upload ke marketplace manual; tidak ada kredensial marketplace di sistem.
2. Sumber yang boleh dijual sebagai stock hanya `OWN` dan `AI_GENERATED`; `LICENSED` dan `CLIENT_PROVIDED` diblokir.
3. Agent hanya membuat draf ide dan draf metadata; tidak ada tool agent untuk meminta persetujuan.
4. Hanya versi metadata buatan manusia yang bisa diajukan ("Simpan sebagai versi saya").
5. Persetujuan pengajuan: Owner **dan** Administrator (pola `creative.approve`), dengan step-up; peminta tidak
   boleh menyetujui pengajuannya sendiri kecuali Owner.
6. Status `NOT_READY`/`QA_REQUIRED` dari skema referensi tidak disimpan; kesiapan dihitung live oleh checklist.
   `NEEDS_REVISION` diganti: revisi = pengajuan baru. Ditambah `DECLINED`, `WITHDRAWN`, `REMOVED`.
7. Perubahan versi rule set tidak membatalkan persetujuan yang sudah ada; hak pakai tetap diperiksa ulang.
8. Royalti: pemetaan kolom generik + input manual; tanpa kurs; total per mata uang; bruto/potongan/neto disimpan
   terpisah; posting butuh persetujuan orang lain (Owner/Admin/Finance + step-up) dan ditolak bila ada error;
   void = status `VOIDED` dengan baris tetap utuh (catatan reversal untuk pembukuan diputuskan di Phase 5).
9. Agent tidak melihat isi video; metadata disusun dari `content_note` manusia dan fakta teknis. Keyframe ke
   model (vision) ditunda — butuh jalur gambar baru ke worker agent yang kini tidak memegang kredensial storage.
10. Nama release hanya referensi teks; dokumen release tidak disimpan (data pribadi).
11. Marketplace awal: Adobe Stock dan Shutterstock, nonaktif sampai diaktifkan Owner/Admin. Marketplace lain
    = rule set baru dalam kode.
12. File CSV royalti diparse di API (≤ 1 MB, modul `csv`), tidak dipindai ClamAV, tidak pernah disajikan kembali.
13. Finance membaca royalti dan menyetujui posting/void; impor oleh Stock Operator/Owner/Admin. Penyetuju butuh
    MFA aktif untuk step-up; anggota Finance tanpa MFA tidak bisa menyetujui (gagal-tertutup).
14. Satu akun kontributor per marketplace per unit (tanpa field akun).
15. Adobe Stock jalur utama; rule set Shutterstock tetap dibangun untuk item non-AI tetapi tetap nonaktif sampai
    daftar kategorinya terverifikasi.
16. Upscaling klip AI tidak disediakan sistem; dilakukan di luar sistem dan diatestasi (`AI_QUALITY`).
17. CSV paket tidak dipecah otomatis: pilihan > 1 MB ditolak (volume < 30 klip/bulan).
18. File CSV royalti dari impor yang dibuang langsung dihapus, bukan ditahan 30 hari (tanpa job baru, data minimal).

## 19. Pertanyaan pemilik produk yang sudah dijawab (2026-12-19)
1. **Sumber dan format klip → klip AI dan motion graphic.** Tidak perlu job transcode atau kebijakan file > 2 GiB
   di Phase 3; batas Phase 2 tetap. Adobe Stock jalur utama; Shutterstock hanya untuk item non-AI.
2. **Portofolio yang sudah ada → belum ada.** Tidak perlu jalur "daftarkan listing lama" atau impor riwayat.
3. **Volume → < 30 klip per bulan.** Persetujuan satu per satu; tanpa persetujuan massal atau batch status.
4. **Laporan royalti → bisa ekspor CSV.** Impor CSV dengan pemetaan kolom tetap jalur utama; contoh laporan asli
   dipakai untuk menguji pemetaan pertama kali.
5. **Posting royalti** tidak ditanyakan: sudah ditetapkan proyek (SECURITY_CHECKLIST baris 31, blueprint §9.7) —
   butuh persetujuan orang lain (§5.8).

## 20. Risiko
- Aturan marketplace berubah tanpa pemberitahuan → peringatan umur aturan, sumber tertaut, runbook verifikasi.
- Status marketplace dicatat manual → bisa terlambat atau salah; timeline + audit memperlihatkan siapa mencatat.
- Format laporan royalti tidak diketahui → pemetaan manual pertama kali butuh ketelitian; preview wajib.
- Kualitas draf metadata terbatas tanpa vision (§18 #9).

## 21. As-built (2026-12-20): perbedaan dari desain di atas

Setiap butir diputuskan saat implementasi dan dicatat beserta biayanya bila keliru. Yang tidak disebut di sini
dibangun seperti tertulis.

**Umum dan katalog**
- Galat validasi menjawab `400 VALIDATION_FAILED` dengan error per field, bukan `422` (kontrak API Phase 0).
- Kode tambahan: `ASSET_ARCHIVED` (aset diarsipkan saat membuat item), `IDEA_NOT_OPEN` (ide hanya bisa dihubungkan
  saat `ACCEPTED`/`IN_PRODUCTION`), `SUBMISSION_OPEN` (item dengan pengajuan terbuka tidak bisa diarsipkan),
  `NOT_APPLICABLE` (`ai_tool` untuk klip non-AI).
- Task bisa dihubungkan ke item setelah dibuat lewat `PUT /stock/items/{id}/task` (dengan `expected_version`,
  audit baru `stock.item.task_linked`); ide hanya saat item dibuat.
- Membuat atau mengadopsi metadata tidak menaikkan `version` item; metadata punya versinya sendiri. Penomoran
  versi memakai advisory lock transaksi, untuk simpanan manusia dan draf agent.
- Pembersih teks juga menolak U+200C/U+200D dan huruf pengisi Hangul di semua teks stock (§7 "semua teks").
- Kategori: Adobe `categories=None` (ATTEST "pilih di portal"), Shutterstock `enableable=False` (§6 as-built).
- `rules_stale` dihitung backend dari jam server (`STALE_AFTER` = 180 hari).

**Pengajuan dan paket**
- `payload_hash` juga mengikat **nama release** yang di-snapshot saat permintaan (ditampilkan di dialog
  persetujuan dan ditulis ke CSV). Fakta konten dikunci selama ada pengajuan `APPROVED_TO_SUBMIT`
  (`409 SUBMISSION_APPROVED`: tarik dulu).
- Persetujuan mengevaluasi ulang item aktif, marketplace aktif, gerbang hak pakai, checklist AUTO, dan atestasi.
  Kode: `PAYLOAD_CHANGED`, `RULES_CHANGED` (rule set yang berlaku bukan versi yang diminta), `FACTS_CHANGED`,
  `CHECKLIST_FAILED`, `RIGHTS_BLOCKED`, `PLATFORM_DISABLED`, `SELF_APPROVAL` (diaudit terpisah). Versi metadata
  dipatok pengajuan; `METADATA_CHANGED` hanya saat permintaan. Izin dan status diperiksa sebelum
  step-up.
- Unduh file paket dan CSV juga menolak `409 PLATFORM_DISABLED`; CSV lintas unit menolak `409 MIXED_UNITS`.
- Approve, decline, dan withdraw tidak memakai `Idempotency-Key`: kunci baris + tabel transisi membuat replay
  menjadi `409` tanpa efek ganda. Permintaan dan pencatatan status memakai `Idempotency-Key`.
- Hak pakai yang dicabut saat `SUBMITTED`/`UNDER_REVIEW` juga menandai takedown (desain hanya menyebut
  `ACCEPTED`). Tidak ada transisi otomatis; operator mencatat hasilnya (runbook §5).
- `GET /stock/submissions` mendapat filter `item_id`; timeline item mendapat event `SUBMISSION_STATUS`.
- CSV paket tetap UTF-8 tanpa BOM (untuk marketplace); kolom `Releases` dari snapshot pengajuan.

**Royalti dan laporan**
- `line_hash` memuat urutan kemunculan fakta identik dalam satu file (salinan ke-n cocok dengan salinan ke-n).
- Duplikat (§5.8 "`transaction_ref` sama atau `line_hash` sama"): referensi menentukan hanya bila kedua baris
  punya referensi (dua referensi berbeda = dua pembayaran); bila salah satu tidak punya, `line_hash` yang
  menentukan. Laporan yang diekspor ulang setelah kolom referensi dipetakan tidak terposting dua kali.
- Impor yang belum diposting menampilkan `overlapping_lines` (peringatan, tidak masuk hash persetujuan); impor
  `POSTED` menampilkan `dependent_duplicates` untuk dialog void. Void tidak membalik `DUPLICATE` impor lain.
- Kode tambahan: `MAPPING_MISMATCH`, `MAPPING_COLUMN_AMBIGUOUS`, `MAPPING_REQUIRED_FIELD`, `PLATFORM_MISMATCH`,
  `NOTHING_TO_POST`, `DUPLICATES_CHANGED` (impor tetap `PENDING_APPROVAL`), `EXTRA_CELLS`, `MALFORMED_CSV`.
- Kolom mata uang dan mata uang tetap boleh dipetakan bersamaan: sel menang, sel kosong memakai yang tetap.
- Impor manual menolak input salah utuh dengan error `lines.<n>.<field>`, bukan menyimpan baris `ERROR`.
- Self-approval posting dan void mencakup importir dan peminta (kecuali Owner global, §9); keputusan dijaga status
  dan versi, tanpa `Idempotency-Key`.
- Laporan: `business_unit_id` wajib; respons berupa objek; item dinamai dengan judul asetnya; item dengan beberapa
  kategori dihitung di kategori pertama; bulan `YYYY-MM` tahun 2000–2099; hanya ekspor CSV yang diaudit; CSV
  laporan UTF-8 dengan BOM untuk Excel.

**Agent**
- Item di snapshot hanya bila **tepat satu** item `ACTIVE` terhubung ke task; snapshot tanpa nama release (hanya
  jumlahnya) dan tanpa nama tool AI (hanya `ai_generated`). `RuleSet.metadata_limits` memberi model batas tiap
  marketplace.
- Argumen tool yang ditolak aturan teks stock **ditolak saat rencana** (langkah `DENIED`, run `FAILED`
  `PLAN_REJECTED_BY_POLICY`, alasan `invalid_arguments:<kode>`), bukan "langkah gagal" saat eksekusi (§10).
  Perubahan aturan bisnis antara rencana dan eksekusi tetap `TOOL_FAILED` (`business_rule:<kode>`).
- `categories` di `draft_stock_metadata` adalah objek tertutup dengan satu daftar per marketplace (skema tool ketat).
- Ide agent membawa `task_id` run; audit memakai aksi API (`stock.idea.created`,
  `stock.metadata.version_created`) dengan `actor_type = AGENT`.
- Provider `scripted` (tanpa egress) menyusun draf metadata dari kata-kata `content_note` bila ada item, dan
  mengusulkan ide hanya bila judul/deskripsi task memuat kata "ide", "idea", atau "konsep".

**Ditunda (minor, tercatat di `VALIDATION_REPORT.md`):** entri manual menerima pemisah ribuan; header tidak
dinormalisasi NFC; trigger `app.guard_royalty_line_update` membandingkan dengan `<>`; nomor baris salah bila ada
baris kosong sebelum header; penjaga formula CSV laporan tidak membuang spasi di depan; fallback nama file hanya
untuk baris tanpa ID aset; picker pencocokan dibatasi 100 pengajuan per status.

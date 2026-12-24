# ADR-008 — Model eksekusi agent Phase 1: plan-then-execute dengan executor deterministik

- Status: Accepted (Phase 1)
- Date: 2026-12-11
- Terkait: `docs/phase-1/DESIGN.md` §5, `backend/app/domains/agents/`, blueprint §6.2–6.4, §13

## Context
Blueprint §6.3 menggambarkan loop: model mengusulkan tool, backend memvalidasi dan mengeksekusi, hasil tool
dikembalikan ke model sebagai observasi tak tepercaya, berulang dalam batas. Phase 1 hanya punya tool tiruan
(draft subtask, brief, simulasi kirim pesan, simulasi publish) dan approval manusia yang bisa memakan waktu
berjam-jam. Mengembalikan hasil tool ke model membuka kanal prompt injection kedua, menuntut penyimpanan
percakapan lengkap (termasuk blok thinking yang terikat model) untuk melanjutkan setelah approval, dan
membuat biaya per run sulit dibatasi.

## Decision
1. **Satu panggilan model per run untuk perencanaan.** Brief task dikirim sebagai data tak tepercaya
   (di-escape, berlabel `trust="untrusted"`). Model mengembalikan ringkasan dan blok `tool_use` yang
   diperlakukan sebagai **usulan langkah**, bukan perintah. Hasil tool tidak pernah dikirim ke model.
2. **Backend memvalidasi seluruh rencana sebelum apa pun berjalan**: allowlist agent, skema strict, jumlah
   langkah, permission user peminta di unit run, aturan bisnis. Satu usulan ditolak → seluruh run gagal
   (`PLAN_REJECTED_BY_POLICY`). Ini lebih ketat dari "lewati langkah yang ditolak": usulan terlarang adalah
   indikasi injection, dan rencana yang dipangkas bisa berubah makna.
3. **Executor deterministik** menjalankan langkah yang sudah divalidasi dan disetujui secara berurutan, satu
   transaksi per langkah, dengan pemeriksaan ulang otorisasi, kill switch, deadline, dan hash approval tepat
   sebelum setiap langkah. Semua-atau-tidak terhadap approval: eksekusi baru dimulai setelah semua approval
   run diputuskan.
4. "Bounded tool loop" blueprint di Phase 1 diwujudkan sebagai loop executor terbatas (`max_tool_calls`,
   `max_runtime_seconds`) ditambah batas panggilan model (`max_turns`, dihitung dari ledger yang di-commit
   sebelum panggilan).
5. Loop observasi model ditunda ke Phase 2, ketika ada tool baca (aset brand, aturan platform) yang hasilnya
   memang dibutuhkan model. Saat itu: hasil tool dinormalisasi dan diberi label tak tepercaya, percakapan
   disimpan di DB, dan setiap giliran mereservasi budget.

## Consequences
- (+) Permukaan injection minimal: satu-satunya input model adalah brief task dan instruksi sistem berversi.
- (+) Rencana lengkap terlihat dan dapat diaudit sebelum ada efek; approval mengikat payload yang tepat.
- (+) Biaya per run terprediksi (satu panggilan, maksimal tiga percobaan).
- (−) Model tidak bisa bereaksi terhadap hasil langkah sebelumnya; rencana bergantung pada brief saja.
- (−) Penyimpangan sadar dari blueprint §6.3 langkah 8–9 untuk Phase 1; harus ditinjau di awal Phase 2.

## Addendum — tinjauan awal Phase 2 (2026-12-13)
- Status: Accepted (Phase 2). Terkait: `docs/phase-2/DESIGN.md` §11, §19 #18; IMPLEMENTATION_PLAN Task 10.

**Keputusan: satu panggilan model per run tetap berlaku di Phase 2, tanpa loop observasi.** Tool Phase 2 hanya
menyusun draf (`draft_creative_brief`, `draft_storyboard`). Yang dibutuhkan model untuk menyusunnya (brief
proyek dan katalog aset terpilih) diberikan di awal sebagai blok data berlabel tak tepercaya, bukan sebagai
hasil tool. Jadi belum ada tool baca yang hasilnya memang dibutuhkan model di tengah run, dan loop observasi
hanya akan menambah kanal injection kedua. Tinjauan ini diulang bila ada tool baca seperti itu.

**Tambahan: tool yang ditawarkan per run.**
- Model hanya ditawari tool yang izinnya dipegang peminta di unit run dan yang prasyaratnya dipenuhi snapshot
  run (tool kreatif butuh proyek). Panduan proyek video di system prompt hanya ada bersama tool kreatif.
- Ini **mempersempit yang dilihat model dan tidak mengotorisasi apa pun**: planner dan executor tetap
  memeriksa setiap usulan dengan aturan keputusan 2 dan 3. Usulan tool yang tidak ditawarkan tetap ditolak
  seperti usulan terlarang lain.
- Audit `agent.model.call` mencatat tool yang ditawarkan dan fingerprint prompt yang dikirim.
- Alasannya biaya dan fokus: tanpa penyempitan ini, setiap run membawa skema tool kreatif, dan run biasa
  kehilangan ruang retry dalam budget run (addendum ADR-011).

**Konsekuensi tambahan:**
- (+) Proyek ditentukan server dari task, bukan oleh model; render, review, dan delivery tidak tersedia untuk
  agent.
- (−) Model tidak melihat hasil draf yang ditolak validasi bisnis; run gagal dan orang menyusun ulang.

## Addendum #2 — tool stock Phase 3 (2026-12-20)
- Status: Accepted (Phase 3). Terkait: `docs/phase-3/DESIGN.md` §10, §18 #3 dan #9; IMPLEMENTATION_PLAN Task 13;
  `backend/app/domains/stock/drafts.py`; ADR-016.

**Keputusan: tetap satu panggilan model per run, tanpa loop observasi.** Tool Phase 3 hanya menyusun draf:
`create_stock_idea_draft` (ide `PROPOSED`, `source = AGENT`) dan `draft_stock_metadata` (versi metadata draf yang
tidak pernah menjadi `current`). Tidak ada tool stock yang membutuhkan hasil tool lain dalam run yang sama. Riset
pasar tanpa sumber data juga tidak mendapat manfaat dari loop; ia hanya menambah kanal injection.

**Yang dilihat model.** Snapshot run (dibekukan di `input_snapshot`) memuat item stock **hanya bila tepat satu**
item `ACTIVE` di unit run terhubung ke task (`stock_items.task_id`); nol atau lebih dari satu → tidak ada item, dan
`draft_stock_metadata` tidak ditawarkan. Item ditentukan server, bukan model; argumen tool tidak punya `item_id`
atau unit (`extra="forbid"`). Isinya: fakta teknis, fakta konten (tanpa nama release, hanya jumlahnya; tanpa
nama tool AI, hanya `ai_generated`), `content_note`, ide terkait, metadata manusia terakhir, serta batas dan
kategori marketplace aktif. Semua di blok `<stock_item source="user" trust="untrusted">` yang di-escape.
Panduan "Stock video" di system prompt (`orchestrator.v3`) hanya ada bersama tool stock.

**Penawaran tool.** Tool stock ditawarkan hanya bila unit run berkode `STOCK_VIDEO` dan peminta memegang
`stock.edit` di sana; `draft_stock_metadata` juga butuh `stock.read` dan item di snapshot. Seperti addendum
pertama, ini mempersempit yang dilihat model dan **tidak mengotorisasi apa pun**: planner dan executor memeriksa
ulang setiap usulan, dan role DB `kbt_agent_worker` hanya bisa `INSERT` ide `PROPOSED` dan versi metadata atas nama
run (tidak bisa menulis pengajuan, royalti, atau versi atas nama user).

**Validasi.** Argumen dicek dengan aturan teks stock (`stock/text.py`: tanpa karakter tak terlihat/bidi, tanpa
awalan formula, tanpa koma di kata kunci) dan batas marketplace. Argumen tak valid ditolak saat rencana dibuat
(langkah `DENIED`, run `FAILED` dengan `invalid_arguments:<kode>`), bukan dipotong. Aturan bisnis yang berubah
antara rencana dan eksekusi (item diarsipkan, task dilepas) menggagalkan langkah (`business_rule:<kode>`).
Penomoran versi metadata memakai advisory lock transaksi yang sama untuk draf agent dan simpanan manusia.

**Tidak menjadi tool agent:** `request_stock_submission_approval`, unduh paket, pencatatan status marketplace,
impor/posting royalti. Pengajuan dan keuangan tetap keputusan manusia (ADR-016, ADR-017).

**Konsekuensi tambahan:**
- (+) Agent tidak bisa memilih item atau unit di luar yang ditentukan server (`target_platforms` ide hanya usulan
  dalam draf); tidak ada jalur dari model ke marketplace atau ke angka keuangan.
- (−) Model tidak melihat isi video (tanpa vision); kualitas draf bergantung pada `content_note` manusia.
- (−) Task yang terhubung ke beberapa item tidak mendapat draf metadata sampai hanya satu item yang aktif.

## Addendum #3 — tool draf klien Phase 4 (2026-12-21)
- Status: Accepted (Phase 4). Terkait: `docs/phase-4/DESIGN.md` bagian 10 dan 18 (#22-#24); IMPLEMENTATION_PLAN
  Task 16; `backend/app/domains/clients/drafts.py`, `placeholders.py`, `task_links.py`; ADR-018, ADR-019.

**Keputusan: tetap satu panggilan model per run, tanpa loop observasi.** Tool Phase 4 hanya menyusun draf teks:
`draft_client_intake` (field brief, pertanyaan terbuka, saran paket) dan `draft_client_message` (draf pesan
`QUOTE_COVER`, `INVOICE_REMINDER`, `PROJECT_UPDATE`, `PREVIEW_COVER`, atau `CLARIFICATION`). Keduanya `LOW`, tanpa
persetujuan (`requires_approval` hanya untuk risiko di atas `LOW`), dan hanya menyisipkan baris di
`client_agent_drafts` atas nama run (audit `client.draft.created`, aktor `AGENT`). Tidak ada tool klien yang
membutuhkan hasil tool lain dalam run yang sama. Agent `orchestrator` memakai registry versi 4 dan prompt
`orchestrator.v4`.

**Yang dilihat model.** Snapshot klien dibuat di API saat run diminta, dengan permission peminta
(`client_drafts.client_context`), lalu dibekukan di `input_snapshot`:
- `client_unit`: benar hanya bila task ada di unit `CLIENT_SERVICES` **dan** peminta memegang `clients.edit` di
  sana;
- `client`: hanya nama tampilan klien, dari tautan task di `client_task_links` (ditentukan data, bukan model);
- `project` (bila tautan menunjuk proyek klien): kode, judul, lingkup, tenggat, dan paling banyak 20 video (kode,
  judul, tahap, jatah dan pemakaian revisi);
- `packages`: paling banyak 20 item `PACKAGE` dari rate card `ACTIVE` (kode, nama, satuan), tanpa harga;
- `client_link`: id klien dan proyek, hanya untuk handler; prompt tidak pernah menampilkannya.

Tidak ada kontak, alamat, NPWP, rekening, bukti bayar, atau jumlah uang. Tahap video dihitung di API dari status
uang, sehingga role DB `kbt_agent_worker` tidak perlu (dan tidak punya) grant kolom uang atau kontak. Saat eksekusi
ia hanya membaca tautan task (`client_task_links`) dan kode paket rate card aktif, lalu `INSERT` ke
`client_agent_drafts`. Migrasi 0006 juga memberinya grant kolom tanpa kontak atau uang pada `clients`,
`client_projects`, `client_quotes`, `client_quote_versions` (termasuk `scope`) dan `client_project_videos` yang tidak
dipakai kode sekarang (koreksi review akhir; mencabutnya dicatat sebagai minor yang ditunda). Teks melewati
`strip_invisible` dan dirender dalam blok `<client_context source="user" trust="untrusted">` yang di-escape.
Panduan `CLIENT_WORK_V4` di system prompt hanya ada bila tool klien ditawarkan.

**Penawaran tool.** `draft_client_intake` dan `draft_client_message` butuh `clients.edit` dan precondition
`_needs_linked_client` (`not_a_client_task` bila `client_unit` tidak benar, `no_linked_client` bila task tidak
tertaut ke klien). `snapshot_rule` (hook baru di `ToolDefinition`) memeriksa argumen terhadap snapshot: paket yang
disarankan harus ada di `packages` (`unknown_package`), dan `INVOICE_REMINDER`, `PROJECT_UPDATE`, `PREVIEW_COVER`
butuh tautan ke proyek (`no_linked_project`). Tool simulasi `send_client_message` (Phase 1) tetap ada di registry,
tetapi precondition `_not_a_client_services_task` menolaknya untuk run di unit Client Services
(`client_services_task`): di Client Services agent menyusun draf, orang yang mengirim. Seperti addendum sebelumnya,
`offered_tools` hanya mempersempit yang dilihat model dan **tidak mengotorisasi apa pun**: planner memeriksa ulang
izin, precondition, dan `snapshot_rule` untuk setiap usulan, dan satu penolakan menggagalkan seluruh rencana.

**Validasi.**
- Argumen `extra="forbid"` tanpa id klien, proyek, atau unit. Teks pesan paling banyak 2000 karakter
  (`MESSAGE_MAX`), dinormalisasi NFC.
- Placeholder hanya sepuluh nama tetap (`placeholders.PLACEHOLDERS`): `nama_klien`, `nomor_penawaran`,
  `total_penawaran`, `nomor_invoice`, `jumlah_invoice`, `sisa_tagihan`, `jatuh_tempo`, `rekening_tujuan`,
  `kode_video`, `tenggat`.
- Penolakan teks: `UNKNOWN_PLACEHOLDER` (nama di luar daftar, atau `{{`/`}}` yang tidak berpasangan),
  `MONEY_IN_TEXT`, `INVISIBLE_CHARACTER`, `EMPTY`, `TOO_LONG`. `MONEY_IN_TEXT` (diperketat di review akhir, I-1)
  menolak, di luar placeholder: mata uang (Rp, IDR, USD, SGD, EUR, rupiah, `$`, `€`, `£`, `¥`) di mana pun; angka
  berkelompok ribuan (`1.500.000`); angka atau kata bilangan + juta/jt/ribu/rb/miliar/milyar/triliun (`5 juta`,
  `lima juta`, `sejuta`); `3500k`/`1.5M`; dan deretan angka panjang (spasi, titik, koma, atau strip di antaranya
  dihitung satu deret; jam `HH.MM` tidak). Di pesan, deret 4 angka atau lebih ditolak (jumlah polos, rekening,
  telepon, tahun), juga nomor dokumen (`PNW`/`INV`/`KWT` + angka) dan tanggal (angka + nama bulan): itu semua hanya
  boleh lewat placeholder. Di field intake batasnya 5 angka, dan tanggal serta tahun yang disebut klien boleh.
  `MONEY_IN_TEXT` dan `INVISIBLE_CHARACTER` berlaku untuk setiap field intake, termasuk `budget_text`.
- Intake: tujuan <= 500 karakter (boleh beberapa baris), audiens dan pesan utama <= 500, durasi 5-600 detik atau
  kosong, format dari tiga profil render, tenggat dan anggaran sebagai teks <= 100, pertanyaan terbuka <= 10 x 300,
  saran paket <= 5 tanpa duplikat (kode `[A-Z0-9_]{2,30}`, 1-20 video).
- Argumen yang ditolak saat rencana menjadi langkah `DENIED` dengan `invalid_arguments:<KODE>`; tidak ada draf yang
  tertulis. Saat eksekusi, handler menjalankan precondition dan `snapshot_rule` lagi, dan mensyaratkan tautan task
  **saat ini sama** dengan `client_link` di snapshot; bila tidak, langkah gagal `business_rule:no_client_link` atau
  `business_rule:client_link_changed` (`NO_CLIENT_LINK`, `CLIENT_LINK_CHANGED`). Paket yang sudah tidak ada di rate
  card aktif menjadi `business_rule:unknown_package`.

**Mengisi dan memakai draf.** Draf dibaca pemegang `clients.summary.read` di unit task
(`GET /client-drafts?task_id=`). Placeholder diisi saat orang menyalin teks, lewat `POST /client-drafts/{id}/fill`,
dengan permission **pembaca itu sendiri**: `nama_klien`, `kode_video`, dan `tenggat` untuk setiap pembaca;
`nomor_penawaran` dengan `clients.read`; `total_penawaran` dengan `clients.read` dan `clients.invoices.read`;
placeholder invoice dan `rekening_tujuan` dengan `clients.invoices.read`. Placeholder yang tidak boleh atau tidak
bisa diisi dibiarkan dan disebut di `unfilled`. Pengisian satu putaran (nilai tidak diisi ulang), tidak menyimpan
apa pun, dan menolak subjek proyek lain (404), invoice `VOID` (`INVOICE_VOIDED`), draf yang bukan pesan
(`NOT_A_MESSAGE`), penawaran yang versi terkininya belum disetujui Owner (`DRAFT`, `PENDING_APPROVAL`, `REJECTED`,
`WITHDRAWN`, atau versi baru dari penawaran terkirim: `QUOTE_NOT_APPROVED`), dan penawaran yang lewat tanggal
berlaku (`QUOTE_EXPIRED`): nomor dan total penawaran hanya sampai ke klien setelah disetujui (review akhir, I-2).
Halaman task (`ClientTaskPanel`) menautkan task ke klien atau proyek (`clients.edit` +
`tasks.update`, `PUT /client-task-links/{task_id}`), menampilkan draf sebagai teks, mengisi placeholder, dan
menyalin teks ke clipboard; teks yang berisi karakter tersembunyi tidak disalin. Aplikasi tidak mengirim apa pun.

**Tidak menjadi tool agent:** membuat atau mengajukan penawaran, menerbitkan invoice, mencatat atau memverifikasi
pembayaran, meminta refund, membatalkan proyek, memberi override, mengunduh file, menautkan task, atau mengirim
pesan. Uang dan pesan ke klien tetap keputusan manusia (ADR-018, ADR-019).

**Konsekuensi tambahan:**
- (+) Model tidak pernah melihat kontak, rekening, atau angka uang, dan tidak bisa menulis angka uang ke draf; angka
  hanya masuk lewat placeholder yang diisi backend untuk orang yang berhak melihatnya.
- (+) Klien ditentukan server dari tautan task; draf tidak bisa menempel ke klien yang tidak dilihat peminta saat
  rencana dibuat.
- (-) `MONEY_IN_TEXT` sengaja ketat: anggaran yang disebut klien tidak bisa dikutip model ("anggaran sudah dibahas"
  menggantikan angkanya), dan penolakan palsu memaksa run diulang.
- (-) Task yang tertaut ke proyek dengan lebih dari 20 video atau rate card dengan lebih dari 20 paket hanya
  menunjukkan 20 pertama ke model; add-on tidak pernah disarankan.
- (-) Pembaca draf tanpa `clients.invoices.read` (misalnya Creative Operator) mendapat teks dengan placeholder uang
  dan rekening yang belum terisi; orang yang berhak harus mengisinya.

## Addendum #4 — tool draf Kopi Phase 5 (2026-12-23)
- Status: Accepted (Phase 5). Terkait: `docs/phase-5/DESIGN.md` bagian 10 dan 21; IMPLEMENTATION_PLAN Task 15;
  `backend/app/domains/kopi/drafts.py`, `placeholders.py`; `backend/app/domains/agents/tools.py`, `prompts.py`,
  `registry.py`, `runs.py`; `backend/app/api/v1/kopi_drafts.py`; ADR-021, ADR-022; `docs/phase-5/BUILD_RULINGS.md`
  (review akhir I-1, I-2, M-1 sampai M-8).

**Keputusan: tetap satu panggilan model per run, tanpa loop observasi.** Tool Phase 5 hanya menyimpan draf:
`request_hpp_preview` (skenario "bagaimana jika" HPP dan margin satu produk) dan `draft_kopi_daily_summary` (narasi
satu hari dengan placeholder). Keduanya `LOW`, tanpa persetujuan, dengan permission `kopi.costs.read` dan
`kopi.reports.read`, dan hanya menyisipkan baris di `kopi_agent_drafts` atas nama run (jenis `HPP_PREVIEW` atau
`DAILY_SUMMARY`, `content` JSON <= 8192 karakter, task dan run dari unit yang sama; audit `kopi.draft.created`,
aktor `AGENT`, metadata jenis dan task). Draf pratinjau hanya menyimpan skenarionya (kode produk, kode pilihan,
perubahan biaya, harga baru, tanggal bisnis), tidak pernah angka. Agent `orchestrator` memakai registry versi 5
(dua tool baru di `allowed_tools`; batas turn, tool call, dan waktu tidak berubah) dan prompt `orchestrator.v5`.

**Yang dilihat model.** Snapshot Kopi dibuat di API saat run diminta, dengan permission peminta
(`runs.kopi_snapshot` -> `kopi_drafts.kopi_context`), lalu dibekukan di `input_snapshot`:
- `kopi_unit`: benar bila task ada di unit `KOPI_RETAIL`;
- `kopi_catalog`: hanya bila peminta memegang `kopi.catalog.read` **dan** `kopi.costs.read` atau `kopi.reports.read`
  di unit itu: `business_date` (hari bisnis berjalan), produk `ACTIVE` urut menu (kode, nama, jenis, pilihan resep
  jual aktif dengan kode, nama, dan grupnya, serta grup pilihan dengan kode, aturan, dan `max_select`), barang
  `ACTIVE` dan kanal `ACTIVE` (kode dan nama), dan `truncated`;
- batas: 30 produk utuh dalam urutan menu, 96 pilihan seluruhnya, 50 barang, 10 kanal, nama dipotong 60 karakter
  (nama pilihan 30), setelah `strip_invisible`. Batas itu diukur supaya snapshot terbesar tetap muat satu panggilan
  dalam anggaran run bawaan (rencana Kopi terbesar yang valid sekitar US$0,98 terhadap US$1,00 menurut catatan
  pembangun; karena itu pilihan dirender di dalam `<group code rule max>`, bukan sebagai atribut setiap pilihan).

Tidak ada biaya, harga, komisi, stok, pesanan, pembayaran, atau pelanggan. Role DB `kbt_agent_worker` hanya diberi
grant kolom `SELECT (id, business_unit_id, code, kind, status)` pada `kopi_products`, `(id, business_unit_id, code,
status)` pada `kopi_items`, `(id, business_unit_id, product_id, purpose, status)` pada `kopi_recipes`, `(id,
business_unit_id, recipe_id, code)` pada `kopi_options`, `(business_unit_id, day_cutoff_hour)` pada `kopi_settings`,
dan `INSERT` pada `kopi_agent_drafts`: tanpa nama, tanpa `SELECT` draf (handler menyisipkan tanpa `RETURNING`), dan
tanpa tabel Kopi lain. Nama hanya sampai ke model lewat snapshot yang dibuat API. Snapshot dirender sesudah brief task
dalam blok `<kopi_context source="system">`; blok itu dirakit aplikasi, tetapi setiap nama di dalamnya ditulis orang,
jadi setiap nama dan atribut di-escape (`html.escape`) dan prompt v5 menyebut nama produk, pilihan, barang, dan kanal
sebagai data tak tepercaya. Panduan `KOPI_WORK_V5` di system prompt hanya ada bila tool Kopi ditawarkan, dan
menyatakan model tidak pernah melihat biaya, harga, komisi, stok, pesanan, atau pelanggan sehingga tidak boleh menulis
jumlah, hitungan, atau persen sendiri.

**Penawaran tool.** Kedua tool butuh precondition `_needs_kopi_catalog` (`not_a_kopi_task` bila `kopi_unit` tidak
benar, `no_kopi_catalog` bila katalog tidak ada di snapshot) dan permission masing-masing di unit task. `snapshot_rule`
memeriksa argumen terhadap snapshot: produk, pilihan, dan barang harus ada di `kopi_catalog` (`unknown_product`,
`unknown_option`, `unknown_item`), pilihan harus mematuhi aturan grup yang diperlihatkan (paling banyak satu per grup
`PILIH_SATU`, paling banyak `max_select` per grup `TAMBAHAN`: `option_selection_invalid`), dan tanggal ringkasan harus
hari bisnis snapshot atau salah satu dari 31 hari sebelumnya (`date_out_of_range`). Penolakan dibaca
`business_rule:<kode>` dalam huruf kecil. Saat eksekusi, handler memeriksa lagi dengan data saat itu: produk masih
`ACTIVE`, pilihan milik resep jual aktifnya, barang masih aktif (409 `UNKNOWN_PRODUCT`/`UNKNOWN_OPTION`/
`UNKNOWN_ITEM`), dan tanggal ringkasan dihitung ulang dengan jam batas unit (worker membaca
`kopi_settings.day_cutoff_hour`), supaya run yang direncanakan sebelum jam batas dan dijalankan sesudahnya tidak
membuat ringkasan "besok". Tool simulasi `send_client_message` (Phase 1) kini juga ditolak untuk task `KOPI_RETAIL`
(`_not_a_client_services_task` -> `kopi_task`): di Kopi agent menyusun draf, orang yang mengirim. Tes Phase 1 dan E2E
`phase1.spec.ts` untuk alur pesan dipindah ke `STOCK_VIDEO`. Seperti addendum sebelumnya, `offered_tools` hanya
mempersempit yang dilihat model dan tidak mengotorisasi apa pun. Dengan role bawaan, Finance tidak memegang
`tasks.create`/`agent_runs.create` dan kasir (Sales/CS) tidak memegang `kopi.costs.read` maupun `kopi.reports.read`,
jadi praktis hanya Owner yang menjalankan draf agent Kopi; Finance membaca dan mengisinya. Pemilik produk memutuskan
pada 2026-12-24 bahwa ini tetap begitu ("Tetap Owner saja"): Finance tidak mendapat `tasks.create` maupun
`agent_runs.create` untuk Kopi.

**Validasi.**
- Argumen `extra="forbid"`, `strict`, tanpa id produk, unit, atau biaya. `request_hpp_preview`: `product_code` dengan
  pola kode produk Kopi; `option_codes` paling banyak 10, tanpa duplikat (`DUPLICATE_OPTION`); `cost_changes`
  paling banyak 5, satu per barang (`DUPLICATE_ITEM`), persen bulat -50 sampai 200 dan bukan 0 (`ZERO_PERCENT`);
  `new_price` rupiah bulat 1-10.000.000 atau `null` (harga dasar baru).
- `draft_kopi_daily_summary`: `business_date` dan teks <= 1500 karakter dalam <= 30 baris, NFC, dengan aturan
  `placeholders.check_summary_text`: `INVISIBLE_CHARACTER` (kontrol, bidi, zero-width, tag, private use; baris baru
  boleh), `EMPTY`, `TOO_LONG`, `UNKNOWN_PLACEHOLDER` (nama di luar sepuluh nama tetap `jumlah_pesanan`,
  `penjualan_bersih`, `potongan_platform`, `hpp`, `laba_kotor`, `produk_terlaris`, `kanal_terbesar`, `selisih_kas`,
  `stok_menipis`, `waste`, atau `{{`/`}}` yang tersisa), dan `MONEY_IN_TEXT` untuk setiap angka di luar placeholder:
  karakter bernilai angka dari aksara apa pun (digit, angka berlingkar dan Romawi, pecahan, angka CJK), angka atau
  persen dalam kata Indonesia (`dua puluh`, `seratus`, `separuh`, `persen`; `salah satu` dan bilangan bertingkat
  seperti `kedua` boleh), `%`, dan pola uang Phase 4 (`MONEY_PATTERN`: mata uang, besaran seperti `lima juta`).
  Lebih ketat dari filter pesan klien karena semua angka hari itu ada di laporan.
- Argumen yang ditolak saat rencana menjadi langkah `DENIED` dengan `invalid_arguments:<KODE>`, dan satu penolakan
  menggagalkan seluruh rencana (`PLAN_REJECTED_BY_POLICY`); tidak ada draf yang tertulis.

**Mengisi dan memakai draf.** `GET /api/v1/kopi-drafts?task_id=` mendaftar draf task (terbaru dulu, paling banyak 50)
bagi pembaca task di unitnya (`tasks.read`), setiap jenis hanya bagi pemegang permission jenis itu
(`kopi.costs.read` untuk pratinjau, `kopi.reports.read` untuk ringkasan). `POST /api/v1/kopi-drafts/{id}/fill`
menghitung dengan permission **pembaca itu sendiri**: 404 di luar unit yang task-nya ia baca, 403 tanpa permission
jenisnya, dan tidak menyimpan apa pun.
- Pratinjau HPP dihitung `costing.py` saat dibuka, dari rata-rata, harga, dan komisi hari itu (`computed_at`): HPP
  sekarang dan HPP dengan perubahan biaya, serta harga dan margin per kanal aktif (harga baru = `new_price` + tambahan
  harga pilihan, sama di setiap kanal; promo diabaikan; kanal tanpa versi komisi memberi `fee_percent` dan kedua
  margin `null`, bukan komisi 0). Pilihan = kode yang disebut + bawaan grup yang tidak disebut. Bila produk sudah
  diarsipkan, pilihan atau barang hilang, atau pilihan tidak lagi cocok dengan resep aktif, jawabannya 409
  `DRAFT_STALE` (layar: "Jalankan agent lagi untuk task ini."), bukan angka dari resep yang sudah berubah.
- Ringkasan diisi dari `ReportService.daily` tanggal itu dengan permission pembaca, satu putaran (nilai tidak diisi
  ulang): angka uang dibulatkan ke rupiah, produk terlaris dan kanal terbesar atau "tidak ada", selisih kas tunai atau
  "belum ditutup", stok menipis paling banyak lima nama; `waste` dibiarkan tidak terisi bila daftar waste laporan
  terpotong.
- Halaman task (`KopiTaskPanel`) tampil di task Kopi bagi pemegang `kopi.costs.read` atau `kopi.reports.read`;
  "Hitung" butuh `kopi.costs.read`, "Isi angka" dan "Salin" butuh `kopi.reports.read`; teks yang memuat karakter
  tersembunyi tidak diisi dan tidak disalin. Aplikasi tidak mengirim apa pun.

**Tidak menjadi tool agent:** mengubah katalog, harga, resep, promo, kebijakan diskon, atau jam batas; mencatat stok,
opname, waste, atau produksi; membuat, mengonfirmasi, atau membatalkan pesanan; menyetujui diskon; mencatat atau
membalik pembayaran; meminta atau memutuskan refund; mencatat kas laci; menutup hari; mencatat pencairan; mengirim
pesan ke pelanggan. Semua itu tetap tindakan manusia lewat API dengan aturannya sendiri (ADR-021, ADR-022).

**Konsekuensi tambahan:**
- (+) Model tidak pernah melihat biaya, harga, stok, pesanan, atau pelanggan, dan tidak bisa menulis angka ke draf;
  setiap angka dihitung backend saat dibaca, untuk orang yang berhak melihatnya.
- (+) Worker agent tidak bisa membaca nama, biaya, atau draf Kopi, dan tidak bisa menulis tabel Kopi selain
  menyisipkan draf di unit run-nya.
- (+) Skenario yang tidak cocok lagi dengan menu ditolak `DRAFT_STALE`, bukan dihitung diam-diam dari resep baru.
- (-) Nama produk, pilihan, barang, dan kanal tetap dikirim ke penyedia model (di-escape, berlabel data). Label
  `source="system"` pada blok yang memuat teks pengguna bergantung pada pernyataan prompt dan escaping.
- (-) `MONEY_IN_TEXT` sengaja ketat: kata bilangan ditolak sebagai kata utuh dalam huruf apa pun, jadi kalimat wajar
  ("dua menu baru", `satu-satunya`, `setengah hari`) ditolak dan run diulang.
- (-) Toko dengan lebih dari 30 produk atau 96 pilihan tidak bisa menanyakan sisanya ke agent; layar HPP tetap ada.
- (-) Pratinjau menyimpan tanggal bisnis saat dibuat, tetapi angkanya selalu dihitung dari data hari dibuka; pembaca
  bisa mengira angkanya dari tanggal itu.
- (-) Aturan grup diperiksa terhadap snapshot saat rencana dan saat langkah berjalan, karena worker tidak membaca aturan
  resep; resep yang berubah setelah run diminta meninggalkan draf yang terisi `DRAFT_STALE`.
- (-) Dengan role bawaan hanya Owner yang memulai run Kopi, sesuai keputusan pemilik produk (2026-12-24); menambah hak
  run ke Finance nanti adalah perubahan kebijakan tersendiri lewat `policy.py` dan `sync-rbac`.
- (-) `input_snapshot` run memperlihatkan nama produk, pilihan, barang, dan kanal kepada pembaca run
  (`agent.runs.read`) yang tidak memegang `kopi.catalog.read`; hanya nama, tidak pernah angka (diterima, pola yang sama
  dengan nama klien Phase 4).
- (-) Minor yang ditunda dari review akhir: perubahan biaya pada barang yang tidak dipakai pilihan diam-diam tidak
  berpengaruh (M-1); barang yang belum pernah diterima dihitung biaya 0 tanpa peringatan (M-2); `{{stok_menipis}}`
  adalah stok hari ini walau ringkasan untuk hari lalu (M-3); ringkasan terisi tidak menyebut apakah harinya sudah
  ditutup (M-4); `new_price` mengabaikan harga khusus kanal tanpa catatan di layar (M-5); kode `business_rule:` huruf
  kecil sedangkan API huruf besar (M-6); fill bisa menjawab 400 `in_future` setelah jam batas diubah (M-7).

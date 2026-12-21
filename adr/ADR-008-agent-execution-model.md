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

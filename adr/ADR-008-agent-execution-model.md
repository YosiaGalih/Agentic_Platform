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

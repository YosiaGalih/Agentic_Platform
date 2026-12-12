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

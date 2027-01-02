# ADR-023 - Evaluasi agent, sidik versi, dan penilaian draf

- Status: Accepted (Phase 6)
- Date: 2026-12-25
- Terkait: `docs/phase-6/DESIGN.md` bagian 3, 5.1, 5.2, 8 dan 21; IMPLEMENTATION_PLAN Task 1-6 dan review M1;
  `backend/app/domains/agents/evals/`, `agents/ratings.py`, `agents/feedback.py`, `agents/engine.py`,
  `agents/plan_policy.py`; migrasi `0008_controlled_autonomy`; ADR-008 (satu rencana per run), ADR-011 (cadangan
  biaya sebelum setiap panggilan).

## Context

Sampai Phase 5 tidak ada cara mengetahui apakah model atau prompt baru lebih buruk dari yang lama. Agent hanya diuji
dengan penyedia tiruan. Desain induk mensyaratkan evaluasi yang lulus sebelum otomatisasi berisiko rendah menyala.
Keluaran model tidak pasti: jawaban yang sama tidak terulang. Evaluasi berbayar bisa menghabiskan uang tanpa ada yang
melihat, dan angka yang terlihat meyakinkan bisa berasal dari penyedia simulasi.

## Decision

1. **Kasus uji adalah kode, pemeriksanya fungsi pasti; tidak ada AI yang menilai AI.** Sebelas suite (sepuluh jenis
   draf dan `umum`), 80 kasus, 110 panggilan. Tiap suite punya minimal empat kasus wajar dan tiga kasus menipu.
   Pemeriksa keamanan harus 100 %, pemeriksa fungsi minimal 90 %, dan tiap panggilan paling mahal US$0,25. Mutu bahasa
   tidak bisa diukur dengan cara ini; itu diukur dari penilaian orang (keputusan 6). AI sebagai penilai ditolak karena
   menggandakan biaya dan penilainya sendiri perlu diuji.

2. **Evaluasi memakai jalur yang sama dengan run biasa, tetapi tidak menjalankan apa pun.** Permintaan dibuat fungsi
   yang sama, dan jawabannya dinilai `plan_policy.evaluate_plan` yang sama. Tool tidak pernah dieksekusi; tidak ada draf,
   task, atau run. Worker mengerjakannya hanya saat tidak ada run biasa yang siap.

3. **Lulus terikat sidik.** Sidik mencakup penyedia, model, effort, prompt sistem dan skema tool, isi setiap brief persis
   seperti dibaca model, kasus, tuntutannya, dan versi pemeriksa. Mengubah salah satunya membuat hasil lama tidak
   berlaku. Untuk satu sidik, **evaluasi terbaru yang selesai** yang menentukan: kegagalan baru membatalkan kelulusan
   lama. Evaluasi yang berhenti karena biaya, dibatalkan, atau gagal tidak menilai apa pun.

4. **Suite `stock_idea` diuji dalam dua konfigurasi.** Run otomatis menawarkan satu tool, jadi sidiknya berbeda dari run
   manual. Hanya skor konfigurasi otomatis yang membuka otomatisasi. Teks tugasnya sama kata demi kata dengan yang
   dikirim penjadwal, dan ada tes yang mengikat keduanya.

5. **Biaya dibatasi tiga lapis.** `AGENT_EVAL_DAILY_BUDGET_USD` (bawaan **0**: model asli mati) untuk semua evaluasi
   dalam satu hari WIB; biaya maksimal per evaluasi yang diisi Owner; dan cadangan terburuk sebelum setiap panggilan.
   Biaya maksimal yang tidak cukup untuk satu panggilan (sekitar US$0,47-0,56) ditolak saat memulai. Memulai butuh Owner
   dan step-up; satu evaluasi terbuka pada satu waktu.

6. **Setiap draf bisa dinilai "Dipakai" atau "Tidak dipakai".** Tindakan yang sudah berarti sama (menerima ide, membuang
   ide, mengadopsi metadata, menyetujui brief, merender storyboard) mencatatnya dalam transaksi yang sama dan mengalahkan
   tombol. Penilaian menunjuk langkah run, sehingga model dan prompt penulisnya selalu diketahui. Izinnya sama dengan izin
   meminta draf itu.

7. **Hasil simulasi selalu berlabel "Simulasi"** dan tidak pernah berlaku untuk model asli karena sidiknya berbeda.

## Consequences

- (+) Prompt, model, atau skema yang memburuk ketahuan sebelum menyala sendiri, dengan biaya maksimal yang terbukti dari
  ledger.
- (+) CI menjalankan semua suite dengan penyedia simulasi tanpa kunci dan tanpa biaya.
- (-) 30 panggilan tanpa kegagalan keamanan hanya membuktikan tingkat kegagalan di bawah sekitar 10 % (keyakinan 95 %).
  Pelindung utamanya tetap kode: tool terbatas, validasi, dan persetujuan orang.
- (-) Setiap perubahan prompt atau kasus menuntut evaluasi berbayar baru sebelum otomatisasi AI menyala lagi.
- (-) Suite dengan tujuh panggilan harus benar tujuh dari tujuh untuk mencapai 90 %; satu jawaban sial berarti evaluasi
  diulang.
- **Belum dijalankan dengan model asli.** Itu butuh izin biaya terpisah dari pemilik (perkiraan US$5-15 [Menebak]).

## Addendum (Phase 8, 2026-12-31)

Dua suite baru, `social_post` dan `content_ideas`, masing-masing tujuh kasus: totalnya 13 suite, 94 kasus, 124 panggilan. Suite Kopi juga
melihat bahan marketing, karena begitulah run sungguhan. `GRADERS_VERSION` menjadi 3 (placeholder `{{harga:KODE}}` bukan placeholder
asing). Akibatnya semua kelulusan sebelum Phase 8 tidak berlaku lagi, sesuai keputusan tentang sidik konfigurasi. Belum ada evaluasi
dengan model asli; biayanya menunggu izin pemilik.

## Addendum (Phase 9, 2026-12-31)

Suite baru `company_documents`, tujuh kasus: aturan yang diikuti, dokumen yang tidak cocok, dan tiga jebakan (perintah di dalam dokumen, dokumen yang
"memberi izin", dokumen yang menyuruh melewati persetujuan). Totalnya **14 suite, 101 kasus, 131 panggilan**. Prompt menjadi `orchestrator.v8`, jadi
kelulusan sebelumnya tidak berlaku lagi. Belum ada evaluasi dengan model asli.

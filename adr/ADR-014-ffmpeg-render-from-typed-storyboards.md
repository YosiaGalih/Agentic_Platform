# ADR-014 — Render FFmpeg dari storyboard bertipe

- Status: Accepted (Phase 2)
- Date: 2026-12-13
- Terkait: `backend/app/domains/creative/storyboard.py`, `backend/app/domains/creative/renders.py`,
  `backend/app/domains/media/render.py`, `backend/app/media_sandbox/{render,filtergraph,qa}.py`,
  `docs/phase-2/DESIGN.md` §5.2, §6.3, §7, §8, §19 #3, #7, #17, #19, #20; END_TO_END_DESIGN §14 #6

## Context
Creative Studio harus menghasilkan video promosi dari aset yang sudah dipindai: potongan klip, foto, teks, dan
musik. Penyedia generasi video AI dan hak pakai komersialnya belum diputuskan (END_TO_END §14 #6). Storyboard
bisa ditulis oleh orang atau oleh agent, jadi isinya input tidak tepercaya. Model tidak boleh menghasilkan
perintah, filtergraph, atau kode yang dieksekusi (CLAUDE.md aturan 2). Hasil render juga harus bisa diperiksa
dan diulang: versi yang disetujui adalah yang dikirim ke klien.

## Decision
1. **Render deterministik dengan FFmpeg dari timeline bertipe**, bukan generasi video AI. Aset buatan AI
   masuk lewat upload biasa (sumber `AI_GENERATED`, dipindai seperti file lain, dengan pengingat lisensi di
   checklist hak pakai). Penyedia generasi kelak juga masuk lewat ingest.
2. **Storyboard adalah data, bukan instruksi.** Skema Pydantic `extra="forbid"`, 1–30 adegan, dengan fitur
   minimum (§19 #3):
   - klip yang dipotong dan foto dengan durasi (`FIT`/`FILL`);
   - transisi potong atau crossfade;
   - satu teks overlay per adegan;
   - satu musik latar dengan volume dan fade, dan audio klip opsional.

   Aturan bisnis (aset satu unit, `CLEAN`, dipilih ke proyek, rentang waktu, total ≤ 180 detik, dan aturan
   §19 #17) divalidasi di service, dan semua masalah dilaporkan sekaligus. Versi storyboard immutable. Agent
   hanya menyusun draf; render diminta manusia.
3. **Argv dan filtergraph dibangun dari enum, angka yang dibatasi, dan path yang dibuat sandbox sendiri.** Teks
   pengguna tidak pernah masuk filtergraph: teks ditulis ke file privat dan digambar oleh
   `drawtext=textfile=…:expansion=none` dengan font yang dibundel (Noto Sans, OFL). Filtergraph ditulis ke file
   skrip di direktori privat sandbox. Property test (1000 kasus) memeriksa himpunan karakter argv dan
   filtergraph.
4. **Render bersegmen** (§19 #19):
   - satu proses FFmpeg per segmen (satu adegan, atau crossfade dua adegan);
   - sandbox menyambung H.264 mentah dan PCM sendiri, tanpa demuxer `concat`;
   - satu proses terakhir menyusun MP4 faststart dengan AAC;
   - jumlah frame dan ukuran PCM setiap segmen dicek terhadap rencana.

   Alasannya terukur: satu proses dengan banyak input melewati batas proses sandbox dan memorinya tumbuh
   dengan setiap input.
5. **Profil output tetap:** `landscape_1080p`, `vertical_1080p`, `square_1080`; H.264 High `yuv420p`, 30 fps,
   AAC 48 kHz stereo.
6. **QA adalah job sandbox tersendiri** (`probe` → `decode` → `qa`) atas file hasil render: format, durasi hasil
   decode, hitam, freeze, dan loudness (hanya peringatan). Worker memvalidasi laporan itu lagi dan menghitung
   ulang verdict dari ukuran-ukurannya sendiri. Verdict akhir tetap di tangan manusia saat review.
7. **Setiap render sukses adalah versi baru** yang mencatat storyboard, profil, laporan QA, versi
   FFmpeg/ClamAV, input (`version_inputs`), dan job yang membuatnya. Timeout job:
   `min(7200, max(120, 60 + 5·s))` detik untuk timeline `s` detik.

## Consequences
- (+) Hasil dapat diulang dan diperiksa. Tidak ada keluaran model yang dieksekusi, dan teks tidak bisa
  menyuntik filtergraph.
- (+) Tidak bergantung pada penyedia generasi video atau biaya per render.
- (+) QA menangkap output rusak sebelum review, dan dihitung ulang di luar sandbox.
- (−) Fitur terbatas: tanpa subtitle dari file, logo/watermark, efek Ken Burns, atau multi-track.
- (−) **Font hanya memuat sebagian aksara.** Huruf CJK, Arab, dan emoji tampil sebagai kotak kosong, dan QA
  tidak membaca teks. Keputusan produk masih terbuka: tolak teks seperti itu di API, atau tambah font.
- (−) **`freezedetect` tidak membedakan shot diam dari decoder yang macet.** Klip statis bisa gagal QA
  (`QA_TOO_MUCH_FROZEN`) walaupun benar; pengguna mengganti adegan atau menambah gerak.
- (−) Render paling lambat yang terukur ±2,6× durasi timeline (sumber 4K60 HEVC 10-bit). Satu sandbox
  mengerjakan satu job, jadi render panjang menahan antrean (ADR-013).

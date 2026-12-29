# ADR-026 - Adegan sebagai data bertipe, digambar oleh program kita

- Status: Accepted (Phase 7)
- Date: 2026-12-29
- Terkait: `docs/phase-7/DESIGN.md` bagian 3, 4, 5.4, 5.5, 5.9 dan 21; `docs/phase-7/SCENE_FORMAT.md`; IMPLEMENTATION_PLAN
  Task 1-3 dan 7; `backend/app/media_sandbox/scene/`, `backend/app/domains/media/video_render.py`; ADR-013 (sandbox tanpa
  jaringan), ADR-014 (argv dari kode), ADR-027.

## Context

Pemilik meminta video dibuat otomatis dari naskah, dan memilih Claude sebagai satu-satunya mesin. Claude hanya menghasilkan
teks, jadi sesuatu harus mengubah teks itu menjadi gambar. Cara yang paling umum adalah membiarkan model menulis program
(JavaScript di browser, Python, atau perintah FFmpeg) lalu menjalankannya. Aturan 2 CLAUDE.md melarang itu: naskah bisa berisi
perintah tersembunyi, dan kode buatan model akan menjalankannya di mesin kita.

## Decision

1. **Model menulis data, bukan program.** Satu adegan adalah satu objek JSON dengan field tetap: lapisan, bentuk, warna,
   gerak, teks (`model.py`, Pydantic, `extra="forbid"`). Tidak ada tempat untuk kode, alamat internet, nama file, atau
   ekspresi. Garis `path` SVG dibaca pembaca kita sendiri (`path.py`, Python murni), bukan pustaka.

2. **Semua batas diperiksa sebelum menggambar** (`rules.py`): ukuran, jumlah bentuk setelah pengulangan dan simbol
   dijabarkan, kedalaman, nama yang tidak terdaftar, karakter yang tidak ada di font, dan teks di video Stock. Pemeriksaan
   yang sama berjalan di worker agent (untuk memberi tahu model kesalahannya) dan lagi di sandbox (karena sandbox tidak
   memercayai siapa pun).

3. **Hanya sandbox yang menggambar.** Skia ada di image `media-sandbox` saja: tanpa jaringan, tanpa secret, root hanya
   baca, uid tersendiri, dengan batas memori, waktu CPU, jumlah proses, dan waktu. Image lain tidak memuat pustakanya, dan tes
   impor menjaganya.

4. **Skia (`skia-python`) tanpa paket sistem tambahan.** Pustakanya menautkan driver grafis dan pembaca XML yang tidak kita
   pakai; `backend/docker/relink_skia.py` membuang tautan itu saat image dibangun, jadi apt, Mesa, dan numpy tidak ikut
   masuk. Versinya dipatok dengan hash dan tersedia untuk amd64 dan arm64; CI membangun dan menggambar di arm64 karena
   komputer pemilik arm64.

5. **Program gambarnya pasti.** Masukan yang sama menghasilkan piksel yang sama; acak berasal dari nilai benih di data. Data
   disimpan sebagai JSON kanonik (teks) dengan sidik SHA-256, dan revisi menyalinnya apa adanya. Itu yang membuat adegan yang
   tidak disebut tetap sama.

6. **Dua proses menggambar bergantian** (gambar genap dan ganjil), 30 gambar per detik, paling lama 15 menit. FFmpeg hanya
   menerima gambar mentah lewat pipa dan argv dari kode (ADR-014).

7. **Pemeriksaan gambar oleh kode** (`measure.py`): teks di luar bidang aman, terlalu kecil, kurang kontras, atau tertutup;
   adegan kosong, diam, atau terlalu berat. Temuannya catatan, bukan alasan menggagalkan versi.

8. **Hasil simulasi ditandai di dalam gambarnya** oleh program, bukan oleh data adegan, jadi tidak bisa dihilangkan dengan
   mengubah naskah.

## Consequences

- (+) Naskah berisi jebakan paling buruk menghasilkan gambar yang aneh. Tidak ada kode, alamat, atau file yang bisa disentuhnya.
- (+) Revisi satu adegan tidak mengubah adegan lain, dan menggambar ulang tidak memerlukan biaya AI.
- (+) Mesin lain (misalnya video realistis) bisa ditambahkan di belakang langkah yang sama tanpa mengubah alur atau revisi.
- (-) Hasilnya ilustrasi bergerak, bukan rekaman. Mutunya bergantung pada kemampuan model menyusun bentuk, dan **itu belum
  diuji dengan model yang dipakai aplikasi** (titik keputusan setelah M1).
- (-) Kemampuan baru (misalnya foto di dalam video) berarti menambah format, pemeriksaan, dan program gambar.
- (-) Program gambar yang diperbarui bisa membuat adegan lama sedikit berbeda. Versinya disimpan di setiap versi video.
- (-) Skia pustaka besar yang memproses data tidak tepercaya. Isolasi sandbox adalah penahannya, bukan pustakanya.

## Alternatif yang ditolak

- **Kode buatan model (JavaScript/Python) di sandbox.** Lebih luwes, tetapi melanggar aturan 2 dan menaruh seluruh beban pada
  sandbox.
- **Browser Chromium di sandbox.** Memasukkan browser utuh ke jalur data tidak tepercaya, dan jauh lebih lambat pada
  percobaan pertama.
- **FFmpeg saja.** Tidak bisa menggambar bentuk bebas.
- **Mesin video realistis.** Biaya dan akun baru; pemilik memilih Claude saja.

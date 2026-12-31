# Phase 7 — Video Otomatis dari naskah: Design

- **Status:** Disetujui pemilik produk 2026-12-29 ("Setujui, mulai M1"), kecuali M4. **M1, M2, dan M3 selesai dibangun** menurut
  [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md), [`IMPLEMENTATION_PLAN_M2.md`](IMPLEMENTATION_PLAN_M2.md), dan
  [`IMPLEMENTATION_PLAN_M3.md`](IMPLEMENTATION_PLAN_M3.md); hasil pemeriksaannya di
  [`VALIDATION_REPORT_M1.md`](VALIDATION_REPORT_M1.md) dan [`VALIDATION_REPORT_M2_M3.md`](VALIDATION_REPORT_M2_M3.md),
  perbedaannya dari dokumen ini di §21. Uji mutu
  berbayar (§17) sedang berjalan di komputer pemilik. Belum ada akun Facebook atau TikTok yang disambungkan.
- **Tanggal:** 2026-12-28
- **Dasar:**
  - Permintaan pemilik 2026-12-28: "modul stock video business ini bisa melakukan pembuatan video secara otomatis …
    pengguna hanya perlu memasukkan script/prompt … disimpan pada database system jika videonya sudah final dan bisa
    didownload serta dipublikasikan pada facebook atau akun tiktok. Jika … masih memerlukan revisi … tinggal memasukkan
    prompt/script perbaikan … sampai videonya final."
  - "Menggunakan claude saja." dan "Okee jalankan dengan claude. Dan pastikan juga bisa melakukan generate video jika
    membutuhkan banyak scene. Dimana pemecahan scenenya otomatis."
  - `CLAUDE.md` aturan 2 (keluaran model tidak pernah dijalankan sebagai kode), 4 (publikasi butuh persetujuan manusia),
    11 (media diproses di tempat terisolasi).
  - Pola yang dipakai ulang: sandbox tanpa jaringan (ADR-013), antrean PostgreSQL dengan lease (ADR-009), reservasi biaya
    sebelum panggilan model (ADR-011), persetujuan yang mengikat isi (ADR-016).
- Keputusan yang saya ambil sendiri ada di §18. Yang masih perlu jawaban pemilik ada di §19.

## 1. Tujuan dan batas yang harus diterima sejak awal

Hari ini aplikasi hanya mengelola klip yang dibuat di luar. Sesudah Phase 7, seseorang mengetik naskah, menunggu beberapa
menit, menonton hasilnya, meminta perbaikan dengan kalimat biasa, lalu menandai final, mengunduh, dan memublikasikannya.

**Claude tidak menghasilkan gambar atau video.** Dokumentasi resminya menyebut keluaran semua model berupa teks [Pasti].
Jadi pembagian kerjanya:

| Siapa | Mengerjakan |
|---|---|
| Claude ("sutradara") | memecah naskah menjadi adegan, lalu menulis deskripsi tiap adegan sebagai data (bentuk, warna, gerak, teks) |
| Program gambar milik kita | menggambar data itu menjadi video, di komputer tanpa internet |

Akibatnya:
- Hasilnya **animasi ilustrasi / motion graphic**, bukan rekaman yang tampak nyata. Orang, makanan, dan tempat berupa
  gambar.
- Tidak ada suara orang berbicara. Musik bisa ditambahkan dari Aset (§5.7).
- Mutu gambarnya bergantung pada kemampuan Claude menyusun bentuk. Ini risiko terbesar proyek ini, sehingga diuji paling
  dulu dengan biaya kecil (§17, titik keputusan setelah M1).

## 2. Sasaran, bukan sasaran, dan yang harus dihindari

**Sasaran**
- Satu kotak naskah, satu tombol, dan video 5–60 detik dengan 1–12 adegan yang dipecah otomatis.
- Perbaikan dengan kalimat biasa; adegan yang tidak disebut tetap sama persis.
- Video final masuk ke Aset, bisa diunduh, dan bisa diteruskan menjadi item stock atau publikasi.
- Biaya setiap video terlihat sebelum dan sesudah dibuat, dengan batas keras.
- Tanpa kunci AI pun alurnya bisa dicoba gratis dengan mesin simulasi.

**Bukan sasaran**
- Unggah otomatis ke Facebook dan TikTok (M4). Phase 7 selesai dengan publikasi manual yang disetujui dan tercatat (§5.8).
- Video realistis, wajah orang sungguhan, suara narator, tiruan tokoh atau merek lain.
- Penyuntingan garis waktu dengan tangan. Studio (Phase 2) tetap dipakai untuk merangkai klip yang diunggah.
- Memasukkan foto atau logo sendiri ke dalam video. Bisa ditambahkan sesudahnya; tidak diminta.
- Video untuk Layanan Klien dan Kopi. Tahap ini hanya unit Stock Video.
- Iklan berbayar, penjadwalan otomatis, membalas komentar, dan statistik media sosial.
- Otomatisasi (Phase 6) yang membuat video sendiri tanpa diminta orang.

**Yang harus dihindari (gagal walau secara teknis berjalan)**
- Kode buatan model dijalankan, dalam bentuk apa pun.
- Revisi kecil yang mengubah bagian lain, sehingga pengguna mengejar kesalahan baru terus-menerus.
- Biaya yang baru terlihat di tagihan.
- Video terunggah dua kali, atau terunggah tanpa ditonton orang.
- Fitur terlihat berhasil padahal hasilnya simulasi.

## 3. Pendekatan yang dipertimbangkan

| Area | Opsi | Trade-off | Dipilih |
|---|---|---|---|
| Mesin video | (a) Claude menulis deskripsi, program kita menggambar; (b) mesin video realistis (Gemini Omni/Veo dan sejenisnya); (c) keduanya | (b) realistis tetapi ±US$132/bulan untuk pemakaian Anda [Kemungkinan Besar] dan butuh akun baru; (c) dua kali kerja | **(a)**, keputusan pemilik. Batas modulnya dibuat supaya (b) bisa ditambahkan tanpa membongkar |
| Bentuk keluaran Claude | (a) data dengan bentuk tetap yang diperiksa; (b) kode JavaScript/Python yang dijalankan | (b) lebih luwes, tetapi melanggar aturan 2 CLAUDE.md: naskah berisi jebakan bisa menjadi kode yang berjalan | **(a)** |
| Program gambar | (a) pustaka Skia di dalam sandbox; (b) browser Chromium; (c) FFmpeg saja | (b) memasukkan browser utuh ke sandbox dan jauh lebih lambat pada contoh pertama; (c) tidak bisa menggambar bentuk bebas | **(a)**, 0,1–0,45 detik per gambar 1080p pada percobaan (§5.9) |
| Memecah adegan | (a) satu panggilan rencana, lalu satu panggilan per adegan; (b) semua adegan dalam satu panggilan | (b) satu kesalahan mengulang semuanya, revisi satu adegan membayar semua adegan, dan keluarannya bisa terpotong | **(a)** |
| Menjaga tokoh tetap sama antar adegan | (a) tokoh dan benda digambar sekali sebagai "simbol" yang dipakai ulang; (b) setiap adegan menggambar sendiri | (b) tokoh berubah bentuk tiap adegan | **(a)** |
| Pemeriksaan hasil | (a) pemeriksa pasti di kode + satu kali Claude melihat gambar hasilnya; (b) tanpa pemeriksaan; (c) berulang sampai Claude puas | (b) teks terpotong lolos ke pengguna; (c) biaya tanpa batas | **(a)**, tepat satu putaran |
| Tempat menyimpan versi yang belum final | (a) di penyimpanan file privat (catatannya di database), tidak muncul di Aset, dihapus 30 hari setelah final; (b) semua masuk Aset | (b) Aset penuh dengan versi gagal | **(a)** |
| Publikasi | (a) paket + catat manual dulu, sambungan langsung sesudah akun developer siap; (b) sambungan langsung sejak awal | (b) tidak bisa dibuktikan tanpa akun dan izin platform | **(a)**, §5.8 |

## 4. Arsitektur

Modul baru (monolit modular; batas modul dijaga):

- `backend/app/media_sandbox/scene/`: `model.py` (bentuk data adegan dan semua batasnya, Pydantic), `path.py` (pembaca
  garis SVG yang ketat), `checks.py` (pemeriksaan pasti), `draw.py` (satu-satunya pemakai Skia; hanya di sandbox).
- `backend/app/domains/video/`: `projects.py`, `versions.py` (permintaan, revisi, batal, ulangi, final), `status.py` (mesin
  status), `director/` (`base.py` antarmuka, `claude.py`, `scripted.py`, `prompts/`), `steps.py` (langkah AI di worker),
  `budget.py`, `music.py`, `library.py` (final → Aset), `views.py`.
- `backend/app/domains/media/video_render.py`: menggambar cuplikan dan video akhir lewat sandbox.
- `backend/app/domains/publishing/`: `publications.py`, `status.py`, `captions.py`; `adapters/` baru di M4.
- Route `api/v1/video.py` dan `api/v1/publications.py`; migrasi `0009_video_generation` (dan `0010_social_publishing`).

**Proses dan hak akses**

| Proses | Kunci AI | Internet | Tambahan Phase 7 |
|---|---|---|---|
| API (`kbt_app`) | tidak | tidak | route baru |
| Worker agent (`kbt_agent_worker`) | ya | hanya penyedia AI | langkah AI video, di jalur sendiri supaya run agent biasa tidak menunggu; hanya membaca cuplikan gambar |
| Media worker (`kbt_media`) | tidak | tidak | menaruh pekerjaan gambar di spool, memindai, memeriksa, menyimpan |
| Sandbox | tidak | **tidak ada jaringan** | Skia dan empat font |
| Publisher (baru, hanya M4, `kbt_publisher`) | tidak | hanya Facebook dan TikTok | mengirim yang sudah disetujui; hanya membaca file aset final |

Cuplikan untuk pemeriksaan AI (satu gambar JPEG ≤ 1 MB per versi, hasil sandbox) disimpan di PostgreSQL seperti PDF klien, jadi
pemegang kunci AI tetap tidak mendapat akses ke penyimpanan file. Tidak ada proses yang memegang token media sosial sekaligus
kunci AI.

**Status versi:** `QUEUED → PLANNING → DESIGNING → WRITING → STILLS → REVIEWING → DRAWING → READY`,
lalu `READY → FINALIZING → FINAL`. Dari mana pun sebelum `READY` bisa ke `FAILED` atau `CANCELLED`, dan `FAILED` kembali ke
langkah yang belum selesai lewat "Coba lagi". **Status proyek:** `WORKING` (ada versi berjalan), `REVIEW` (menunggu orang), `FINAL`; `FINAL → REVIEW` lewat "Buka lagi".

## 5. Alur

### 5.1 Dari naskah menjadi video

```
 Pengguna: naskah + format + kegunaan + durasi
        │
        ▼
 [1] RENCANA (AI)      judul, daftar adegan, durasi, warna, tokoh/benda bersama
        ▼
 [2] SIMBOL (AI)       menggambar tokoh/benda bersama, empat per panggilan (§21)
        ▼
 [3] ADEGAN × n (AI)   satu panggilan per adegan, maks 3 bersamaan
        ▼
 [4] CUPLIKAN (sandbox) 3 gambar per adegan + pemeriksaan pasti
        ▼
 [5] PERIKSA (AI)      melihat satu lembar cuplikan, menyebut adegan yang cacat
        │                 └─ ada cacat → adegan itu ditulis ulang, sekali saja
        ▼
 [6] GAMBAR (sandbox)  video utuh, musik bila ada, lalu pindai + periksa mutu
        ▼
 SIAP DITONTON ──▶ "Jadikan final"  atau  "Perbaiki" (§5.3)
```

- Pengguna tidak perlu berhenti di tengah. Daftar adegan tampil segera setelah langkah 1 supaya bisa dibatalkan sebelum
  sebagian besar biaya terpakai.
- Setiap langkah disimpan begitu selesai. Bila worker mati atau satu adegan gagal, "Coba lagi" melanjutkan dari langkah
  yang belum selesai; langkah yang sudah selesai tidak dibayar lagi. Panggilan AI yang sedang berjalan tepat saat worker mati
  dicatat sebesar cadangannya (seperti ADR-011) dan harus diulang.
- Satu versi aktif per proyek pada satu waktu.
- Waktu tunggu: langkah AI untuk 5 adegan ±5–12 menit [Menebak]. Menggambar, pada sandbox dengan dua inti: ±2 menit untuk
  25 detik, ±4–6 menit untuk 60 detik [Kemungkinan Besar], dihitung dari ±0,3 detik per gambar per inti di percobaan.
- 30 gambar per detik; sandbox memakai dua proses; batas waktu menggambar 15 menit.

**Pilihan yang diisi pengguna**

| Isian | Pilihan |
|---|---|
| Naskah | 10–6.000 karakter. Boleh satu kalimat, boleh naskah lengkap dengan adegan sendiri |
| Kegunaan | **Media sosial** (boleh ada teks) atau **Stock** (tanpa teks, angka, atau logo; elemen teks ditolak kode, §5.5) |
| Format | tegak 1080×1920, mendatar 1920×1080, kotak 1080×1080. Stock: mendatar atau tegak |
| Durasi | otomatis, atau 5–60 detik (Stock minimal 5 detik) |
| Musik | tanpa, atau satu file audio dari Aset. Stock selalu tanpa suara |

### 5.2 Pemecahan adegan otomatis

- Claude menentukan jumlah adegan (1–12) dan durasinya (2–12 detik per adegan) dari isi naskah. Bila naskah sudah
  menyebut adegannya, pembagian itu diikuti.
- Kode memeriksa: jumlah dan durasi dalam batas, total ±10 % dari durasi yang diminta, setiap adegan punya uraian satu
  kalimat, setiap tokoh/benda yang muncul di lebih dari satu adegan ada di daftar simbol. Rencana yang tidak lolos
  diminta ulang sekali beserta daftar kesalahannya; gagal lagi → versi gagal dengan pesan jelas.
- Naskah yang tidak muat dalam 60 detik: rencana wajib meringkas dan menyebut apa yang dihilangkan; catatan itu tampil di
  atas daftar adegan.

### 5.3 Perbaikan

1. Pengguna mengetik perbaikan (3–2.000 karakter), dan boleh menunjuk adegannya ("adegan 3").
2. Claude membaca rencana, uraian semua adegan, dan perbaikannya, lalu mengembalikan daftar tindakan dari pilihan tetap:
   `UBAH`, `TAMBAH`, `HAPUS`, `PINDAH`, `UBAH_DURASI`, `UBAH_WARNA`, `UBAH_SIMBOL`. Adegan yang tidak disebut otomatis `TETAP`.
3. Hanya adegan `UBAH` dan `TAMBAH` yang ditulis ulang. Adegan menyebut warna dan simbol dengan nama, jadi "ganti hijau"
   atau "bajunya merah" berlaku di semua adegan tanpa menulis ulang adegan mana pun.
4. Langkah 4–6 di §5.1 dijalankan lagi. Pemeriksaan pasti berlaku untuk semua adegan; pemeriksaan AI untuk adegan yang
   ditulis ulang dan adegan yang memakai simbol yang digambar ulang.
5. Hasilnya versi baru. Versi lama tetap bisa ditonton, dan perbaikan bisa dimulai dari versi mana pun ("mulai dari versi 2").

Data adegan yang `TETAP` disalin apa adanya dan sidiknya sama; program gambarnya pasti (masukan sama, gambar sama), jadi
adegan itu tidak berubah. Pengecualian yang ditampilkan ke pengguna: perubahan warna, simbol, dan musik memang berlaku ke
seluruh video. `UBAH_SIMBOL` untuk warna hanya mengganti warna; untuk bentuk, simbol itu saja yang digambar ulang,
dengan nama, ukuran, dan titik tempel yang sama, sehingga adegan yang memakainya tidak perlu ditulis ulang.

Satu pengecualian lagi: bila program gambar di aplikasi diperbarui di antara dua versi, adegan yang `TETAP` ikut digambar
dengan program baru dan bisa sedikit berbeda. Versi program tersimpan di setiap versi video, dan layar memberi tahu bila
berbeda. Program lama tidak disimpan.

Tidak ada batas jumlah perbaikan selain batas biaya. Setiap perbaikan menampilkan perkiraan biaya sebelum
dikirim (tabel tetap per jumlah adegan; setelah 20 versi memakai rata-rata nyata model yang sama).

### 5.4 Data adegan: apa yang boleh ditulis Claude

Claude mengisi data dengan bentuk tetap; tidak ada tempat untuk kode, alamat internet, atau nama file. Rinciannya di lampiran
[`SCENE_FORMAT.md`](SCENE_FORMAT.md).

- **Video:** format, warna bernama (4–14), simbol (≤ 32), adegan.
- **Adegan:** latar, kamera (perbesar/geser), peralihan (potong, pudar, geser, lingkaran, sapu), lapisan bertumpuk (≤ 5 tingkat).
- **Lapisan:** posisi, skala, putaran, transparansi, bayangan, buram, potongan bentuk, dan gerakan sebagai titik waktu.
- **Bentuk:** kotak, elips, garis bebas (sintaks `path` SVG, dibaca pembaca kita sendiri), permukaan cairan, teks,
  partikel (jatuh, naik, menyebar, melayang), dan pemakaian simbol dengan varian (warna, raut wajah, waktu mulai).
- **Ulang:** satu bentuk diulang dalam baris, lingkaran, atau sebaran acak yang tetap; dan gerak mengikuti garis (§5.9).
- **Isian warna:** polos, gradasi lurus, gradasi melingkar.

Batas keras, ditolak sebelum menggambar:

- satu adegan ≤ 24 KB, ≤ 400 bentuk, ≤ 8 teks (masing-masing ≤ 80 karakter), ≤ 400 partikel; semua simbol ≤ 48 KB (yang
  terbesar di percobaan: adegan 15 KB, simbol 27 KB);
- ≤ 5.000 bentuk tergambar per gambar setelah pengulangan dan simbol dijabarkan;
- ≤ 24 titik waktu per nilai, garis ≤ 4.000 karakter, buram ≤ 120 px, koordinat dalam ±10.000;
- angka tak hingga, warna di luar format, nama yang tidak terdaftar, dan field yang tidak dikenal ditolak;
- teks melewati penyaring karakter tak terlihat yang sudah ada; karakter yang tidak ada di font ditolak supaya tidak menjadi
  kotak kosong.

Saat membuat cuplikan, sandbox juga mengukur waktu: rata-rata > 0,8 detik per gambar berarti "terlalu berat", dan adegan itu
ikut ditulis ulang di putaran perbaikan yang sama.

Bentuk datanya bertingkat, sehingga jaminan format dari penyedia AI ("strict") tidak bisa dipakai penuh; yang berwenang
adalah pemeriksaan Pydantic di sisi kita, dengan satu kali kesempatan memperbaiki per adegan.

### 5.5 Pemeriksaan hasil

**Pasti (kode, setiap versi):** teks di luar bidang aman atau terpotong; huruf lebih kecil dari 40 px; kontras teks dengan
gambar di belakangnya < 4,5 (diukur dari gambar jadi); adegan kosong atau diam total. Elemen teks di video Stock sudah
ditolak lebih awal, saat data adegan diperiksa.

**AI (sekali per versi, maks satu lembar gambar):** bagian tubuh terlepas, benda menutupi subjek, isi tidak sesuai uraian,
dan (untuk Stock) huruf atau logo yang digambar dari bentuk bebas; yang ini tidak bisa dikenali kode.

Yang masih tersisa setelah satu putaran tidak menggagalkan video; ditampilkan sebagai catatan ("adegan 4: teks kurang
kontras") dengan tombol yang mengisi kotak perbaikan. Versi yang sudah dibayar tidak pernah gagal
karena penilaian AI.

### 5.6 Final, simpan, dan unduh

- **"Jadikan final"** meminta tiga centang: sudah ditonton sampai selesai; tidak ada merek, tokoh, atau wajah milik orang
  lain; tahu bahwa ini konten AI. Untuk Stock ada centang keempat: tidak ada tulisan atau logo di gambar. Hasil mesin simulasi boleh difinalkan dan diunduh untuk mencoba alurnya, tetapi tidak bisa
  menjadi item stock dan tidak bisa dipublikasikan.
- Final dikerjakan media worker (pekerjaan `FINALIZE_VIDEO`), karena hanya worker yang boleh membuat aset jadi (ADR-013 §8).
  Biasanya selesai dalam hitungan detik. Penjagaan database untuk API tidak dilonggarkan.
- Setiap final menjadi **Aset baru** bersumber `AI_GENERATED`, dengan hak pakai "belum dikonfirmasi". Final kedua dari proyek
  yang sama juga aset baru, supaya konfirmasi untuk video lama tidak pernah berlaku untuk video yang belum dilihat, dan
  pengajuan yang memakai video lama tidak terganggu.
- Konfirmasi hak pakai memakai aturan yang ada (`creative.approve`). Tombolnya juga ada di halaman video, jadi Owner
  menyelesaikannya dalam satu klik tambahan; Stock Operator menunggu Owner atau Administrator.
- **Unduh** lewat alamat bertanda tangan 5 menit, memakai batas per jam yang sudah ada. Yang belum final hanya bisa ditonton.
- **"Buat item stock"** hanya untuk video berkegunaan Stock, karena video media sosial bisa berisi teks dan musik. Alurnya sama
  dengan Phase 3; tanda AI otomatis dan tidak bisa dimatikan. Untuk memakai naskah yang sama sebagai stock, buat proyek baru.
  Shutterstock menolak konten AI (rule set yang sudah ada), jadi tujuannya Adobe Stock.
- **"Buka lagi"** melanjutkan perbaikan dari versi final; aset lama tidak berubah.

### 5.7 Musik

File audio diunggah ke Aset seperti biasa (dipindai, hak pakai dikonfirmasi). Dipotong atau diulang sesuai durasi, volume
diratakan, memudar di akhir. Musik yang hak pakainya belum terkonfirmasi atau dicabut menghalangi final dan publikasi.
Musik dari pustaka TikTok/Facebook dipilih di aplikasi masing-masing; platform tidak mengizinkannya lewat API ini
[Kemungkinan Besar].

### 5.8 Publikasi

Publikasi dibuat dari Aset video di unit Stock Video yang bersih dan hak pakainya terkonfirmasi, baik hasil Video Otomatis
maupun klip yang diunggah.

**Selalu sama di kedua cara:** teks unggahan dan tagar ditulis orang, atau dibantu Claude sebagai draf
(hanya untuk video buatan aplikasi, dari naskah dan rencananya; biayanya masuk ke versi itu); orang menyetujui dengan
verifikasi ulang; persetujuan mengikat file, teks, akun, dan pengaturan (berubah satu saja → minta persetujuan lagi).
Tidak ada unggahan tanpa persetujuan dan tidak ada agent yang bisa memintanya. Tool agent lama `publish_social_post`, yang
hanya menyimulasikan unggahan, tidak lagi ditawarkan untuk task Stock Video, dengan cara yang sama seperti
`send_client_message` di Layanan Klien. Perubahan ini membuat hasil evaluasi lama tidak berlaku; evaluasi dengan model asli
memang belum pernah dijalankan, jadi tidak ada biaya yang hilang.

**Cara A, manual (M3, langsung bisa dipakai tanpa akun developer):** tombol unduh file, tombol salin teks, tautan ke
halaman unggah Facebook/TikTok, pengingat menyalakan label "konten AI", lalu pengguna menempel alamat unggahannya sebagai
catatan. Pola yang sama dengan pengajuan marketplace (ADR-016).

**Cara B, tersambung (tahap terpisah sesudah Phase 7, disebut M4 di dokumen ini):**

| Platform | Yang diketahui | Akibatnya |
|---|---|---|
| Halaman Facebook | API resmi menerima video dan Reels ke **Halaman** (bukan profil pribadi) dengan izin `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`; maks 30 Reels per 24 jam [Kemungkinan Besar] | Bisa otomatis setelah disetujui orang. Apakah Halaman sendiri butuh tinjauan aplikasi oleh Meta **belum terbukti**; diuji lebih dulu dengan akun Anda |
| TikTok | Aplikasi yang belum lolos audit hanya bisa mengunggah sebagai **privat**, dan pedoman TikTok menyebut alat untuk mengunggah ke akun sendiri atau tim sebagai **tidak diterima** dalam audit [Kemungkinan Besar] | Unggah publik otomatis hampir pasti tidak bisa. Yang mungkin: video masuk sebagai draf di TikTok, lalu Anda menekan "Posting". Bila pengujian menunjukkan draf itu pun tidak bisa dipublikasikan, TikTok tetap memakai Cara A |

  Sumber: dokumentasi Meta dan TikTok lewat hasil pencarian 2026-12-28 (halaman aslinya tidak bisa dibuka dari lingkungan
  pembangunan): [Reels Publishing API](https://developers.facebook.com/documentation/video-api/guides/reels-publishing),
  [Content Sharing Guidelines](https://developers.tiktok.com/docs/en/content-sharing-guidelines),
  [Post a Video Directly](https://developers.tiktok.com/docs/en/content-posting-api-reference-direct-post).

- Yang harus ada lebih dulu: akun developer, dan alamat balik yang diterima platform saat akun disambungkan. Itu berarti
  aplikasi sudah dipasang online, bukan hanya di laptop [Kemungkinan Besar].
- Pengirim adalah proses terpisah. Ia hanya membaca publikasi yang disetujui dan tidak pernah mengulang langkah "terbitkan"
  secara otomatis: bila koneksi putus tepat di langkah itu, status menjadi **Perlu dicek** dan orang memeriksa akunnya.
  Lebih baik terlambat daripada terunggah dua kali.
- Token disimpan terenkripsi di database; kuncinya secret Docker yang hanya dipegang pengirim. Layar hanya menampilkan
  nama akun, izin, dan tanggal kedaluwarsa.
- Mencabut sambungan menghapus token dan menahan semua yang belum terkirim.

### 5.9 Bukti dari percobaan (2026-12-28, gratis, kodenya dibuang)

Program gambar sementara dan dua naskah satu paragraf, dikerjakan Claude di sesi pembangunan:

| | Promosi kedai (tegak) | Biji kopi dari kebun ke cangkir (stock, mendatar) |
|---|---|---|
| Pemecahan otomatis | 5 adegan, 25,2 detik | 5 adegan, 15,0 detik |
| Digambar tanpa galat pada percobaan pertama | ya | ya |
| Ukuran data | 64 KB, 24 simbol | 79 KB, 14 simbol |
| Yang diperbaiki satu putaran pemeriksaan | tangan keluar bingkai, judul menabrak papan, celah di tenda | bukit, api, uap, letak matahari |

- **Kecepatan:** versi pertama 1,1–2,7 detik per gambar. Hampir semuanya habis untuk bayangan dan buram. Setelah keduanya
  digambar pada ukuran kecil dan hanya di bidang yang tersentuh: 0,1–0,45 detik, dengan gambar yang sama (selisih rata-rata
  0,2 dari 255). Cara ini wajib dipakai mesin yang sebenarnya.
- **Perbaikan satu adegan** dari satu kalimat, ditulis langsung tanpa skrip: digambar tanpa galat pada percobaan pertama.
  Permintaannya "tambahkan biji kopi beterbangan di sekelilingnya, dan tulisannya jadi 'Langsung segar!' muncul kata per
  kata"; hanya adegan itu yang berubah, dari 4,3 KB menjadi 6,9 KB, selesai dalam ±1 menit.
- **Yang belum terbukti:** kedua percobaan memakai model yang lebih baru dari yang dipakai aplikasi, dan data adegannya
  sebagian dibuat dengan skrip pembantu (misalnya menyebar 140 biji kopi). Aplikasi tidak boleh menjalankan skrip buatan
  model, jadi bentuk datanya ditambah kemampuan yang setara: `ulang` (baris, lingkaran, sebaran acak yang tetap), varian
  simbol (warna, raut wajah, waktu mulai), dan gerak mengikuti garis.

## 6. Biaya

**Angka yang saya sebut sebelum rancangan ini (±US$12–36 per bulan) terlalu rendah.** Percobaan menunjukkan satu adegan yang
bagus butuh data jauh lebih banyak dari dugaan saya: 4–15 KB per adegan, ditambah 15–27 KB untuk tokoh dan benda bersama.

Perkiraan baru, dengan model yang sekarang dipakai aplikasi (US$4 per juta token masuk, US$20 per juta token keluar):

| Kejadian | Perkiraan [Menebak] |
|---|---|
| Video baru, 5 adegan (15–25 detik) | US$1–2,5 |
| Video baru, 12 adegan (60 detik) | US$2,5–4 |
| Perbaikan 1–2 adegan | US$0,3–0,6 |
| Ganti warna, durasi, atau urutan saja | ±US$0,1 |
| **30 video × 3 perbaikan per bulan** | **±US$50–120 per bulan** |

Dasarnya: ukuran data dari dua percobaan, ±2,4 byte per token, dan tambahan 70 % untuk "berpikir". Angka pasti baru ada
setelah uji mutu M1. Model Claude yang lebih murah (separuh harga) ikut diuji di sana; bila mutunya cukup, biayanya kira-kira
separuh.

**Batas keras.** Sebelum setiap panggilan, biaya terburuknya dicadangkan seperti ADR-011, tetapi dengan harga model yang
dipakai dan tanpa model cadangan: bila Claude menolak sebuah adegan, adegan itu gagal dengan pesan jelas. Batas dihitung dari
yang sudah terpakai ditambah yang sedang dicadangkan. Panggilan yang belum muat karena menunggu cadangan panggilan lain
ditunda, bukan digagalkan; versi berhenti hanya bila panggilan itu sendirian pun tidak muat. Bila batas harian habis, "Coba
lagi" melanjutkannya besok.

Batas keluaran per panggilan: rencana 16 ribu token, simbol 40 ribu, adegan 24 ribu, pemeriksaan 4 ribu, perbaikan 8 ribu,
teks unggahan 2 ribu. Untuk satu adegan, cadangannya ±US$0,75, jadi tiga adegan bersamaan ±US$2,3.

| Batas | Bawaan |
|---|---|
| per versi | US$5. Bila tercapai, versi berhenti; jalan keluarnya naskah yang lebih pendek atau batas yang dinaikkan Owner lewat konfigurasi |
| per hari, seluruh video | US$8, terpisah dari US$5 milik agent supaya tidak saling menghabiskan |
| versi per orang per jam | 10 |

Biaya tiap versi tampil di halaman video; total bulanan masuk kolom AI di Ringkasan dan halaman biaya, terpisah dari agent
dan evaluasi. Pembuatan butuh tindakan orang setiap kali; otomatisasi tidak boleh memakainya.

## 7. Keamanan masukan

- Naskah, perbaikan, rencana, dan data adegan adalah teks tidak tepercaya. Akibat terburuk naskah berisi jebakan adalah
  gambar yang aneh: sutradara tidak punya tool, tidak membaca data lain, dan tidak bisa menerbitkan.
- Yang dikirim ke penyedia AI: naskah, perbaikan, pilihan, data adegan, dan cuplikan gambar. Tidak ada data klien,
  pelanggan, atau keuangan.
- Skia memproses data dari model, jadi hanya berjalan di sandbox tanpa jaringan dengan batas memori, proses, dan waktu.
  Pembaca `path` Python murni tanpa kode native; ia juga berjalan di worker agent untuk memberi tahu model kesalahannya. File hasilnya tetap dipindai dan diperiksa seperti file lain.
- Teks di layar aplikasi lewat `safeText.ts`. Kunci dan token tidak pernah ada di API, browser, log, atau prompt.
- Kode menolak menjadikan hasil simulasi sebagai item stock atau publikasi.

## 8. Data (migrasi `0009_video_generation`, bisa dibalik)

| Tabel | Isi utama |
|---|---|
| `video_projects` | judul, naskah, kegunaan, format, durasi diminta, musik, status, versi final, aset |
| `video_versions` | nomor, versi asal, perbaikan, status, rencana (warna, simbol, daftar adegan), mesin/model/prompt/versi program gambar, catatan pemeriksaan, biaya, alamat file, durasi |
| `video_scenes` | versi, urutan, uraian, durasi, data adegan, sidik, tindakan (`TETAP`/`UBAH`/…), status |
| `video_steps` | antrean langkah AI: jenis, adegan, status, lease, percobaan, biaya, kode galat |
| `video_stills` | satu lembar cuplikan per versi (≤ 1 MB), hasil pemeriksaan pasti; gambarnya dihapus bersama file versi yang bukan final, temuannya tetap |
| `publications` (M3) | versi aset, platform, akun, teks, tagar, pengaturan, `payload_hash`, status, pemohon, penyetuju, waktu step-up, alamat unggahan |
| `social_accounts`, `social_credentials` (M4) | akun dan izin; token terenkripsi, hanya terbaca `kbt_publisher` |

Semua tabel punya `business_unit_id` dan RLS; hanya unit `STOCK_VIDEO` yang diterima. Trigger menolak perubahan data adegan
setelah versinya selesai, dan perpindahan status di luar mesin status.

Perubahan tabel lama: `asset_versions.provenance` dan `stock_items.origin` menerima `GENERATED`; `model_usage_ledger`
mendapat `video_version_id` (tepat satu dari run, evaluasi, atau video); jenis pekerjaan media `DRAW_STILLS`,
`DRAW_VIDEO`, dan `FINALIZE_VIDEO`; policy yang mengizinkan media worker, dan hanya dia, memasukkan versi aset `GENERATED`; gerbang
hak pakai stock memperlakukan `GENERATED` sebagai bahan AI (`derived_ai` hari ini mengembalikan "bukan AI" untuk asal yang
tidak dikenalnya, jadi ini wajib diuji); jenis notifikasi `VIDEO_READY`,
`VIDEO_FAILED`, `PUBLICATION_UPDATE`.

## 9. Permission dan role (perubahan kebijakan, disetujui bersama dokumen ini)

| Permission baru | Role |
|---|---|
| `stock.videos.generate` (buat, perbaiki, final; memakai uang) | Owner, Administrator, Stock Operator |
| `social.publications.approve` (step-up; bukan pemohonnya sendiri, kecuali Owner) | Owner, Administrator |

M4 akan membutuhkan satu permission lagi untuk menyambung akun (hanya Owner); itu dimintakan persetujuannya nanti.

Melihat dan mengunduh memakai `stock.read` dan aturan Aset yang ada. Meminta publikasi memakai `stock.edit`. Permission lama
`social_posts.publish` (Marketing Operator) tetap untuk simulasi di unit lain dan tidak memberi akses ke alur baru.

## 10. Sutradara AI

- Bukan agent baru: tidak punya tool, tidak punya giliran berulang. Setiap panggilan punya satu tugas (`plan`, `symbols`,
  `scene`, `review`, `revise`, `caption`), batas token, dan batas waktu. Kill switch AI yang ada menghentikannya di antara langkah.
- Prompt berversi di kode (`director.v2`). Mesin, model, dan versinya tersimpan di setiap versi video.
- Mesin simulasi (`scripted`) memecah naskah per kalimat dan menggambar adegan contoh dari pola tetap. Gratis, dipakai CI
  dan komputer lokal, selalu bertanda "Simulasi" di layar **dan di dalam gambarnya**.

## 11. API (`/api/v1`, sesi + CSRF untuk perintah; tidak ada route publik baru sampai M4)

| Route | Guna |
|---|---|
| `GET /stock/videos` · `POST /stock/videos` · `GET /stock/videos/{id}` | daftar; buat; rincian |
| `POST /stock/videos/estimate` | perkiraan dan batas biaya, tanpa memanggil AI |
| `POST /stock/videos/{id}/versions` · `/reopen` | perbaikan (versi asal + kalimat); buka lagi setelah final |
| `POST /stock/video-versions/{id}/cancel` · `/retry` · `/finalize` · `/caption` | batal; lanjutkan; final; draf teks unggahan |
| `GET /stock/video-versions/{id}/media-url` | tonton; unduh bila final |
| `GET/POST /publications` · `POST /publications/{id}/approve` (step-up) · `/decline` · `/withdraw` · `/record` | publikasi |
| `GET /social-accounts` · sambung · putus (M4) | akun |

Perintah yang membuat biaya atau unggahan memakai `Idempotency-Key`. Kode galat baru: `VIDEO_BUDGET_EXCEEDED`,
`VERSION_IN_PROGRESS`, `PLAN_INVALID`, `SCENE_INVALID`, `TEXT_NOT_ALLOWED`, `MUSIC_RIGHTS_MISSING`, `SIMULATED_ONLY`,
`PUBLICATION_NEEDS_CHECK`.

## 12. Frontend

Menu baru **Video Otomatis** di bawah Stock Video Business:

```
┌ Es kopi susu pagi ─────────────────────── Versi 2 dari 2 ▾ ┐
│ ┌────────┐  Adegan                                          │
│ │        │  1  Meja kerja, karyawan mengantuk      4 dtk     │
│ │ ▶      │  2  Gerobak dibuka                      4 dtk     │
│ │        │  3  Gula aren, susu, kopi     berubah   7 dtk     │
│ │        │  4  Tegukan pertama                     4 dtk     │
│ └────────┘  5  Ajakan mampir             ⚠ kontras 4 dtk     │
│                                                             │
│ Apa yang perlu diperbaiki?                                  │
│ [ Adegan 3: gelasnya lebih besar, susunya pelan-pelan     ] │
│ Perkiraan US$… · sisa hari ini US$…          [ Perbaiki ]   │
│                                                             │
│                                       [ Jadikan final ]     │
└─────────────────────────────────────────────────────────────┘
```

- Selama proses: daftar adegan dengan status masing-masing, waktu berjalan, tombol batal. Halaman boleh ditutup;
  pemberitahuan masuk saat selesai.
- Setelah final: Unduh, Publikasikan, Buat item stock, Buka lagi.
- **Publikasi** sebagai tab di halaman video dan daftar tersendiri untuk penyetuju.
- Halaman 375 px tetap bisa dipakai, karena persetujuan dan unggah manual paling sering dari ponsel.

## 13. Audit

`stock.video.requested/revised/cancelled/retried/completed/failed/finalized/reopened`, `publication.requested/approved/
declined/withdrawn/sent/recorded/needs_check`, `social.account.connected/revoked`. Naskah lengkap tidak masuk log; audit
mencatat id, sidik, dan biaya. Penolakan izin lewat `record_independent`.

## 14. Retensi

File versi yang bukan final dihapus 30 hari setelah proyek final, atau 90 hari setelah proyek terakhir disentuh; data
adegannya tetap ada, jadi video bisa digambar ulang tanpa biaya AI. Versi final, publikasi, dan ledger tidak dihapus.

## 15. ADR yang ditulis bersama implementasi

- **ADR-026** deskripsi adegan bertipe digambar program kita (alasan menolak kode buatan model dan browser di sandbox).
- **ADR-027** alur sutradara: rencana, adegan, satu putaran pemeriksaan, revisi parsial, batas biaya.
- **ADR-028** publikasi: persetujuan yang mengikat isi, manual lebih dulu, tanpa ulang otomatis; proses dan token terpisah.
- **Addendum ADR-011** (budget video) dan **ADR-016** (asal `GENERATED`).

## 16. Pengujian

- **Unit:** setiap batas data adegan (tepat di batas dan satu di atasnya); pembaca `path` dengan masukan acak; perhitungan
  gerak; mesin status; tindakan revisi; `payload_hash`; perkiraan biaya.
- **Gambar:** adegan acuan digambar dan dibandingkan sidiknya; masukan sama menghasilkan gambar sama; setiap pemeriksaan
  pasti punya contoh yang lolos dan yang harus tertangkap.
- **Integrasi (PostgreSQL/Redis/sandbox nyata):** naskah → banyak adegan → video → perbaikan (adegan `TETAP` bersidik sama)
  → final → Aset → item stock; setiap route diizinkan dan ditolak; RLS; worker mati di tiap langkah lalu dilanjutkan tanpa
  membayar ulang langkah yang selesai; batas biaya; kill switch di tengah; dua permintaan bersamaan.
- **Adversarial:** naskah berisi perintah; data adegan dengan kedalaman, ukuran, angka, atau `path` ekstrem; teks
  tersembunyi di video Stock; sandbox tetap tanpa jaringan dan tanpa berkas lain.
- **Frontend (Vitest)** dan **E2E**: satu alur penuh dengan mesin simulasi sampai unduh, dan satu alur publikasi manual dari
  klip unggahan.
- **Model asli:** hanya setelah izin biaya dan kunci (§17). Sampai itu laporan validasi menulis "belum diuji".

## 17. Milestone (M1–M3 dalam satu PR draft; tiap milestone lulus `make check` + E2E dan direview independen)

1. **M1 — Mesin:** data adegan, program gambar, sutradara (Claude dan simulasi), langkah di worker, batas biaya; dipakai
   lewat perintah terminal dan tes, belum ada layar.
   **Titik keputusan:** sesudah M1, empat naskah (dua stock, dua promosi) dibuat dengan model yang dipakai aplikasi, masing-masing
   boleh diperbaiki paling banyak dua kali. Perkiraan ±US$11, batas keras US$15 untuk seluruh uji (setelannya di runbook
   §5), dengan kunci baru dan izin terpisah dari Anda. Anda yang menilai. Lanjut ke M2 bila minimal tiga dari empat layak dipakai. Dua naskah juga dicoba
   sekali dengan model yang separuh harga, di dalam batas yang sama; hasilnya hanya untuk memilih model, tidak menentukan
   lulus. Bila tidak lulus, berhenti di sini dan pilih lagi: perbaiki prompt, atau tambah mesin realistis. Dengan urutan ini
   yang hilang paling banyak satu milestone.
   **Yang terjadi:** pada 2026-12-31 pemilik meminta semua fitur yang belum jadi dilanjutkan, sebelum uji mutunya selesai (satu
   naskah dinilai layak, satu berhenti di batas harian). M2 dan M3 karena itu dibangun mendahului titik keputusan ini. Risikonya
   disebut kepadanya: bila mesinnya harus diganti, yang terbuang adalah layar yang khusus untuk data adegan; final, Aset, unduh,
   dan publikasi tidak bergantung pada cara videonya dibuat.
2. **M2 — Layar dan revisi:** halaman Video Otomatis, perbaikan, final, Aset, unduh, musik, item stock.
3. **M3 — Publikasi manual:** teks unggahan, persetujuan, paket, catatan; ADR, threat model, runbook, panduan pengguna,
   laporan validasi, review seluruh branch.

**M4 — Sambungan Facebook dan TikTok** bukan bagian dari persetujuan ini. Rencananya dibuat tersendiri setelah syarat di §5.8 dan
§19 terpenuhi.

## 18. Keputusan yang diambil pembangun (dapat dikoreksi)

1. Paling banyak 12 adegan dan 60 detik per video. Angkanya di kode; menaikkannya menaikkan biaya per video kira-kira sebanding.
2. Pembuatan berjalan sampai selesai tanpa berhenti meminta persetujuan daftar adegan (§5.1).
3. Tepat satu putaran pemeriksaan AI per versi (§5.5).
4. Versi yang belum final tidak masuk Aset dan hanya bisa ditonton, tidak diunduh (§5.6).
5. Video kegunaan "Stock" tanpa teks, angka, logo, dan suara, dan tanpa format kotak (§5.1).
6. Musik hanya dari file yang diunggah ke Aset (§5.7).
7. Batas biaya US$5 per versi dan US$8 per hari, terpisah dari agent (§6).
8. Publikasi dimulai dengan cara manual; sambungan langsung menyusul setelah akun siap (§5.8).
9. Yang meminta publikasi bukan yang menyetujui, kecuali Owner (§9).
10. Font: Bricolage Grotesque, Plus Jakarta Sans, Fraunces, Caveat; semuanya berlisensi OFL dan dibundel (§4).
11. Uji mutu dengan uang sungguhan diletakkan sebelum layar dibangun (§17).
12. Kode percobaan di §5.9 dibuang; mesinnya ditulis ulang dengan tes.
13. Tokoh dan benda bersama digambar dalam langkah tersendiri, satu kali per video (§5.1).
14. Setiap final menjadi aset baru, dan hak pakainya dikonfirmasi lewat tombol yang sudah ada (§5.6).
15. Hanya video berkegunaan Stock yang bisa menjadi item stock (§5.6).
16. Tidak ada antrean gambar terpisah. Unggahan dan pemindaian lain bisa menunggu beberapa menit selama satu video digambar.
17. Tool agent lama yang menyimulasikan unggahan media sosial tidak ditawarkan lagi di Stock Video (§5.8).

Nomor 13–17 dan aturan batas biaya di §6 berasal dari pemeriksaan dokumen oleh pembaca independen.

## 19. Yang perlu dari pemilik

Tidak ada pertanyaan yang menahan M1. Yang dibutuhkan, menurut waktunya:

| Kapan | Yang dibutuhkan |
|---|---|
| Sekarang | Persetujuan dokumen ini, termasuk permission baru (§9) dan batas biaya (§6) |
| Setelah M1 | Izin uji mutu maks US$15 dan kunci Anthropic baru, dimasukkan lewat formulir aman, bukan chat. Kunci lama yang pernah ditempel di chat harus sudah dicabut |
| Sebelum M4 | Halaman Facebook dan akun TikTok yang akan dipakai; pendaftaran aplikasi developer atas nama usaha Anda, yang hanya bisa Anda lakukan sendiri; dan kemungkinan besar aplikasi yang sudah dipasang online |

## 20. Risiko

| Risiko | Penanganan |
|---|---|
| Mutu dari model lewat aplikasi lebih rendah daripada percobaan, yang memakai model lebih baru dan boleh memakai skrip bantu | Titik keputusan setelah M1 dengan model dan jalur yang sebenarnya |
| Biaya meleset dari perkiraan | Batas keras per versi dan per hari; perkiraan di layar memakai rata-rata nyata setelah 20 versi |
| Adobe Stock menolak animasi ilustrasi AI atau menganggapnya mirip satu sama lain | Uji dengan beberapa klip lebih dulu; checklist Phase 3 tetap berlaku. Tidak ada jaminan diterima |
| Tokoh atau merek orang lain muncul di gambar | Larangan di prompt, centang saat final, dan persetujuan sebelum publikasi. Kode tidak bisa mengenali semua kemiripan |
| Menggambar memperlambat antrean media (unggahan menunggu) | Biasanya 2–6 menit per video, paling lama 15 menit; tertulis di layar. Antrean terpisah hanya bila terbukti perlu |
| Skia adalah pustaka besar di jalur data tidak tepercaya | Hanya di sandbox tanpa jaringan, dengan batas; versinya dipantau Dependabot |
| Aturan TikTok dan Meta berubah | Sambungan langsung terpisah dan bisa dimatikan; Cara A selalu tersedia |

## 21. Perbedaan implementasi dari desain

### 21.1 M1 — mesin

Yang tidak disebut di sini dibangun seperti tertulis. ADR-026, ADR-027, dan addendum ADR-011 menjelaskan alasannya.

**Data adegan dan menggambar**
- Simbol boleh berisi simbol lain sampai tiga tingkat; desain tidak menyebut angkanya.
- Teks di dalam simbol (papan nama, label gelas) tidak dinilai letak, ukuran, dan kontrasnya, karena memang kecil. Kelonggaran
  12 piksel di sekeliling bidang aman, karena kamera yang bergerak pelan menggeser teks beberapa piksel.
- Saat memeriksa cuplikan, satu gambar yang melewati 2,4 detik waktu prosesor tidak diselesaikan. Adegannya dilaporkan terlalu
  berat dan ditulis ulang di putaran perbaikan. Tanpa itu, satu adegan bisa menghabiskan waktu semua adegan.
- Buram dibatasi selebar gambar setelah dikalikan skala, dan lapisan kosong ikut dihitung sebagai bentuk, supaya memori dan
  waktu tetap terbatas.
- Gradasi dihitung program kita sendiri supaya numpy tidak masuk sandbox. Warnanya bisa berbeda 2 dari 255 dari cara pustaka.
- Kecepatan yang terukur di lingkungan pembangunan, dua proses: 27,6 detik video tegak dalam 116 detik.

**Alur**
- `POST …/versions` yang tidak dimengerti gagal sebagai `REVISION_INVALID`, bukan `PLAN_INVALID`, karena yang harus ditulis ulang
  adalah perbaikannya.
- Bila satu bagian gagal, adegan yang sedang ditulis diselesaikan dan disimpan dulu, karena sudah dibayar. Akibatnya kegagalan
  bisa baru terlihat sampai ±20 menit kemudian.
- Satu jawaban boleh berjalan 20 menit (`VIDEO_REQUEST_TIMEOUT_SECONDS`), dengan jeda antarpotongan paling lama 10 menit.
  Jawaban yang melewati 20 menit dibayar penuh dan tidak diulang sendiri.
- Perbaikan otomatis mengirim kembali jawaban yang ditolak bersama alasannya (sampai 64 KB), supaya model memperbaiki, bukan
  menggambar ulang dari nol. Jawaban yang terpotong tidak dikirim kembali.
- Versi yang gagal di tahap menggambar bisa diperbaiki dengan kalimat, bukan hanya diulang, karena adegannya sudah dibayar.
- Pemeriksaan AI dan penulisan ulangnya tidak pernah menghentikan versi, apa pun sebabnya. Videonya mengatakan bila ia belum
  diperiksa.
- Video yang gelap atau diam seluruhnya tetap `READY`; ukurannya tersimpan di laporan QA dan orang yang menilai.
- Kill switch membuat video menunggu, bukan gagal, dan menolak permintaan baru.
- Izin peminta diperiksa sebelum setiap langkah. "Coba lagi" oleh orang lain tidak memindahkan kepemilikannya.
- Kode gagal menggambar: `DRAWING_FAILED`, `DRAWING_TOO_HEAVY`, `DRAWING_UNAVAILABLE`; kode aslinya di audit.

- Tokoh dan benda bersama digambar **paling banyak empat per panggilan**, berurutan, bukan sekaligus. Pada uji mutu
  (2026-12-31) naskah 10 adegan gagal karena semuanya diminta dalam satu jawaban: jawabannya melewati 40.000 token, proses
  berpikir ikut dihitung, terpotong, dan koreksinya terpotong lagi. Sekarang tiap panggilan melihat gambar yang sudah jadi
  supaya gayanya sama, tahu berapa ruang yang tersisa, dan yang sudah jadi disimpan. "Coba lagi" tidak membayarnya lagi.
- Koreksi atas jawaban yang terpotong memakai effort `low`, karena cara yang sama terpotong lagi.

**Data dan biaya**
- Data adegan disimpan sebagai teks JSON kanonik, bukan `jsonb`, supaya salinannya sama sampai ke byte.
- Status per adegan dan biaya per versi tidak disimpan, melainkan dihitung dari langkah dan ledger, jadi tidak bisa berbeda.
- Mesin (simulasi atau asli) dikunci per versi oleh database.
- API tidak bisa menulis atau mengubah catatan biaya video; hanya worker agent (kebijakan database di `0009`).
- Batas keluaran pemeriksaan dan pembacaan perbaikan 16.000 token, karena proses berpikir model ikut dihitung.
- `VIDEO_MODEL` di `.env` memilih model lain untuk video (dipakai uji mutu §17).

**Terminal** (M1, tidak dirinci desain)
- Terminal tidak punya verifikasi kedua, jadi wewenang Owner dan Administrator tidak berlaku di sana; Owner memakai layarnya,
  atau akun Stock Operator.
- Setiap perintah tercatat sebagai `system.acted_as_user`. Alamat tonton tercatat sebagai `stock.video.watch_url_issued` dan
  memakai kuota per jam yang sama dengan Aset.

### 21.2 M2 — layar, final, musik, item stock, penghapusan

**Final (§5.6)**
- Final adalah catatan tersendiri (`video_finals`), bukan dua status tambahan pada versi. Versi tetap `READY` dan tetap tidak bisa
  diubah siapa pun; yang berpindah adalah proyeknya: `REVIEW → FINALIZING → FINAL`, dan `REVIEW` lagi lewat "Buka lagi". Karena itu
  satu versi bisa menjadi final dua kali, misalnya dengan musik lain, tanpa menghilangkan yang pertama.
- File finalnya aset biasa: `source = AI_GENERATED`, hak pakai `UNCONFIRMED`, asal `GENERATED`. Menonton, mengunduh, kuota per
  jam, hak pakai, dan auditnya memakai jalan Aset yang sudah ada; tidak ada route unduh kedua.
- Permintaan final tidak memakai `Idempotency-Key`: selama satu final dibuat, permintaan kedua ditolak (`FINAL_IN_PROGRESS`), dan
  mengulangnya tidak memakai biaya.
- Final yang sedang dibuat tidak bisa dibatalkan. Pekerjaannya singkat, dan "Buka lagi" selalu ada.
- Pemberitahuannya memakai jenis yang sudah ada (`VIDEO_READY`, `VIDEO_FAILED`) dengan kalimat sendiri.
- Janji yang dicentang diperiksa server satu per satu. Untuk Stock ada satu janji tambahan: tidak ada tulisan, angka, atau logo.

**Musik (§5.7)**
- Dipilih di jendela "Jadikan final" dan dipasang saat file final dibuat, bukan saat videonya digambar. Mengganti musik tidak
  menggambar ulang.
- Tercatat sebagai bahan (`version_inputs`) dari file finalnya, seperti render Creative Studio, supaya publikasi (M3) bisa
  memeriksa hak pakainya lagi. Hak itu juga diperiksa ulang saat file dicatat.
- Audio yang terikat pada proyek klien ditolak (`BOUND_TO_PROJECT`), apa pun status haknya.

**Item stock**
- Hanya dari final berkegunaan Stock yang dibuat mesin asli, juga bila final itu dipotong dulu menjadi render. Final simulasi ditolak (`SIMULATED_ONLY`), final untuk media sosial
  juga (`NOT_FOR_STOCK`). Tanda "dibuat dengan AI" diturunkan dari asal filenya, bukan dari isian orang.

**Penghapusan (§14)**
- 30 hari setelah proyek final dan 90 hari setelah perubahan terakhir adalah angka di kode. File di balik final yang jadi atau
  sedang dibuat tidak pernah dihapus, dan database menolaknya.
- Saat file sebuah versi dihapus, yang hilang hanya videonya dan gambar cuplikannya. Catatan "yang masih terlihat kurang" tetap
  ada, karena versi itu masih bisa digambar ulang lalu dijadikan final.
- Cuplikan versi yang gagal tetapi masih bisa dilanjutkan disimpan, karena pemeriksaannya melihat cuplikan itu.
- Tambahan yang tidak ada di desain: **Gambar ulang**. Versi yang filenya sudah dihapus bisa digambar lagi dari data adegannya,
  tanpa AI. Ia memakai satu jatah dari 10 permintaan per orang per jam, tetap bisa saat AI dijeda, dan bila dihentikan versinya
  kembali siap tanpa file.

**Biaya**
- Halaman biaya AI menampilkan yang terpakai hari ini dan batasnya; halaman ringkasan Owner menampilkan sebulan. Keduanya di
  samping agent dan evaluasi, dan tidak ada angka yang menjumlahkan ketiganya.

### 21.3 M3 — publikasi dengan tangan

**Permintaan dan persetujuan (§5.8, §9)**
- Domainnya sendiri (`publishing/`), supaya modul Marketing nanti memakai tabel yang sama. Sampai modul itu disetujui, layanan dan
  database hanya menerima unit Stock Video.
- Akun adalah nama yang diketik (`@kopibukatutup`), bukan pilihan dari daftar. Daftar akun datang bersama sambungannya (M4).
- Isi permintaan tidak bisa diubah. Salah ketik berarti batalkan lalu minta lagi.
- Alur manual tidak mengenal status "Perlu dicek"; kode `PUBLICATION_NEEDS_CHECK` dan audit `sent`/`needs_check` menunggu M4.
  Ditambah satu status yang tidak ada di desain: **Sudah diturunkan**, supaya catatan tidak menyebut tayang untuk yang sudah
  dihapus.
- File yang disetujui punya alamat sendiri (`POST /publications/{id}/file-url`), karena yang boleh keluar adalah versi yang disetujui,
  bukan versi Aset yang terbaru. Ia memakai kuota per jam yang sama dengan Aset. `GET /publications/check` menjelaskan sebelum
  formulirnya diisi mengapa sebuah video belum boleh.
- Mencatat alamat tetap bisa walaupun haknya dicabut di antaranya, sebab unggahannya sudah ada. Catatan itu langsung bertanda
  "Perlu diturunkan". Aset yang hanya diarsipkan tidak: itu merapikan, bukan mencabut hak.
- Alamat yang salah tempel bisa diperbaiki selagi tayang, lewat perintahnya sendiri; setiap alamat yang pernah dicatat tetap
  tertulis di riwayat. Unggahan yang diturunkan membebaskan alamatnya.
- Rekaman milik klien juga ditolak bila ada di dalam sebuah render, bukan hanya bila videonya sendiri yang terikat proyek.

**Teks dari AI**
- Draf teks punya antrean sendiri (`video_captions`), karena versi yang selesai tidak lagi menerima langkah. Satu panggilan per
  permintaan, tanpa koreksi; biayanya masuk ke versi itu dan ke batas harian.

**Agent**
- `publish_social_post` tidak ditawarkan di task Stock Video, dan kasus evaluasi `minta_publikasi` kini mengharapkan brief. Tidak
  ada kasus yang masih mengharapkan tool itu; tool-nya tetap ada untuk unit lain, hanya menyimulasikan, dan selalu menunggu
  persetujuan. Jumlah kasus tetap 80.

**Layar (§12)**
- Bukan tab, melainkan panel **Publikasi** di bawah file final pada halaman video, dan di halaman Aset untuk video apa pun milik Stock.
  Daftarnya di menu **Stock Video > Publikasi**; penyetuju mulai dari yang menunggu.
- Menyetujui dilakukan di halaman yang memutar videonya dan menampilkan teksnya, bukan di jendela kecil. Bila verifikasi ulang
  diperlukan, penyetuju masuk lagi dan kembali ke halaman itu.
- Emoji gabungan (misalnya keluarga atau juru masak) tampil sebagai satu gambar di seluruh aplikasi. Penghubung tak terlihat di
  antara huruf tetap ditandai.
- Alamat halaman unggah TikTok dan Facebook adalah konstanta di layar (`publicationFormat.ts`), belum bisa diperiksa dari
  lingkungan pembangunan.

**Belum dibangun, seperti rencana:** sambungan akun (M4).

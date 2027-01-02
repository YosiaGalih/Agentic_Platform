# Runbook — Video Otomatis (Phase 7)

- **Lingkup:** membuat, memperbaiki, dan menonton video; langkah AI di worker agent; menggambar di media worker dan sandbox;
  video final, musik, publikasi, dan penghapusan file lama; biaya. Berlaku untuk lokal (Docker Compose). Sehari-hari dipakai lewat menu
  **Stock Video > Video Otomatis**; terminal (§2) untuk uji mutu dan untuk memeriksa saat ada masalah.
- **Terkait:** `docs/phase-7/DESIGN.md`, `docs/phase-7/SCENE_FORMAT.md`, ADR-026, ADR-027, ADR-028, addendum ADR-011,
  `security/THREAT_MODEL_PHASE7.md`, `AGENT_OPERATIONS.md` (kunci, kill switch), `MEDIA_OPERATIONS.md` (sandbox, clamd, spool).

## 1. Yang harus dipahami dulu

- Dengan `make up` videonya **simulasi**: gratis, gambarnya pola tetap, dan setiap gambar bertanda "SIMULASI". Itu untuk mencoba
  alurnya, bukan menilai mutunya.
- Dengan `make up-anthropic` naskahnya dikirim ke penyedia AI dan **setiap video memakai uang** (§5).
- Hasilnya ilustrasi bergerak tanpa suara. Versi yang disukai **dijadikan final** oleh orang (§9): baru saat itu ia masuk Aset,
  bisa diberi musik, dan bisa diunduh. Menjadikan final tidak memakai AI dan tidak memakai biaya.

## 2. Membuat, melihat, memperbaiki dari terminal

Perintahnya dijalankan di kontainer `api`, atas nama orang yang disebut di `--as`. Terminal tidak punya verifikasi kedua, jadi
**wewenang Owner dan Administrator tidak berlaku di sini**; pakai akun Stock Operator (lokal: `stock@kbt.test`).
Akun yang baru diundang ditolak dengan `USER_NOT_ACTIVE` sampai orangnya masuk sekali lewat browser.

Naskah ditulis di sebuah file teks, lalu:

```bash
docker compose exec -T api python -m app.cli video create --as stock@kbt.test --purpose social --format vertical --script-file - < naskah.txt
```

| Isian | Pilihan |
|---|---|
| `--purpose` | `social` (boleh ada teks) atau `stock` (tanpa teks, angka, dan logo) |
| `--format` | `social`: `vertical`, `square`, `landscape`; `stock`: `landscape`, `vertical` |
| `--seconds` | 5-60; dikosongkan berarti mengikuti naskah |
| `--script-file` | file UTF-8, atau `-` untuk masukan standar. 10-6.000 karakter |

Jawabannya satu baris JSON berisi nomor `project` dan `version`. Untuk melihat kemajuan, biaya, daftar adegan, dan alamat tonton
(berlaku 5 menit):

```bash
docker compose exec -T api python -m app.cli video show NOMOR_PROJECT --as stock@kbt.test
```

Alamat tonton **tidak bisa diputar dengan membukanya langsung di browser**: edge memberi setiap berkas tersimpan
`Content-Security-Policy: default-src 'none'; sandbox`, jadi halaman video bawaan browser ditolak memuat videonya sendiri. Itu
disengaja; jangan dilonggarkan. Simpan dulu sebagai berkas, lalu putar berkasnya:

```bash
curl -fsS -o video.mp4 'ALAMAT_TONTON'
```

Perbaikan dimulai dari versi yang sudah siap, atau versi yang semua adegannya sudah ditulis tetapi gagal digambar. `--scene`
boleh dikosongkan bila kalimatnya sudah menyebut adegannya:

```bash
docker compose exec -T api python -m app.cli video revise NOMOR_VERSION --as stock@kbt.test --text "gelasnya lebih besar" --scene 3
```

Menghentikan versi yang sedang dibuat, atau melanjutkan versi yang gagal:

```bash
docker compose exec -T api python -m app.cli video cancel NOMOR_VERSION --as stock@kbt.test
```

```bash
docker compose exec -T api python -m app.cli video retry NOMOR_VERSION --as stock@kbt.test
```

Menjalankan `create` atau `revise` dua kali berarti dua permintaan. Setiap perintah tercatat di audit sebagai
`system.acted_as_user`, dengan nomor permintaan `cli-…` yang sama seperti tindakannya.

## 3. Jalannya satu versi

`QUEUED → PLANNING → DESIGNING → WRITING → STILLS → REVIEWING → DRAWING → READY`

| Status | Siapa yang bekerja | Biasanya |
|---|---|---|
| `PLANNING`, `DESIGNING`, `WRITING`, `REVIEWING` | worker agent, satu panggilan AI per langkah, tiga adegan bersamaan; gambar bersama empat per panggilan, berurutan | simulasi: detik; model asli: ±5-12 menit untuk 5 adegan [Menebak] |
| `STILLS`, `DRAWING` | media worker dan sandbox | ±2 menit untuk 25 detik video, ±4-6 menit untuk 60 detik, paling lama 15 menit |

- Paling banyak satu versi berjalan per video. Unggahan dan render lain menunggu selama satu video digambar.
- Temuan pemeriksaan (`notes`) tidak menggagalkan versi. Orang yang memutuskan.
- **Jeda semua run** di halaman Agents membuat video menunggu di langkahnya dan menolak video baru (`AGENTS_PAUSED`); setelah
  diizinkan kembali, videonya lanjut sendiri. Gambar yang sedang berjalan diselesaikan.

## 4. Bila gagal

Kode ada di `failure_code` hasil `show`, dan di audit `stock.video.failed`.

| Kode | Arti | Tindakan |
|---|---|---|
| `PLAN_INVALID` | dua kali tidak berhasil membagi naskah | `retry`, atau sederhanakan naskah |
| `REVISION_INVALID` | perbaikannya tidak dimengerti | tulis ulang, sebut nomor adegannya |
| `SCENE_INVALID` | dua kali satu bagian (satu adegan atau sekelompok gambar bersama) tidak lolos pemeriksaan | lihat `kind` dan `problems` di log `video_step_given_up`. `ANSWER_CUT`: jawabannya terlalu panjang. `retry` hanya mengulang yang belum jadi; gagal lagi dengan sebab yang sama: jangan diulang, sederhanakan naskah |
| `MODEL_REFUSED` | model menolak isinya | ubah naskah |
| `MODEL_ERROR` | penyedia menolak permintaan | cek `status` di log worker. 401: kunci salah atau dicabut. 400: saldo habis, batas belanja tercapai, atau kuncinya untuk seluruh organisasi; buat kunci dengan **Scope** satu workspace |
| `MODEL_UNAVAILABLE` | penyedia tidak bisa dihubungi, sudah diulang; atau satu jawaban melewati batas waktu (`answer_timeout` di log, tidak diulang sendiri karena dibayar penuh) | tunggu, `retry` |
| `VIDEO_BUDGET_EXCEEDED` | batas satu versi tercapai; yang sudah jadi tersimpan | Owner menaikkan batas versi itu di halaman videonya (§5) |
| `VIDEO_DAILY_BUDGET_EXCEEDED` | batas hari ini tercapai | `retry` besok |
| `REQUESTER_NOT_AUTHORIZED` | peminta kehilangan izin | orang lain membuat video baru |
| `ENGINE_CHANGED` | mesin AI diganti di tengah jalan (simulasi ke asli atau sebaliknya) | buat video baru |
| `DRAWING_TOO_HEAVY` | tidak selesai dalam batas waktu atau memori | `retry` (tanpa biaya AI); bila tetap gagal, `revise` dengan permintaan menyederhanakan adegannya |
| `DRAWING_FAILED` | gambar gagal atau tidak lolos pemeriksaan | lihat `detail` di audit; `retry` tanpa biaya AI, lalu `revise` |
| `DRAWING_UNAVAILABLE` | sandbox, clamd, storage, atau ruang spool tidak tersedia | `MEDIA_OPERATIONS.md` §4, lalu `retry` |
| `WORKER_ERROR` | kesalahan aplikasi, atau worker mati tiga kali di langkah yang sama | cek log worker, lalu `retry` |

`DRAWING_FAILED` menyimpan kode aslinya di audit (`detail`), misalnya `SCENE_FAILED` (program gambar jatuh) atau kode QA.
`SANDBOX_RESULT_INVALID` di sana, atau `sandbox_result_invalid` di log, berarti sandbox melanggar protokol: perlakukan sebagai
kemungkinan disusupi (`INCIDENT_RESPONSE.md`).

**Penolakan perintah** (tidak ada yang dibuat): `USER_NOT_ACTIVE`, `PERMISSION_DENIED`, `VALIDATION_FAILED` (lihat `fields`),
`SCRIPT_UNREADABLE` (bukan UTF-8), `VERSION_IN_PROGRESS`, `VERSION_NOT_READY`, `VERSION_NOT_FAILED`, `VERSION_FINISHED`,
`FINAL_IN_PROGRESS` (tunggu), `VIDEO_IS_FINAL` (buka lagi dulu, §9), `AGENTS_PAUSED`, `RATE_LIMITED` (10 versi per
orang per jam; gambar ulang ikut dihitung).

## 5. Biaya

| Setelan di `.env` | Bawaan | Arti |
|---|---|---|
| `VIDEO_VERSION_BUDGET_USD` | 5.00 | batas satu versi, kecuali versi itu punya batas sendiri |
| `VIDEO_DAILY_BUDGET_USD` | 8.00 | batas semua video satu hari WIB, terpisah dari agent dan evaluasi |
| `VIDEO_MODEL` | kosong | kosong berarti model yang sama dengan agent. Model yang tidak ada di tabel harga dihitung dengan harga tertinggi |
| `VIDEO_REQUEST_TIMEOUT_SECONDS` | 1200 | batas waktu satu jawaban, 60-1800 detik; hanya dipakai worker |

**Satu versi boleh punya batas sendiri.** Bila sebuah versi berhenti dengan `VIDEO_BUDGET_EXCEEDED`, Owner melihat "Naikkan dan
lanjutkan" di halaman videonya: jumlahnya harus di atas yang sudah terpakai dan paling tinggi sama dengan batas harian, dan
aplikasi meminta masuk ulang dengan kode. Versi lain tetap memakai setelan. Siapa menaikkan, kapan, dan berapa tercatat di
`video_version_limits` dan di audit (`stock.video.retried`, `limit_usd`). Batas yang lebih **rendah** dari setelan boleh diberikan
siapa pun yang membuat videonya, di terminal: `--limit-usd` pada `create`, `revise`, dan `retry`. Terminal tidak bisa menaikkan
di atas setelan, karena tidak punya kode kedua.

Video 7-12 adegan diperkirakan US$4,00-7,50 (10 adegan sudah US$3,77 sebelum selesai, 2026-12-31), jadi dengan batas US$5 sebagian
akan berhenti dan menunggu Owner. Menaikkan setelannya adalah keputusan Owner setelah uji mutu selesai.

Yang terpakai hari ini terlihat di menu **Agents** (bagian biaya) dan yang terpakai sebulan di halaman ringkasan Owner, terpisah
dari agent dan evaluasi.

**Api dan worker harus memakai nilai yang sama.** Setelah mengubahnya, jalankan ulang keduanya (`make up-anthropic`). Sebelum
setiap panggilan biaya terburuknya dicadangkan; panggilan yang tidak muat tidak pernah dilakukan. `cost_usd` di hasil `show`
menghitung panggilan yang sedang berjalan sebesar cadangannya.

Mengganti `VIDEO_MODEL` tidak mengganggu video yang sudah jadi. Perbaikan berikutnya memakai model yang baru; setiap versi
menyimpan model dan prompt yang menulisnya.

**Jangan menjalankan ulang worker selama ada video yang sedang ditulis.** Panggilan yang terputus (paling banyak tiga) dibukukan
sebesar cadangannya, dan langkahnya baru diulang setelah sewanya habis, ±21 menit. Tunggu sampai `show` menyebut `READY` atau
`FAILED`, atau batalkan dulu videonya.

### Uji mutu berbayar (DESIGN §17): cara menjaga US$15

Panduan langkah demi langkah untuk pemilik: `docs/phase-7/uji-mutu/PANDUAN.md`. Perintahnya, `scripts/uji-video.sh`, memberi setiap
versi batas sebesar sisa uang uji (`--limit-usd`) dan tidak memulai yang tidak akan selesai dengan sisanya; `selesaikan`
mengerjakan semua sisanya berurutan. Dengan perintah itu langkah 2 di bawah tidak diperlukan. Izin pemilik: 2026-12-29, paling banyak US$15.

Tanpa perintah itu aplikasi hanya mengenal batas per versi dan per hari, dan batas US$15 dijaga dengan setelan ini:

1. Buat kunci Anthropic baru khusus uji ini, di workspace dengan batas belanja US$15. Itu penjaga terakhir bila aplikasi salah
   hitung. Kunci dimasukkan dengan `make anthropic-key`, tidak pernah lewat chat.
2. Hari pertama: `VIDEO_DAILY_BUDGET_USD=8.00`. Hari kedua (WIB): `VIDEO_DAILY_BUDGET_USD=7.00`. Tidak ada hari ketiga.
3. `VIDEO_VERSION_BUDGET_USD=5.00` tetap. `AGENT_EVAL_DAILY_BUDGET_USD=0`, dan jangan menjalankan agent lain dengan kunci ini.
4. Ganti `.env` dan jalankan `make up-anthropic` hanya bila tidak ada video yang sedang dibuat, termasuk saat mengganti
   `VIDEO_MODEL` untuk naskah pembanding.
5. Setelah selesai: `make up` (kembali ke simulasi) dan cabut kunci uji.

## 6. Yang dilihat di log

```bash
docker compose logs -f worker media-worker media-sandbox
```

| Event | Dari | Arti |
|---|---|---|
| `video_call_done` | worker | satu pertanyaan ke model sudah dijawab: `version_id`, `kind`, `outcome`, `cost_usd`. Selama baris ini bertambah, videonya sedang dikerjakan |
| `video_drawing_done` | media worker | satu pekerjaan gambar selesai: `kind` `DRAW_STILLS` (contoh gambar untuk dinilai) atau `DRAW_VIDEO`, `outcome` `DONE`, `FAILED` (`code`), atau `DROPPED`. `DRAW_VIDEO` dengan `DONE` berarti videonya siap ditonton |
| `video_step_given_up` | worker | satu langkah gagal untuk selamanya; `code` seperti §4, `kind` langkahnya, `problems` kode kesalahan jawaban terakhir |
| `video_step_abandoned` | worker | worker sebelumnya mati saat memegang langkah ini; langkah diulang, biayanya dibukukan penuh |
| `video_step_failed` | worker | kesalahan tak terduga saat bertanya ke model |
| `video_step_unreadable` | worker | data tersimpan tidak terbaca; versinya digagalkan |
| `video_lane_error` | worker | antrean tidak bisa dibaca, biasanya database |
| `video_drawing_dead` | media worker | pekerjaan gambar mati dan versinya digagalkan |
| `video_drawing_stopped` | media worker | gambar dihentikan karena versinya dibatalkan |
| `video_drawing_detected` | media worker | clamd menemukan sesuatu di hasil gambar; tidak disimpan |
| `video_leftovers_kept` | media worker | file versi yang batal belum bisa dihapus dari penyimpanan |
| `sandbox_result_invalid` | media worker | §4 |
| `video_final_done` | media worker | satu permintaan final selesai: `outcome` `DONE` (masuk Aset), `FAILED` (`code`, `detail`), atau `SKIPPED` (sudah diputuskan sebelumnya) |
| `video_final_dead` | media worker | file final tidak jadi; proyek kembali seperti sebelum diminta (§9) |
| `media_final_stranded` | media worker | permintaan final yang pekerjaannya hilang sudah ditutup sebagai gagal |

Isi naskah tidak pernah ada di log.

## 7. Ruang dan file

- Satu video butuh ruang sampai ±3 GiB di volume spool selama digambar; kurang dari itu pekerjaannya menunggu.
- Video disimpan di `kbt-media` dengan awalan `videos/`. Cuplikan (<= 1 MB per versi) ada di PostgreSQL.
- **File versi yang tidak dipakai dihapus otomatis** oleh media worker, bersama pembersihan Aset tiap jam: 30 hari setelah
  proyeknya menjadi final, atau 90 hari setelah perubahan terakhir bila tidak pernah final. Yang tersisa: naskah, data adegan,
  riwayat, dan biayanya. File di balik video final tidak pernah dihapus aturan ini. Jumlahnya tercatat di audit `media.purged`
  (`video_files_removed`).
- Versi yang filenya sudah dihapus tetap terbaca, dan tombol **Gambar ulang** membuat filenya lagi dari data adegan yang sama:
  tanpa AI dan tanpa biaya, tetapi menunggu antrean gambar seperti biasa.
- Backup storage (`BACKUP_RESTORE.md` §7) ikut membawa file ini.

## 8. Database lokal dengan migrasi `0009` lama

Selama M2 migrasi `0009_video_generation` masih bertambah. Bila `make up` gagal setelah `git pull` dengan pesan tentang tabel
`video_*`, turunkan lalu naikkan lagi. **Hanya untuk database lokal:** semua video lokal hilang, data lain tidak.

```bash
docker compose run --rm --no-deps migrate alembic downgrade 0008_controlled_autonomy
```

```bash
make up
```

## 9. Video final

**Yang terjadi:** orang menekan **Jadikan final** pada versi yang siap, mencentang janjinya, dan boleh memilih satu file audio
dari Aset. Proyek menjadi `FINALIZING`; media worker menyalin gambarnya tanpa diubah, memasang musik di sandbox (dipotong atau
diulang sepanjang video, volumenya diratakan, dan mengecil di akhir), memeriksanya, memindainya, lalu menyimpannya sebagai aset
baru. Proyek menjadi `FINAL` dan peminta diberi tahu. Biasanya di bawah satu menit [Kemungkinan Besar].

- Aset barunya bersumber AI dan hak pakainya **belum dikonfirmasi**. Sampai dikonfirmasi, ia tidak bisa menjadi item stock.
- **Buka lagi** mengembalikan proyek supaya bisa diperbaiki. File final yang lama tetap ada di Aset; menjadikan final lagi membuat
  file baru, bukan menimpa.
- Mengganti musik: buka lagi, lalu jadikan final dengan musik lain. Videonya tidak digambar ulang.

Yang bisa menolak permintaannya (tidak ada yang dibuat):

| Kode | Arti | Tindakan |
|---|---|---|
| `MUST_BE_CONFIRMED` | satu janji belum dicentang | centang setelah benar-benar diperiksa |
| `VERSION_FILE_REMOVED` | file versi itu sudah dihapus aturan §7 | gambar ulang dulu; gratis |
| `FINAL_IN_PROGRESS` | permintaan sebelumnya masih berjalan | tunggu |
| `VIDEO_IS_FINAL`, `VIDEO_NOT_FINAL` | keadaannya sudah berubah sejak layar dibuka | muat ulang halaman |
| `NOT_FOR_STOCK` | video Stock selalu tanpa suara | kosongkan musiknya |
| `NOT_FOUND`, `NOT_AUDIO`, `MUSIC_TOO_SHORT` | bukan audio dari unit ini, atau lebih pendek dari batas | pilih file lain |
| `MUSIC_UNAVAILABLE` | audionya diarsipkan atau belum selesai dipindai | pilih file lain |
| `MUSIC_RIGHTS_MISSING` | hak pakai audionya belum dikonfirmasi | konfirmasi di Aset setelah izinnya memang ada |
| `BOUND_TO_PROJECT` | audio itu milik proyek klien di Creative Studio | pakai file lain; jangan diakali |

Yang bisa menggagalkannya sesudah diminta (`failure_code` di catatan final; kode aslinya di audit `stock.video.finalize_failed`):

| Kode | Arti | Tindakan |
|---|---|---|
| `MUSIC_RIGHTS_MISSING`, `MUSIC_UNAVAILABLE` | hak atau file musiknya berubah selama dikerjakan | seperti di atas |
| `VIDEO_FILE_LOST` | file versi itu hilang atau berubah di penyimpanan | perlakukan sebagai insiden storage (`INCIDENT_RESPONSE.md`); untuk pemakainya: minta satu perbaikan kecil |
| `FINAL_FAILED` | sandbox atau pemeriksaan menolak hasilnya | coba tanpa musik; lihat `detail` di audit |
| `FINAL_UNAVAILABLE` | sandbox, clamd, storage, atau ruang spool tidak tersedia setelah diulang | `MEDIA_OPERATIONS.md` §4, lalu jadikan final lagi |
| `WORKER_ERROR` | kesalahan aplikasi | log media worker |

Tidak satu pun memakai biaya, dan versinya tetap seperti semula.

**Menurunkan migrasi `0010_video_finals`** hanya bisa selama belum ada video yang dijadikan final dan belum ada file yang
dihapus aturan §7. Sesudah itu penurunan menolak dengan pesan yang jelas: perbaiki dengan migrasi maju, atau pulihkan dari backup.

## 10. Publikasi dengan tangan

Bagian ini tentang video **Stock Video** ke Facebook dan TikTok. Kiriman Kopi (foto, Instagram, kalender) memakai halaman publikasi yang
sama, tetapi dimulai dari kalender: lihat [`MARKETING_OPERATIONS.md`](MARKETING_OPERATIONS.md).

**Aplikasi tidak mengunggah apa pun.** Ia menjaga supaya yang diunggah orang adalah file dan teks yang disetujui, dan mencatat
alamatnya. Tidak ada akun yang disambungkan dan tidak ada kunci yang disimpan.

1. Pengelola Stock Video membuka video final (atau video di Aset), panel **Publikasi**, mengisi akun dan teksnya, lalu
   **Minta persetujuan**.
2. Owner atau Administrator membuka **Marketing & Social Media > Publikasi**, menonton, membaca, lalu **Setujui** atau **Tolak**. Verifikasi
   ulang diminta bila login terakhirnya lebih dari 15 menit. Tidak ada yang menyetujui permintaannya sendiri kecuali Owner.
3. Pengelola mengikuti lima langkah di halaman itu: unduh, salin teks, buka halaman unggah, label AI, tempel alamat.
4. Bila alamatnya salah tempel, tekan **Alamatnya salah…** di halaman yang sama dan tempel yang benar. Kedua alamat tetap
   tertulis di riwayat.
5. Bila unggahannya dihapus, catat **Sudah saya turunkan**. Alamatnya lalu bebas dipakai lagi.

Yang menahan sebuah video (layar menyebutkan semuanya):

| Kode | Arti | Tindakan |
|---|---|---|
| `NOT_A_VIDEO`, `FILE_NOT_READY` | bukan video, atau belum selesai dipindai | tunggu, atau pilih file lain |
| `ASSET_ARCHIVED` | asetnya diarsipkan | pakai aset lain. Yang sudah tayang tidak perlu diturunkan karena ini |
| `BOUND_TO_PROJECT` | videonya, atau rekaman di dalamnya, milik proyek klien | jangan diakali; pakai **Pengiriman** di Creative Studio |
| `RIGHTS_NOT_CONFIRMED`, `INPUT_RIGHTS_NOT_CONFIRMED` | hak pakai video, musik, atau bahannya belum dikonfirmasi | konfirmasi di Aset setelah izinnya memang ada |
| `VERSION_NOT_APPROVED` | render Creative Studio yang belum disetujui | setujui versinya di Studio |
| `SIMULATED_ONLY` | dibuat simulator | tidak pernah bisa; buat dengan mesin asli |

| Gejala | Tindakan |
|---|---|
| "Perlu diturunkan" pada yang sudah tayang | hak pakainya berubah. Hapus di platformnya **sekarang**, lalu catat |
| "Keadaan videonya berubah sejak permintaan ini dibuat" (`FACTS_CHANGED`) | asal bahannya, dan karena itu label AI-nya, berubah: tolak, lalu minta lagi |
| "Alamat itu sudah dicatat untuk publikasi lain" (`POST_URL_TAKEN`) | cari publikasi yang mencatatnya. Bila di sana yang salah tempel, perbaiki di sana dulu (**Alamatnya salah…**), lalu catat di sini |
| Alamat yang dicatat orang lain sudah ada (`INVALID_PUBLICATION_TRANSITION`) | videonya terunggah dua kali: hapus salah satunya di platformnya, lalu bila perlu perbaiki alamatnya |
| Alamat ditolak padahal benar | hanya `facebook.com`, `fb.watch`, `tiktok.com`, dan (untuk Instagram) `instagram.com` beserta alamat pendek resminya, dan bukan halaman unggahnya (TikTok Studio, `/upload`, `/reels/create`). Buka unggahannya di browser, lalu salin alamat lengkapnya |
| Tombol "Buka halaman unggah" membuka halaman lain | platformnya memindahkan halaman itu: cari tombol unggah di sana; perbaiki `UPLOAD_PAGES` di `frontend/src/lib/publicationFormat.ts` |
| Draf teks AI gagal | `CAPTION_INVALID`: minta lagi atau tulis sendiri; batas biaya: §5; AI dijeda: `AGENT_OPERATIONS.md` |
| Terlanjur diunggah tanpa persetujuan | turunkan, lalu minta persetujuan seperti biasa. Jangan mencatatnya di permintaan lain |

Audit: `publication.requested`, `approved`, `declined`, `withdrawn`, `recorded`, dan `file_url_issued`; penolakan izin tercatat sebagai
penolakan. Teks dan alamat unggahan tidak ditulis ke log; perbaikan alamat tercatat sebagai `recorded` dengan `corrected`.

Rollback migrasi `0011_publications` menolak berjalan begitu ada publikasi yang pernah disetujui: itu catatan yang harus tetap ada.
Majukan dengan migrasi perbaikan, atau pulihkan dari cadangan.

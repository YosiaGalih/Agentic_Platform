# Phase 10 — Siap dipakai sungguhan: data pribadi, alarm sistem, video tanpa lokasi, paket server

- **Status:** dibangun atas mandat pemilik produk 2027-01-01 ("Boleh, anggap semua batasan adalah boleh sesuai yang anda
  sarankan. Jalankan pengembangan lagi aplikasinya"). Mandat itu mencakup rekomendasi di §9, termasuk izin barunya.
- **Tanggal:** 2027-01-01
- **Dasar:** bagian "belum dikerjakan" di laporan validasi Phase 4–9; `docs/END_TO_END_DESIGN.md` §9.6, §9.9, §12.2; `CLAUDE.md` aturan
  1, 4, 9, 10, 11, 12.
- Label: **[Pasti]** ada di kode atau dokumen; **[Kemungkinan Besar]** inferensi kuat; **[Menebak]** asumsi.

## 1. Yang harus diterima sejak awal

1. **Setelah fase ini aplikasi tetap belum "jalan di internet".** [Pasti] Yang selesai adalah paket untuk memasangnya dan bukti
   bahwa paket itu hidup di mesin uji. Menyewa server, membeli nama domain, dan membuat akun tetap keputusan dan uang Anda.
2. **Ini bukan jaminan patuh hukum.** Tenggat dan istilah data pribadi di sini diambil dari UU 27/2022 menurut ingatan saya
   **[Kemungkinan Besar]**; teks PP 33/2026 tidak bisa saya buka dari lingkungan ini. Ahli hukum tetap harus memeriksanya.
3. **Data pelanggan tidak bisa dihapus seluruhnya.** [Pasti] Invoice, kwitansi, dan bukti bayar adalah catatan pembukuan dan tetap
   disimpan. Yang dihapus adalah nama dan kontaknya di semua tempat lain. Halaman menyebut apa yang tertinggal.
4. **Alarm di dalam aplikasi tidak bisa memberi tahu bahwa aplikasinya sendiri mati.** Untuk itu perlu pemantau dari luar (§5).

## 2. Sasaran dan yang bukan sasaran

**Sasaran:** permintaan data pribadi dicatat, dijawab tepat waktu, dan terbukti; Owner tahu dalam hitungan menit kalau ada bagian
sistem yang berhenti atau cadangan yang tidak dibuat; video dari HP yang keluar dari sini tidak membawa lokasi; aplikasi dapat
dipasang di satu server dengan login sungguhan (kata sandi dan kode HP), HTTPS, dan cadangan harian.

**Bukan sasaran:** menyewa server atau domain; menggabungkan PR; panggilan AI berbayar; sambungan Facebook, TikTok, bank, atau
marketplace; mengirim WhatsApp atau email; aplikasi HP; beberapa server sekaligus.

**Yang dihindari:** alat "hapus semua" yang diam-diam merusak pembukuan; alarm yang terlalu cerewet sehingga diabaikan; panduan
pemasangan yang tidak pernah dijalankan sungguhan.

## 3. Operator Marketing boleh mengunggah

Izin `assets.upload` diberikan kepada peran Operator Marketing di unitnya. Mengonfirmasi hak pakai tetap Owner dan Administrator; tanpa itu
foto tidak bisa dipublikasikan. Konsekuensi yang ikut dengan izin ini: ia juga dapat mengubah judul dan keterangan aset di unitnya.

## 4. Data pribadi pelanggan

**Halaman "Data Pribadi"** (Owner saja): daftar permintaan dengan tenggat, dan pencatatan permintaan baru.

- **Permintaan** berisi: pelanggan yang dimaksud (pelanggan Kopi atau klien), jenis (`SALINAN`, `PERBAIKAN`, `HAPUS`), kapan diterima, lewat
  apa, dan pernyataan bahwa Owner sudah memastikan orangnya. **Tenggat 3 × 24 jam** sejak diterima. Tidak ada kolom teks bebas, supaya nama
  dan nomor yang dihapus tidak tertulis lagi di catatannya sendiri.
- **Salinan:** satu file CSV: kontak, pesanan atau penawaran (semua versi), proyek, invoice, pembayaran, dan uang kembali. Tanpa harga pokok,
  catatan internal orang lain, atau data pelanggan lain. Yang tersimpan di luar file itu (PDF, bukti, video, brief, tugas) dihitung di
  baris-baris terakhirnya.
- **Perbaikan:** klien sudah bisa diedit; pelanggan Kopi sekarang belum bisa. Ditambahkan: ubah nama dan telepon, oleh peran yang
  boleh mencatat pelanggan. Juga untuk pelanggan yang sudah diarsipkan; tidak untuk yang sudah dihapus.
- **Hapus** (Owner, verifikasi ulang, tidak bisa dibatalkan): nama menjadi "Pelanggan dihapus" dengan empat huruf/angka, semua kontak dan catatan
  dikosongkan, diarsipkan. Catatan bebas pada pesanan Kopi orang itu dihapus. Untuk klien: draf AI, yang dibaca dan dijawab AI tentangnya,
  pemberitahuannya, dan target penonton di brief ikut dihapus; judul proyek dan videonya menjadi kodenya. **Ditolak** selama masih
  ada pesanan berjalan, utang, proyek berjalan, atau invoice terbuka. Setelah dihapus barisnya tidak bisa diubah lagi, oleh siapa pun.
- **Yang tertinggal dan disebut di halaman:** PDF penawaran, invoice, kwitansi, dan bukti bayar (pembukuan, **[Kemungkinan Besar]** 10 tahun, UU
  KUP); versi penawaran tanpa PDF; alasan, catatan, dan referensi bayar yang diketik orang; isi studio; dan tugas. Semuanya dihitung, dan
  tugas ditautkan karena masih bisa diubah.
- **Cadangan** lama masih memuat data itu sampai cadangan tersebut habis masa simpannya. Di samping setiap cadangan ditulis daftar siapa
  yang sudah dihapus (tanpa nama); setelah memulihkan cadangan lama, penghapusan diulang dari semua daftar (perintah `privacy-reapply`).
- **Masa simpan:** bukti bayar yang diunggah tetapi tidak pernah dipakai dihapus setelah 30 hari. Pelanggan Kopi tanpa pesanan dua tahun
  ditampilkan sebagai usulan untuk dihapus; tidak ada yang dihapus sendiri.

## 5. Kesehatan sistem dan alarm

**Halaman "Kesehatan Sistem"** (Owner dan Administrator). Setiap pemeriksaan punya keadaan `BAIK`, `PERHATIAN`, `GAWAT`, atau `TIDAK DIPASANG`, satu kalimat
penjelasan, dan satu kalimat apa yang harus dilakukan:

| Pemeriksaan | PERHATIAN | GAWAT |
|---|---|---|
| Pekerja AI, penjadwal, pekerja media | — | tidak memberi tanda hidup 3 menit |
| Pemindai virus; ruang olah video | — | tidak menjawab |
| Daftar virus | lebih tua dari 7 hari | lebih tua dari 30 hari |
| Antrean AI dan media | pekerjaan tertua menunggu 15 menit | 60 menit |
| Pekerjaan gagal total | ada dalam 24 jam | — |
| Cadangan database dan file | lebih tua dari 36 jam, atau belum pernah | lebih tua dari 72 jam |
| Catatan audit utuh; stok Kopi cocok | belum diperiksa 48 jam | tidak cocok |
| Anggaran AI hari ini | 80% terpakai | 100% |
| Penolakan izin | satu orang ditolak 20 kali dalam satu jam | — |
| Login | masih simulasi | — |

- Penjadwal memeriksa setiap lima menit dan menulis **pemberitahuan** ke Owner saat sebuah pemeriksaan memburuk; paling banyak sekali
  sehari untuk pemeriksaan yang sama. Halaman dan pita peringatan di Home menghitung ulang sendiri, jadi penjadwal yang mati pun terlihat.
- Audit dan stok Kopi diperiksa penuh sekali semalam oleh penjadwal.
- Pemantau dari luar: alamat `/readyz` untuk layanan pemantau apa pun; langkahnya di runbook.

## 6. Video dari HP tanpa lokasi

Video yang keluar lewat publikasi Kopi kini adalah **salinan**: gambar dan suara disalin apa adanya, tetapi lokasi, merek HP, waktu, dan
jalur data tambahan tidak ikut. Dibuat di ruang olah yang sama dengan foto, dan hasilnya diperiksa: bila masih ada keterangan lokasi, salinan
ditolak. Aslinya tetap di Asset Library.

## 7. Paket server

Satu server, satu perintah. Isi: aplikasi yang sama, ditambah

- **Login sungguhan**: Keycloak di server yang sama; kata sandi dan kode dari aplikasi autentikator. Aplikasi hanya percaya pada bukti faktor
  kedua dari token, bukan pada klaim pengguna.
- **HTTPS otomatis** di pintu depan; di dalam, setiap sambungan ke database, Redis, dan penyimpanan memakai TLS dengan CA milik server itu
  sendiri, karena mode produksi menolak menyala tanpa itu.
- **Cadangan harian** yang mencatat dirinya sendiri, sehingga halaman kesehatan tahu kapan terakhir berhasil, dan uji pulih mingguan.
- **Pemeriksaan sebelum menyala** yang menolak rahasia lemah, domain salah, dan login simulasi, dengan kalimat yang bisa ditindaklanjuti.
- **AI boleh tidak dipasang**: tanpa kunci, aplikasi berjalan penuh tanpa agen.

**Bukti yang dituntut dari fase ini:** seluruh paket dinyalakan di mesin uji dalam mode produksi, seorang Owner masuk dengan kata sandi dan
kode, mendaftarkan orang kedua, menjalankan satu tindakan berverifikasi ulang, lalu cadangan dibuat dan dipulihkan.

## 8. Pendekatan yang dipertimbangkan

| Pilihan | Diambil | Mengapa |
|---|---|---|
| Hapus baris pelanggan / **kosongkan isinya** | kosongkan | pesanan dan invoice menunjuk baris itu; laporan lama harus tetap sama |
| Permintaan dicatat di tugas biasa / **tabel sendiri** | sendiri | tenggat, bukti, dan larangan teks bebas tidak ada di tugas |
| Alarm lewat layanan luar / **di dalam aplikasi** | di dalam | tanpa akun baru; pemantau luar cukup satu alamat |
| Login buatan sendiri / layanan berbayar / **Keycloak** | Keycloak | menyimpan kata sandi sendiri adalah risiko terbesar; gratis dan berada di server Anda; layanan lain tetap bisa dipakai bila memberi bukti faktor kedua |
| Kubernetes / **satu server Compose** | satu server | empat orang dan satu toko; lebih sedikit yang bisa rusak |

## 9. Izin

| Izin | Owner | Administrator | Operator Marketing | lainnya |
|---|---|---|---|---|
| `assets.upload` (sudah ada, unit) | ya | ya | **baru** | tidak berubah |
| `privacy.manage` (baru, seluruh perusahaan) | ya | tidak | tidak | tidak |
| `system.health.read` (baru, seluruh perusahaan) | ya | ya | tidak | tidak |

Mengubah nama dan telepon pelanggan Kopi memakai `kopi.orders.manage`, izin yang sudah dipakai untuk mencatat pelanggan, dan hanya untuk yang juga
boleh melihat teleponnya (`kopi.customers.read`) bila telepon yang diubah.

## 10. Yang diputuskan pembangun

Keputusan kecil ditulis di `BUILD_RULINGS.md`. Keputusan yang mengubah uang, izin di luar §9, atau yang keluar dari aplikasi tetap ditanyakan.

## 11. Yang dibangun berbeda dari rancangan

| Rancangan | Yang dibangun | Mengapa |
|---|---|---|
| Audit dan stok Kopi diperiksa penuh oleh **penjadwal** (§5) | diperiksa oleh **API** pada malam hari | penjadwal tidak boleh membaca isi catatan audit; larangan itu lebih berharga daripada tempatnya (keputusan 15) |
| Daftar pemeriksaan di §5 | ditambah **Ruang disk**: perhatian di bawah 10 GB, gawat di bawah 3 GB | satu server yang penuh berhenti menerima pesanan dan cadangan, dan tidak ada yang memberi tahu (keputusan 64) |
| `privacy-reapply` membaca permintaan di database | membaca **daftar di samping setiap cadangan** | database lama tidak tahu siapa yang dihapus sesudahnya (keputusan 8) |
| Video dari HP yang dipublikasikan (§6) | **setiap** video kiriman Kopi keluar sebagai salinan | satu aturan lebih mudah diperiksa daripada "hanya yang dari HP" (keputusan 31) |
| "AI boleh tidak dipasang" (§7) | permintaan ke AI **ditolak dengan kalimat** selama AI tidak dipasang | sebelumnya pekerjaannya menunggu selamanya dan antreannya membunyikan alarm (keputusan 69) |
| Faktor kedua untuk Owner dan Administrator | login sungguhan memintanya dari **setiap orang, setiap kali** | kasir dipakai bergantian; keluar dari aplikasi harus cukup (keputusan 55) |
| Pemulihan cadangan | hanya cadangan **terbaru**, dan hanya ke server yang **kosong** | memilih tanggal lama berarti memilih apa yang hilang; itu pekerjaan orang, bukan perintah (keputusan 68) |
| Tidak disebut: pembaruan yang bermasalah | `perbarui` dan `mundur`: kembali ke versi dan data sesaat sebelum pembaruan | migrasi tidak bisa dibalik, dan "pulihkan di server kosong" bukan jawaban untuk malam pembaruan (keputusan 81) |

Kecil tetapi mengubah yang dilihat orang, dan tidak ada di rancangan: alamat profil ditolak sebagai alamat kiriman (48), jam pergantian hari tidak bisa
diubah selagi jam itu sedang menentukan harinya (50), dokumen Knowledge Base tidak lagi terbuat dua kali (49), dan video berbayar mencatat
kemajuannya di log (51).

Keputusan pembangun ada di `BUILD_RULINGS.md`; ancaman dan buktinya di `security/THREAT_MODEL_PHASE10.md`.

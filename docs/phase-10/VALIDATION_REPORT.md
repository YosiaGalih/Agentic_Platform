# Laporan Validasi — Phase 10 (Siap dipakai sungguhan: data pribadi, alarm sistem, video tanpa lokasi, paket server)

- **Tanggal:** 2027-01-01 (WIB).
- **Kode yang divalidasi:** branch `claude/vibrant-wozniak-5rf6hg`, commit `3168b4d`. Sesudahnya hanya laporan ini
  dan perbaikan tes dari CI (§5) yang ditambahkan; kode aplikasinya sama.
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan ada di §7. Label
  keyakinan seperti di [`../phase-7/VALIDATION_REPORT_M1.md`](../phase-7/VALIDATION_REPORT_M1.md).
- **Persetujuan:** mandat pemilik pada 2027-01-01, termasuk dua izin baru di `DESIGN.md` §9: `privacy.manage` (Owner) dan
  `system.health.read` (Owner dan Administrator), serta `assets.upload` untuk Operator Marketing.

## 0. Hal yang perlu diketahui lebih dulu

1. **Aplikasi belum ada di internet.** Yang terbukti adalah paket pemasangannya, di mesin uji. Server, dua nama domain, dan akun belum ada.
2. **Dua hal di paket server tidak bisa dibuktikan dari sini,** karena alamatnya tidak terjangkau: sertifikat HTTPS otomatis dari Let's
   Encrypt, dan pengunduhan daftar virus yang baru. Di gladi bersih keduanya diganti sertifikat buatan sendiri dan daftar bawaan.
3. **Mutu AI dengan model asli masih belum terbukti.** Semua hasil di bawah memakai simulator. Tidak ada panggilan berbayar.
4. **Ini bukan jaminan patuh hukum.** Tenggat tiga hari dan istilahnya berasal dari UU 27/2022 menurut ingatan, bukan dari teks resminya
   **[Kemungkinan Besar]**. PP 33/2026 tidak bisa dibuka dari sini.
5. **Aplikasi yang mati tidak bisa memberi tahu bahwa ia mati.** Pemantau dari luar tetap perlu dipasang.

## 1. Ringkasan

| Area | Status | Bukti utama |
|---|---|---|
| Operator Marketing mengunggah foto dan video | selesai | `test_policy.py`, `test_uploads_api.py`, `phase10.spec.ts` |
| Permintaan data pribadi: salinan, perbaikan, penghapusan, tenggat | selesai | `test_privacy_requests.py`, `test_privacy_columns.py`, `phase10.spec.ts` |
| Penghapusan diulang sesudah memulihkan cadangan lama | selesai | `test_privacy_requests.py`, gladi pemulihan di §4 |
| Kesehatan Sistem, pemberitahuan, pemeriksaan malam | selesai | `test_system_health.py`, `test_system_checks.py`, `phase10.spec.ts` |
| Salinan video tanpa lokasi untuk kiriman | selesai | `test_video_copies.py` dengan sandbox sungguhan, `test_video_copy.py` |
| Login dengan kata sandi dan kode HP | selesai di mesin uji | `test_login_server.py` terhadap Keycloak sungguhan, gladi bersih |
| Paket server, cadangan terenkripsi, pemulihan, pembaruan, jalan mundur | selesai di mesin uji | `test_server_package.py`, `test_server_backup.py`, gladi bersih |

## 2. Lingkungan uji lokal

- Docker Compose project `kbt-office` dibangun ulang dari kode akhir dengan **database kosong**. Untuk pytest: klaster PostgreSQL, Redis,
  VersityGW, ClamAV, sandbox media, dan Keycloak terpisah.
- Paket server dinyalakan sendiri sebagai project `kbt-server` dalam mode produksi, dari hasil `git clone`.
- Mesin: 4 inti, 15 GB RAM, linux/amd64.
- Tidak ada panggilan ke model asli dan tidak ada biaya.

## 3. Gate otomatis (lokal)

| Gate | Hasil |
|---|---|
| ruff (lint + format), mypy strict | lulus; 474 file sumber backend |
| pytest backend, seluruhnya | **8.254 tes:** 8.252 lulus dalam satu putaran penuh, dua lulus sesudah tesnya diperbaiki (§5); dua tes ditambahkan sesudahnya |
| eslint `--max-warnings 0`, `tsc --noEmit` | lulus |
| Vitest | **1.198 lulus (72 berkas)** |
| bandit | tidak ada temuan |
| pip-audit / npm audit | tidak ada kelemahan yang dikenal (satu dikecualikan dengan alasan di `test_pillow_exposure.py`) / 0 |
| Bundle canary | lulus: 4.321 berkas hasil build, tidak ada satu pun rahasia umpan |
| gitleaks (seluruh riwayat), pemindai Unicode tersembunyi, kedua konfigurasi nginx | lulus |
| shellcheck semua skrip | lima catatan lama yang sudah dikenal, tidak ada yang baru |

E2E Playwright (`--trace off`) **[Pasti]**: **123 skenario lulus dalam satu putaran, 7,6 menit** pada database kosong.

## 4. Pemeriksaan operasional

### Gladi bersih paket server (`make server-rehearsal`) **[Pasti]**

Satu skrip menjalani seluruh runbook dalam mode produksi dengan browser, 11 menit, `exit 0`:

1. `siapkan`, lalu `jalankan`: 13 layanan menyala; rahasia, sertifikat internal, dan lima peran database dibuat sendiri. Tanpa kunci AI.
2. Dari luar hanya kantor dan halaman masuk yang terbuka, lewat HTTPS. Dua puluh satu alamat lain di layanan login ditolak, termasuk halaman
   pengelolanya dan alamat berisi `..` atau `//`.
3. Cadangan pertama dibuat saat belum ada satu file pun, dan langsung diuji pulih.
4. Owner pertama memasang kata sandi dan kode HP, masuk, mengundang orang kedua, lalu menjalankan satu tindakan yang meminta verifikasi
   ulang. Orang kedua masuk.
5. Sebuah cadangan diputus di tengah; containernya dibiarkan menahan kunci. Cadangan dan uji pulih berikutnya tetap berhasil.
6. Log semua layanan tidak memuat kata sandi, kode masuk, atau tanda tangan alamat unduhan.
7. Server dihapus seluruhnya. `pulihkan` dengan kata sandi salah ditolak. Dengan yang benar, prosesnya dimatikan paksa di tengah: kantor
   menolak menyala sampai perintah yang sama diulang. Sesudah diulang, semua datanya ada.
8. `reset-akun` untuk HP yang hilang: orangnya memasang kode baru.
9. `perbarui` ke versi dengan tabel baru, `mundur` ke versi dan data sebelumnya, `perbarui` ke versi yang sama ditolak, lalu versi yang
   dibetulkan dipasang. Jejak audit tetap utuh di akhir.

Gladi yang sama lalu diulang penuh sebagai **pengguna biasa** dari grup Docker, seperti kebanyakan server dijalankan: `exit 0` juga. Di luar
skrip itu terbukti:
13 service sehat lagi sekitar 20 detik sesudah Docker dimulai ulang, dan setiap rahasia yang bisa diganti diganti pada paket yang berjalan.

### Aplikasi lokal **[Pasti]**

- Jejak audit utuh: 561 catatan. `/readyz` menjawab siap. 12 service sehat. Stok 11 barang cocok dengan mutasinya.
- Cadangan database dipulihkan ke database sementara dan jejak auditnya diperiksa di sana. Cadangan file: 58 dari 58 objek identik.
- Turun versi dari `0020` berhenti di `0019`, karena pemberitahuan tentang sistem sudah pernah terkirim. Naik lagi ke `0020` berhasil dan
  datanya utuh.
- Tidak ada catatan `error` di log API, pekerja AI, pekerja media, dan penjadwal selama semua skenario browser.
- Gladi pemulihan cadangan lama: pelanggan yang sudah dihapus muncul lagi sesudah pemulihan, lalu kosong lagi sesudah `privacy-reapply`.
  Mengulang perintah itu tidak mengubah apa pun.

## 5. Bukti bahwa pemeriksaan bisa gagal (non-vakum)

| Pemeriksaan | Kegagalan yang terjadi |
|---|---|
| Tes skrip server yang baru, pada kode sebelum perbaikan | 14 gagal dan 6 galat, lalu 6 gagal; semuanya lulus sesudahnya |
| Tes salinan video dan `AI_NOT_INSTALLED`, pada kode sebelum perbaikan | 4 gagal |
| Gladi bersih yang diperpanjang, putaran pertama | berhenti di langkah "listrik mati": perintah `kill` di skripnya sendiri tidak dikenal `dash`. Aplikasinya tidak salah; skripnya diperbaiki dan diulang dari awal |
| Gladi bersih yang diperpanjang, putaran kedua | **kesalahan nyata**: `mundur` tidak pernah membaca jawaban MUNDUR kalau tidak diketik di terminal, karena restic menelannya. Diperbaiki; Docker tiruan di tes unit sekarang ikut menelan masukan, dan tiga tesnya gagal tanpa perbaikan itu |
| Suite penuh sebelum perbaikan review (dihentikan di tengah) | satu tes gagal karena kesalahan tes: ia mencari "0813" di seluruh log audit dan sebuah kode acak memuatnya. Tiga tes sejenis sekarang mencari nomor utuh |
| Gladi bersih pertama | menemukan lima kesalahan nyata: layanan login disebut sehat sebelum hidup, penyimpanan mengabaikan sertifikat internal, kata sandi sementara bisa tercetak kosong, `/readyz` dijanjikan ke pemantau luar tetapi menjawab 404, dan latihan pemulihan bisa memeriksa database yang salah |
| Suite backend penuh pada `cda35b4` | 8.252 lulus, dua gagal. Kesalahan tes: suite dijalankan lewat `nohup`, sehingga sinyal "sambungan putus" tidak pernah sampai ke skrip. Pembantunya diperbaiki, lalu berkas tes skrip server diulang, dengan dan tanpa `nohup`: lulus. Kode aplikasi tidak berubah sejak itu, jadi suite penuh tidak diulang |
| CI pada `6e31ecf` | 11 tes backend gagal, semuanya kesalahan tes. CI memakai satu database dan pengguna biasa; mesin uji memakai tiga database dan root. Enam tes menghitung penolakan izin yang ditinggalkan tes lain di jejak audit. Lima tes memakai Docker tiruan yang salah mengenali container pengembali kepemilikan file. Keduanya diulang di mesin uji, diperbaiki, dan pemulihan oleh pengguna biasa sekarang punya tes sendiri |
| Semua skenario browser, putaran pertama | satu gagal dan dua tidak jalan. Tes Phase 2 masih menuntut Operator Marketing **tidak** punya formulir unggah. Harapannya disesuaikan dengan izin yang disetujui, lalu semua skenario diulang dari database kosong |

## 6. Temuan review dan statusnya

Tiga review independen. Semua temuan dibuktikan dulu di kode; tidak ada yang keliru. Semua Critical dan Important diperbaiki dengan tes yang
gagal lebih dulu. Perbaikannya dijaga tes dan gladi bersih, tidak dibaca ulang oleh reviewer.

| Bagian | Critical | Important | Minor |
|---|---|---|---|
| Data pribadi dan kesehatan sistem | 0 | 6 | 8 |
| Paket server dan login | 1 | 9 | 9 |
| Salinan video dan AI yang belum dipasang | 0 | 1 | 9 |

| Temuan penting | Akibat bila dibiarkan |
|---|---|
| server: pemulihan yang terputus meninggalkan separuh data, lalu kantor bisa dinyalakan seolah-olah lengkap | usaha berjalan di atas data yang hilang, tanpa ada yang tahu |
| server: `pulihkan` menganggap server yang hidup kosong kalau Docker sedang mati | rahasianya dipindahkan, dan pesannya menyalahkan kata sandi |
| server: cadangan pertama gagal selama belum ada satu file pun | hari pertama berakhir tanpa cadangan |
| server: kunci cadangan yang tertinggal tidak pernah dibersihkan | sesudah satu kali listrik mati, setiap malam gagal |
| server: latihan pemulihan yang gagal berbulan-bulan tidak memberi tahu siapa pun | cadangan yang tidak bisa dibuka baru ketahuan saat dibutuhkan |
| server: jalan mundur dari pembaruan yang gagal ditolak oleh kodenya sendiri | tidak ada jalan kembali kecuali teknisi |
| server: salinan cadangan di luar server ikut terhapus kalau sumbernya dikosongkan | satu pembobolan menghapus keduanya |
| data pribadi: jejak AI dan isi studio tentang seorang klien tidak ikut terhapus | nama tetap tersimpan sesudah Owner menyatakan sudah dihapus |
| data pribadi: halamannya mengatakan tidak ada yang tertinggal padahal ada | jawaban yang keliru kepada orangnya |
| kesehatan: video yang dibatalkan dihitung sebagai antrean selamanya | alarm gawat setiap hari, lalu diabaikan |
| video: penyebab salinan gagal tidak disebut | orang mengunggah file aslinya, dengan lokasinya |

Semuanya, termasuk Minor, ada di keputusan 36–47 dan 73–86. Keputusan pembangun, nomor 1 sampai 86, tercantum di
[`BUILD_RULINGS.md`](BUILD_RULINGS.md).

## 7. Belum divalidasi atau belum dikerjakan

- **Sertifikat Let's Encrypt dan unduhan daftar virus** (§0.2): dicoba pertama kali di server sungguhan.
- **Server sungguhan:** ukuran disk, kecepatan unggah dari Indonesia, dan zona waktu hanya ditulis di runbook, tidak diukur.
- **Salinan cadangan ke mesin lain** dicoba dengan dua folder di mesin yang sama, bukan lewat jaringan.
- **Halaman login tanpa batas per pengunjung** (keputusan 85). Setiap akun mengunci dirinya sendiri dan meminta kode kedua.
- **Apakah video dari setiap merek HP lolos.** Empat belas jenis file terbukti; yang tidak dikenal ditolak, bukan diloloskan.
- **Publikasi Stock Video** tetap memakai file asli, dengan lokasi kalau ada; halamannya mengatakan itu.
- **Aturan data pribadi** belum diperiksa ahli hukum (§0.4).
- **AI dengan model asli** (§0.3) dan semua integrasi resmi: menunggu izin dan akun pemilik.
- **Dua kelemahan sedang (moderate) di alat pemeriksa kode**, `minimatch` di dalam typescript-eslint. Tidak ikut ke aplikasi.

## 8. Status GitHub

PR draft 31. Hasil CI untuk commit ini tercantum di PR; laporan ini ditulis sebelum CI selesai.

## 9. Mengulang validasi

```bash
make check
```

```bash
make up
```

```bash
make e2e
```

Gladi bersih paket server, di mesin yang **tidak** memuat server sungguhan:

```bash
make server-rehearsal
```

# Runbook - Marketing Kopi

- **Lingkup:** kalender dan kiriman, foto yang keluar, kampanye dan biayanya, angka hasil, gaya bahasa, dan draf AI, semuanya untuk unit
  KOPI BUKA TUTUP. Mengunggah dengan tangan dan mencatat alamatnya: `VIDEO_OPERATIONS.md` §10 (langkahnya sama).
- **Terkait:** `docs/phase-8/DESIGN.md`, ADR-028, ADR-029, `security/THREAT_MODEL_PHASE8.md`, `AGENT_OPERATIONS.md`.

## 1. Yang harus dipahami dulu

- **Aplikasi tidak memposting apa pun.** Ia menyimpan rencana, menjaga persetujuan, dan mencatat apa yang sudah diunggah orang.
- **Tidak ada angka yang datang sendiri.** Jumlah penonton, suka, dan klik diketik orang dari aplikasi media sosialnya. Yang tidak
  diketik tertulis "belum dicatat", bukan nol.
- **Penjualan di samping kampanye bukan bukti** bahwa kampanyenya berhasil. Itu hanya penjualan pada tanggal yang sama.

## 2. Siapa mengerjakan apa

| Pekerjaan | Role |
|---|---|
| Menulis kiriman, kampanye, gaya bahasa; meminta persetujuan; mencatat angka hasil; meminta draf AI | Owner, Administrator, Marketing Operator |
| Menyetujui kiriman | Owner, Administrator (bukan pemintanya sendiri, kecuali Owner) |
| Mencatat dan membalik biaya kampanye | Owner, Marketing Operator, Finance |
| Mengunggah foto dan video ke Aset | Owner, Administrator, Creative Operator, dan Marketing Operator unit Kopi (sejak Phase 10) |
| Mengonfirmasi hak pakai foto | Owner, Administrator |

## 3. Satu kiriman, dari rencana sampai tercatat

1. Foto diunggah di **Aset**, selesai dipindai, dan haknya dikonfirmasi.
2. **Marketing & Social Media > Kiriman baru:** judul, platform, akun, jam, file, teks. Harga jangan diketik: tekan **Sisipkan harga**.
3. Tunggu salinan foto atau videonya jadi (biasanya di bawah satu menit; video besar lebih lama), centang janji soal wajah dan data pelanggan, **Minta persetujuan**.
4. Owner atau Administrator melihat setiap foto dan teksnya, lalu menyetujui atau menolak dengan alasan.
5. Pengunggah mengikuti langkah di halaman itu, lalu menempel alamatnya.

## 4. Bila tertahan

| Yang tertulis | Arti | Tindakan |
|---|---|---|
| "Salinan untuk diunggah belum jadi" (`COPY_NOT_READY`) | salinannya masih dibuat, gagal, atau belum pernah diminta (video yang dipilih sebelum Phase 10) | tunggu satu menit, lalu buka kirimannya. Bila gagal, sebab dan langkahnya tertulis di bawah filenya; paling sering: ekspor ulang dari aplikasi edit. Bila belum pernah dibuat, tarik permintaannya dulu, tekan **Buat lagi salinannya**, lalu kirim ulang |
| "Harga di teksnya sudah berubah" (`PRICE_CHANGED`) | harga produknya diganti sesudah diminta | batalkan permintaannya, lalu kirim lagi |
| "Ada kode produk yang tidak ada di daftar harga" (`PRICE_UNKNOWN`) | kode salah ketik, produknya diarsipkan, atau belum punya harga | hapus kodenya, sisipkan lagi lewat tombol |
| `POST_IS_FROZEN` | kirimannya sedang menunggu, disetujui, atau tayang | tarik permintaannya dulu. Hanya jamnya yang boleh digeser |
| `POST_ALREADY_REQUESTED` | dua orang menekan bersamaan | buka permintaan yang sudah ada |
| `VERSION_CONFLICT` | orang lain menyimpan lebih dulu | **Muat yang terbaru**; yang sudah diketik tetap ada |
| `FILE_CHANGED` | fotonya diganti di Aset | lihat foto barunya, lalu minta lagi |

Kode kegagalan salinan foto (kolom `error_code` di `photo_copies`, audit `photo.copy.failed`). Video memakai awalan `VIDEO_` (audit
`video.copy.failed`) dan punya beberapa kode sendiri: `MEDIA_OPERATIONS.md` §13.

| Kode | Tindakan |
|---|---|
| `PHOTO_SOURCE_INVALID` | fotonya bukan foto bersih lagi: unggah ulang |
| `PHOTO_SOURCE_MISSING`, `PHOTO_SOURCE_INTEGRITY_FAILED` | file di penyimpanan hilang atau berubah: **jangan dipakai**, periksa penyimpanan (`BACKUP_RESTORE.md` §7) |
| `PHOTO_OUTPUT_INFECTED`, `PHOTO_OUTPUT_UNSCANNABLE` | pemindai menolak hasilnya: karantina fotonya, `MEDIA_OPERATIONS.md` §7 |
| `PHOTO_UNAVAILABLE`, `PHOTO_ERROR` | sandbox, pemindai, atau penyimpanan sedang mati: `MEDIA_OPERATIONS.md` §3, lalu pilih lagi fotonya |

## 5. Kampanye, biaya, dan angka hasil

- Kampanye tidak dihapus, hanya **diarsipkan**. Biaya yang terlupa masih bisa dicatat sesudahnya.
- **Biaya salah catat:** tekan **Balik biaya…**, tulis alasannya, lalu catat yang benar. Baris lama tetap terlihat.
- Biaya kampanye mengurangi hasil bulanan di **Keuangan** (`FINANCE_OPERATIONS.md`), bukan laba kotor di laporan Kopi. Di atas Rp 2.000.000 ia
  menunggu Owner, dan yang menunggu belum dihitung.
- Angka hasil hanya untuk kiriman yang sudah tayang. Pencatatan baru tidak menghapus yang lama; yang terbaru yang dipakai.

## 6. Gaya bahasa dan draf AI

1. **Gaya bahasa:** satu teks pendek (paling panjang 1.500 huruf) tentang cara bicara merek: sapaan, nada, kata yang dihindari. Jangan
   menulis harga, janji, atau perintah di sana. Setiap versi tetap tersimpan dengan nama penulisnya.
2. **Minta AI** ada di kalender dan di halaman kampanye yang berjalan atau mulai dalam 14 hari. Tombolnya membuat sebuah tugas dan
   langsung menjalankannya.
3. Hasilnya **Draf** atau **Ide** di kalender, bertanda "AI yang menulis draf pertamanya". Orang memilih file, akun, dan jam, membaca
   ulang, lalu meminta persetujuan seperti kiriman lain.
4. Kotak kuning **"Baca dua kali"** menyebut kata yang harus bisa dibuktikan (khasiat, "terbaik", halal, gratis). Aplikasi tidak
   menahannya; orang yang memutuskan.

| Gejala | Arti dan tindakan |
|---|---|
| Tombol **Minta AI** tidak ada | butuh `marketing.edit`, `tasks.create`, dan `agent_runs.create` di unit Kopi; atau kampanyenya sudah lewat atau masih jauh |
| Ditolak `business_rule:figure_in_…` | AI menulis angka atau bilangan. Minta lagi; bila perlu, jangan menyebut angka di permintaan |
| Ditolak `business_rule:unknown_product` | produknya tidak dijual, belum punya harga, atau di luar 30 produk pertama |
| Ditolak `business_rule:unknown_campaign` | kampanyenya tidak ada di daftar yang diperlihatkan (paling banyak 3) |
| `BUDGET_EXCEEDED` pada uraian yang panjang | pendekkan uraiannya. Untuk Owner dengan daftar penuh, batasnya kira-kira 3.000 huruf (`AGENT_OPERATIONS.md` §10) |
| Draf berbunyi "contoh" yang selalu sama | mesin simulasi (`make up`); itu bukan tulisan model asli |

## 7. Yang dilihat Owner

- **Ada kiriman yang terlewat** (`MARKETING_POST_MISSED`): jam rencananya sudah lewat 2 hari dan belum tayang. Unggah, geser, atau
  singkirkan.
- **Tidak ada kiriman untuk 7 hari ke depan** (`MARKETING_WEEK_EMPTY`): isi kalendernya. Ambang keduanya bisa diubah di **Ringkasan &
  Rekomendasi**.

## 8. Permintaan persetujuan lama dari tool yang sudah dicabut

`publish_social_post` dihapus di Phase 8. Permintaan yang masih menunggu sejak sebelum pembaruan tidak bisa disetujui atau ditolak lagi
(`unknown_tool`) dan kedaluwarsa sendiri. Yang sudah disetujui tetapi belum dijalankan gagal dengan aman (`tool_unavailable`). Batalkan
run-nya bila mengganggu.

## 9. Audit dan rollback

Audit: `marketing.post.*`, `marketing.campaign.*`, `marketing.cost.recorded` dan `reversed`, `marketing.metrics.recorded`,
`marketing.brand_voice.saved`, `photo.copy.*`, dan `publication.*`. Teks kiriman tidak ditulis ke audit; jumlah biaya iya.

Rollback migrasi `0012` sampai `0014` **menolak berjalan** begitu ada kiriman, salinan foto, kampanye, angka hasil, atau gaya bahasa:
itu catatan yang harus tetap ada. Majukan dengan migrasi perbaikan, atau pulihkan dari cadangan (`BACKUP_RESTORE.md`).

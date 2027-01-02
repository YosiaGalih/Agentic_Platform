# ADR-029 - Marketing Kopi: kalender, foto, kampanye, dan AI yang hanya menulis draf

- Status: Accepted (Phase 8, M1-M3)
- Date: 2026-12-31
- Terkait: `docs/phase-8/DESIGN.md`, `docs/phase-8/BUILD_RULINGS.md`; `backend/app/domains/marketing/`,
  `backend/app/domains/publishing/`; migrasi `0012_marketing_posts`, `0013_marketing_campaigns`, `0014_marketing_ai`;
  ADR-028 (publikasi dengan tangan), ADR-022 (uang Kopi), ADR-008 dan ADR-011 (agent dan budget), ADR-023 (evaluasi).

## Context

KOPI BUKA TUTUP memposting foto dan video hampir setiap hari, dengan harga yang bisa berubah, dan ingin tahu berapa biaya sebuah
kampanye. ADR-028 sudah menjaga satu video Stock dari permintaan sampai alamatnya tercatat. Tidak ada akun media sosial yang
tersambung, jadi angka hasil hanya bisa diketik orang. Tool agent lama `publish_social_post` hanya pura-pura menerbitkan.

## Decision

1. **Rencana dan publikasi dipisah.** `social_posts` adalah rencana yang boleh diubah; meminta persetujuan membuat satu baris
   `publications` yang tidak bisa diubah. Keadaan kiriman **dibaca** dari publikasinya, tidak disalin. Selama publikasinya hidup, isi
   kiriman beku, oleh layanan dan oleh database.
2. **Foto keluar sebagai salinan.** Sandbox menggambar ulang foto menjadi JPEG polos tanpa lokasi, kamera, atau gambar kecil di
   dalamnya. Aslinya tetap di Aset. Yang disetujui adalah sidik salinan itu.
3. **Harga ditulis sebagai kode** (`{{harga:KODE}}`) dan diisi dari daftar harga saat persetujuan diminta. Harga yang berubah
   sesudahnya menahan unggahan. Orang boleh mengetik angka sendiri; AI tidak.
4. **Kampanye, biaya, dan angka hasil hanya dicatat.** Biaya masuk ke tabel `expenses` yang akan dipakai semua unit (Phase 9), tidak
   pernah diubah, hanya dibalik. Yang tidak dicatat tertulis "belum dicatat", bukan nol. Penjualan di samping kampanye berasal dari
   laporan Kopi, dengan kalimat bahwa itu bukan bukti sebab-akibat.
5. **AI menulis draf, bukan menerbitkan.** Dua tool LOW: `draft_social_post` (satu draf) dan `draft_content_ideas` (3-7 ide). Keduanya
   hanya untuk task unit Kopi dan orang yang punya `marketing.edit`. Tidak ada tanggal, akun, atau file di dalamnya; orang yang
   melengkapinya dan meminta persetujuan.
6. **Database menjaga hal yang sama.** Role worker agent hanya bisa menambah kiriman `DRAFT` atau `IDEA` di unit Kopi, yang menyebut
   sebuah run dan ditulis atas nama orang yang meminta run itu. Database tidak tahu run mana yang sedang dikerjakan; itu dijaga kode. Ia tidak bisa membaca kiriman, dan API tidak bisa mengaku bahwa sebuah run yang
   menulis sebuah kiriman.
7. **Yang diperlihatkan ke model** hanya nama: produk yang dijual, kanal yang sedang promo, kampanye yang berjalan atau mulai dalam
   dua minggu beserta tujuannya, dan gaya bahasa. Tidak pernah harga, persen, HPP, stok, pesanan, pelanggan, atau angka hasil.
8. **Klaim ditandai, bukan ditolak.** Kata tentang khasiat, keunggulan, sertifikat, dan hadiah ditemukan oleh kode, siapa pun
   penulisnya, dan ditunjukkan ke penulis dan penyetuju. Kata itu bisa saja benar; yang tahu adalah orang.
9. **`publish_social_post` dan permission `social_posts.publish` dihapus.** Tidak ada lagi tool HIGH di registry. Alur persetujuan
   HIGH tetap ada dan tetap diuji, dengan sebuah tool yang hanya ada di tes.
10. **Daftar yang diperlihatkan ke model dibatasi biayanya:** 30 produk, 5 kanal, 3 kampanye, nama 60 huruf, tujuan 200 huruf. Run
    terbesar tetap di bawah US$1 per perintah (ADR-011).

## Alternatives considered

- **Satu tabel untuk rencana dan publikasi:** rencana harus bebas diubah, yang disetujui tidak boleh. Ditolak.
- **Menghapus EXIF dari file asli, bukan menggambar ulang:** format foto menyimpan data di banyak tempat; melupakan satu berarti
  lokasi rumah pelanggan ikut tayang. Ditolak.
- **AI membaca angka hasil lalu menyarankan:** angkanya sedikit, diketik tangan, dan bisa kosong; sarannya akan terdengar lebih yakin
  dari datanya. Ditunda.
- **Menolak draf yang berisi "terbaik" atau "sehat":** daftar kata tidak bisa menilai benar atau salah, dan penulis akan menghindar
  dengan kata lain. Ditolak.
- **Membiarkan AI meminta persetujuan setelah menulis:** melanggar keputusan "agent menyiapkan, orang memutuskan". Ditolak.

## Consequences

- (+) Satu kiriman bisa dilacak dari ide sampai alamatnya, termasuk siapa atau apa yang menulis draf pertamanya.
- (+) Perintah tersembunyi di nama produk, kampanye, atau gaya bahasa paling jauh menghasilkan draf aneh yang dibaca orang.
- (−) Mengisi angka hasil dan mencatat unggahan adalah pekerjaan tangan yang bisa ditinggalkan.
- (−) Untuk Owner, perintah ke AI di unit Kopi dengan daftar penuh memuat uraian sampai kira-kira 3.000 huruf; yang lebih panjang
  bisa ditolak karena batas biaya. Menaikkan batas itu keputusan Owner.
- (−) Marketing Operator tidak bisa mengunggah foto sendiri; itu butuh permission yang belum diputuskan pemilik.
- (−) Mutu tulisan AI dengan model asli belum pernah diuji: evaluasinya siap (dua kelompok soal baru), biayanya belum disetujui.

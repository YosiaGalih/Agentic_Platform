# Phase 8 — Marketing & Social Media: Design

- **Status:** **Disetujui pemilik produk pada 2026-12-31** ("Boleeh, jalankan pengembangan aplikasinya"), dengan rekomendasi di §13
  sebagai jawabannya, termasuk izin barunya. **Selesai dibangun pada 2026-12-31**; bedanya dengan rancangan ini di §15, hasil
  ujinya di `VALIDATION_REPORT.md`.
- **Tanggal:** 2026-12-31
- **Dasar:** permintaan pemilik 2026-12-31 ("lanjutkan semua fitur dan modul untuk dikembangkan kembali");
  `docs/END_TO_END_DESIGN.md` bagian F (kalender kampanye, ide, draf, teks, pratinjau, antrean persetujuan, jadwal, angka
  kinerja, biaya kampanye); `CLAUDE.md` aturan 1, 4, 5, 6, 7; ADR-028 (publikasi dengan tangan).
- Label: **[Pasti]** ada di kode atau dokumen; **[Kemungkinan Besar]** inferensi kuat; **[Menebak]** asumsi.

## 1. Yang harus diterima sejak awal

1. **Tanpa akun yang tersambung, modul ini tidak bisa memposting sendiri dan tidak bisa membaca jumlah tayang atau suka.**
   Orang yang mengunggah, orang yang mengetik angkanya. Yang dijual modul ini adalah keteraturan: satu kalender, satu antrean
   persetujuan, dan catatan apa yang tayang di mana.
2. **Biaya kampanye yang dicatat di sini belum mengurangi laba di laporan Kopi.** Laba lintas unit menunggu modul keuangan
   (Phase 9). Layarnya akan mengatakan itu di samping angkanya.
3. **AI tidak tahu apa yang sedang ramai.** Ia tidak punya internet di aplikasi ini. Idenya datang dari produk, promo, dan gaya
   bahasa yang Anda isi, bukan dari tren.

## 2. Sasaran dan yang bukan sasaran

**Sasaran:** Marketing Operator merencanakan seminggu dalam satu halaman; setiap kiriman punya file, teks, akun, dan tanggal;
orang lain menyetujui tepat itu; yang tayang tercatat beserta alamat dan angkanya; setiap kampanye menunjukkan biaya dan
kirimannya.

**Bukan sasaran:** mengunggah otomatis (M4 Phase 7, izin terpisah); membeli iklan; pesan massal WhatsApp atau email (butuh izin
penerima dan penyedia resmi); membalas komentar; memantau pesaing; mengambil data dari situs media sosial (dilarang desain
induk); akun milik klien (itu Layanan Klien, dengan persetujuan klien).

**Yang dihindari:** antrean persetujuan kedua. Satu kiriman, satu persetujuan, di tempat yang sudah ada.

## 3. Pendekatan yang dipertimbangkan

| | Isi | Untung | Rugi |
|---|---|---|---|
| **A. Kalender di atas `publishing/` (dipilih)** | tabel rencana (`social_posts`, `campaigns`) + permintaan publikasi yang sudah ada, dibuka untuk Kopi dan untuk foto | persetujuan, gerbang hak pakai, label AI, dan catatan alamat sudah diuji; tidak ada jalan kedua untuk menerbitkan | rencana dan publikasi dua catatan yang harus tetap cocok |
| B. Modul terpisah penuh | tabel dan persetujuannya sendiri | bebas dari bentuk yang lama | dua aturan "apa yang boleh tayang"; satu pasti tertinggal |
| C. Tunggu sambungan akun | bangun sekali bersama API resmi | angka kinerja otomatis | menunggu pendaftaran developer, aplikasi online, dan tinjauan platform; tidak ada tanggalnya |

## 4. Alur

```
Ide ──▶ Draf (file + teks + akun + tanggal) ──▶ Menunggu ──▶ Siap ──▶ Tayang ──▶ (Diturunkan)
 ▲            │                                 └────────── satu permintaan publikasi (Phase 7) ──────────┘
 └ orang      └ AI boleh menulis teksnya; orang memakainya, mengubahnya, atau tidak
   atau AI
```

1. **Kalender** (minggu atau daftar; di ponsel daftar): tiap kiriman satu kotak dengan platform, jam rencana, dan status. Yang
   lewat tanggalnya tetapi belum tayang ditandai "Terlewat". Rencana jam hanyalah pengingat; tidak ada yang terkirim sendiri.
2. **Kiriman:** judul, kampanye (boleh kosong), platform, akun, tanggal, produk yang diangkat (boleh kosong), satu video **atau** 1–10
   foto dari Aset, teks, tagar. Tombol **Salin ke platform lain** membuat kiriman kedua.
3. **Minta persetujuan** membekukan isinya menjadi permintaan publikasi. Sejak itu berlaku aturan ADR-028 tanpa kecuali: hash,
   penyetuju lain, verifikasi ulang, langkah unggah dengan tangan, alamat. Ditolak atau dibatalkan mengembalikannya ke Draf.
4. **Angka hasil:** pada kiriman yang tayang, orang mengetik tayangan, suka, komentar, dibagikan, dan klik, dengan tanggal bacanya.
   Setiap isian baris baru; yang lama tidak ditimpa. Kosong ditulis "belum dicatat", tidak pernah nol.
5. **Kampanye:** nama, tujuan (satu kalimat), periode, promo Kopi yang terkait (boleh kosong), rencana biaya. Halamannya
   menampilkan kiriman, angka hasil per kiriman, biaya tercatat dibanding rencana, dan penjualan periode itu **berdampingan**,
   dengan kalimat "bukan bukti bahwa kampanye ini penyebabnya".
6. **Biaya kampanye:** tanggal, jenis (iklan, jasa, bahan, lain-lain), jumlah, catatan. Salah catat dibalik dengan baris baru.

## 5. Gerbang yang berubah

- Unit: `STOCK_VIDEO` dan `KOPI_RETAIL`. Layanan Klien tetap ditolak.
- File: video seperti sekarang; ditambah **foto** (JPEG, PNG) yang bersih, tidak diarsipkan, dan hak pakainya terkonfirmasi. Satu
  permintaan memuat 1 video atau 1–10 foto berurutan; urutannya ikut di hash.
- Instagram ditambahkan bila Anda menyetujuinya (§13): `instagram.com`, teks 2.200, tagar kami batasi 10.
- Teks yang menyebut harga atau promo: harga ditulis sebagai `{{harga:KODE_PRODUK}}` dan diisi dari daftar harga saat **minta
  persetujuan**. Bila harga berubah sebelum tayang, publikasinya ditandai "Harga sudah berubah" dan pengunggah diminta membatalkan.
  Orang tetap boleh mengetik harga sendiri; yang tidak boleh adalah AI.

## 6. AI

Dua tool baru di orchestrator, hanya untuk task unit Kopi dan pemohon dengan `marketing.edit`:

| Tool | Menghasilkan | Batas |
|---|---|---|
| `draft_social_post` | satu kiriman berstatus Draf: judul, platform, teks, tagar, saran gambar dalam kata | tanpa tanggal pasti, tanpa file, tanpa angka: harga hanya lewat placeholder; tidak bisa meminta persetujuan |
| `draft_content_ideas` | 3–7 ide untuk satu minggu | hanya judul dan satu kalimat; orang memilih mana yang menjadi draf |

- Yang dilihat model: nama dan keterangan produk yang dijual, nama promo aktif, gaya bahasa merek, tujuan kampanye. **Tidak**
  dilihat: harga, HPP, stok, pesanan, pelanggan, angka hasil.
- Penyaring angka dari ringkasan harian Kopi dipakai ulang: draf dengan angka atau persen ditolak. Klaim kesehatan dan "terbaik/
  nomor satu" ditandai untuk dibaca orang, karena bisa melanggar aturan periklanan [Kemungkinan Besar].
- `publish_social_post` (hanya simulasi) **dihapus** dari daftar tool; penggantinya alur sungguhan di atas.
- **Gaya bahasa merek:** satu teks pendek per unit (≤ 1.500 huruf), berversi, diisi Owner atau Marketing. Inilah satu-satunya pengetahuan
  merek yang dibaca AI sampai Knowledge Base ada (Phase 9).
- Biayanya memakai batas harian agent yang sudah ada. Otomatisasi mingguan tidak termasuk; bila perlu, diusulkan sesudah evaluasi.

## 7. Permission dan role (perubahan kebijakan, perlu persetujuan)

| Permission baru | Guna | Role |
|---|---|---|
| `marketing.read` | kalender, kampanye, angka hasil | Owner, Administrator, Marketing Operator, Sales/CS, Viewer/Auditor |
| `marketing.edit` | kiriman, kampanye, gaya bahasa, angka hasil, meminta persetujuan (Kopi) | Owner, Administrator, Marketing Operator |
| `marketing.costs.read` | biaya kampanye | Owner, Administrator, Marketing Operator, Finance |
| `marketing.costs.record` | mencatat dan membalik biaya | Owner, Marketing Operator, Finance |

Menyetujui tetap `social.publications.approve` (Owner, Administrator). Stock Video tetap memakai `stock.edit`. `social_posts.publish`
dicabut dari semua role bersama tool simulasinya.

## 8. Data (migrasi `0012_marketing`, bisa dibalik)

`campaigns`, `expenses` (dibuat di sini dengan `campaign_id`, dipakai semua biaya di Phase 9 §4; `numeric(14,2)` IDR, hanya
tambah, pembalikan menunjuk baris asal), `social_posts` (rencana; menunjuk
publikasi yang dibuat darinya), `social_post_assets` (urutan), `post_metrics` (hanya tambah), `brand_voices` (berversi);
`publications` menerima `KOPI_RETAIL` dan daftar file (`publication_files`, termasuk yang sudah ada). Semua ber-`business_unit_id`,
RLS, tes boleh dan ditolak. Status kiriman **dibaca** dari publikasinya, tidak disalin.

## 9. API dan layar

`/marketing/posts`, `/marketing/calendar`, `/marketing/campaigns` (+ `/costs`), `/marketing/posts/{id}/request`, `/metrics`,
`/marketing/brand-voice`. Menu **Marketing & Social Media** (kini "BELUM TERJADWAL"): Kalender, Kampanye, Publikasi (halaman Phase 7,
untuk semua unit), Gaya bahasa. Kartu Marketing di kantor digital: yang terlewat, yang menunggu, yang tayang minggu ini.

Halaman Owner mendapat dua aturan: "ada kiriman terlewat lebih dari 2 hari" dan "tidak ada kiriman direncanakan 7 hari ke depan".

## 10. Keamanan

- Tidak ada token, egress, atau tool yang menerbitkan. Yang baru dalam ancaman: harga lama ikut tayang, foto berisi data orang
  (struk, wajah pelanggan), klaim berlebihan dari AI. Kontrolnya: placeholder harga, janji yang dicentang saat meminta
  persetujuan ("tidak ada wajah atau data pelanggan tanpa izin"), persetujuan orang lain.
- Metadata lokasi foto (EXIF/GPS) dihapus dari salinan yang diunduh untuk diunggah.
- Audit: `marketing.post.*`, `marketing.campaign.*`, `marketing.cost.recorded/reversed`, `marketing.metrics.recorded`.

## 11. Pengujian

Unit (status, placeholder harga, penyaring), integrasi dengan PostgreSQL nyata (isolasi unit, dua orang, harga berubah, pembalikan
biaya), adversarial untuk kedua tool, kasus evaluasi baru, Vitest, E2E satu minggu penuh di 375 px dan di layar lebar.

## 12. Milestone

| | Isi | Selesai bila |
|---|---|---|
| M1 | publikasi untuk Kopi dan foto; kalender dan kiriman | satu kiriman foto Kopi berjalan dari draf sampai alamatnya tercatat |
| M2 | kampanye, biaya, angka hasil, kartu dan aturan Owner | satu kampanye menunjukkan biaya, kiriman, dan angkanya |
| M3 | gaya bahasa, dua tool AI, evaluasi, dokumen, review | draf AI menjadi kiriman yang disetujui orang; semua tes ditolak-nya hijau |

## 13. Yang perlu dari pemilik

Rekomendasi saya ada di kolom kanan; "pakai rekomendasi" sudah cukup sebagai jawaban.

| # | Pertanyaan | Rekomendasi |
|---|---|---|
| 1 | Platform mana untuk Kopi? | TikTok, Facebook, **dan Instagram** |
| 2 | Foto juga, atau hanya video? | foto dan video |
| 3 | Siapa boleh menyetujui kiriman Kopi? | tetap Owner dan Administrator |
| 4 | Izin baru di §7, termasuk Finance melihat dan mencatat biaya kampanye | seperti tabel |

## 14. Risiko

| Risiko | Kemungkinan | Akibat | Penanganan |
|---|---|---|---|
| Mengetik angka hasil terasa merepotkan lalu ditinggalkan | tinggi [Kemungkinan Besar] | laporan kosong | angka boleh kosong selamanya; tidak ada fitur yang bergantung padanya |
| Kalender kosong karena tidak ada yang bertugas | sedang | modul tidak terpakai | aturan Owner "7 hari ke depan kosong" |
| Orang memposting di luar aplikasi | tinggi | catatan tidak lengkap | bisa dicatat belakangan? **Tidak**: tanpa persetujuan tidak ada catatan "tayang"; itu disengaja |

## 15. Yang dibangun berbeda dari rancangan

| Rancangan | Yang dibangun | Mengapa |
|---|---|---|
| §6: AI melihat keterangan produk dan nama promo | hanya nama produk, dan nama kanal yang sedang promo | produk belum punya keterangan dan promo belum punya nama di aplikasi ini (ruling 52) |
| §6: draf dengan angka ditolak | ditolak bersama seluruh rencananya, termasuk kiasan seperti "seribu cerita" dan angka di dalam tagar | kode tidak bisa membedakan kiasan dari tawaran (ruling 63); orang minta lagi |
| §8: satu migrasi `0012_marketing` | tiga: `0012_marketing_posts`, `0013_marketing_campaigns`, `0014_marketing_ai` | satu per milestone, supaya masing-masing bisa dibalik sendiri |
| §8: `publication_files` termasuk yang sudah ada | sama, ditambah `photo_copies`: salinan foto tanpa lokasi | yang disetujui adalah sidik salinan itu, bukan aslinya |
| §9: `/marketing/posts/{id}/metrics` dan `/costs` | sama, ditambah `/marketing/costs/{id}/reverse` | salah catat dibalik, bukan diubah |
| §10: metadata lokasi dihapus dari salinan | hanya untuk **foto**. Video keluar apa adanya | menulis ulang video menurunkan mutunya; keputusan pemilik (`THREAT_MODEL_PHASE8.md` §6) |
| §11: evaluasi dengan model asli | kasusnya ada (13 suite, 94 kasus), belum pernah dijalankan dengan model asli | biayanya belum diizinkan |

Keputusan pembangun yang lain, nomor 1 sampai 73, ada di `BUILD_RULINGS.md`.

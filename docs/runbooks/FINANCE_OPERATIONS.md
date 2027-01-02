# Runbook - Keuangan

- **Lingkup:** biaya dan tagihan semua unit, bukti, bulan yang dikunci, hasil per unit, arus kas, piutang, dan pengingatnya.
- **Terkait:** `docs/phase-9/DESIGN.md`, ADR-030, `security/THREAT_MODEL_PHASE9.md`, `KOPI_OPERATIONS.md`, `CLIENT_OPERATIONS.md`,
  `STOCK_OPERATIONS.md`.

## 1. Yang harus dipahami dulu

- **Aplikasi tidak membayar apa pun.** Ia mencatat uang yang Anda bayar sendiri.
- **Hasil sebuah bulan hanya sebaik biaya yang dicatat.** Selama ada tulisan "Biaya belum dicatat", hasilnya terlalu bagus.
- **Ini bukan laporan pajak.** Untuk konsultan pajak, unduh CSV-nya.
- **Jangan dicatat dua kali.** Belanja bahan lewat Penerimaan Barang, uang dari laci lewat Kas Laci, potongan marketplace lewat pesanan, dan biaya
  kampanye di halaman kampanyenya. Semuanya sudah dibaca laporan.

## 2. Siapa mengerjakan apa

| Pekerjaan | Role |
|---|---|
| Melihat Keuangan | Owner, Finance, Auditor |
| Mencatat, menandai dibayar, membalik biaya | Owner, Finance |
| Menyetujui atau menolak biaya di atas Rp 2.000.000; membalik yang sudah disetujui | Owner, dengan verifikasi ulang |
| Mengunci bulan | Owner, dengan verifikasi ulang |
| Biaya "Bersama" | hanya role untuk seluruh perusahaan, bukan role satu unit |

Administrator tidak melihat Keuangan. Auditor melihat semua angka, tetapi hanya bisa membuka baris biaya dan royalti.

## 3. Setiap bulan

1. **Sales & Finance > Biaya & Tagihan > Catat biaya:** gaji, sewa, listrik, langganan. Tanggal biaya menentukan bulan hasilnya; tanggal
   bayar menentukan bulan arus kasnya. Sesudah tersimpan, tambahkan foto struknya.
2. Biaya yang sama seperti bulan lalu: buka yang lama, **Salin untuk bulan ini**, periksa, kirim.
3. Yang belum dibayar dicatat sebagai **Belum dibayar (tagihan)** dengan jatuh temponya, lalu **Tandai sudah dibayar…** setelah lunas.
4. Owner memutuskan yang menunggu (`Tampilkan: Menunggu persetujuan`).
5. Bandingkan **Arus Kas** dengan mutasi rekening dan isi laci. Royalti tidak ada di sana; halaman itu menyebut jumlahnya. Biaya yang sudah dibayar
   tetapi menunggu atau ditolak juga disebut, tidak dijumlahkan.
6. Bila semuanya cocok, Owner membuka bulannya di **Keuangan** dan menekan **Kunci**. **Tidak ada pembuka kunci.**

## 4. Bila tertahan

| Kode | Arti | Tindakan |
|---|---|---|
| `MONTH_LOCKED` | tanggal biaya atau bayarnya di bulan yang dikunci | catat dengan tanggal di bulan berjalan dan sebut bulannya di catatan |
| `MONTH_WAITS` | masih ada biaya bertanggal bulan itu yang menunggu | setujui, tolak, atau tarik dulu |
| `MONTH_NOT_OVER`, `MONTH_ALREADY_LOCKED` | bulannya belum selesai, atau orang lain lebih dulu | - |
| `SELF_APPROVAL` | yang mencatat bukan yang menyetujui (Owner dikecualikan, dan itu tercatat) | minta Owner |
| `INVALID_EXPENSE_TRANSITION` | orang lain memutuskan, menarik, atau membayar lebih dulu | muat ulang halamannya |
| `EXPENSE_ALREADY_REVERSED` | sudah dibalik | catat yang benar sebagai biaya baru |
| `TOO_MANY_PROOFS`, `PROOF_NOT_CLEAN` | lebih dari lima bukti; atau belum selesai dipindai atau ditolak pemindai | tunggu; bila lama, `MEDIA_OPERATIONS.md` §3 |
| `IDEMPOTENCY_KEY_REUSED` | kunci yang sama untuk isi yang berbeda | muat ulang formulirnya |

- **Biaya kecil ikut menunggu:** pada hari yang sama, orang yang sama sudah mencatat jenis dan penerima yang sama, dan jumlahnya bersama-sama lewat
  Rp 2.000.000. Itu disengaja.
- **Salah catat:** **Balik…** dengan alasan, lalu catat yang benar. Di bulan terkunci, pembaliknya masuk hari ini.

## 5. Bila sebuah angka terasa salah

1. Klik angkanya: daftar barisnya adalah seluruh isi angka itu. Tidak ada koreksi tersembunyi.
2. Bandingkan dasar hitungnya (tulisan kecil di bawah nama baris). Hasil dan arus kas memang berbeda: bahan dihitung saat dijual di hasil dan saat
   dibeli di arus kas.
3. Kopi: jalankan `python -m app.cli kopi-verify-stock` bila HPP atau selisih stoknya janggal (`KOPI_OPERATIONS.md`).
4. Baris milik modul lain diperbaiki di modulnya. Keuangan tidak punya tombol untuk itu. Belanja bahan yang salah ketik: batalkan penerimaannya
   (`KOPI_OPERATIONS.md` §5), jangan lewat opname.
5. "Belum dihitung: n baris royalti hanya punya nilai kotor" berarti laporannya tidak menyebut potongan pajaknya. Impor ulang dengan kolom bersih bila
   ada (`STOCK_OPERATIONS.md`); aplikasi tidak menebaknya.
6. Bulan yang dikunci masih bisa berubah oleh laporan royalti atau pembayaran klien yang datang belakangan; hanya biayanya yang terkunci.

## 6. Pengingat Owner

| Aturan | Kapan | Bisa diatur |
|---|---|---|
| Tagihan jatuh tempo | 3 hari sebelumnya dan sesudah lewat | 0-30 hari |
| Biaya menunggu keputusan | sesudah 1 hari | 0-14 hari |
| Bulan lalu belum ada biaya | unit yang punya uang masuk atau keluar | nyala atau mati |
| Hasil bulan lalu minus | per unit | nyala atau mati |

Diatur di **Ringkasan & Rekomendasi > Aturan rekomendasi > Atur aturan**. Pemberitahuan pagi memakai hitungan yang sama.

## 7. Cadangan

Biaya, riwayat, dan bukti ada di PostgreSQL dan penyimpanan file yang sama dengan yang lain (`BACKUP_RESTORE.md`). Bukti tidak ikut
pembersihan 30/90 hari.

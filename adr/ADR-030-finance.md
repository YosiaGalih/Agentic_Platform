# ADR-030 - Keuangan lintas unit: catatan biaya dan laporan yang membaca unit

- Status: Accepted (Phase 9, M1)
- Date: 2026-12-31
- Terkait: `docs/phase-9/DESIGN.md`, `docs/phase-9/BUILD_RULINGS.md`; `backend/app/domains/finance/`; migrasi `0015_finance`; ADR-017
  (royalti), ADR-019 (uang klien), ADR-021 dan ADR-022 (Kopi), ADR-024 (penjadwal), ADR-029 (biaya kampanye).

## Context

Laporan Kopi berhenti di laba kotor. Gaji, sewa, listrik, dan langganan tidak tercatat di mana pun, jadi tidak ada yang bisa menjawab apakah
sebuah unit untung. Tiga unit mencatat uang dengan cara berbeda: Kopi saat pesanan dikonfirmasi, Klien saat uang diterima, Stock saat
laporan royalti diposting, sebagian dalam dolar.

## Decision

1. **Satu tabel `expenses` untuk semua unit,** yang sudah dibuat Phase 8 untuk kampanye. `business_unit_id` kosong berarti "Bersama": biaya
   seluruh perusahaan. Barisnya hanya terlihat oleh sesi yang melihat semua unit aktif (`app.sees_every_unit()`).
2. **Laporan membaca, tidak menyalin.** Hasil per unit, arus kas, dan piutang dihitung SQL dari pesanan, pembayaran, stok, dan royalti
   yang sudah ada. Setiap angka adalah jumlah baris dari satu query, dan query yang sama menampilkan barisnya.
3. **Dua tanggal.** Tanggal biaya menentukan bulan hasilnya, tanggal bayar menentukan bulan arus kasnya. Tagihan adalah biaya tanpa tanggal
   bayar.
4. **Hasil tidak dijumlahkan antar-unit,** karena saat pengakuannya berbeda. Yang dijumlahkan hanya uang rupiah yang benar-benar bergerak.
   Royalti tidak ada di arus kas: aplikasi tahu laporannya, bukan hari uangnya masuk rekening. Yang tidak dihitung selalu disebut di sampingnya:
   royalti, baris royalti tanpa nilai bersih, dan biaya yang sudah dibayar tetapi menunggu atau ditolak.
5. **Biaya tidak pernah diubah atau dihapus.** Koreksinya baris cermin dengan jumlah negatif. Database yang menjaganya.
6. **Di atas Rp 2.000.000 menunggu** `finance.expenses.approve` dengan verifikasi ulang; yang dipecah pada hari, jenis, dan penerima yang sama
   ikut menunggu, juga bila tersebar di beberapa kampanye. Biaya kampanye memakai aturan yang sama. Yang menunggu tidak dihitung, tetapi selalu ditampilkan di samping hasilnya.
7. **Bulan dikunci Owner, sekali untuk semua unit, tanpa pembuka kunci.** Trigger `trg_expenses_guard` menolak biaya dan pembayaran di
   bulan itu untuk setiap role. Kuncinya tidak membekukan angka unit; itu dijaga tutup hari Kopi dan aturan modul masing-masing.
8. **Tidak ada AI di sini.** Tidak ada tool agent yang membaca atau menulis biaya, dan kalimat pengingat Owner ditulis kode.

## Alternatives considered

- **Buku besar debit-kredit:** mengubah semua unit dan butuh orang yang paham akun; aplikasi akuntansi melakukannya lebih baik. Ditolak.
- **Hanya ekspor ke aplikasi akuntansi:** Owner tetap tidak melihat hasilnya di sini. Ditolak.
- **Menyimpan angka laporan per bulan:** salinan yang bisa berbeda dari sumbernya. Ditolak; bila nanti lambat, dibuat sebagai cache yang bisa
  dihitung ulang.
- **Membagi biaya bersama ke tiga unit dengan persentase:** persentasenya tebakan dan mengubah hasil setiap unit. Ditolak; ditampilkan
  terpisah.
- **Membuka kunci bulan:** laporan yang sudah dibaca bisa berubah diam-diam. Ditolak; koreksi masuk bulan berjalan.

## Consequences

- (+) Hasil sebuah bulan bisa ditelusuri sampai pesanan, pembayaran, dan struknya.
- (+) Tidak ada angka yang diketik dua kali: belanja bahan dan kas keluar laci dibaca dari Kopi.
- (−) Hasilnya hanya sebaik biaya yang dicatat. Bulan tanpa biaya ditandai "biaya belum dicatat", tidak bisa lebih dari itu.
- (−) Ini bukan pembukuan pajak: tidak ada penyusutan, utang, neraca, atau hitungan pajak.
- (−) Orang yang memecah pembayaran ke hari atau penerima berbeda tetap bisa melewati batas; Owner melihatnya di daftar.
- (−) Proses penjadwal sekarang boleh membaca jumlah uang (bukan nama) untuk menghitung pengingat pagi.

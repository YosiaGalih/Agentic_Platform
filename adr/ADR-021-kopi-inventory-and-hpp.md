# ADR-021 - Persediaan dan HPP KOPI BUKA TUTUP: pergerakan, rata-rata bergerak, stok negatif, opname

- Status: Accepted (Phase 5)
- Date: 2026-12-23
- Terkait: `docs/phase-5/DESIGN.md` bagian 5.1, 5.2, 6, 8 dan 18 (#2, #6-#8, #20); IMPLEMENTATION_PLAN Task 1-7
  (Review Focus 1) dan review M1; `backend/app/domains/kopi/` (`costing.py`, `inventory.py`, `receipts.py`,
  `waste.py`, `production.py`, `adjustments.py`, `catalog.py`, `orders.py`); `backend/app/cli.py`
  (`kopi-verify-stock`); migrasi `0007_kopi_retail`; ADR-017 (uang tanpa float), ADR-019 (koreksi lewat entri
  baru), ADR-022.

## Context

KOPI BUKA TUTUP menjual minuman yang diracik per pesanan (`RACIK`) dan kopi botol produksi sendiri (`STOK`).
Pemilik ingin tahu HPP per gelas dan laba kotor per hari, tetapi pencatatan dilakukan barista di tablet di sela
melayani: penerimaan barang diketik dari nota, bahan olahan (sirup, konsentrat) dibuat dalam batch, stok sering
dihitung terlambat, dan pesanan tidak boleh tertahan karena stok di sistem belum diperbarui. CLAUDE.md aturan 5
mewajibkan HPP, nilai persediaan, dan laba dihitung layanan backend yang pasti dalam transaksi database, bukan oleh
model; aturan 3 dan 12 mewajibkan otorisasi di server dan fail closed. Kesalahan yang paling mungkin bukan serangan
dari luar, tetapi salah ketik (total per kilo diketik sebagai per gram), stok yang hilang tanpa jejak, dan biaya
lama yang berubah diam-diam sehingga laporan bulan lalu ikut berubah.

## Decision

1. **Persediaan adalah daftar pergerakan; saldo hanya cache yang selalu bisa dicocokkan.**
   - Kebenaran ada di `kopi_stock_movements`: hanya sisip (trigger `guard_kopi_append_only` menolak `UPDATE` dan
     `DELETE` untuk setiap role), nomor urut `seq`, jumlah bertanda sesuai jenisnya (CHECK tanda per jenis dan
     pasangan jenis/sumber), biaya per unit, nilai, `on_hand_after`, `avg_after`, sumber (jenis + id), pencatat,
     dan tanggal bisnis.
   - Jenis pergerakan: `PENERIMAAN`, `PEMAKAIAN_PESANAN`, `PENJUALAN_STOK`, `PRODUKSI_PAKAI`, `PRODUKSI_HASIL`,
     `WASTE`, `PENYESUAIAN`, `PEMBALIKAN`, masing-masing dengan sumber tetap (`RECEIPT`, `ORDER`, `ORDER_CANCEL`,
     `PRODUCTION`, `WASTE`, `STOCK_COUNT`). Pergerakan yang salah jenis, tanda, atau sumber adalah kesalahan program
     (`check_move` melempar `ValueError`, 500), ditolak sebelum menulis.
   - `kopi_stock_balances` (satu baris per barang: `on_hand`, `avg_cost`) ditulis hanya oleh `inventory.post()`, dalam
     transaksi yang sama dengan pergerakannya, setelah mengunci baris saldo `FOR UPDATE` dalam urutan barang
     (mencegah deadlock antar pesanan yang memakai bahan sama). Baris saldo tidak pernah dihapus atau dipindah
     barang/unit (`guard_kopi_balance_change`); sisipan pertama wajib `on_hand = 0` dan `avg_cost = 0`.

2. **Biaya rata-rata bergerak per barang, per satuan dasar (`costing.py`, `Decimal` + `ROUND_HALF_UP`).**
   - Barang masuk `q` dengan biaya `c`: bila `on_hand > 0`, `avg' = (on_hand x avg + q x c) / (on_hand + q)`
     dibulatkan 6 desimal; bila `on_hand <= 0`, `avg' = c` (stok negatif tidak ikut merata-ratakan).
   - Barang keluar dinilai `-(q x avg)` 4 desimal; `avg` tidak berubah.
   - Biaya per unit penerimaan = total baris (rupiah bulat) / jumlah dasar, 6 desimal. Satuan beli dikonversi
     dengan faktor tetap barang (misalnya `KG` = 1000 gram).

3. **Stok negatif boleh, dinilai pada rata-rata saat itu, dan ditandai.**
   - Konfirmasi pesanan, waste, dan produksi tetap jalan walau stok tidak cukup (DESIGN 18 #7): pesanan tidak boleh
     menunggu stok di sistem. Pergerakan keluar dari saldo negatif tetap bernilai `q x avg` saat itu.
   - Ditandai, tidak dicegah: konfirmasi mengembalikan `stock_warnings` untuk barang yang akan di bawah nol; daftar
     stok membawa flag `negative` dan `below_min`; laporan harian memuat `current_stock` (stok negatif atau di bawah
     minimum); placeholder `{{stok_menipis}}` menyebut barang negatif dan menipis (urut kode, paling banyak lima
     nama lalu "dan N lainnya").
   - Penyelesaiannya lewat penerimaan yang terlambat dicatat atau lewat opname (butir 7).

4. **Barang jadi `PRODUK_JADI` dibuat sistem untuk setiap produk `STOK`.**
   - Membuat produk `STOK` sekaligus membuat barang `PJ_<kode produk>` berjenis `PRODUK_JADI`, satuan `PCS`, tanpa
     satuan beli. CHECK `ck_kopi_items_finished_goods` mengikat jenis itu ke awalan `PJ_` (dua arah); orang yang
     mengetik kode berawalan `PJ_` ditolak `CODE_RESERVED`.
   - Barang jadi hanya masuk lewat produksi batch (`PRODUKSI_HASIL`); penerimaan menolaknya dengan field error
     `produced_item`. Penjualan produk `STOK` mengurangi barang itu (`PENJUALAN_STOK`).

5. **Produksi batch.** Pemegang `kopi.inventory.record` memilih resep `PRODUKSI` yang aktif dan jumlah batch. Setiap
   bahan dipakai sebagai `PRODUKSI_PAKAI` pada rata-rata saat itu; hasil nyata (boleh beda dari hasil standar) masuk
   sebagai `PRODUKSI_HASIL` dengan biaya per unit = nilai bahan terpakai / hasil nyata. Baris resep diambil di bawah
   kunci baris resep (`FOR NO KEY UPDATE`), sehingga aktivasi versi baru menunggu.

6. **HPP dibekukan di baris pesanan saat konfirmasi.**
   - `RACIK`: HPP per unit = jumlah per bahan (resep dasar + selisih pilihan terpilih) x (1 + waste %) x `avg`
     bahan (`racik_hpp`, 4 desimal). `STOK`: `avg` barang jadinya, 4 desimal.
   - Dihitung di bawah kunci saldo yang sama dengan pemotongan stok, lalu disimpan di `kopi_order_lines`
     (`hpp_unit`, `hpp_total`) bersama versi resep, harga, dan pilihan. Trigger menjaga snapshot itu ditulis sekali
     saat konfirmasi dan tidak pernah berubah.
   - Laporan menjumlahkan snapshot, tidak menghitung ulang dari biaya sekarang: harga atau biaya yang naik kemudian
     tidak mengubah laporan lama.
   - HPP tidak memuat overhead (sewa, gaji, listrik); laporan menyebutnya "laba kotor" dengan catatan (DESIGN 18 #3).

7. **Opname diajukan satu orang, diputuskan orang lain; selisih dihitung ulang saat diputuskan.**
   - Pengaju (`kopi.inventory.record`) memasukkan hasil hitung untuk 1-200 barang aktif, masing-masing sekali.
     Formulir tidak menampilkan saldo sistem (hitung buta). Backend menyimpan `system_quantity_at_count` dan
     `counted_at`; `counted_at` diambil setelah kunci saldo, sehingga setiap pergerakan yang sudah tercatat lebih tua
     dari hitungan.
   - Satu barang paling banyak di satu opname `PENDING` (409 `ITEM_IN_PENDING_COUNT`), supaya dua opname tidak
     menyesuaikan stok yang sama dua kali.
   - Penyetuju memegang `kopi.inventory.approve` (Finance, Owner), bukan pengaju (`SELF_APPROVAL`; Owner global
     dikecualikan dan diaudit `own_request`), dengan step-up. Aturan yang sama berlaku untuk menolak. Opname
     diputuskan sekali (`STOCK_COUNT_NOT_PENDING`; trigger menolak jumlah hitung yang berubah).
   - Saat disetujui, selisih = hasil hitung - jumlah pergerakan barang itu dengan `created_at <= counted_at`. Jadi
     penjualan atau waste yang tercatat di antara hitungan dan persetujuan tetap berlaku di atas penyesuaian.
     Selisih bukan nol menjadi `PENYESUAIAN` bernilai rata-rata saat itu, bertanggal bisnis hari persetujuan, setelah
     `ensure_open` (ADR-022). Audit `kopi.stock_count.approved` memuat paling banyak 50 selisih
     (`differences_truncated`); semua selisih tetap ada di baris opname dan pergerakan.
   - Hitungan di atas nol untuk barang yang `avg_cost`-nya 0 dan belum pernah punya `PENERIMAAN` atau
     `PRODUKSI_HASIL` ditolak (`no_opening_cost`): stok awal masuk lewat penerimaan dengan sumber bayar `LAINNYA`,
     bukan lewat opname bernilai Rp 0 yang menyeret rata-rata berikutnya.

8. **Salah ketik biaya: `cost_jump` di pratinjau dan konfirmasi kedua; tanpa void penerimaan.**
   - `POST /kopi/receipts/preview` mengembalikan jumlah dasar dan biaya per unit setiap baris, dan
     `cost_jump = avg > 0 dan (c > 3 x avg atau 3 x c < avg)`: dua arah, faktor 3, tidak ditandai bila belum ada
     rata-rata. Rata-rata itu sendiri hanya terlihat oleh `kopi.costs.read`.
   - Pratinjau tidak menulis apa pun. Layar mengirim tubuh yang sama dengan yang dipratinjau; setiap perubahan baris
     membuang pratinjau, dan "Simpan" membuka konfirmasi kedua yang mengulang peringatan `cost_jump`.
   - Baris bertanda tetap boleh dicatat (bisa jadi harga memang naik). Tidak ada void penerimaan di Phase 5. Perbaikan:
     opname ke 0 yang disetujui orang lain, lalu penerimaan ulang dengan sumber `LAINNYA` pada total yang benar
     (penerimaan pada `on_hand <= 0` mengambil biaya masuk sebagai rata-rata baru). Langkahnya ditulis di
     `docs/runbooks/KOPI_OPERATIONS.md` (Task 16).
   - Penerimaan: tanggal datang paling lama 30 hari sebelum hari bisnis berjalan, tetapi pergerakannya bertanggal hari
     bisnis berjalan; satu barang sekali per penerimaan; `KAS_LACI` juga butuh `kopi.cash.record` dan menulis
     `KAS_KELUAR` di transaksi yang sama (ADR-022).

9. **Waste dicatat tanpa persetujuan, dengan alasan, dan dilaporkan** (DESIGN 18 #8): pergerakan `WASTE` pada
   rata-rata saat itu, terlihat di laporan harian bersama nilai pesanan batal "sudah dibuat".

10. **Presisi dan tipe.** Jumlah `numeric(14, 3)` dalam satuan dasar; biaya per unit `numeric(18, 6)` (Rp per gram
    bisa < 1); nilai pergerakan dan HPP `numeric(18, 4)`; uang (harga, total, pembayaran) rupiah bulat
    `numeric(14, 2)` dengan `currency_code = 'IDR'` (ADR-022). Tidak ada float. HPP dibulatkan ke rupiah bulat
    (`ROUND_HALF_UP`) hanya untuk tampilan, narasi agent, dan CSV; JSON laporan tetap 4 desimal.

11. **Biaya hanya untuk pemegang `kopi.costs.read`** (Finance, Owner). Sales/CS mencatat penerimaan (mereka yang
    mengetik totalnya) tetapi tidak melihat rata-rata, nilai stok, HPP, atau margin; API mengirim `null` dan UI
    menyembunyikan kolomnya.

12. **`python -m app.cli kopi-verify-stock`.** Membaca sebagai role runtime di dalam RLS setiap unit
    `KOPI_RETAIL`, membandingkan setiap saldo dengan pergerakannya (`on_hand` = jumlah `quantity`, dan
    `on_hand_after` pergerakan terbaru = `on_hand`), lalu mencetak JSON `{command, ok, items_checked,
    mismatched_item_ids}`. Keluar 0 bila cocok, 1 bila ada yang tidak cocok. Tidak mengubah apa pun dan tidak
    mencetak kredensial database.

## Alternatives considered

- **Saldo dihitung dari pergerakan pada setiap baca (tanpa tabel saldo).** Ditolak: konfirmasi pesanan butuh kunci
  per barang dan rata-rata saat itu; menjumlahkan seluruh riwayat di setiap pesanan makin lambat seiring umur toko.
  Tabel saldo + verifikasi memberi kunci yang jelas tanpa membuang sumber kebenaran.
- **FIFO atau biaya standar.** Ditolak: FIFO butuh lapisan per penerimaan dan alokasi per pesanan yang mahal dan sulit
  dijelaskan ke barista; biaya standar butuh pembaruan manual. Rata-rata bergerak cukup untuk toko kecil dan langsung
  mengikuti harga bahan yang naik di semua varian (DESIGN 18 #28).
- **Menolak konfirmasi bila stok tidak cukup.** Ditolak (DESIGN 18 #7): penerimaan sering dicatat setelah barang
  dipakai; kasir yang tertahan akan berhenti mencatat, dan kebocoran pencatatan lebih mahal daripada stok negatif
  yang ditandai.
- **Opname langsung mengubah saldo, atau disetujui pengajunya sendiri.** Ditolak: opname adalah cara paling mudah
  menutup kehilangan; empat mata dan step-up membuatnya terlihat (CLAUDE.md aturan 4 untuk tindakan yang tidak bisa
  dibatalkan).
- **Selisih opname dihitung terhadap saldo saat disetujui.** Ditolak: penjualan di antara hitungan dan persetujuan
  akan ikut "dihapus" oleh penyesuaian.
- **Void atau edit penerimaan.** Ditolak untuk Phase 5: mengedit biaya yang sudah dipakai pesanan berikutnya akan
  menulis ulang rata-rata dan HPP yang sudah dibekukan. Koreksi lewat entri baru menjaga jejak (pola ADR-019).
- **Menolak `cost_jump`.** Ditolak: harga bahan memang bisa melompat (musim, pemasok baru); penanda + konfirmasi kedua
  menahan salah ketik tanpa memblokir kenyataan.
- **HPP dihitung ulang dari biaya sekarang di laporan.** Ditolak: laporan lama berubah setiap harga susu naik.

## Consequences

- (+) Setiap perubahan stok punya pergerakan, pencatat, sumber, dan tanggal bisnis; tidak ada pergerakan yang diedit
  atau dihapus oleh role aplikasi mana pun.
- (+) HPP dan laba kotor laporan lama stabil; angka dihitung `Decimal` di backend dan dijumlahkan SQL.
- (+) Pesanan tidak tertahan oleh stok; stok negatif terlihat di layar, laporan, dan dasbor.
- (+) Salah ketik biaya yang paling umum (per kilo vs per gram, nol kelebihan) ditandai sebelum tersimpan.
- (+) Penyesuaian opname butuh dua orang dan MFA segar, kecuali Owner global yang diaudit `own_request`.
- (-) Saldo bisa disimpangkan oleh kode API yang salah: role API punya `UPDATE (on_hand, avg_cost, updated_at)` di
  `kopi_stock_balances`, jadi database tidak menolak tulisan langsung ke saldo. Pendeteksinya `kopi-verify-stock`,
  yang hanya memeriksa jumlah, tidak memeriksa `avg_cost`, dan belum dijadwalkan (dijalankan orang).
- (-) Dengan stok negatif, nilai persediaan tidak lagi sama dengan jumlah nilai pergerakan: barang yang keluar saat
  negatif dinilai pada rata-rata lama, lalu penerimaan berikutnya mengganti rata-rata dengan biaya baru. Uji properti
  `costing` hanya menjamin kecocokan (dalam batas pembulatan) untuk riwayat yang tidak pernah negatif.
- (-) Produk `STOK` yang terjual sebelum ada produksi tercatat (rata-rata 0) mendapat HPP 0 di snapshot-nya, dan
  snapshot itu tidak pernah diperbaiki. Penandanya hanya stok negatif barang jadinya.
- (-) Rounding: nilai `PRODUKSI_HASIL` (hasil x biaya per unit 6 desimal) bisa berbeda sepersekian rupiah dari nilai
  bahan terpakai; CSV yang membulatkan HPP per baris bisa tidak sama persis dengan ringkasan (minor yang ditunda).
- (-) `cost_jump` adalah oracle kasar rata-rata (faktor 3) bagi orang tanpa `kopi.costs.read` yang mencoba-coba
  total di pratinjau (minor M1 #12, dicatat di threat model).
- (-) Konfirmasi kedua hanya ada di layar: skrip yang memanggil API langsung tidak melihatnya (penanda adalah
  peringatan salah ketik, bukan otorisasi). Penerimaan pertama sebuah barang (rata-rata 0) tidak bertanda, jadi biaya
  pertama yang salah ketik baru terlihat di penerimaan berikutnya atau saat opname (ruling review akhir).
- (-) Perbaikan salah ketik penerimaan butuh dua langkah dan terlihat sebagai penyusutan di laporan.
- (-) Opname yang lupa diputuskan menahan barangnya dari opname lain sampai ditolak.

## Catatan as-built (beda dari DESIGN.md)

- Jenis barang keempat `PRODUK_JADI` (DESIGN 5.1 #1 hanya menyebut `BAHAN`/`BAHAN_OLAHAN`/`KEMASAN`): barang
  `PJ_<kode>` dibuat otomatis untuk produk `STOK`, kode `PJ_` dicadangkan (`CODE_RESERVED`), dan barang jadi ditolak
  di penerimaan (`produced_item`, perbaikan M1 #4). Mengganti nama produk `STOK` tidak mengganti nama barang `PJ_`-nya,
  dan barang `PJ_` bisa diarsipkan sendiri (minor M1 #9).
- Stok awal: opname di atas nol untuk barang tanpa biaya ditolak `no_opening_cost` (ruling M1 #2); stok awal adalah
  penerimaan `LAINNYA`. DESIGN tidak menyebut jalur stok awal.
- Satu opname `PENDING` per barang (`ITEM_IN_PENDING_COUNT`) dan penolakan opname yang juga butuh orang lain dan
  step-up: DESIGN tidak menyebutnya (ruling Task 6).
- Opname berisi 1-200 baris; persetujuan tanpa body (baris dikunci dan harus `PENDING`); audit persetujuan memotong
  daftar selisih di 50.
- `cost_jump`, pratinjau penerimaan, dan konfirmasi kedua berasal dari IMPLEMENTATION_PLAN (Review Focus 1), bukan
  DESIGN; ambangnya dua arah (> 3x atau < 1/3 rata-rata). Konfirmasi kedua hanya menampilkan biaya per satuan dasar,
  belum per satuan beli (minor M1 #13).
- Tidak ada void penerimaan (ruling M1 #3); koreksi lewat opname ke 0 dan penerimaan `LAINNYA`.
- Penerimaan menolak barang yang sama dua kali dalam satu nota (ruling Task 5); tanggal datang boleh sampai 30 hari
  ke belakang, pergerakan tetap bertanggal hari bisnis berjalan.
- Watermark opname membandingkan waktu jam dinding (`created_at <= counted_at`); pergerakan yang berpacu dengan
  pengajuan bisa terserap ke hitungan (minor M1 #6). Biaya per unit dan jumlah resep tanpa batas gabungan, sehingga
  input absurd berakhir 500 overflow numerik (minor M1 #7). Barang yang diarsipkan dengan sisa stok tersembunyi dari
  layar Bahan & Stok dan tidak bisa diopname (minor M1 #8), tetapi sisa stoknya masih bisa dibuang sebagai waste.
- Kartu stok membaca per halaman berdasarkan `seq`; daftar penerimaan, waste, dan batch berhenti di 200 baris dengan
  `truncated` (minor M1 #11: layar tanpa filter periode).
- `kopi-verify-stock` tidak ada di DESIGN sebagai nama perintah ("perintah verifikasi", 5.2); bentuk dan kode keluar
  ditetapkan di ruling Task 5.

## Addendum (Phase 9): penerimaan yang salah ketik dibatalkan

- **Status:** Accepted, 2026-12-31. Menggantikan keputusan 8 di atas untuk bagian "tanpa void penerimaan" (ruling M1 #3).
- **Mengapa berubah:** opname ke 0 lalu penerimaan ulang membuat stoknya benar, tetapi laporan Keuangan (ADR-030) membaca pergerakan yang sama:
  selisih opname menjadi kerugian yang tidak pernah terjadi, dan penerimaan kedua menjadi uang keluar kedua.
- **Keputusan:** `POST /kopi/receipts/{id}/void`, oleh pemegang `kopi.inventory.record` dan `kopi.inventory.approve` (untuk `KAS_LACI` juga
  `kopi.cash.record`), bukan pencatatnya (Owner global dikecualikan, `own_request`), dengan alasan dan step-up, sekali per penerimaan. Tabel
  `kopi_receipt_voids` hanya menerima baris baru (migrasi `0016_receipt_voids`).
- **Stok tetap buku pergerakan.** Pembatalan menulis `PENERIMAAN_BATAL` pada hari usaha berjalan dengan jumlah dan nilai penerimaannya. Saldo dan
  rata-rata barang dihitung ulang dari pergerakan sesudah penerimaan itu, seolah ia tidak pernah ada (`inventory.average_of`). Pergerakan lama
  tidak diubah; `kopi-verify-stock` tetap berlaku.
- **Yang tidak ikut berubah:** HPP pesanan yang sudah dikonfirmasi dan batch yang sudah jadi (snapshot), dan laci pada hari yang sudah ditutup.
- **Batas:** barang yang menunggu opname menahan pembatalan (`ITEM_IN_PENDING_COUNT`). Barang yang sudah diopname sesudah penerimaan perlu
  dihitung lagi, karena opname itu sudah mengeluarkan kelebihannya.
- `LAINNYA` sekarang berarti "tanpa bayar" (stok awal, pemberian) dan tidak dihitung sebagai uang keluar.

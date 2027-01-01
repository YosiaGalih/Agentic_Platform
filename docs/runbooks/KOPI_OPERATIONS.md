# Runbook - Operasi KOPI BUKA TUTUP (Phase 5)

- **Lingkup:** pengaturan pertama (jam pergantian hari, kanal, potongan platform, promo, kebijakan diskon, pemasok),
  katalog, resep dan harga, layar kasir, diskon, pembayaran, pembatalan dan refund, penerimaan barang, produksi,
  waste, stock opname, kas laci, tutup hari, pencairan marketplace, laporan, draf agent, `kopi-verify-stock`, dan
  reset data Kopi lokal. Berlaku untuk lokal (Docker Compose). Bagian produksi ditandai **[PRODUKSI]**.
- **Terkait:** `docs/phase-5/DESIGN.md` (§18 keputusan pembangun), ADR-021, ADR-022, addendum #4 ADR-008,
  `security/THREAT_MODEL_PHASE5.md`, `AGENT_OPERATIONS.md`, `INCIDENT_RESPONSE.md`, `BACKUP_RESTORE.md`,
  `LOCAL_DEVELOPMENT.md`.
- **Halaman:** `/kopi` (ringkasan), `/kopi/kasir`, `/kopi/orders` dan `/kopi/orders/{id}`, `/kopi/refunds`,
  `/kopi/products` dan `/kopi/products/{id}`, `/kopi/items` dan `/kopi/items/{id}`, `/kopi/receipts` (Pembelian),
  `/kopi/production`, `/kopi/stock-counts`, `/kopi/waste`, `/kopi/cash` (Kas laci), `/kopi/day-close`,
  `/kopi/payouts`, `/kopi/reports`, `/kopi/settings`; panel "Draf agent Kopi" di halaman task.

Semua angka uang dan biaya (rupiah bulat, HPP dari rata-rata bergerak, total, selisih, harapan kas) dihitung
backend; layar tidak menjumlah sendiri. Tidak ada yang dihapus atau diedit setelah tercatat: koreksi selalu entri
baru (dibalik, penyesuaian opname, setoran Owner).

## 1. Siapa boleh apa

| Pekerjaan | Izin | Peran bawaan |
|---|---|---|
| Pengaturan Kopi, barang, produk, resep, harga, kanal, potongan, promo, kebijakan diskon, pemasok, jam pergantian hari | `kopi.catalog.manage` | Owner |
| Kasir: membuat, mengonfirmasi, menyelesaikan, membatalkan pesanan; mencatat dan membalik pembayaran; pelanggan baru | `kopi.orders.manage` | Sales/CS (kasir), Owner |
| Membaca pesanan dan refund | `kopi.orders.read` | Sales/CS, Finance, Owner |
| Menyetujui atau menolak diskon di atas batas | `kopi.discounts.approve` + step-up | Owner |
| Meminta refund, mencatat refund sudah dibayar, membatalkan refund | `kopi.refunds.request` | Sales/CS, Finance, Owner |
| Menyetujui atau menolak refund | `kopi.refunds.approve` + step-up | Owner |
| Penerimaan barang, produksi, waste, mengajukan opname | `kopi.inventory.record` | Sales/CS, Owner |
| Menyetujui atau menolak opname | `kopi.inventory.approve` + step-up | Finance, Owner |
| Melihat HPP dan rata-rata biaya | `kopi.costs.read` | Finance, Owner |
| Kas laci: modal awal, kas keluar, melihat laci | `kopi.cash.record` | Sales/CS, Finance, Owner |
| Setoran dan pengambilan Owner; pratinjau dan tutup hari (tutup: step-up) | `kopi.dayclose.manage` | Finance, Owner |
| Pencairan marketplace | `kopi.payouts.record` | Finance, Owner |
| Laporan dan kartu laba | `kopi.reports.read` | Finance, Owner |
| Melihat katalog | `kopi.catalog.read` | semua peran di atas, Administrator, Marketing Operator, Viewer/Auditor |

- Step-up (MFA <= 15 menit) hanya untuk: menyetujui/menolak opname, menerbitkan/mengakhiri promo, menyetujui/menolak
  diskon, menyetujui/menolak refund, dan tutup hari. Menerbitkan harga atau potongan, mengaktifkan resep, dan
  mengubah pengaturan lain tidak meminta step-up (tetap diaudit).
- Opname, diskon, dan refund diputuskan **orang lain** daripada pengaju (`409 SELF_APPROVAL`); untuk diskon,
  pengajunya adalah pembuat pesanan. Owner global dikecualikan dan tercatat `own_request` (chip "Diputuskan Owner
  atas pengajuannya sendiri").
- Finance tidak memegang `kopi.orders.manage` (tidak bisa mencatat atau membalik pembayaran) dan tidak memegang
  `kopi.inventory.record` (tidak bisa mencatat penerimaan, produksi, atau waste).
- Pengguna lokal: `kasir@kbt.test` (Sales/CS unit `KOPI_RETAIL`), `finance@kbt.test` (Finance, tanpa batas unit),
  `owner@kbt.test` (Owner), `kopi@kbt.test` (Marketing Operator, hanya baca katalog). `sales@kbt.test` adalah
  Sales/CS Client Services dan tidak melihat Kopi.

## 2. Urutan pengaturan pertama

Owner, di Pengaturan Kopi lalu Bahan & Stok dan Produk & Harga; urutan yang sama dipakai
`frontend/e2e/phase5.spec.ts`.

1. **Jam pergantian hari** (panel "Jam pergantian hari usaha"): "Hari usaha dimulai pukul (WIB)" 00:00-06:00,
   bawaan 04:00 (unit yang belum pernah menyimpan memakai 4). Tanggal usaha = tanggal WIB dikurangi jam itu: pesanan
   pukul 01:30 masuk hari usaha sebelumnya. "Simpan jam". Baca bagian 10 langkah 9 sebelum mengubahnya nanti.
2. **Kanal** ("Kode kanal", "Nama kanal", "Jenis kanal", "Tambah kanal"): satu "Langsung (kasir, WhatsApp)" dan satu
   "Marketplace" per aplikasi pesan-antar. Kanal baru mulai dengan potongan versi 1 sebesar 0 %.
3. **Potongan platform** kanal marketplace: "Potongan platform <nama> (%)" 0-50, "Terbitkan potongan". Kanal
   Langsung tidak boleh berpotongan (`400 FEE_NOT_ALLOWED`). Versi yang terbit tidak pernah berubah.
4. **Kebijakan diskon**: "Diskon manual tanpa persetujuan, paling banyak (%)" 0-100, "Terbitkan kebijakan". Tanpa
   kebijakan terbit, batasnya 10 %.
5. **Pemasok** (opsional): "Nama pemasok", "Catatan pemasok (opsional)", "Tambah pemasok". Tanpa rekening.
6. **Barang** (Bahan & Stok, "Bahan baru"): Kode (huruf besar, angka, `_`; tetap setelah dibuat; awalan `PJ_`
   dicadangkan), Nama, Jenis (Bahan, Bahan olahan, Kemasan), Satuan dasar, satuan beli opsional (nama dan isi
   berdua), Stok minimum. Barang diarsipkan, tidak dihapus; arsip ditolak `ITEM_IN_USE` selama resep aktif memakainya.
7. **Produk** ("Produk baru"): "Racik (dibuat per pesanan)" atau "Stok (produksi batch)". Produk Stok otomatis
   membuat barang jadi `PJ_<kode>` (Produk jadi, PCS).
8. **Resep produksi** untuk Bahan olahan dan barang `PJ_` (halaman barang, "Resep produksi"): baris bahan, "Hasil
   standar per batch", "Simpan draf", "Aktifkan resep". Tanpa grup pilihan (`400 OPTIONS_NOT_ALLOWED`).
9. **Resep penjualan** produk Racik (halaman produk): baris bahan dan kemasan, "Susut (%)" 0-50, grup "Pilih satu
   (wajib)" dan "Tambahan (opsional)" (paling banyak 8 grup, 12 pilihan per grup), "Simpan draf", "Aktifkan resep".
   Masalah tampil sebagai `RECIPE_INVALID` (bagian 17). Mengaktifkan memensiunkan versi lama; resep aktif atau
   pensiun tidak diubah (`RECIPE_LOCKED`): "Buat versi baru".
10. **Harga** ("Ubah harga"): "Harga dasar (Rp)" 1-10.000.000, "Harga <kanal> (Rp, opsional)", dan "Tambahan <KODE>
    (Rp)" untuk setiap pilihan resep (bawaan 0), "Terbitkan harga". Setiap pilihan yang dipilih kasir butuh baris
    tambahan di versi harga terbaru: setelah resep mendapat pilihan baru, **terbitkan harga lagi**, atau pesanan
    ditolak `OPTION_PRICE_MISSING`. Harga baru berlaku untuk pesanan berikutnya.
11. **Stok awal** dicatat sebagai penerimaan dengan "Sumber uang" Tanpa bayar pada nilai sebenarnya (bagian 5); nilainya masuk
    stok, bukan arus kas. Opname di
    atas nol untuk barang yang belum pernah diterima atau diproduksi ditolak (`no_opening_cost`), agar stok awal
    tidak masuk dengan biaya Rp 0 dan menyeret rata-rata. Lalu **modal awal** laci (bagian 9).

Produk bisa dijual di kasir bila punya harga dan, untuk Racik, resep penjualan aktif; selain itu tombolnya mati.

## 3. Layar kasir

`/kopi/kasir`, untuk `kopi.orders.manage`. Draf pesanan disimpan di server dan dihargai ulang setiap dibaca (harga,
promo, potongan, kebijakan diskon terbaru); angka di layar selalu dari API.

1. Pilih "Kanal". Ketuk produk, pilih opsi ("Pilih satu" sudah terisi bawaannya), "Tambah ke pesanan"; ubah jumlah
   dengan [-] dan [+].
2. "Diskon": Tanpa diskon, Persen (%), atau Rupiah, "Nilai diskon", "Terapkan diskon". Diskon persen dibanding batas
   apa adanya; diskon rupiah dibanding bagiannya dari (subtotal - promo). Di atas batas: "Menunggu persetujuan
   diskon Owner". "Tunda, pesanan baru" memarkir draf; Owner memutuskan dari detail pesanan ("Putuskan diskon",
   step-up), kasir menekan "Periksa persetujuan". Perubahan apa pun membuat keputusan gugur (`ORDER_CHANGED` saat
   diputuskan, `DISCOUNT_ABOVE_POLICY` saat dikonfirmasi).
3. Pelanggan (opsional) dan "Catatan (opsional)" + "Simpan catatan".
4. "Konfirmasi" mengirim total yang terlihat. Bila harga, promo, atau potongan berubah sejak itu:
   `ORDER_TOTAL_CHANGED` dan layar memuat ulang; periksa total bersama tamu lalu konfirmasi lagi. Konfirmasi memberi
   nomor `PSN/YYYYMMDD/NNNN`, menyimpan snapshot harga dan HPP per baris, dan mengambil stok. Stok boleh minus.
5. "Menu berubah: N baris tidak dijual lagi.": tekan "Hapus baris yang tidak dijual"; tidak ada baris yang
   dibuang diam-diam.
6. Panel "Pembayaran": Tunai, QRIS, Transfer (kanal Langsung) atau Marketplace (kanal marketplace), "Jumlah (Rp)",
   "Referensi" (wajib untuk QRIS dan Transfer), "Catat pembayaran"; boleh beberapa pembayaran per pesanan. Aplikasi
   tidak menghitung kembalian: catat jumlah milik toko, bukan uang yang diserahkan tamu (lebih dari sisa ditolak
   `OVERPAYMENT`).
7. Pembayaran masuk **hari usaha saat dicatat**, bukan hari pesanannya: bayar-nanti kemarin yang dilunasi hari ini
   masuk kas hari ini.
8. "Tandai selesai": kanal Langsung harus lunas, atau dicentang "Bayar nanti (pelanggan tercatat)" dengan "Pelanggan
   yang membayar nanti" (`PAY_LATER_NEEDS_CUSTOMER`). Pesanan marketplace boleh selesai tanpa pembayaran; uangnya
   diperiksa lewat pencairan (bagian 12).
9. Draf yang lewat jam pergantian hari tidak bisa dikonfirmasi (`ORDER_DAY_PASSED`): batalkan dan ambil ulang.
10. **Menagih yang bayar nanti:** menu "Pelanggan", centang "Hanya yang belum lunas". Buka namanya untuk melihat pesanan
    mana yang masih tersisa, lalu buka pesanannya dan catat pembayarannya di sana. Nomor telepon hanya tampil bagi
    Sales/CS dan Owner. Nama atau nomor yang salah belum bisa diubah: arsipkan, lalu catat yang baru.

## 4. Promo pesan-antar

Promo kanal dibuat Owner di depan, agar kasir tidak menunggu persetujuan saat pengemudi menunggu (DESIGN §18 #22).

1. Pengaturan Kopi, kanal marketplace: "Promo (%)" 1-90, "Mulai" (tidak sebelum tanggal usaha hari ini), "Selesai"
   (tidak sebelum Mulai, paling lambat 92 hari setelahnya), "Terbitkan promo" (step-up). Dua promo Aktif di kanal
   yang sama tidak boleh bertumpuk (`PROMO_OVERLAP`).
2. Promo berlaku otomatis untuk pesanan kanal itu yang tanggal usahanya di dalam periode, dan tidak dihitung terhadap
   batas diskon manual.
3. Hitungannya: promo = subtotal x promo %, dibulatkan ke rupiah; total = subtotal - promo - diskon manual; potongan
   platform = total x potongan % (perkiraan; angka nyata dari pencairan). Promo mengurangi total pesanan dan
   penjualan bersih toko.
4. Promo kanal adalah promo yang ditanggung toko (DESIGN §5.1 #8), dan panel promo menyebutnya begitu.
5. Mengubah persen: "Akhiri promo" (step-up; berlaku seketika; mengakhiri promo yang sudah berakhir tidak berbuat
   apa-apa), lalu terbitkan promo baru. Draf yang terbuka ikut dihargai ulang (`ORDER_TOTAL_CHANGED` saat konfirmasi).

## 5. Penerimaan barang dan salah ketik

Pembelian (`/kopi/receipts`), panel "Penerimaan baru", untuk `kopi.inventory.record`; "Sumber uang" Kas laci juga
butuh `kopi.cash.record`.

1. Pemasok (atau "Tanpa pemasok"), "Tanggal terima" (30 hari ke belakang sampai hari ini), "Sumber uang" (Kas laci,
   Transfer atau QRIS, Tanpa bayar), "Catatan (opsional)", 1-50 baris: setiap barang sekali, jumlah dalam satuan dasar atau satuan
   beli, dan **total yang dibayar untuk baris itu** dalam rupiah bulat, bukan harga per satuan.
2. "Periksa penerimaan" menampilkan jumlah dasar dan harga per satuan dasar. "Harga per satuan jauh berbeda dari
   biasanya — periksa jumlah dan total" muncul bila harga per satuan lebih dari 3x atau kurang dari 1/3 rata-rata
   (biasanya total diketik per kilo, atau kelebihan satu nol). Baris bertanda tetap boleh disimpan; rata-ratanya
   hanya terlihat oleh `kopi.costs.read`.
3. "Simpan penerimaan", lalu "Periksa sekali lagi harga per satuan dasar:" dengan "Kembali" atau "Ya, harga per
   satuan sudah benar".
4. Pergerakan stok dicatat pada **tanggal usaha hari ini**, apa pun "Tanggal terima"-nya. Kas laci dengan total > 0
   otomatis menulis Kas keluar sebesar total pada tanggal yang sama: jangan catat Kas keluar manual untuk belanja itu.
5. Barang jadi (`PJ_`) tidak diterima (`produced_item`); barang itu datang dari produksi.

**Salah ketik atau tercatat dua kali.** Penerimaan tidak diubah; ia dibatalkan, lalu ditulis lagi dengan benar.

1. Owner menekan "Batalkan…" di baris penerimaannya ("Penerimaan terakhir"), menulis alasan, dan masuk ulang dengan MFA.
   Barangnya keluar lagi dari stok hari ini, dan rata-ratanya dihitung ulang seolah penerimaan itu tidak pernah ada.
2. Dibayar dari laci dan harinya belum ditutup: Kas keluarnya ikut dibalik. Harinya sudah ditutup: laci hari itu tetap; bila uangnya
   memang kembali ke laci, Owner mencatat Setoran Owner.
3. Catat penerimaan yang benar seperti biasa, dengan sumber uang yang sebenarnya.
4. Barang yang **sudah diopname sesudah** penerimaan itu harus dihitung lagi: opname tersebut sudah mengeluarkan kelebihannya.
5. HPP pesanan yang sudah dikonfirmasi dan batch yang sudah jadi tidak berubah (snapshot).

Ditolak bila barangnya masih menunggu opname (`ITEM_IN_PENDING_COUNT`) atau sudah pernah dibatalkan (`RECEIPT_ALREADY_VOIDED`).
Jangan memakai opname ke 0 dan penerimaan ulang: di Keuangan itu terbaca sebagai kerugian dan belanja dua kali.

## 6. Produksi dan waste

**Produksi** (`/kopi/production`, `kopi.inventory.record`):

1. "Pilih barang hasil…" (Bahan olahan atau Produk jadi aktif). Tanpa resep produksi aktif: "Barang ini belum punya
   resep produksi aktif."
2. "Jumlah batch" (boleh pecahan, mis. 0.5; > 0 sampai 100), "Hasil sebenarnya" (> 0), "Catat produksi".
3. Bahan keluar sebesar resep x batch pada rata-rata bergerak; hasil masuk dengan nilai bahan itu dibagi hasil
   sebenarnya. Hasil di bawah standar menaikkan biaya per satuan: itulah susut yang sebenarnya.
4. Bahan boleh minus; catat penerimaan dulu agar biayanya benar. Resep yang dipensiunkan sementara itu ditolak
   `RECIPE_NOT_ACTIVE`: muat ulang. Produksi tidak bisa dibatalkan; salah catat diperbaiki lewat opname.

**Waste** (`/kopi/waste`): barang, "Jumlah terbuang", "Alasan" (<= 200), "Catat waste". Langsung tercatat tanpa
persetujuan, dinilai pada rata-rata, tidak bisa dibatalkan (koreksi lewat opname). Sisa stok barang yang sudah
diarsipkan tetap bisa di-waste.

## 7. Stock opname

1. Sales/CS (`/kopi/stock-counts`): isi "Hitungan <KODE>" untuk 1-200 barang (kosongkan yang tidak dihitung),
   "Catatan (opsional)", "Ajukan opname". Formulir tidak menampilkan saldo sistem (hitung buta). Barang yang masih
   menunggu di opname lain ditolak `ITEM_IN_PENDING_COUNT` (detail barang dan opname yang menahannya).
2. Finance atau Owner, orang lain, step-up: tabel Barang, Dihitung, "Saldo saat diajukan", Selisih; "Setujui
   opname", atau "Tolak opname" dengan "Alasan penolakan" dan "Kirim penolakan". Yang sudah diputuskan:
   `STOCK_COUNT_NOT_PENDING`.
3. Saat disetujui, selisih = hitungan - saldo pada saat hitungan dicatat, sehingga penjualan sesudah menghitung tidak
   terhapus ("Selisih saat disetujui"). Penyesuaian dicatat pada tanggal usaha persetujuan, dinilai rata-rata.
   Penolakan tidak mengubah stok.
4. Barang refund yang kembali dan masih layak jual dicatat lewat opname; refund sendiri tidak mengubah stok.

## 8. Batal atau refund

| Situasi | Jalan |
|---|---|
| Draf atau "Menunggu diskon" | "Batal" di kasir atau "Batalkan pesanan" dengan "Alasan pembatalan"; stok belum diambil |
| Dikonfirmasi, belum ada uang | "Batalkan pesanan", alasan, dan "Sudah dibuat?": "Belum dibuat (stok kembali)" membalik setiap pergerakan pada biayanya sendiri, bertanggal hari ini; "Sudah dibuat (dicatat sebagai waste pesanan batal)" membiarkan stok terpakai |
| Dikonfirmasi, sudah ada pembayaran | `ORDER_HAS_PAYMENTS`: balik pembayaran dulu (selama harinya terbuka), atau selesaikan lalu refund |
| Selesai | tidak bisa dibatalkan; refund |
| Pembayaran salah metode atau jumlah | "Balik" di detail pesanan, "Alasan pembalikan", "Balik pembayaran", lalu catat yang benar |

**Membalik pembayaran** hanya selama tanggal usaha pembayaran itu belum ditutup, sekali per pembayaran, dan tidak bila
uang yang tersisa kurang dari refund yang sedang ditahan (`PAYMENT_NOT_REVERSIBLE`, `details.reason` `REFUNDS`).
Setelah harinya ditutup, pembayaran tidak bisa dibalik; selisihnya sudah tercatat di tutup hari itu.

**Refund** (uang kembali untuk pesanan yang sudah dibayar):

1. Detail pesanan, "Minta refund" (`kopi.refunds.request`): "Bisa direfund: X", "Jumlah refund (Rp)", "Cara
   pengembalian" (sesuai kanal), "Alasan", "Kirim permintaan". Batasnya uang diterima dikurangi refund yang diminta,
   disetujui, atau sudah dibayar (`REFUND_EXCEEDS_RECEIVED`, detail `refundable`).
2. Owner di Refund Kopi (saringan bawaan "Menunggu persetujuan"): "Setujui refund" atau "Tolak" dengan "Alasan
   penolakan", step-up, **sebelum** uang keluar.
3. Bayar manual, hanya setelah "Disetujui, belum dibayar"; lalu "Sudah dibayar", "Referensi pembayaran" (wajib untuk
   transfer), "Catat sudah dibayar". Refund selesai masuk **hari usaha saat dicatat**: refund tunai mengurangi
   harapan kas hari itu, QRIS dan transfer mengurangi harapan metodenya.
4. Tidak jadi dibayar: "Batalkan" dengan "Alasan pembatalan refund". Status pembayaran pesanan menjadi "Refund
   sebagian" atau "Refund penuh".

## 9. Kas laci dan koreksinya (DIBALIK)

Kas laci (`/kopi/cash`) menampilkan laci tanggal usaha hari ini, termasuk entri yang dibalik. Isi "Jenis", "Jumlah
(Rp)" (1-100.000.000), "Alasan", "Catat".

| Jenis | Siapa | Pakai untuk |
|---|---|---|
| Modal awal | `kopi.cash.record` | uang kembalian di laci saat buka |
| Kas keluar | `kopi.cash.record` | uang laci yang dibayarkan, selain belanja barang (itu lewat penerimaan dengan Kas laci) |
| Setoran Owner | `kopi.dayclose.manage` | uang yang dimasukkan Owner |
| Pengambilan Owner | `kopi.dayclose.manage` | uang yang diambil dari laci (setor ke bank, dibawa Owner) |

**Koreksi:** "Balik", "Alasan pembalikan", "Balik entri". Syaratnya: status Tercatat, sekali saja, sebelum harinya
ditutup, izin jenisnya (jenis Owner butuh `kopi.dayclose.manage`), dan bukan Kas keluar dari penerimaan
(`CASH_NOT_REVERSIBLE`). "Entri tidak dihapus: tetap tampil sebagai dibalik dengan alasannya, dan harapan kas laci
ikut berubah." Setelah membalik, catat entri yang benar. Kasir melihat daftar laci, tetapi tidak harapan kasnya
(pratinjau tutup hari butuh `kopi.dayclose.manage`).

**[PRODUKSI]** Peran aplikasi tidak bisa menghapus baris laci (grant dan trigger), tetapi superuser PostgreSQL bisa.
Batasi akses superuser; backup dan rantai audit (`make audit-verify`) menunjukkan bila itu terjadi.

## 10. Tutup hari dan selisih

Finance atau Owner (`kopi.dayclose.manage`), halaman "Tutup hari" (`/kopi/day-close`), step-up.

1. **Sebelum menghitung:** setiap pesanan Dikonfirmasi tanggal itu selesai atau dibatalkan (`OPEN_ORDERS`, detail
   nomor pesanan), dan setiap pesanan Langsung yang selesai lunas atau bayar-nanti (`UNPAID_DIRECT_ORDERS`; catat
   pembayaran yang kurang, yang masuk hari ini). Draf tidak menahan tutup hari.
2. **Hitung:** "Tunai dihitung (Rp)" dari laci, "QRIS menurut mutasi (Rp)" dan "Transfer menurut mutasi (Rp)" dari
   mutasi. Tabel Metode, Harapan, Dihitung, Selisih, dengan rincian Modal awal, Tunai diterima, Refund tunai, Kas
   keluar, Setoran Owner, Pengambilan Owner, QRIS diterima, Refund QRIS, Transfer diterima, Refund transfer.
3. **Harapan** tunai = modal awal + tunai diterima - refund tunai selesai - kas keluar + setoran Owner - pengambilan
   Owner; QRIS dan transfer = diterima - refund selesai dengan metode itu. Hanya yang Tercatat (yang dibalik tidak
   dihitung) dan bertanggal usaha itu.
4. **Selisih** = dihitung - harapan: minus berarti kurang, plus berarti lebih, nol tampil "(cocok)". Selisih apa pun
   wajib "Catatan selisih" (<= 500; `NOTE_REQUIRED`). Penutup melihat Harapan saat menghitung: hitung laci dulu,
   baru bandingkan. Catatan, audit, dan modal awal besok adalah pengamannya.
5. "Tutup hari…" aktif bila angka pratinjau sama dengan yang diketik, tidak ada pesanan yang menahan, dan catatan
   yang dibutuhkan sudah ditulis; dialog "Tutup hari" atau "Batal". Saat step-up angka ikut di alamat halaman dan
   catatan disimpan di tab; bila browser menolak penyimpanan, ketik ulang catatan setelah MFA.
6. Bila penutup juga mencatat pembayaran atau kas laci tanggal itu, penutupan tercatat "ditutup oleh pencatat" dan
   layar memperingatkannya. Bila bisa, minta orang lain menghitung dan menutup.
7. **Setelah ditutup** tidak ada yang bisa dicatat atau diubah pada tanggal itu: pesanan, pembayaran, refund selesai,
   kas laci, dan pergerakan stok ditolak `DAY_CLOSED` (diaudit `kopi.day.denied`) untuk semua peran, juga oleh
   trigger database. **Tidak ada pembukaan ulang.** Koreksi untuk tanggal yang sudah lewat dicatat di hari usaha
   berjalan. Draf tanggal itu tetap draf selamanya.
8. **Menutup hari berjalan lebih awal** diizinkan, tetapi sampai jam pergantian berikutnya tidak ada pesanan,
   pembayaran, refund, kas laci, penerimaan, produksi, waste, atau persetujuan opname yang bisa dicatat; dialog
   memperingatkannya. Tutup setelah penjualan terakhir. Tanggal sesudah hari ini: `DAY_NOT_STARTED`.
9. **Jam pergantian hari** diubah siang atau sore hari. Antara tengah malam dan jam yang lebih akhir dari keduanya
   (lama atau baru) aplikasi menolaknya dengan `DAY_IS_TURNING`, karena perubahan itu akan memindahkan hari usaha yang
   sedang berjalan ke tanggal lain yang mungkin sudah ditutup. Entri yang sudah tercatat tidak pernah pindah tanggal.
   Perubahannya diaudit (`kopi.settings.changed`, lama dan baru).

Laporan harian bertanda "Sementara" sampai tanggalnya ditutup, lalu "Final".

## 11. Tanggal yang lupa ditutup

1. Halaman Tutup hari menampilkan "Hari usaha sebelumnya yang belum ditutup:" dengan tombol per tanggal: paling banyak
   31 tanggal sebelum tanggal yang dibuka, yang punya pembayaran, entri kas, pesanan dikonfirmasi, atau refund
   selesai dan belum ditutup, terbaru dulu. Urutan menutup bebas; aplikasi tidak mewajibkan yang lama dulu.
2. Tanggal yang hanya berisi pergerakan stok (waste, produksi, opname) atau hanya draf **tidak pernah muncul**;
   laporannya tetap "Sementara". Bila perlu ditutup juga, buka `/kopi/day-close?date=YYYY-MM-DD`.
3. Pesanan Dikonfirmasi yang tertinggal: selesaikan (pembayaran yang kurang masuk hari ini) atau batalkan ("Belum
   dibuat" mengembalikan stok bertanggal hari ini; butuh hari ini terbuka).
4. Isi hitungan dari catatan malam itu. Bila laci malam itu tidak dihitung, jangan menyalin Harapan diam-diam: tulis
   di "Catatan selisih" bagaimana angkanya diperoleh. Kartu "Tutup hari kemarin" di `/kopi` menunjukkan Sudah/Belum.

## 12. Pencairan marketplace

"Pencairan marketplace" (`/kopi/payouts`), Finance atau Owner (`kopi.payouts.record`), tanpa step-up.

1. "Kanal marketplace", "Periode dari", "Periode sampai" (1-62 hari termasuk kedua ujung, tidak melewati hari usaha
   berjalan; `PAYOUT_PERIOD_INVALID`), "Jumlah masuk rekening (Rp)", "Referensi mutasi bank" (<= 64), "Catatan
   (opsional)", "Catat pencairan". Periode kanal yang sama tidak boleh bertumpuk (`PAYOUT_PERIOD_OVERLAP`); kanal
   Langsung ditolak (`NOT_A_MARKETPLACE_CHANNEL`); kanal yang sudah diarsipkan tetap bisa.
2. Harapan = jumlah (total - potongan platform) pesanan Dikonfirmasi dan Selesai kanal itu dalam periode, dikurangi
   refund marketplace yang selesai untuk pesanan itu. Selisih = masuk - harapan; minus berarti platform membayar
   kurang dari perkiraan (mis. potongan nyata berbeda dari perkiraan). Tulis penjelasannya di catatan.
3. Harapan dihitung ulang setiap dibaca: refund yang selesai belakangan menggeser Harapan dan Selisih pencairan lama;
   audit menyimpan angka saat dicatat. Pembayaran marketplace pada tanggal yang dicakup dianggap terverifikasi di
   laporan harian.
4. Pencairan tidak bisa diubah atau dibalik, dan periodenya tidak bisa dicatat ulang. Periksa kanal, periode, dan
   jumlah terhadap mutasi sebelum menyimpan; kesalahan dilaporkan ke Owner dengan buktinya.

## 13. Laporan

"Laporan Kopi" (`/kopi/reports`, `kopi.reports.read`), tab Harian dan Periode.

- Laba kotor = penjualan bersih - potongan platform - HPP, bukan laba bersih. HPP dari snapshot saat konfirmasi:
  kenaikan harga bahan sesudahnya tidak mengubah laporan lama. Layar membulatkan ke rupiah; API menyimpan 4 desimal.
- Tanggal sesudah hari usaha berjalan ditolak (`in_future`); periode paling lama 366 hari dan tidak terbalik
  (`PERIOD_TOO_LONG`). Pesanan batal "Sudah dibuat" tampil sebagai waste pesanan batal.
- "Unduh CSV" (`kopi-laporan-periode.csv`): semua sel dikutip, sel yang diawali karakter rumus diberi `'`. HPP per
  baris CSV dibulatkan sendiri, jadi jumlah kolomnya bisa berbeda satu rupiah dari ringkasan.
- Kartu di `/kopi`: penjualan bersih hari ini, laba kotor kemarin (setelah ditutup), tutup hari kemarin, stok
  menipis atau minus, antrean diskon, opname, dan refund (bagi yang berhak memutuskan).

## 14. Draf agent Kopi

Dua tool (`request_hpp_preview`, `draft_kopi_daily_summary`) hanya untuk task unit `KOPI_RETAIL`. Agent tidak pernah
menulis angka, mencatat, atau mengirim pesan (`send_client_message` ditolak di unit ini).

- Pemohon run butuh `kopi.catalog.read` dan `kopi.costs.read` (pratinjau HPP) atau `kopi.reports.read` (ringkasan).
  Finance tidak bisa memulai run (tanpa izin run dan task) dan kasir tidak memegang kedua izin itu, jadi **dalam
  praktik hanya Owner** yang mendapat draf; Finance bisa membaca dan mengisi draf. Ini keputusan pemilik produk
  (2026-12-24, ADR-008 addendum #4); mengubahnya berarti mengubah `policy.py` lalu `sync-rbac`.
- Panel "Draf agent Kopi": "Hitung" (pratinjau HPP, `kopi.costs.read`) menghitung dengan rata-rata, harga, dan
  potongan hari ini tanpa menyimpan; "Isi angka" lalu "Salin" (ringkasan, `kopi.reports.read`) mengisi placeholder
  dari laporan harian dengan izin pembaca.
- Ringkasan untuk hari ini atau sampai 31 hari ke belakang, <= 1500 karakter, paling banyak 30 baris. Angka hanya
  sebagai `{{jumlah_pesanan}}`, `{{penjualan_bersih}}`, `{{potongan_platform}}`, `{{hpp}}`, `{{laba_kotor}}`,
  `{{produk_terlaris}}`, `{{kanal_terbesar}}`, `{{selisih_kas}}`, `{{stok_menipis}}`, `{{waste}}`.
- Isi ringkasan setelah hari itu ditutup: sebelumnya angkanya masih bisa berubah, dan panel tidak menandainya.
  `{{stok_menipis}}` selalu stok saat ini, juga untuk ringkasan hari lalu (minor yang ditunda M-3, M-4).
- Snapshot agent dibatasi (30 produk, 96 pilihan, 50 barang, 10 kanal); di luar itu agent menolak dan orang memakai
  layar HPP langsung. Penolakan di langkah run terbaca `business_rule:unknown_product`, `unknown_option`,
  `option_selection_invalid` (dua pilihan di satu grup "Pilih satu", atau tambahan melebihi batas grup),
  `unknown_item`, atau `date_out_of_range`. Operasi agent lainnya: `AGENT_OPERATIONS.md`.

## 15. `kopi-verify-stock`

Memeriksa setiap saldo stok Kopi terhadap pergerakannya: barang ditandai bila saldo berbeda dari jumlah pergerakannya,
atau bila `on_hand_after` pergerakan terakhir berbeda dari saldo. Hanya membaca, sebagai peran runtime di dalam RLS
unit `KOPI_RETAIL`. Tidak ada target make; jalankan seperti `make audit-verify`:

```bash
docker compose run --rm --no-deps migrate python -m app.cli kopi-verify-stock
```

Keluaran satu baris JSON, mis. `{"command": "kopi-verify-stock", "items_checked": 12, "mismatched_item_ids": [],
"ok": true}`; exit 0 bila cocok, exit 1 bila ada `mismatched_item_ids`. Jalankan setelah restore drill dan setelah
insiden database. **[PRODUKSI]** Exit 1 adalah insiden (`INCIDENT_RESPONSE.md`): simpan keluarannya, jangan
memperbaiki saldo dengan SQL, dan jangan mengoreksi lewat opname sebelum penyebabnya diketahui.

## 16. Database lokal: reset data Kopi dan E2E Phase 5

`0007_kopi_retail` bertambah selama Phase 5 karena belum dirilis. Database lokal dengan bentuk lamanya gagal dengan
"relation app.kopi_orders does not exist". **Hanya untuk database lokal:** downgrade menghapus semua tabel Kopi
beserta isinya; jangan pernah di lingkungan lain (**[PRODUKSI]**: backup dulu, `BACKUP_RESTORE.md`).

```bash
docker compose run --rm --no-deps migrate alembic downgrade 0006_client_services
docker compose run --rm --no-deps migrate     # upgrade head, sync-rbac, sync-agents, seed-dev, audit-verify
# atau hapus SEMUA volume lokal (database dan object storage), bukan hanya Kopi:
make reset && make up
```

E2E `phase5.spec.ts` menutup hari usaha berjalan unit `KOPI_RETAIL` dev, yang tidak bisa dibuka lagi. Run kedua pada
hari usaha yang sama berhenti di tes pertama ("business day X of the dev KOPI_RETAIL unit is already closed by an
earlier run"): reset data Kopi seperti di atas, atau jalankan lagi setelah jam pergantian hari. Tes yang berjalan
melewati 04:00 WIB bisa gagal `ORDER_DAY_PASSED`; ulangi setelah jam itu.

## 17. Kode error

Error validasi selalu `400 VALIDATION_FAILED` dengan field dan kode per field (mis. `out_of_range`, `duplicate`,
`unknown`, `invalid_code`, `reserved`, `no_opening_cost`, `produced_item`, `before_business_date`, `in_future`,
`not_for_marketplace`). Kode umum: `401 STEP_UP_REQUIRED` (ulang MFA lalu ulangi aksi), `403 PERMISSION_DENIED`
(diaudit; minta peran yang tepat), `403 SCOPE_DENIED` (unit di luar cakupan), `404 NOT_FOUND` (tidak ada, atau
milik unit lain), `409 CONFLICT` (umum), `409 IDEMPOTENCY_KEY_REUSED` (kunci yang sama untuk isi lain: periksa
daftar sebelum mencatat lagi), `409 VERSION_CONFLICT` (data diubah orang lain: muat ulang), `409 NOT_A_KOPI_UNIT`
(unit bukan KOPI BUKA TUTUP).

**Katalog, resep, harga, kanal, persediaan**

| Kode | Arti | Tindakan |
|---|---|---|
| `409 CODE_TAKEN` | kode sudah dipakai di unit | pilih kode lain |
| `400 CODE_RESERVED` | kode diawali `PJ_` | awalan itu milik barang jadi |
| `409 ITEM_IN_USE` | resep aktif memakai barang yang diarsipkan | pensiunkan resepnya (versi baru tanpa barang itu) |
| `409 RECIPE_LOCKED` | resep aktif atau pensiun, atau bukan draf saat diaktifkan | "Buat versi baru" |
| `409 RECIPE_INVALID` | resep tidak bisa diaktifkan (`details.problems`) | perbaiki masalah yang disebut |
| `409 RECIPE_NOT_ACTIVE` | resep produksi bukan yang aktif | muat ulang, pakai resep aktif |
| `400 OPTIONS_NOT_ALLOWED` | resep produksi diberi grup pilihan | hapus grupnya |
| `409 OPTION_USAGE_NEGATIVE` | pilihan mengurangi bahan melebihi resep (400 di pesanan) | ubah selisih pilihan di resep |
| `400 UNKNOWN_OPTION_CODE` | tambahan harga untuk pilihan yang tidak ada di resep | muat ulang harga |
| `400 FEE_NOT_ALLOWED` | potongan bukan 0 di kanal Langsung | kanal Langsung tanpa potongan |
| `409 PROMO_OVERLAP` | promo Aktif lain di kanal itu bertumpuk | akhiri promo lama atau geser tanggal |
| `409 ITEM_IN_PENDING_COUNT` | barang masih menunggu di opname lain | putuskan opname itu dulu |
| `409 STOCK_COUNT_NOT_PENDING` | opname sudah diputuskan | muat ulang |
| `409 SELF_APPROVAL` | pengaju memutuskan sendiri (opname, diskon, refund) | minta orang lain; Owner global dikecualikan |
| `400 PERIOD_TOO_LONG` | periode > 366 hari atau terbalik | perpendek periode |

Masalah `RECIPE_INVALID`: `NO_LINES`, `ITEM_KIND_NOT_ALLOWED`, `ITEM_INACTIVE`, `OUTPUT_IN_LINES`, `DEFAULT_COUNT`,
`DEFAULT_IN_TAMBAHAN`, `MAX_SELECT_TOO_HIGH`, `NEGATIVE_DELTA_EXCEEDS_BASE`.

**Pesanan dan diskon**

| Kode | Arti | Tindakan |
|---|---|---|
| `409 STALE_ORDER` | draf diubah di layar lain | muat ulang draf |
| `409 ORDER_TOTAL_CHANGED` | total berubah sejak dilihat (`details.total`) | periksa total, konfirmasi lagi |
| `409 DISCOUNT_ABOVE_POLICY` | diskon di atas batas tanpa persetujuan | tunggu Owner, atau turunkan diskon |
| `409 ORDER_CHANGED` | pesanan berubah sejak diputuskan | muat ulang, putuskan lagi |
| `409 DISCOUNT_ALREADY_DECIDED` | diskon sudah diputuskan | muat ulang |
| `409 ORDER_DAY_PASSED` | draf dari hari usaha yang sudah lewat | batalkan, ambil ulang |
| `409 INVALID_ORDER_TRANSITION` | langkah status tidak sah | muat ulang dan lihat status |
| `409 PRODUCT_NOT_SELLABLE` | produk tanpa harga atau resep aktif (`details.product_ids`) | hapus baris; Owner melengkapi |
| `409 OPTION_PRICE_MISSING` | pilihan tanpa tambahan harga (`details.option_codes`) | Owner menerbitkan harga lagi |
| `400 OPTION_SELECTION_INVALID` | pilihan tidak sah (`details.problems`) | pilih ulang |
| `400 ORDER_TOO_LARGE` | subtotal di atas batas satu pesanan | pecah pesanan |
| `400 DISCOUNT_TOO_LARGE` | diskon melebihi sisa setelah promo | kecilkan diskon |
| `400 PAY_LATER_NEEDS_CUSTOMER` | bayar nanti tanpa pelanggan | pilih atau buat pelanggan |
| `409 UNPAID_ORDER` | pesanan Langsung belum lunas (`details.remaining`) | catat pembayaran atau bayar nanti |
| `409 ORDER_HAS_PAYMENTS` | pesanan berbayar dibatalkan | balik pembayaran atau refund |

Masalah `OPTION_SELECTION_INVALID`: `NOT_FOR_PRODUCT`, `PILIH_SATU_MISSING`, `PILIH_SATU_TWICE`,
`TOO_MANY_IN_GROUP`, `TOO_MANY_OPTIONS`, `OPTIONS_ON_STOK`.

**Pembayaran dan refund**

| Kode | Arti | Tindakan |
|---|---|---|
| `409 ORDER_NOT_PAYABLE` | pesanan bukan Dikonfirmasi atau Selesai | konfirmasi dulu |
| `409 METHOD_NOT_FOR_CHANNEL` | metode tidak cocok dengan kanal | Marketplace hanya di kanal marketplace |
| `409 OVERPAYMENT` | melebihi sisa tagihan | catat sebesar sisa |
| `409 PAYMENT_NOT_REVERSIBLE` | sudah dibalik, atau menahan refund (`REFUNDS`) | batalkan refund dulu, atau biarkan |
| `409 REFUND_EXCEEDS_RECEIVED` | melebihi yang bisa direfund (`details.refundable`) | kecilkan jumlah |
| `409 INVALID_REFUND_TRANSITION` | langkah refund tidak sah | muat ulang dan lihat status |

**Hari usaha, kas laci, pencairan**

| Kode | Arti | Tindakan |
|---|---|---|
| `409 DAY_CLOSED` | tanggal usaha sudah ditutup (`details.business_date`) | catat koreksi di hari berjalan (bagian 10) |
| `409 DAY_ALREADY_CLOSED` | tanggal itu sudah ditutup | tidak ada; lihat penutupannya |
| `409 DAY_NOT_STARTED` | tanggal sesudah hari usaha berjalan | tunggu harinya |
| `409 OPEN_ORDERS` | pesanan Dikonfirmasi belum selesai (`details.orders`) | selesaikan atau batalkan |
| `409 UNPAID_DIRECT_ORDERS` | pesanan Langsung selesai tapi belum lunas (`details.orders`) | catat pembayaran |
| `400 NOTE_REQUIRED` | ada selisih tanpa catatan | tulis "Catatan selisih" |
| `409 CASH_NOT_REVERSIBLE` | sudah dibalik, atau Kas keluar dari penerimaan | batalkan penerimaannya (bagian 5) |
| `409 RECEIPT_ALREADY_VOIDED` | penerimaan itu sudah dibatalkan | muat ulang; catat yang benar sebagai penerimaan baru |
| `409 NOT_A_MARKETPLACE_CHANNEL` | pencairan untuk kanal Langsung | pilih kanal marketplace |
| `400 PAYOUT_PERIOD_INVALID` | periode > 62 hari, terbalik, atau melewati hari ini | perbaiki tanggal |
| `409 PAYOUT_PERIOD_OVERLAP` | bertumpuk dengan pencairan kanal itu | pilih periode lain |

**Draf agent:** `409 DRAFT_STALE` (menu berubah sejak draf ditulis: jalankan agent lagi untuk task ini);
`409 UNKNOWN_PRODUCT`, `409 UNKNOWN_OPTION`, `409 UNKNOWN_ITEM` (kode tidak ada lagi saat draf dibuat: jalankan
ulang); `409 DATE_OUT_OF_RANGE` (ringkasan di luar hari ini sampai 31 hari ke belakang); `409 NO_TASK` (run tanpa
task; tidak terjadi lewat aplikasi, laporkan sebagai bug).
Teks ringkasan ditolak dengan `EMPTY`, `TOO_LONG`, `UNKNOWN_PLACEHOLDER`, `MONEY_IN_TEXT` (angka, `%`, atau
bilangan yang ditulis dengan kata di luar placeholder), atau `INVISIBLE_CHARACTER`.

# ADR-022 - Pesanan, pembayaran, diskon, refund, tutup hari, dan pencairan marketplace KOPI BUKA TUTUP

- Status: Accepted (Phase 5)
- Date: 2026-12-23
- Terkait: `docs/phase-5/DESIGN.md` bagian 5.1 (#5-#10), 5.3-5.8, 6, 9, 11, 14 dan 18 (#9-#15, #19, #21-#25);
  IMPLEMENTATION_PLAN Task 8-14 dan review M2/M3; `backend/app/domains/kopi/` (`prices.py`, `channels.py`,
  `orders.py`, `discounts.py`, `numbering.py`, `payments.py`, `money.py`, `refunds.py`, `cash.py`,
  `day_close.py`, `business_day.py`, `payouts.py`, `reports.py`, `report_csv.py`, `records.py`); migrasi
  `0007_kopi_retail`; ADR-018 (persetujuan terikat `payload_hash`), ADR-019 (uang tidak diedit, orang lain
  memutuskan), ADR-021.

## Context

Kasir di unit Kopi Retail menerima puluhan pesanan kecil per hari (dirancang sampai sekitar 300 per outlet, DESIGN
18 #26) lewat konter, WhatsApp, dan aplikasi pesan-antar, dibayar tunai, QRIS, transfer, atau lewat marketplace.
Toko buka lewat tengah malam, sering hanya dijaga satu orang, dan uang laci dipakai belanja kecil di pasar.
Pola Phase 4 (setiap pembayaran diverifikasi orang lain) tidak realistis untuk volume ini. Risiko utamanya: harga
atau diskon yang diubah di konter, uang tunai yang tidak dicatat, pembayaran yang dibalik setelah uangnya diambil,
refund tanpa keputusan Owner, dan catatan hari lalu yang diubah setelah kas dihitung. CLAUDE.md mewajibkan total
dan uang dihitung backend (aturan 5), persetujuan manusia untuk diskon di luar kebijakan, refund, dan pembayaran
(aturan 4), kunci idempotensi untuk perintah yang membuat transaksi, dan koreksi tanpa mengedit angka.

## Decision

1. **Harga datang dari daftar harga berversi di server; kasir tidak pernah mengetik harga.**
   - Versi harga produk (`kopi_product_prices`, harga dasar 1-10.000.000) dengan harga kanal opsional dan tambahan
     harga per pilihan (0-10.000.000, sama di semua kanal) dibuat pemegang `kopi.catalog.manage` (Owner), hanya
     disisipkan, dan diaudit `kopi.price.published`. Komisi kanal (persen berversi; kanal `LANGSUNG` tidak boleh
     punya komisi, `FEE_NOT_ALLOWED`), promo kanal (1-90 %, paling lama 92 hari, tanpa tumpang tindih,
     `PROMO_OVERLAP`, dibuat dan diakhiri dengan step-up), dan kebijakan diskon (bawaan 10 %) juga berversi.
   - Body pesanan (`extra="forbid"`) hanya berisi kanal, pelanggan, baris (produk, jumlah 1-999, id pilihan),
     diskon, dan catatan: tidak ada field harga. Setiap baca draf (`DRAFT`/`MENUNGGU_DISKON`) menghitung ulang dari
     versi harga terbaru, promo hari bisnis itu, komisi, dan kebijakan diskon (`costing.price_order`): promo dari
     subtotal, diskon manual dari sisanya, total, lalu potongan platform dari total; semua rupiah bulat
     `ROUND_HALF_UP`. Klien menyebut setiap pilihan `PILIH_SATU` sendiri; pilihan tanpa baris tambahan harga di
     versi terbaru ditolak `OPTION_PRICE_MISSING`. Batas: 50 baris, total paling banyak 100 miliar
     (`ORDER_TOO_LARGE`).
   - Saat konfirmasi, harga, promo, bagian diskon dan komisi, nama, kode, pilihan, versi resep, dan HPP disalin ke
     baris pesanan (snapshot, ADR-021) dan tidak pernah berubah lagi.

2. **Konfirmasi memeriksa `expected_total`.** `POST /kopi/orders/{id}/confirm` membawa total yang ditunjukkan kasir
   ke pelanggan. Urutannya: hari bisnis draf belum lewat (`ORDER_DAY_PASSED`), diskon di atas kebijakan sudah
   disetujui pada hash saat ini (`DISCOUNT_ABOVE_POLICY`), lalu total yang dihitung ulang harus sama dengan
   `expected_total` (409 `ORDER_TOTAL_CHANGED`, `details.total` berisi total baru). Penolakan tidak meninggalkan
   jejak: tanpa pergerakan stok, tanpa nomor. Baru setelah itu saldo dikunci, nomor diberikan, snapshot ditulis,
   dan stok dipotong, semua dalam satu transaksi. Layar kasir tidak menghitung apa pun; ia menampilkan jawaban API
   dan membaca ulang pesanan setelah `ORDER_TOTAL_CHANGED`.

3. **Diskon di atas kebijakan butuh keputusan Owner yang terikat `payload_hash`.**
   - PERSEN dibandingkan seperti diketik (nilai > batas); RUPIAH butuh persetujuan bila jumlah x 100 > batas x
     (subtotal - promo), sehingga pembulatan tidak pernah memaksa persetujuan untuk persen di dalam batas.
   - `payload_hash` (kanonik, `agents.canonical`) mencakup kanal, pelanggan, baris (produk, jumlah, id pilihan
     terurut), jenis dan nilai diskon, serta lima total uang; catatan tidak termasuk.
   - Hanya pemegang `kopi.discounts.approve` (Owner) di unit itu, dengan step-up, yang memutuskan, dan tidak pernah
     orang yang membuat pesanan (`created_by`) kecuali Owner global (diaudit `own_request`). Keputusan menyebut hash
     yang dilihat; hash yang tidak sama lagi ditolak `ORDER_CHANGED`; satu hash diputuskan sekali
     (`DISCOUNT_ALREADY_DECIDED`); penolakan wajib alasan. Setiap perubahan isi pesanan memberi hash baru, sehingga
     persetujuan lama gugur sendiri. Keputusan disimpan hanya-sisip di `kopi_discount_approvals` dengan
     `step_up_at`; audit `kopi.discount.approved|rejected`.

4. **Nomor pesanan `PSN/YYYYMMDD/NNNN`** per unit dan tanggal bisnis, diberikan saat konfirmasi lewat satu upsert
   penghitung dalam transaksi konfirmasi: tanpa celah, tidak dipakai dua kali, konfirmasi yang gagal (rollback)
   tidak memakai nomor, dan penghitung hanya naik satu (trigger).

5. **Pembayaran dicatat di konter; status bayar diturunkan SQL.**
   - Dicatat dan dibalik dengan `kopi.orders.manage` (Sales/CS, Owner) pada pesanan `DIKONFIRMASI`/`SELESAI`
     (`ORDER_NOT_PAYABLE`), satu atau lebih baris: `TUNAI`, `QRIS`, `TRANSFER` (keduanya wajib referensi <= 64
     karakter, juga CHECK di database), atau `MARKETPLACE` (hanya untuk kanal marketplace, dan sebaliknya:
     `METHOD_NOT_FOR_CHANNEL`).
   - Di bawah kunci baris pesanan, uang diterima + jumlah baru tidak pernah melebihi total (409 `OVERPAYMENT`,
     details menyebut sisa).
   - Pembayaran bertanggal bisnis saat dicatat, bukan tanggal pesanan (kas hari itu).
   - Diterima, direfund, dan status (`BELUM_BAYAR`, `LUNAS`, `REFUND_SEBAGIAN`, `REFUND_PENUH`) dihitung SQL dari
     pembayaran `TERCATAT` dan refund; tidak disimpan.
   - Pesanan kanal langsung boleh `SELESAI` tanpa lunas hanya bila ditandai bayar nanti dengan pelanggan bernama;
     bayar nanti ditolak di kanal marketplace.

6. **Verifikasi pembayaran per hari bisnis, bukan per pembayaran** (DESIGN 18 #9). Orang lain dari kasir (pemegang
   `kopi.dayclose.manage`: Finance, Owner) memverifikasi saat tutup hari: tunai dihitung dari laci, QRIS dari
   laporan penyedia QRIS, transfer dari mutasi rekening, lalu dibandingkan dengan harapan yang dihitung backend.
   Pembayaran `MARKETPLACE` diverifikasi lewat pencairan (butir 11).

7. **Refund disetujui sebelum uang keluar.** Diminta dengan `kopi.refunds.request` (Sales/CS, Finance, Owner) dengan
   jumlah, metode yang cocok dengan kanal, dan alasan; di bawah kunci pesanan, permintaan baru tidak pernah melebihi
   uang diterima dikurangi refund yang diminta, disetujui, atau dibayar (`REFUND_EXCEEDS_RECEIVED`). Disetujui atau
   ditolak `kopi.refunds.approve` (Owner) dengan step-up, oleh orang selain peminta (`SELF_APPROVAL`; Owner global
   diaudit `own_request`). Dibayar manual lalu dicatat `COMPLETED` pada hari bisnis pencatatan (transfer wajib
   referensi); permintaan atau persetujuan yang tidak jadi dibatalkan dengan alasan. Langkah lain
   `INVALID_REFUND_TRANSITION`. Stok tidak berubah karena refund.

8. **Kas laci.** `MODAL_AWAL` dan `KAS_KELUAR` dengan `kopi.cash.record`; `SETORAN_OWNER` dan `PENGAMBILAN_OWNER`
   dengan `kopi.dayclose.manage`; setiap entri 1-100.000.000 rupiah bulat dengan alasan. Penerimaan barang
   `KAS_LACI` menulis `KAS_KELUAR`-nya sendiri dalam transaksi penerimaan (bersumber penerimaan, tidak bisa dibalik di
   sini; dikoreksi dengan `SETORAN_OWNER`).

9. **Tutup hari: satu kali per unit dan tanggal bisnis, oleh `kopi.dayclose.manage` dengan step-up.**
   - Urutan pemeriksaan: kunci idempotensi, izin, unit, step-up, catatan, `DAY_NOT_STARTED` (tidak pernah menutup
     hari depan), kunci advisory eksklusif tanggal itu, replay, `DAY_ALREADY_CLOSED`, `OPEN_ORDERS` (masih ada pesanan
     `DIKONFIRMASI`), `UNPAID_DIRECT_ORDERS` (pesanan kanal langsung `SELESAI` yang belum lunas dan tidak bayar nanti),
     `NOTE_REQUIRED`.
   - Harapan per metode dari baris bertanggal bisnis itu (yang `DIBALIK` tidak dihitung): tunai = modal awal +
     pembayaran tunai - refund tunai selesai - kas keluar + setoran Owner - pengambilan Owner
     (`costing.expected_cash`); QRIS dan transfer = pembayaran - refund selesai dengan metode itu. Selisih =
     dihitung - harapan, dihitung backend; selisih bukan nol di metode mana pun wajib catatan (juga CHECK di
     `kopi_day_closes`).
   - Penutup boleh orang yang ikut mencatat (toko satu orang tetap bisa ditutup, DESIGN 18 #24), tetapi
     `closed_by_recorder` (penutup mencatat pembayaran atau entri kas tanggal itu, status apa pun) disimpan,
     diaudit di `kopi.day.closed` bersama harapan, dihitung, dan selisih, dan diperingatkan di layar.
   - Tutup hari tidak bisa dibuka ulang (DESIGN 18 #14); koreksi dicatat di hari berjalan.

10. **Hari tertutup dibekukan di dua lapis: `ensure_open` di layanan dan trigger di database.**
    - Trigger `guard_kopi_day_open(<kolom tanggal>)` (`BEFORE INSERT OR UPDATE`) di delapan tabel bertanggal:
      `kopi_orders`, `kopi_payments`, `kopi_cash_movements`, `kopi_stock_movements`, `kopi_purchase_receipts`,
      `kopi_waste_entries`, `kopi_production_batches` (`business_date`) dan `kopi_refunds`
      (`completed_business_date`). Ia mengambil kunci advisory tanggal itu bersama (shared) dan menanyakan
      `app.kopi_day_is_closed` (`SECURITY DEFINER STABLE`, `EXECUTE` hanya untuk role runtime) sehingga penutupan
      terlihat terlepas dari cakupan RLS pemanggil. Berlaku untuk setiap role aplikasi.
    - Setiap layanan penulis memanggil `ensure_open` lebih dulu (setelah izin dan replay, sebelum aturan bisnis):
      kunci bersama yang sama, lalu 409 `DAY_CLOSED` (`details.business_date`) yang diaudit sendiri lewat
      `record_independent` sebagai `kopi.day.denied` (resource `kopi_business_day/<tanggal>`, metadata
      `attempted_action`).
    - Penutupan memegang kunci yang sama secara eksklusif tanpa kunci baris: ia hanya menghitung pekerjaan yang sudah
      commit, dan tidak ada yang masuk ke tanggal itu sesudahnya.
    - Urutan kunci: setiap penulis mengambil kunci hari bersama di `ensure_open` sebelum kunci barisnya, dan penutupan
      mengambil kunci eksklusif lebih dulu, jadi penulis menunggu penutupan atau sebaliknya, tidak keduanya (ruling
      review akhir). Bila keliru, akibatnya deadlock yang dijawab API sebagai 409, tidak pernah tulisan di hari
      tertutup, karena trigger tetap menolaknya.
    - Draf dari tanggal yang sudah ditutup tetap draf selamanya (ubah, konfirmasi, dan batal ditolak) dan tidak pernah
      dihitung. Pembalikan pembayaran memakai tanggal pembayaran itu, jadi hanya mungkin sebelum harinya ditutup;
      pembatalan "belum dibuat" dan penyelesaian refund memakai tanggal hari ini.

11. **Hari bisnis Jakarta dengan jam batas.** Tanggal bisnis = tanggal WIB (UTC+7 tetap, tanpa DST) dari saat itu
    dikurangi jam batas unit (`kopi_settings.day_cutoff_hour`, bawaan 4, rentang 0-6, diubah Owner dengan
    `kopi.catalog.manage` dan diaudit `kopi.settings.changed`). Pesanan pukul 01.30 WIB masuk hari bisnis
    sebelumnya. Dipakai untuk setiap kolom `business_date`, nomor pesanan, tutup hari, dan laporan; waktu disimpan
    UTC. Layar mengambil tanggal bisnis dari `GET /kopi/settings`, bukan dari jam browser.

12. **Pencairan marketplace.** Pemegang `kopi.payouts.record` (Finance, Owner) mencatat jumlah yang masuk ke bank
    untuk satu kanal marketplace dan periode tanggal bisnis 1-62 hari yang berakhir paling lambat hari ini
    (`PAYOUT_PERIOD_INVALID`), dengan referensi mutasi. Periode satu kanal tidak boleh tumpang tindih, diperiksa di
    bawah kunci advisory kanal (`PAYOUT_PERIOD_OVERLAP`). Harapan dihitung SQL saat dibaca (tidak disimpan): total
    pesanan `DIKONFIRMASI`/`SELESAI` di periode - snapshot potongan platform - refund marketplace `COMPLETED`;
    selisih = diterima - harapan (komisi nyata bisa beda dari persen kanal). Pembayaran `MARKETPLACE` di tanggal
    yang tercakup dianggap terverifikasi (`verified_by_payout` di laporan harian). Pencairan hanya disisipkan,
    tanpa step-up, dan pencatatnya boleh orang yang mencatat pembayaran: ini catatan uang masuk, bukan keputusan.

13. **Koreksi lewat pembalikan dan entri baru, tidak pernah lewat edit.**
    - Trigger menjaga jumlah, metode, pesanan, tanggal, dan referensi pembayaran; pembayaran `TERCATAT -> DIBALIK`
      sekali dengan alasan (`PAYMENT_NOT_REVERSIBLE`, juga bila pembalikan akan membuat uang diterima kurang dari
      refund yang ditahan, `details.reason` `REFUNDS`). Entri kas dibalik sekali. Refund menjaga jumlah dan metode,
      diputuskan sekali, dan bergerak hanya sesuai mesin statusnya. Pesanan: snapshot ditulis sekali, baris hanya
      berubah selama draf, tanggal bisnis tetap, status hanya sepanjang mesinnya.
    - Pembayaran dan refund menolak `DELETE` untuk setiap role, termasuk pemilik migrasi. Transisi pesanan, keputusan
      diskon, transisi refund, tutup hari, dan pencairan hanya disisipkan.
    - Pesanan dengan pembayaran tidak bisa dibatalkan (`ORDER_HAS_PAYMENTS`): balik pembayarannya dulu. Pesanan
      `SELESAI` tidak dibatalkan; uang kembali lewat refund.
    - Audit pembayaran dan refund mencatat pesanan, metode, dan jumlah; tidak pernah referensi atau alasan.

14. **`Idempotency-Key` untuk setiap perintah yang membuat transaksi.** Konfirmasi pesanan, pembayaran, permintaan
    refund, penerimaan, waste, produksi, opname, entri kas, tutup hari, dan pencairan wajib header
    `Idempotency-Key` (`[A-Za-z0-9._:-]{8,100}`). Kunci milik orang yang memakainya (di tabel catatan:
    `UNIQUE (pencatat, idempotency_key)`) dan terikat sidik permintaan SHA-256: kunci dan body yang sama mengembalikan hasil yang sama tanpa baris kedua;
    body lain dengan kunci itu 409 `IDEMPOTENCY_KEY_REUSED`. Layar kasir menyimpan kunci konfirmasi melewati
    kegagalan jaringan dan memperbaruinya setelah pesanan berubah.

15. **Retensi.** Pesanan, pembayaran, refund, pergerakan stok, kas laci, tutup hari, dan pencairan tidak dihapus;
    koreksi lewat pembalikan dan entri baru. [Kemungkinan Besar] Catatan pembukuan wajib disimpan 10 tahun (UU KUP
    Pasal 28 ayat 11), sama dengan ADR-019. Ini bukan nasihat hukum atau pajak: **masa simpan final harus
    dikonfirmasi oleh orang yang berwenang (pemilik produk dengan konsultan pajak/hukum) sebelum produksi.**
    Keputusan pemilik produk yang masih terbuka: masa simpan final, dan anonimisasi data pelanggan atas permintaan
    (pelanggan sekarang hanya bisa diarsipkan; anonimisasi belum dibangun). Downgrade migrasi menghapus semua tabel
    Kopi dan hanya untuk database lokal.

## Alternatives considered

- **Verifikasi setiap pembayaran oleh orang lain (pola Phase 4).** Ditolak: puluhan pembayaran kecil per hari di
  toko satu-dua orang tidak akan diverifikasi dengan jujur; satu hitungan per metode per hari oleh Finance/Owner
  lebih realistis dan tetap empat mata.
- **Harga diketik kasir, atau total dari browser.** Ditolak (aturan 5): kasir tidak memegang angka; server
  menghitung, `expected_total` hanya memastikan pelanggan mendengar angka yang sama.
- **Persetujuan diskon terikat id pesanan saja.** Ditolak: kasir bisa menambah baris atau menaikkan diskon setelah
  disetujui. Hash isi pesanan membuat persetujuan gugur sendiri (pola ADR-018).
- **Membekukan hari tertutup hanya di layanan, atau hanya di trigger.** Ditolak: layanan memberi kode yang jelas dan
  audit penolakan; trigger menahan jalur yang terlewat (bug, skrip) untuk setiap role aplikasi. Kunci advisory
  bersama/eksklusif mencegah penulis yang sedang berjalan lolos dari hitungan penutupan.
- **Tutup hari yang bisa dibuka ulang.** Ditolak untuk Phase 5 (DESIGN 18 #14): membuka ulang membuat kas yang
  sudah dihitung bisa berubah; koreksi di hari berjalan meninggalkan jejak.
- **Melarang penutup yang juga mencatat.** Ditolak (DESIGN 18 #24): toko satu orang tidak akan pernah bisa menutup
  hari. Ditandai, bukan dicegah.
- **Tanggal kalender sebagai tanggal bisnis.** Ditolak: penjualan pukul 01.30 akan pecah ke hari berikutnya dan
  tutup hari malam itu tidak pernah lengkap.
- **Menyimpan harapan pencairan saat dicatat.** Ditolak: refund marketplace yang selesai kemudian mengubah yang
  seharusnya dibayar; audit tetap menyimpan harapan dan selisih saat dicatat.
- **Edit pembayaran atau entri kas yang salah.** Ditolak: koreksi lewat `DIBALIK` dan entri baru menjaga jejak
  (ADR-019).

## Consequences

- (+) Tidak ada harga, total, diskon, kas harapan, atau selisih yang diketik atau dihitung di browser atau model.
- (+) Diskon di luar kebijakan dan refund butuh Owner dengan MFA segar; persetujuan tidak bisa dipakai untuk isi
  pesanan yang berbeda.
- (+) Setelah hari ditutup, catatannya tidak bisa disisipkan atau diubah oleh role aplikasi mana pun; setiap upaya
  ditolak dan diaudit.
- (+) Retry yang hilang di jaringan tidak membuat pesanan bernomor dua, pembayaran ganda, atau refund ganda.
- (+) Pencairan marketplace memperlihatkan selisih komisi nyata terhadap perkiraan.
- (-) Verifikasi per hari: pembayaran yang salah dicatat baru terlihat saat tutup hari, dan selisih yang kecil bisa
  dijelaskan dengan catatan tanpa diperiksa lebih jauh.
- (-) Penutup melihat angka harapan saat menghitung (bukan hitung buta, ruling M3): ia bisa mengetik harapan
  alih-alih menghitung. Penjaganya catatan, audit, dan modal awal hari berikutnya.
- (-) Toko satu orang menutup kasnya sendiri; aplikasi hanya menandai `closed_by_recorder`, dan tanda itu belum
  memperhitungkan refund (minor M3).
- (-) Pencairan tanpa step-up: satu orang bisa mencatat pencairan yang menutupi kekurangan transfer marketplace;
  selisih tetap terlihat dan auditnya menyebut pencatat. Pencairan tidak dibekukan oleh tutup hari.
- (-) Mengubah jam batas di tengah hari langsung menggeser tanggal bisnis, tanpa penjaga; runbook menyuruh
  mengubahnya hanya tepat setelah tutup hari.
- (-) Superuser PostgreSQL (operator) masih bisa menghapus baris kas laci; role aplikasi tidak bisa. Backup dan rantai
  audit yang menunjukkannya.
- (-) Draf yang ditinggalkan di hari yang sudah ditutup tetap terlihat di daftar pesanan hari itu.
- (-) Retensi 10 tahun masih [Kemungkinan Besar] dan anonimisasi pelanggan belum ada.

## Catatan as-built (beda dari DESIGN.md)

- Pembayaran dicatat dan dibalik dengan `kopi.orders.manage`, dibaca dengan `kopi.orders.read`; Finance membaca
  tetapi tidak mencatat atau membalik pembayaran (ruling Task 10). Respons `POST` pembayaran dan pembalikan adalah
  seluruh tampilan pesanan.
- Pembalikan pembayaran tetap bertanggal bisnis pembayaran itu (tidak ada kolom tanggal pembalikan), dan ditolak bila
  akan membuat uang diterima di bawah refund yang ditahan (`PAYMENT_NOT_REVERSIBLE`, `REFUNDS`).
- Refund `QRIS` diizinkan; referensi wajib hanya saat refund `TRANSFER` diselesaikan. Antrean refund `REQUESTED` dan
  `APPROVED` urut terlama, daftar lain terbaru, paling banyak 200.
- `payload_hash` diskon tidak mencakup catatan; mengubah catatan saja mempertahankan persetujuan (ruling Task 9).
  Keputusan pada draf yang baru butuh persetujuan memindahkannya ke `MENUNGGU_DISKON` dalam transaksi yang sama
  (perbaikan M2 I1). Keputusan diskon pada draf di hari yang sudah ditutup tidak ditolak dengan `DAY_CLOSED` yang
  rapi (pembaruan status mengenai trigger sebagai galat tak tertangani; minor M3).
- Replay konfirmasi dengan kunci dan total yang sama mengembalikan pesanan seperti sekarang (bisa sudah selesai atau
  batal); kunci lain menemukan pesanan sudah dikonfirmasi (`INVALID_ORDER_TRANSITION`). `POST /kopi/orders` (buat
  draf) tidak memakai `Idempotency-Key`; jawaban yang hilang bisa meninggalkan draf yatim (minor M2).
- Dua permintaan pencairan bersamaan dengan kunci yang sama memberi 409 ke yang kedua, bukan replay (minor M3).
  Referensi pencairan 1-64 karakter, sedangkan rencana menyebut 1-100 (minor M3). Daftar pencairan paling banyak
  200.
- Pratinjau tutup hari (`GET /kopi/day-closes/{date}/preview`) butuh `kopi.dayclose.manage`: kasir melihat daftar
  laci, bukan harapannya. `unclosed_earlier_dates` menyebut paling banyak 31 tanggal sebelumnya yang punya
  pembayaran, entri kas, pesanan terkonfirmasi, atau refund selesai tanpa tutup; hari yang hanya berisi pergerakan
  stok tidak disebut (ruling review M3).
- `closed_by_recorder` hanya melihat pembayaran dan entri kas (status apa pun), bukan refund, walau teks peringatan
  menyebut refund (minor M3).
- Laporan harian final menghitung ulang harapan secara langsung, bukan membaca angka tutup hari yang tersimpan
  (minor M3). Daftar laporan berhenti di 200 baris dan menyebutnya (`truncated`, perbaikan M3 I4).
- Batas entri kas 100.000.000 ditambahkan di review M3 (I2); DESIGN tidak menyebut batas.
- Angka yang dihitung penutup ikut di query string pratinjau dan alamat kembali step-up, sehingga sampai ke access
  log edge (ruling M3; bukan rahasia atau data pribadi).
- Penolakan hari tertutup belum diuji untuk produksi, persetujuan opname, penyelesaian pesanan, dan pembayaran
  pesanan lama hari ini (minor M3). Tes E2E dan integrasi yang melintasi jam batas 04.00 WIB gagal dengan
  `ORDER_DAY_PASSED` (terlihat sekali pukul 21.00 UTC; minor M3).
- DESIGN 11 menyebut idempotensi untuk konfirmasi, pembayaran, refund, penerimaan, produksi, opname, tutup hari, dan
  pencairan; yang dibangun juga mewajibkannya untuk waste dan entri kas, tetapi tidak untuk pembalikan, keputusan,
  penyelesaian, atau pembatalan (perintah itu dikunci status: kedua kalinya ditolak).

# Phase 9 — Keuangan lintas unit, Knowledge Base, dan pencarian: Design

- **Status:** **Disetujui pemilik produk pada 2026-12-31** ("Boleeh, jalankan pengembangan aplikasinya"), dengan rekomendasi di §10
  sebagai jawabannya, termasuk izin barunya. Dibangun sesudah Phase 8.
- **Tanggal:** 2026-12-31
- **Dasar:** permintaan pemilik 2026-12-31 ("lanjutkan semua fitur dan modul untuk dikembangkan kembali");
  `docs/END_TO_END_DESIGN.md` bagian H, I, J dan §7.4; `CLAUDE.md` aturan 5, 6, 7.
- Label: **[Pasti]** ada di kode atau dokumen; **[Kemungkinan Besar]** inferensi kuat; **[Menebak]** asumsi.

## 1. Yang harus diterima sejak awal

1. **Aplikasi hari ini belum tahu usaha Anda untung atau rugi.** [Pasti] Laporan Kopi berhenti di laba kotor; gaji, sewa, listrik,
   langganan, dan iklan tidak tercatat di mana pun. Dengan 0 biaya tercatat, laba apa pun yang ditampilkan akan terlalu bagus.
2. **Ini bukan pembukuan pajak.** Laporannya untuk mengambil keputusan. SPT dan laporan keuangan resmi tetap urusan
   konsultan pajak; aplikasi memberi mereka CSV.
3. **Angka tiga unit tidak bisa sekadar dijumlah.** [Pasti] Kopi mengakui penjualan saat pesanan, Klien saat uang diterima, Stock saat
   laporan royalti dan dalam beberapa mata uang. Halaman gabungan harus memilih satu dasar (§3) atau ia menyesatkan.
4. **Knowledge Base tanpa isi tidak berguna.** Yang menentukan hasilnya adalah SOP dan panduan merek yang Anda tulis, bukan kodenya.

## 2. Sasaran dan yang bukan sasaran

**Sasaran:** setiap rupiah yang keluar tercatat sekali, dengan unit dan jenisnya; Owner melihat laba operasional per unit per bulan dan
arus kas gabungan; tagihan yang jatuh tempo tidak terlupa; SOP dan panduan merek ada di satu tempat, berversi, dan AI
mengutipnya; satu kotak pencarian untuk semuanya.

**Bukan sasaran:** jurnal debit-kredit dan neraca; penggajian; hitungan pajak; kurs mata uang; sambungan bank; mengunggah PDF ke
Knowledge Base (tahap berikutnya, perlu pembaca file di sandbox); pencarian "berdasarkan makna" (perlu penyedia AI kedua).

**Yang dihindari:** angka yang sama diketik dua kali. Uang keluar dari laci dan pembelian bahan sudah tercatat di Kopi; keduanya
**dibaca** dari sana.

## 3. Pendekatan yang dipertimbangkan

| | Isi | Untung | Rugi |
|---|---|---|---|
| **A. Catatan biaya + laporan yang membaca unit (dipilih)** | satu tabel `expenses`; laba dan arus kas dihitung SQL dari sumber yang sudah ada | kecil, tidak ada salinan angka, bisa ditelusuri sampai pesanan | tidak ada neraca |
| B. Buku besar debit-kredit | setiap kejadian diposting sebagai jurnal | lengkap secara akuntansi | mengubah semua unit; perlu orang yang paham akun; aplikasi akuntansi yang ada melakukannya lebih baik |
| C. Hanya ekspor ke aplikasi akuntansi | tanpa layar baru | paling murah | Owner tetap tidak melihat laba di sini |

Dasar yang dipakai, ditulis di samping setiap angka:

- **Laba operasional per unit:** Kopi = penjualan bersih − potongan platform − HPP − waste dan selisih stok − biaya; Klien = uang
  diterima terverifikasi − refund − biaya; Stock = royalti neto diposting (rupiah saja) − biaya. Royalti dolar ditampilkan terpisah
  dan **tidak** dijumlahkan.
- **Arus kas gabungan:** hanya uang rupiah yang benar-benar masuk dan keluar. Inilah satu-satunya angka yang dijumlah antar-unit.

## 4. Biaya dan tagihan

- **Mencatat:** unit (atau "Bersama"), jenis (gaji, sewa, listrik/air/internet, langganan, iklan, peralatan, transport, jasa, pajak/izin,
  lain-lain), jumlah, tanggal biaya, dibayar ke siapa, catatan, bukti (opsional, lewat jalur bukti bayar yang sudah dipindai).
- **Tagihan** adalah biaya yang belum dibayar: punya jatuh tempo, lalu ditandai dibayar dengan tanggal dan cara bayar.
- **Koreksi:** dibalik dengan alasan, tidak diedit. Bulan yang sudah **dikunci** Owner tidak menerima biaya baru; koreksinya masuk bulan
  berjalan.
- **Persetujuan:** di atas batas (usulan Rp 2.000.000) biaya menunggu orang lain dengan verifikasi ulang; Owner dikecualikan dan
  dicatat seperti di Kopi.
- **Berulang:** sewa dan langganan bisa disalin dari bulan lalu dengan satu tombol; tidak ada yang tercatat sendiri.
- **Kas keluar Kopi** yang bukan pembelian barang tampil otomatis di laporan sebagai "Kas keluar dari laci"; layar biaya
  mengingatkan agar tidak dicatat lagi.
- **Biaya kampanye** (Phase 8) adalah baris di tabel yang sama dengan `campaign_id`. Tabelnya dibuat oleh fase yang dibangun lebih dulu.

## 5. Laporan

`Keuangan > Ringkasan` (bulan, per unit, dengan bulan sebelumnya), `Biaya & Tagihan`, `Piutang` (invoice klien + "bayar nanti" Kopi),
`Arus Kas`. Setiap angka bisa diklik sampai daftar sumbernya. Bila sebuah unit belum punya satu pun biaya pada bulan itu, labanya
ditandai **"biaya belum dicatat"**. Ekspor CSV dengan aturan sel aman yang sudah ada.

Aturan Owner baru: tagihan jatuh tempo ≤ 3 hari; bulan lalu belum punya biaya; laba operasional sebuah unit negatif.

## 6. Knowledge Base

- **Dokumen:** judul, jenis (SOP, merek, produk, ekspor video, marketplace, layanan pelanggan), unit atau "Semua unit", isi teks
  (≤ 20.000 huruf, judul bagian dan daftar), sumber, tanggal berlaku. **Berversi**: Draf → Menunggu → Berlaku → Diganti; versi yang
  berlaku tidak berubah.
- **Persetujuan:** orang lain menyetujui; dokumen "Semua unit" hanya Owner.
- **Pencarian:** PostgreSQL teks penuh dengan kamus Indonesia yang bawaan; hasil menyebut judul, bagian, versi, dan tanggalnya.
- **Dipakai AI:** satu tool baca `search_knowledge` (LOW): maksimal 3 potongan, hanya yang **Berlaku**, hanya unit task dan "Semua
  unit", hanya bila pemohon boleh membacanya. Potongan ditandai sebagai data tak tepercaya: ia tidak bisa memberi izin atau
  tool. Draf AI menyebut dokumen yang dipakainya, sehingga orang bisa memeriksa.
- Gaya bahasa merek dari Phase 8 menjadi dokumen jenis "merek".

## 7. Pencarian dan halaman Integrasi

- **Pencarian** di bilah atas: task, aset, pesanan, pelanggan, klien, proyek, invoice, item stock, dokumen. Setiap sumber memakai
  service dan izinnya sendiri; tidak ada indeks gabungan yang bisa membocorkan data unit lain. Nomor telepon tidak dicari.
- **Integrasi** (Pengaturan): satu halaman jujur per layanan luar: tersambung, simulasi, atau dengan tangan, dan apa yang dibutuhkan
  untuk menyambungkannya. Penyimpanan token dibangun bersama sambungan pertama yang sungguhan, bukan sebelumnya.

## 8. Permission dan role (perubahan kebijakan, perlu persetujuan)

| Permission baru | Role |
|---|---|
| `finance.read` | Owner, Finance, Viewer/Auditor |
| `finance.expenses.record` | Owner, Finance |
| `finance.expenses.approve` (step-up, bukan pencatatnya) | Owner |
| `finance.periods.close` (step-up) | Owner |
| `knowledge.read` | semua role, dalam unitnya |
| `knowledge.edit` | Owner, Administrator, semua operator dalam unitnya |
| `knowledge.approve` (step-up, bukan penulisnya) | Owner, Administrator |

Administrator tidak melihat keuangan, sama seperti sekarang [Pasti: ADR dan matrix role]. Biaya "Bersama" hanya untuk peran global.

## 9. Data, pengujian, milestone

Migrasi: `expenses`, `expense_transitions`, `finance_period_locks`; `knowledge_documents`, `knowledge_versions`, `knowledge_sections`.
Uang `numeric(14,2)` IDR; RLS; bisa dibalik. Tes: laporan dicocokkan dengan angka yang dihitung tangan, isolasi unit, dua orang, bulan
terkunci, balapan; tool baca: dokumen berisi perintah jahat, dokumen unit lain, draf.

| | Isi | Selesai bila |
|---|---|---|
| M1 | biaya, tagihan, kunci bulan, laba dan arus kas, piutang | satu bulan contoh cocok dengan hitungan tangan |
| M2 | Knowledge Base dan tool bacanya, evaluasi | draf AI menyebut dokumen yang berlaku; dokumen berbahaya tidak mengubah apa pun |
| M3 | pencarian, halaman Integrasi, review, laporan | pencarian tidak pernah menampilkan data unit lain |

## 10. Yang perlu dari pemilik

| # | Pertanyaan | Rekomendasi |
|---|---|---|
| 1 | Cukup laba operasional dan arus kas, tanpa jurnal debit-kredit? | ya |
| 2 | Pendapatan klien diakui saat uang diterima? | ya, sama dengan laporan yang ada |
| 3 | Biaya di atas berapa yang butuh persetujuan Anda? | Rp 2.000.000 |
| 4 | Izin baru di §8 | seperti tabel |
| 5 | Biaya bersama (mis. internet kantor) dibagi ke unit? | tidak; tampil sebagai kolom sendiri |

## 11. Yang dibangun berbeda dari rancangan

| Rancangan | Yang dibangun | Mengapa |
|---|---|---|
| §4: struk lewat jalur bukti bayar | sama jalurnya, tetapi tujuan file sendiri | bukti biaya "Bersama" tidak boleh terbaca lewat unit yang menampungnya |
| §4: koreksi biaya dibalik | sama; penerimaan barang yang salah juga bisa dibatalkan Owner | barang yang tidak pernah datang mengubah laba, dan hitung stok hanya menutupinya (ADR-021 addendum) |
| §5: tiga aturan Owner baru | empat: ditambah "biaya menunggu keputusan" | biaya yang menunggu tidak masuk hasil, jadi harus terlihat |
| §5: setiap angka bisa diklik | ya, tetapi isi barisnya hanya untuk pemegang izin baca modul asalnya | Auditor melihat jumlah, bukan nama klien |
| §6: tool baca `search_knowledge` | kode mencari **sebelum** satu-satunya panggilan model | satu run = satu panggilan (ADR-008); bolak-balik berarti dua kali biaya |
| §6: maksimal 3 potongan | paling banyak tiga **dokumen**, sepanjang tiga bagian penuh | panduan pendek dengan lima judul hanya terbaca pembukanya |
| §6: draf menyebut dokumennya | halaman run menunjukkannya, dan rencana AI menamainya | draf sudah tertaut ke run-nya; dua catatan bisa berbeda |
| §6: gaya bahasa menjadi dokumen "merek" | tetap di tempatnya, dengan tautan | dibaca di setiap run marketing, bukan hanya yang cocok katanya |
| §7: pencarian di bilah atas | di layar lebar kotaknya, di layar sempit tombol ke halamannya | bilah atas di ponsel tidak punya ruang |
| §7: satu halaman Integrasi | sama; tidak ada tempat mengetik kunci | tempat menyimpan token dibangun bersama sambungan pertama |
| §7: tersambung, simulasi, dengan tangan | ditambah "belum terbukti" dan "tidak diketahui" | kunci yang salah atau habis saldonya tetap terlihat terpasang |
| §6: draf dibuang, nomornya dipakai lagi | nomornya ya, revisinya tidak pernah | halaman lama bisa menyetujui teks yang belum dibaca |

Keputusan pembangun, nomor 1 sampai 81, ada di `BUILD_RULINGS.md`; ancaman dan buktinya di `security/THREAT_MODEL_PHASE9.md`.

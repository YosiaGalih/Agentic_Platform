# ADR-032 - Data pribadi pelanggan: dikosongkan, bukan dihapus barisnya

- Status: Accepted (Phase 10, M1)
- Date: 2027-01-01
- Terkait: `docs/phase-10/DESIGN.md` §4, `docs/phase-10/BUILD_RULINGS.md` 2-14 dan 39-47; `backend/app/domains/privacy/`; migrasi `0018_privacy`; ADR-008,
  ADR-018, ADR-019, ADR-022; `docs/runbooks/PRIVACY_OPERATIONS.md`.

## Context

Pelanggan boleh meminta salinan, perbaikan, atau penghapusan datanya, dengan tenggat 3 × 24 jam [Kemungkinan Besar, UU 27/2022]. Pesanan, invoice, dan jurnal menunjuk
ke baris pelanggan, hari yang sudah ditutup tidak boleh berubah, dan pembukuan wajib disimpan. Audit tidak bisa diubah. AI pernah membaca sebagian data klien.

## Decision

1. **Permintaan adalah catatan sendiri** (`privacy_requests`) dengan tenggat yang dihitung database, menunjuk tepat satu orang, tanpa kolom teks bebas. Hanya Owner
   (`privacy.manage`), dan identitas pemintanya harus dinyatakan sudah dipastikan.
2. **Menghapus berarti mengosongkan** nama, kontak, dan catatan orang itu dalam satu transaksi, dengan verifikasi ulang. Barisnya tetap, sehingga laporan lama tidak
   berubah. Trigger membekukan baris itu sesudahnya untuk setiap peran database.
3. **Ditolak selama ada yang berjalan.** Pesanan, utang, proyek, atau invoice yang terbuka dibereskan dulu.
4. **Yang dipegang AI tentang klien ikut dikosongkan** oleh satu fungsi database yang menolak selama kliennya belum dihapus. Aplikasi sendiri tidak punya hak mengubah run.
5. **Yang tertinggal disebut dan dihitung,** bukan disembunyikan: PDF dan bukti (pembukuan), catatan yang diketik orang, isi studio, tugas.
6. **Setiap cadangan membawa daftar yang sudah dihapus** (jenis dan id). Setelah cadangan lama dipulihkan, `privacy-reapply` mengulang penghapusan dari semua daftar.
7. **Setiap kolom yang bisa memuat data orang punya keputusan tertulis** di sebuah tes. Kolom baru menggagalkan tes itu sampai diputuskan.

## Alternatives considered

- **Menghapus barisnya:** memutus laporan, invoice, dan hari yang sudah ditutup. Ditolak.
- **Memakai tugas biasa untuk permintaan:** tenggat dan bukti identitas tidak bisa dijaga, dan judul tugas akan memuat nama orang yang dihapus. Ditolak.
- **Menghapus otomatis setelah dua tahun:** keputusan yang tidak bisa dibatalkan tanpa orang yang melihatnya. Ditolak; hanya daftar usulan.
- **Mengenkripsi data tiap orang dengan kunci sendiri, lalu membuang kuncinya:** membuat cadangan ikut terhapus, tetapi setiap pencarian dan laporan harus dibuat ulang.
  Ditolak untuk ukuran usaha ini.

## Consequences

- (+) Permintaan terjawab dengan bukti, tanpa merusak pembukuan.
- (+) Yang tidak bisa dihapus terlihat, jadi Owner bisa menjelaskannya kepada orangnya.
- (−) Nama di catatan bebas dan di dalam video atau PDF tidak ditemukan sendiri; halaman hanya menghitung tempatnya.
- (−) Cadangan lama masih memuat orangnya sampai masa simpannya habis.
- (−) Riwayat run AI klien itu kosong sesudahnya; biayanya tetap tercatat.
- (−) Pilihan hukumnya belum diperiksa ahli.

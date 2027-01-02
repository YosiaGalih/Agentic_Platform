# ADR-028 - Publikasi ke media sosial: persetujuan yang mengikat isi, unggah dengan tangan

- Status: Accepted (Phase 7, M3); keputusan 2, 5, dan 10 diperluas oleh ADR-029 (Phase 8)
- Date: 2026-12-31
- Terkait: `docs/phase-7/DESIGN.md` bagian 5.8, 8, 9, 11-14 dan 21.3; `docs/phase-7/IMPLEMENTATION_PLAN_M3.md`;
  `backend/app/domains/publishing/`, `backend/app/domains/video/captions.py`; migrasi `0011_publications`; ADR-010
  (persetujuan), ADR-016 (pola yang sama untuk marketplace), ADR-027 (sutradara).

## Context

Pemilik ingin video finalnya sampai ke Facebook atau TikTok. Mengunggah ke akun publik tidak bisa benar-benar ditarik
kembali, memakai nama usaha, dan untuk video buatan AI ada kewajiban memberi label. Menyambungkan akun butuh pendaftaran
developer, aplikasi yang sudah online, dan token rahasia (M4, belum disetujui). Volumenya di bawah 30 klip per bulan.

## Decision

1. **Aplikasi tidak mengunggah apa pun.** Orang mengunduh file, menyalin teks, mengunggah sendiri, lalu mencatat alamatnya.
   Tidak ada token, tidak ada egress, dan server tidak pernah membuka alamat yang dicatat.
2. **Satu domain, `publishing/`, bukan bagian dari Stock.** Modul Marketing akan memakai tabel yang sama. Sampai modul itu
   punya desain yang disetujui, layanan **dan** database hanya menerima unit Stock Video.
3. **Persetujuan mengikat isi.** `payload_hash` mencakup nomor permintaan, platform, nama akun, teks, tagar, siapa yang bisa
   melihat, label AI, versi file, dan SHA-256 filenya. Penyetuju mengirim hash dari yang ia baca. Tidak satu pun bagiannya bisa
   diubah sesudah diminta: berubah berarti permintaan baru. Trigger database menjaga hal yang sama.
4. **Orang lain yang menyetujui**, dengan verifikasi ulang (`social.publications.approve`: Owner dan Administrator). Hanya Owner
   yang boleh menyetujui permintaannya sendiri, dan itu tercatat `own_request`.
5. **Yang boleh dipublikasikan diputuskan aturan tetap** (`gate.py`): video bersih milik unit ini, tidak diarsipkan, tidak terikat
   proyek klien (juga tidak satu pun bahannya), hak pakainya terkonfirmasi beserta semua bahannya, dan bukan simulasi.
   Diperiksa saat diminta, saat disetujui, saat filenya diminta, dan setiap kali dibaca. Yang sudah tayang lalu kehilangan haknya
   ditandai "Perlu diturunkan"; aset yang hanya diarsipkan tidak, karena itu merapikan, bukan mencabut hak.
6. **Label AI dihitung dari asal filenya**, tidak pernah diisi orang.
7. **Alur satu arah:** `WAITING → APPROVED → PUBLISHED → REMOVED`, di sampingnya `DECLINED` dan `WITHDRAWN`. Satu permintaan
   terbuka per file, platform, dan akun (huruf besar dan "@" di depan tidak membedakan akun). Mengunggah ulang video yang pernah
   tayang boleh, dengan peringatan.
8. **Alamat unggahan** harus `https` di alamat resmi platformnya, tanpa nama pengguna atau port, bukan halaman unggahnya, dan
   unik di antara yang sedang tayang. Alamat yang salah tempel **bisa diperbaiki**, hanya lewat perintah khusus (`CORRECTED`):
   alamat pertama tetap tertulis di riwayat, dan dua orang yang sama-sama mengunggah tidak bisa saling menimpa tanpa sadar.
9. **Draf teks dari AI** adalah satu panggilan kecil per permintaan, tanpa koreksi, dicatat ke biaya versi itu. Orang yang
   memakainya, mengubahnya, atau tidak. Sutradara tetap tidak bisa meminta publikasi.
10. **Tidak ada agent yang bisa meminta publikasi.** Tool lama `publish_social_post` hanya simulasi dan tidak lagi ditawarkan di
    task Stock Video, supaya persetujuannya tidak dikira persetujuan unggahan sungguhan.

**Perubahan sejak Phase 8 (ADR-029):** keputusan 2 kini juga berlaku untuk unit Kopi, yang menerbitkan hanya dari sebuah kiriman di
kalender. Selain satu video, satu permintaan bisa memuat 1-10 foto, dan yang disetujui adalah salinannya. Instagram ditambahkan.
Hash juga mencakup urutan foto dan harga di dalam teks. Tool `publish_social_post` di keputusan 10 sudah dihapus.

## Alternatives considered

- **Mengunggah otomatis sekarang:** butuh akun, izin platform, dan aplikasi online yang belum ada; TikTok hampir pasti hanya
  menerima unggahan privat dari aplikasi seperti ini [Kemungkinan Besar]. Ditunda ke M4 dengan persetujuan sendiri.
- **Memakai tabel pengajuan marketplace:** gerbang, teks, dan kewajibannya lain; menyatukannya membuat keduanya kabur. Ditolak.
- **Membolehkan teks diubah sesudah disetujui, asal "kecil":** tidak ada batas "kecil" yang bisa diperiksa kode. Ditolak.
- **Memeriksa sendiri apakah unggahannya ada:** server harus membuka alamat dari isian orang. Ditolak (aturan 8 CLAUDE.md).
- **Jendela konfirmasi untuk menyetujui:** yang disetujui harus terlihat utuh. Keputusan ada di halaman yang memutar videonya
  dan menampilkan teksnya. Ditolak.

## Consequences

- (+) Bisa dipakai hari ini tanpa akun developer, dan tidak ada rahasia baru yang bisa bocor.
- (+) Siapa meminta, siapa menyetujui, file yang mana, dan di mana tayangnya bisa dibuktikan sesudahnya.
- (−) Aplikasi tidak tahu apakah orang benar-benar mengunggah file dan teks yang disetujui, atau menyalakan label AI-nya.
- (−) Unggahan yang tidak dicatat tidak terlihat di sini.
- (−) Batas panjang teks (2.200) dan tagar (10) serta alamat halaman unggah berasal dari sumber pihak ketiga atau pengetahuan
  umum, karena situs resminya tidak bisa dibuka dari lingkungan pembangunan. Bila salah, yang terjadi adalah penolakan di
  platformnya, bukan unggahan yang keliru.

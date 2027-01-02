# ADR-034 - Paket untuk satu server: login sungguhan, TLS di mana-mana, cadangan yang membuktikan dirinya

- Status: Accepted (Phase 10, M4)
- Date: 2027-01-01
- Terkait: `docs/phase-10/DESIGN.md` §7, `docs/phase-10/BUILD_RULINGS.md` 54-72 dan 79-86; `docker-compose.production.yml`, `scripts/server.sh`, `infra/front`, `infra/login`;
  ADR-002, ADR-004, ADR-006, ADR-007, ADR-012; `docs/runbooks/PRODUCTION.md`.

## Context

Sampai Phase 9 aplikasi hanya berjalan di laptop, dengan login simulasi yang membiarkan siapa pun masuk sebagai siapa pun. Mode produksi sudah menolak pengaturan seperti
itu, tetapi tidak ada yang menyediakan pengaturan yang benar. Yang akan mengurus server adalah orang yang bukan ahli server, dan usahanya empat orang dengan satu toko.

## Decision

1. **Satu server, satu file Compose yang berdiri sendiri, satu perintah** (`scripts/server.sh`). File itu tidak menumpang pada file laptop, jadi layanan pengembangan tidak
   bisa ikut karena lupa.
2. **Keycloak di server yang sama** sebagai penyedia login: kata sandi dan kode dari HP untuk semua orang, setiap kali. Aplikasi tetap hanya percaya pada bukti di token
   (`amr`) dan tidak pernah menyentuh kata sandi. Realm-nya ditulis kode pada setiap mulai.
3. **Akun dibuat dan dibuka lagi hanya dari terminal server.** Aplikasi tidak bisa melakukannya, jadi yang menguasai aplikasi juga tidak. Halaman administrasi Keycloak
   tidak terjangkau dari luar; Caddy meneruskan hanya alamat yang dibutuhkan untuk masuk.
4. **Caddy di depan** mengurus HTTPS publik; nginx tetap penjaga rute, batas, dan header. Hanya Caddy yang membuka port.
5. **Di dalam, semua sambungan ke PostgreSQL, Redis, storage, dan Keycloak memakai TLS** dengan CA milik server itu. Kunci CA dibuang setelah menandatangani, jadi tidak
   ada yang bisa membuat sertifikat lain yang dipercaya. Sertifikatnya berlaku sepuluh tahun, karena tidak ada yang akan mengingat memperpanjangnya.
6. **Cadangan dengan restic:** satu salinan terenkripsi sehari dari dua database, file, daftar yang dihapus, dan semua rahasia; 14 hari dan 8 minggu. Seminggu sekali ia
   dipulihkan ke samping dan dibandingkan. Sandi cadangannya disimpan orang di luar server.
7. **Memulihkan hanya ke server kosong.** Yang gagal atau terputus di tengah meninggalkan penanda; selama ada, tidak ada yang menyala, dan perintah yang sama
   membersihkan lalu mengulang dari awal. Satu-satunya jalan mundur di server yang berisi adalah `mundur`: versi dan data dari cadangan terbaru, setelah orangnya
   mengetik kata itu dan keadaan sekarang disimpan.
8. **AI boleh tidak ada.** Tanpa kunci, tidak ada worker, dan permintaan kepada AI langsung ditolak (`AI_NOT_INSTALLED`) daripada menunggu selamanya.
9. **Panduannya dijalankan, bukan hanya ditulis:** `scripts/rehearse-server.sh` melakukan semuanya dari awal sampai pemulihan, dalam mode produksi, lewat browser.

## Alternatives considered

- **Menyimpan kata sandi sendiri di aplikasi:** risiko terbesar untuk manfaat terkecil. Ditolak.
- **Layanan login berbayar:** lebih sedikit yang diurus, tetapi butuh akun dan biaya per bulan; tetap bisa dipakai nanti bila memberi bukti faktor kedua yang sama.
- **Kubernetes atau layanan terkelola:** lebih tahan rusak, jauh lebih mahal dan lebih sulit diurus. Ditolak untuk ukuran ini.
- **Sertifikat dalam yang berumur pendek dan diperbarui otomatis:** butuh CA yang hidup terus dan satu layanan lagi yang bisa mati diam-diam. Ditolak.
- **Cadangan sebagai file `pg_dump` dan tar biasa:** isinya bisa dibaca siapa pun yang mendapat salinannya, dan video yang sama disalin lagi tiap hari. Ditolak.

## Consequences

- (+) Pindah dari laptop ke server sungguhan adalah satu halaman perintah, dan jalan pulangnya sudah dicoba.
- (+) Salinan cadangan boleh disimpan di mana saja, karena isinya terenkripsi.
- (−) Satu server berarti satu titik rusak: kantor berhenti sampai server baru dipulihkan, dan pekerjaan sejak cadangan terakhir hilang.
- (−) Alamat masuk tidak bisa diganti, karena akun terikat pada penerbitnya.
- (−) Lupa kata sandi dan HP hilang butuh orang di terminal server.
- (−) Siapa pun yang menjadi `root` di server menguasai semuanya: rahasia, data, akun. Itu orang yang harus dipercaya.
- (−) Sertifikat publik dan unduhan daftar virus baru terbukti pada server pertama yang punya domain.

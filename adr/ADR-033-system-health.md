# ADR-033 - Kesehatan sistem dihitung saat ditanya, dan alarmnya di dalam aplikasi

- Status: Accepted (Phase 10, M2)
- Date: 2027-01-01
- Terkait: `docs/phase-10/DESIGN.md` §5, `docs/phase-10/BUILD_RULINGS.md` 15-26, 36-38, 64; `backend/app/domains/system/`; migrasi `0019_system_health`; ADR-005,
  ADR-021, ADR-024; `docs/runbooks/SYSTEM_HEALTH.md`.

## Context

Proses yang mati, antrean yang macet, atau cadangan yang tidak dibuat sebelumnya hanya terlihat oleh orang yang membaca log. Pemeriksaan audit dan stok ada, tetapi hanya
sebagai perintah. Usaha ini tidak punya orang IT yang berjaga.

## Decision

1. **Satu fungsi murni** (`checks.py`) mengubah fakta menjadi pemeriksaan: keadaan, satu kalimat, dan apa yang harus dilakukan. Halaman, garis merah di Home, dan
   pemberitahuan memakai fungsi yang sama.
2. **Halaman menghitung saat dibuka,** di API. Karena itu penjadwal yang mati pun terlihat.
3. **Pemberitahuan dari penjadwal** kepada setiap Owner: satu kali sehari per pemeriksaan, dan sekali lagi bila memburuk menjadi gawat. Akibat dari gangguan lain tidak
   diberitahukan sendiri.
4. **Cadangan mencatat keberhasilannya saja.** Yang gagal atau tidak pernah dimulai tidak mencatat apa pun, dan umurnyalah yang membunyikan alarm.
5. **Audit dan stok diperiksa penuh setiap malam oleh API,** karena penjadwal tidak boleh membaca isi audit. Rantai audit juga dibandingkan dengan panjangnya yang dulu,
   supaya catatan yang dipotong di ujung ketahuan.
6. **Tanpa nama.** Tidak ada orang, pekerjaan, atau alamat di halaman ini; hitungan datang dari fungsi database.
7. **Sisa disk diperiksa,** karena satu server yang penuh berhenti menyimpan apa pun.
8. **Dari luar cukup satu alamat,** `/readyz`, untuk pemantau mana pun.

## Alternatives considered

- **Prometheus, Grafana, dan Alertmanager:** tiga layanan lagi yang harus diurus oleh orang yang sama. Ditolak untuk satu server.
- **Mengirim alarm lewat email atau WhatsApp:** butuh akun dan kunci pihak luar, dan keluar dari aplikasi. Ditunda sampai pemilik memintanya.
- **Membiarkan penjadwal memeriksa audit:** memberinya hak membaca isi audit. Ditolak.

## Consequences

- (+) Owner tahu dalam hitungan menit, di tempat yang sudah ia buka tiap hari.
- (+) Tidak ada layanan atau biaya baru.
- (−) Server yang mati seluruhnya tidak bisa melapor; itu tugas pemantau dari luar, yang harus dipasang orang.
- (−) Pemegang akun administrator database bisa menghapus catatan pemeriksaannya juga.
- (−) Batasnya ada di kode; mengubahnya berarti versi baru.

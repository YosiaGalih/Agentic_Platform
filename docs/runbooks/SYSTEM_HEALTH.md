# Runbook — Kesehatan sistem

- **Terkait:** halaman `/system` ("Kesehatan Sistem"), `backend/app/domains/system/`, migrasi `0019_system_health`,
  `BACKUP_RESTORE.md`, `MEDIA_OPERATIONS.md`, `AGENT_OPERATIONS.md`, `KOPI_OPERATIONS.md`, `INCIDENT_RESPONSE.md`.
- **Siapa yang melihat:** Owner dan Administrator (`system.health.read`). Halaman itu hanya membaca; tidak ada yang bisa diubah di sana.

## 1. Bagaimana alarmnya bekerja

- **Halaman** menghitung semuanya saat dibuka, di proses API, lalu tiap menit. Ia tetap benar walau penjadwal mati.
- **Home** menampilkan satu baris merah hanya bila ada yang **Gawat**.
- **Pemberitahuan** dikirim penjadwal kepada semua Owner. Ia melihat tiap lima menit, pertama kali lima menit setelah menyala. Satu
  pemeriksaan diberitahukan sekali sehari, dan sekali lagi bila dari "perlu perhatian" menjadi "gawat". Yang hanya akibat dari yang lain
  (umur daftar virus saat pemindai mati, antrean saat pekerjanya mati) tidak diberitahukan sendiri. Anggaran AI punya pemberitahuan sendiri (`BUDGET_WARNING`).
- **Kalau penjadwal atau API mati, tidak ada pemberitahuan dari dalam.** Pasang pemantau dari luar: panggil `https://<domain>/readyz` tiap
  menit dari layanan lain (pemantau uptime mana pun) dan minta ia mengirim pesan bila jawabannya bukan 200. `/readyz` tidak memuat rahasia.

Batasnya ada di `backend/app/domains/system/checks.py`. Mengubahnya berarti mengubah kode dan uji batasnya (`tests/unit/test_system_checks.py`).

| Pemeriksaan | Perlu perhatian | Gawat |
|---|---|---|
| Pekerja AI, Penjadwal, Pekerja media | | tidak memberi tanda hidup lebih dari 3 menit |
| Pemindai virus, Ruang olah video | | tidak menjawab pekerja media |
| Daftar virus | lebih dari 7 hari, atau umurnya tidak diketahui | lebih dari 30 hari |
| Antrean AI, Antrean media | yang tertua menunggu 15 menit | 60 menit |
| Pekerjaan gagal total | ada dalam 24 jam terakhir | |
| Ruang disk | sisa di bawah 10 GB | sisa di bawah 3 GB |
| Cadangan database, Cadangan file | lebih dari 36 jam, atau belum pernah | lebih dari 72 jam |
| Cadangan database: uji pulihnya | lebih dari 10 hari, atau belum pernah | lebih dari 30 hari |
| Catatan audit, Stok Kopi | belum diperiksa 48 jam | tidak cocok |
| Anggaran AI hari ini | 80% terpakai | habis |
| Penolakan izin | satu orang ditolak 20 kali dalam satu jam | |
| Login | masih simulasi | |

Pekerja AI yang belum pernah menyala, atau mati selagi agent dijeda, berlabel **Tidak dipasang** dan bukan masalah. Selama jeda, antrean AI
juga bukan masalah; halamannya menyebut berapa yang menunggu. Langkah video yang dibatalkan atau gagal tidak dihitung menunggu, dan video yang
gagal dihitung sekali di "Pekerjaan gagal total".

## 2. Layanan yang mati

Di laptop seperti di bawah. Di server: `scripts/server.sh status`, `scripts/server.sh log <layanan>`, dan `scripts/server.sh jalankan`
(`PRODUCTION.md` §11).

```bash
docker compose ps
```

```bash
docker compose logs --since 30m media-worker
```

Ganti `media-worker` dengan `worker`, `scheduler`, `clamav` atau `media-sandbox`. Lalu nyalakan ulang yang mati:

```bash
docker compose restart media-worker
```

Halaman berubah dalam satu sampai dua menit. Pekerjaan yang sedang dikerjakan saat layanannya mati diambil lagi setelah sewanya habis
(`MEDIA_OPERATIONS.md`, `AGENT_OPERATIONS.md`); tidak ada yang perlu diantrekan ulang.

- **Pemindai virus baru menyala** butuh sekitar satu menit untuk memuat daftarnya; sampai itu ia "tidak menjawab".
- **Daftar virus tua.** Di laptop daftarnya ikut image: ambil image `clamav` yang lebih baru. Di server layanan `virus-list` mengambilnya tiap hari dari
  `database.clamav.net` (HTTPS keluar, hanya untuk layanan itu); sebabnya ada di `scripts/server.sh log virus-list`.

## 3. Antrean yang panjang

Periksa dulu layanannya di kelompok Layanan. Kalau semuanya hidup, mungkin ada pekerjaan panjang: render dan video AI bisa beberapa
menit per buah, dan pekerja media mengerjakannya satu per satu. Yang tertua menunggu lebih dari satu jam bukan antrean biasa; baca log.

**Pekerjaan gagal total** sudah dicoba sebanyak yang diizinkan. Mintalah ulang dari halamannya; baris lamanya tetap sebagai catatan.

## 4. Cadangan

`make backup` dan `make backup-storage` mencatat keberhasilannya sendiri, begitu juga `make restore-drill`. Yang gagal tidak mencatat apa
pun, dan umurnyalah yang membunyikan alarm. Kalau pencadangannya berhasil tetapi tidak bisa dicatat (database sebelum migrasi `0019`), ia
memberi peringatan dan tetap selesai dengan berhasil. Di server `scripts/server.sh cadangkan` mencatat semuanya; jadwal dan salinan di luar
server: `PRODUCTION.md` §6.

**Uji pulih yang terlambat** berarti cadangan dibuat tetapi tidak lagi dibuktikan. Di server ia ikut `cadangkan` seminggu sekali: jalankan
`scripts/server.sh uji-pulih` dan baca kalimat terakhirnya. Di laptop: `make restore-drill`.

**Ruang disk** yang dihitung adalah disk tempat data Docker berada; di laptop itu disk milik Docker Desktop. `docker system df` menunjukkan apa yang besar, dan
`docker builder prune` membuang sisa pembangunan. Jangan pernah menambahkan `--volumes`: itu menghapus data.

## 5. Catatan audit tidak cocok

Setiap malam setelah pukul 02.00 WIB, API memeriksa rantai hash seluruh catatan audit. Kalau mesinnya mati saat itu, pemeriksaan menyusul
beberapa menit setelah menyala. Dua temuan mungkin:

- **"Catatan nomor N tidak cocok"**: isi atau urutan catatan itu bukan yang ditulis aplikasi.
- **"Catatan yang terakhir hilang"**: rantainya utuh tetapi lebih pendek daripada yang pernah diperiksa.

Aplikasi tidak punya hak mengubah atau menghapus catatan audit. Jadi ada yang bekerja langsung di database dengan akun administrator.
Memulihkan cadangan penuh tidak membunyikan alarm ini, karena catatan pemeriksaannya ikut kembali ke waktu itu.

1. **Hanya tabel audit yang dipulihkan dari cadangan?** Maka "yang terakhir hilang" benar. Catat kapan dan dari berkas apa di catatan
   insiden. Peringatannya tetap sampai catatan auditnya lebih panjang daripada yang pernah diperiksa.
2. **Kunci audit diganti tanpa menyimpan yang lama?** Maka semua catatan lama "tidak cocok" sejak nomor pertama. Pulihkan kunci lamanya
   (`SECRET_MANAGEMENT.md`).
3. **Selain itu, perlakukan sebagai insiden** (`INCIDENT_RESPONSE.md`): jangan hapus apa pun, simpan cadangan terbaru dan yang lebih tua,
   periksa ulang dengan perintah di bawah, lalu cari siapa yang memegang akun administrator database.

```bash
make audit-verify
```

Siapa pun yang memegang akun administrator bisa menghapus catatan pemeriksaannya juga. Jejaknya di luar database: baris log API
`nightly_check` menyebut jumlah catatan tiap malam, dan cadangan lama menyimpan isinya.

## 6. Stok Kopi tidak cocok

Saldo suatu barang berbeda dari jumlah geraknya. Aplikasi menulis keduanya dalam satu transaksi, jadi ini tidak terjadi dari layar. Ikuti
`KOPI_OPERATIONS.md` (`kopi-verify-stock`): jangan membetulkannya dengan stock opname.

Pemeriksaannya malam hari, jadi halaman ini tetap `GAWAT` sampai pemeriksaan malam berikutnya, juga bila sebabnya sudah dibereskan. Untuk
tahu sekarang juga:

```bash
docker compose exec -T api python -m app.cli kopi-verify-stock
```

## 7. Penolakan izin

Satu orang yang ditolak dua puluh kali dalam sejam biasanya membuka halaman yang bukan bagiannya, atau sesinya dipakai orang lain. Buka Audit
Log, saring hasil "ditolak", lihat siapa dan tindakan apa. Kalau bukan dia: cabut sesinya (Pengguna & Role) dan ikuti `INCIDENT_RESPONSE.md`.

## 8. Untuk pengembang

- Hanya tiga peran database yang menulis di sini: API (`AUDIT_CHAIN`, `KOPI_STOCK`), pekerja media (tanda hidupnya sendiri), dan akun
  administrator lewat `scripts/system-record.sh`. Penjadwal hanya membaca, dan tetap tidak boleh membaca isi catatan audit.
- Angka antrean dan penolakan datang dari fungsi `app.system_queues` dan `app.most_refusals`; keduanya mengembalikan hitungan, tanpa nama.
- Pemeriksaan baru: satu fakta di `facts.py`, satu kalimat di `checks.py`, uji kedua sisi batasnya, dan satu baris di tabel §1.

# Phase 11 — Menutup yang tersisa

- **Status:** dibangun atas permintaan pemilik produk 2027-01-02 ("Jalankan keduanya hingga tidak ada lagi pengembangan di
  aplikasi"): menyelesaikan uji mutu video, menyiapkan server, dan membangun semua yang masih terbuka.
- **Tanggal:** 2027-01-02
- **Dasar:** dua pemeriksaan celah 2027-01-02: seluruh `docs/END_TO_END_DESIGN.md` terhadap kode, dan semua "belum dikerjakan" di
  dokumen Phase 0–10; `CLAUDE.md`.
- Label: **[Pasti]** ada di kode atau dokumen; **[Kemungkinan Besar]** inferensi kuat; **[Menebak]** asumsi.

## 1. Yang harus diterima sejak awal

1. **Dua hal tidak bisa selesai dari sini.** [Pasti] Uji mutu video berjalan dengan kunci AI di komputer pemilik, dan server harus
   disewa dengan uang pemilik. Fase ini membuat keduanya tinggal dijalankan: satu perintah untuk sisa uji, dan satu perintah yang
   memeriksa dan menyiapkan server baru.
2. **"Tidak ada lagi pengembangan" berarti: semua janji rancangan induk dibangun atau ditolak dengan alasan (§10).** Pemakaian
   sungguhan hampir pasti memunculkan permintaan baru. [Kemungkinan Besar]
3. **Mutu jawaban AI tetap belum terbukti.** [Pasti] Kode yang hijau tidak menjawab itu; hanya uji berbayar yang menjawabnya.

## 2. Sasaran dan yang bukan sasaran

**Sasaran:** (a) satu tempat untuk memerintah, melihat apa yang menunggu keputusan, dan tahu siapa mengerjakan apa; (b) pekerjaan
yang selama ini dicatat di luar aplikasi punya tempatnya; (c) celah keamanan dan operasional yang dicatat sendiri ditutup; (d) server
bisa disiapkan orang awam.

**Bukan sasaran:** semua yang ada di §10; panggilan AI berbayar di luar uji yang sudah diizinkan; menyambungkan akun sungguhan.

**Yang dihindari:** kotak perintah yang diam-diam bertindak; halaman persetujuan yang menyetujui tanpa memperlihatkan isinya; angka yang
dijumlahkan antarunit; alat AI baru tanpa evaluasi.

## 3. Batas biaya per video (M1, selesai)

- Satu versi video boleh punya batas sendiri (`video_version_limits`, hanya bertambah, tidak diubah). Yang terbaru berlaku.
- Lebih rendah dari setelan: siapa pun yang membuat videonya, juga di terminal (`--limit-usd`). Lebih tinggi: izin baru
  `stock.videos.raise_limit`, **hanya Owner**, dengan kode kedua; paling tinggi sama dengan batas harian. Hanya sebelum versi mulai atau
  setelah berhenti.
- `scripts/uji-video.sh selesaikan` mengerjakan sisa uji mutu berurutan dan memberi setiap versi batas sebesar sisa US$15.
- Perkiraan biaya 7–12 adegan dinaikkan menjadi US$4,00–7,50 dari angka uji nyata. Mengubah setelan US$5/US$8 tetap keputusan Owner.

## 4. Satu kantor (M2)

**4.1 Menunggu keputusan.** `domains/decisions/`: satu `Source` per jenis, dengan izin, unit, dan siapa yang tidak boleh memutuskan
permintaannya sendiri; kueri yang sama menghitung dan mendaftar. Jenis: tindakan agent, tinjauan versi video, penawaran, pembayaran klien,
refund klien, pengajuan stock, posting royalti, publikasi, biaya, dokumen, diskon Kopi, stock opname, refund Kopi. Halaman
`/approvals` menjadi "Persetujuan": di atas semua yang bisa **Anda** putuskan dari semua modul, terlama dulu, masing-masing membuka
halamannya sendiri. Di sini tidak ada tombol setuju: keputusan tetap diambil di halaman yang memperlihatkan isinya. Angka di lonceng dan di
"Ruang Approval" menghitung daftar yang sama. Tidak ada tabel baru dan tidak ada salinan.

**4.2 Pemberi keputusan diberi tahu.** Notifikasi `DECISION_WAITING` untuk jenis yang belum memberi tahu: penawaran, pembayaran dan refund
klien, pengajuan stock, royalti, biaya, diskon dan opname Kopi. Yang meminta diberi tahu hasilnya (`DECISION_MADE`). Judulnya menyebut
nomor atau nama, tidak pernah jumlah uang, kontak, atau alasan. Refund Kopi tetap tanpa notifikasi (keputusan Phase 5), tetapi muncul di daftar.

**4.3 Penanggung jawab.** Task punya `assignee_user_id`; proyek klien punya `owner_user_id`. Hanya orang aktif yang boleh membaca task
atau proyek di unit itu. Yang ditunjuk diberi tahu. Daftar task bisa disaring "Tugas saya"; Home menampilkannya.

**4.4 Kotak perintah** di semua halaman (tombol "Perintah" dan Ctrl/⌘+K): orang menulis dengan kata sendiri, memilih satu atau beberapa unit,
bila perlu penanggung jawab dan tenggat. Hasilnya satu task draf per unit dan, bila dicentang, satu rencana AI per task (mode
**rencana saja**). Aplikasi tidak menebak unit, dan tidak ada yang dijalankan dari sini. Kalimat pertama menjadi judul. `POST /api/v1/commands`
dengan `Idempotency-Key`; semua atau tidak sama sekali.

**4.5 Bantuan** di semua halaman: untuk halaman yang sedang dibuka, "untuk apa", "langkahnya", "kalau macet" (teks di kode, satu tes
memastikan setiap menu punya), dan pencarian di Knowledge Base. **Tidak ada obrolan bebas dengan AI**: itu jalan kedua ke model di luar
batas biaya, evaluasi, dan alat yang diizinkan. Percakapan dengan AI adalah task dengan rencananya.

**4.6 Home.** Kartu Stock Video (ide aktif, item siap, pengajuan menunggu, royalti bulan ini per mata uang bagi pembacanya). "Aktivitas" punya dua
tab: Agent, dan **Orang** — diambil dari audit, hanya tindakan dalam daftar tetap, hanya bagi yang boleh membaca modulnya, dengan nama
pelaku, kalimat tetap, dan tautan; tidak pernah isi `safe_metadata` mentah. Panel orkestrator: yang sedang dikerjakan, yang menunggu, yang
terhalang; meja agent membuka halamannya.

**4.7 Task.** Induk dan anak task terlihat; anak task bisa dibuat orang. "Terhalang" wajib menyebut menunggu apa (teks) dan boleh menunjuk task
lain di unit yang sama (`blocked_by_task_id`, tanpa putaran); saat task itu selesai, penanggung jawabnya diberi tahu.

## 5. Pekerjaan yang belum punya tempat (M3)

**Klien.** Calon klien: status (`BARU`, `DIHUBUNGI`, `TERTARIK`, `TIDAK_JADI`, `KLIEN`), sumber, tanggal tindak lanjut; menjadi klien tanpa
mengetik ulang. Formulir kebutuhan (brief) yang disimpan per klien dan bisa diisi dari draf AI. Catatan serah terima per proyek. Cap
"BATAL" pada PDF invoice dan kwitansi yang dibatalkan. Putar penuh sebelum lunas diaudit dan dibatasi ke versi pratinjau untuk yang
bukan pemberi keputusan. Nama klien ikut dalam `payload_hash` penawaran.

**Kopi.** Kalkulator HPP (tanpa AI, tidak disimpan). Daftar belanja dari stok di bawah minimum, dengan status dipesan/diterima. Pesanan lintas
hari dengan saringan, catatan pengantaran, dan antrean "perlu dilihat". Pembatalan produksi dan waste dengan gerakan balik (pola
ADR-021). Pembalikan pencairan marketplace. `kopi-verify-stock` juga memeriksa harga rata-rata.

**Stock, studio, aset.** Daftar pengambilan gambar (shot list) per proyek. Klip "bisa diputar berulang". Nama model AI pada aset buatan
AI. Versi baru dari aset yang ada. Beda dua versi dokumen. Pemberitahuan saat hak dicabut di belakang posting yang sudah terbit.

**Laporan.** Satu halaman "Laporan" yang membuka laporan setiap unit dengan saringan yang sama (periode, produk, proyek, kampanye, kanal) dan
menyebut "data sampai kapan". Tidak ada jumlah antarunit.

**Agent.** Rincian agent lengkap dengan alat, batas, dan pemakaian; pemakaian AI per orang, unit, dan bulan dengan batas per orang; sakelar
mati untuk satu alat.

## 6. Aman dan bisa dijalankan (M4)

- Alarm: ledakan login gagal atau penolakan, dan unduhan/ekspor tak wajar per orang per jam.
- Perintah pencabutan semua sesi, diaudit. Pembacaan audit log diaudit.
- Batas permintaan IPv6 dihitung per /64. Batas login per pengunjung di server.
- Gambar dasar dan action CI dipatok; pemindaian CVE atas image di CI; batas memori dan CPU untuk semua layanan.
- Worker AI hanya bisa keluar ke satu alamat, lewat proxy dengan daftar izin.
- Pencocokan berkas penyimpanan dengan database. Memulihkan cadangan tertentu, bukan hanya yang terbaru.
- `scripts/server.sh periksa`: memeriksa server baru (Docker, alat, jam, memori, disk, swap, firewall, grup, nama domain, pintu 80/443) dan
  menuliskan perintah perbaikannya; panduan menyewa server dan mengatur domain untuk orang awam.

## 7. Izin baru atau berubah (wajib dikatakan kepada pemilik)

| Izin | Siapa | Untuk |
|---|---|---|
| `stock.videos.raise_limit` | Owner | satu video boleh lebih mahal dari setelan |
| `agents.tools.manage` | Owner, Administrator | mematikan atau menyalakan satu alat agent |

Halaman Persetujuan, kotak perintah, penanggung jawab, daftar belanja, calon klien, dan shot list memakai izin yang sudah ada.

## 8. Data

| Migrasi | Isi |
|---|---|
| `0021_video_limits` | `video_version_limits` |
| `0022_one_office` | `tasks.assignee_user_id`, `blocked_by_task_id`, `waiting_for`; `client_projects.owner_user_id`; jenis notifikasi; `commands` |
| `0023_client_work` | calon klien, formulir kebutuhan, catatan serah terima |
| `0024_kopi_work` | daftar belanja, pengantaran, pembatalan produksi/waste, pembalikan pencairan |
| `0025_library_work` | shot list, `loops`, model AI pada aset |
| `0026_agent_limits` | batas AI per orang, alat yang dimatikan |

Semua tabel baru: `business_unit_id`, RLS, tes boleh dan ditolak. Kolom dengan kata tentang orang mendapat keputusan di
`test_privacy_columns.py`; calon klien ikut dihapus oleh penghapusan data pribadi.

## 9. Ancaman baru

| Ancaman | Penjaga |
|---|---|
| Kotak perintah dipakai menyuntik instruksi | isinya data: masuk sebagai teks task yang tidak dipercaya, mode rencana saja |
| Daftar keputusan membocorkan modul yang tidak boleh dibaca | setiap sumber memakai izin memutuskan di unitnya; tes ditolak per sumber |
| Tab Orang membocorkan isi audit | daftar tindakan tetap, kalimat tetap, tanpa `safe_metadata` |
| Batas biaya dinaikkan diam-diam | izin Owner, kode kedua, tabel yang hanya bertambah, audit |
| Calon klien menjadi tempat data pribadi baru | kolom terdaftar di penghapusan; tidak ikut ke snapshot agent |

## 10. Sengaja tidak dibangun

Membuka bulan terkunci, pembukuan berpasangan, neraca; gaji, pajak, kurs, sambungan bank; membagi biaya bersama ke unit; satu total untuk semua unit;
obrolan bebas dengan AI; AI menilai AI; otomatisasi buatan pengguna; iklan, WhatsApp massal, mengambil data dari situs lain; unggah otomatis ke
marketplace atau media sosial (menunggu akun dan izin pemilik); portal klien; multi-outlet, FIFO, loyalti, perangkat kasir; kantor 3D; Kubernetes,
Prometheus, server kedua. Alasannya ada di dokumen fase masing-masing.

## 11. Urutan

M1 batas per video dan perintah uji (selesai) → M2 satu kantor → M3 pekerjaan tanpa tempat (klien, kopi, aset, laporan, agent) → M4 aman dan
server → validasi: seluruh suite, e2e, latihan server, cadangan, panduan pengguna. Review independen setelah M2 dan setelah M3+M4. Keputusan selama
membangun: `docs/phase-11/BUILD_RULINGS.md`.

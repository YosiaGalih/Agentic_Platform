# Runbook — Data pribadi pelanggan

- **Terkait:** halaman `/privacy` ("Data Pribadi"), `backend/app/domains/privacy/`, migrasi `0018_privacy`, ADR-032, `BACKUP_RESTORE.md` §4,
  `INCIDENT_RESPONSE.md`.
- **Siapa:** hanya Owner (`privacy.manage`). Menghapus meminta verifikasi ulang.
- **Dasar hukumnya** [Kemungkinan Besar], belum diperiksa ahli: UU 27/2022 memberi waktu 3 × 24 jam untuk salinan dan perbaikan; PP 33/2026 berlaku mulai
  16 Januari 2027. Bukti pembukuan disimpan sepuluh tahun (UU KUP). Mintalah ahli hukum membaca §1 sampai §4 sebelum dipakai sungguhan.

## 1. Seseorang menanyakan datanya

1. **Pastikan dulu siapa dia.** Nomor atau email yang dipakai bertanya harus sama dengan yang tersimpan, atau ia datang sendiri. Kalau ragu, telepon nomor
   yang tersimpan, bukan nomor yang ia berikan. Jangan kirim apa pun sebelum yakin.
2. Buka **Data Pribadi** → **Catat permintaan**, cari orangnya, pilih apa yang diminta dan kapan permintaannya diterima. Tenggatnya dihitung sendiri.
3. Kerjakan menurut jenisnya (§2–§4). Yang mendekati tenggat muncul di halaman Pemilik sehari sebelumnya.

Halaman ini tidak punya kolom catatan. Itu disengaja: nama yang dihapus tidak boleh tertulis lagi di catatannya sendiri.

## 2. Minta salinan

**Unduh salinannya** memberi satu file CSV. Kirim lewat jalur yang sudah dipastikan miliknya, lalu **Tandai selesai**. File itu memuat catatan kita tentang dia;
baca dulu sebelum dikirim. Hapus filenya dari komputer Anda setelah terkirim. Yang tidak ada di file (PDF, bukti, video, brief, tugas) dihitung di baris-baris
terakhirnya; kirim terpisah bila ia memintanya.

## 3. Minta diperbaiki

Perbaiki di halaman orangnya: klien lewat **Ubah**, pelanggan kopi juga. PDF yang sudah terbit tidak berubah. Lalu tandai permintaannya selesai.

## 4. Minta dihapus

Ditolak aplikasi selama masih ada pesanan berjalan, utang, refund, proyek, penawaran, invoice terbuka, atau pekerjaan AI yang masih berjalan; halamannya menyebut
yang mana. Selesaikan dulu.

Setelah itu tekan **Hapus datanya** dan masuk ulang. **Tidak bisa dibatalkan.** Nama menjadi "Pelanggan dihapus …" atau "Klien dihapus …", kontak dan catatan orangnya kosong. Untuk klien ikut
hilang: draf AI, isi pekerjaan AI tentangnya, pemberitahuannya, target penonton di brief, dan judul proyek serta videonya (menjadi kode).

**Yang tetap ada** disebut dan dihitung di halaman: PDF dan bukti bayar (pembukuan), penawaran tanpa PDF, catatan dan alasan yang kita ketik, isi studio, dan tugas.
Buka tugas yang ditautkan dan hapus namanya dari sana dengan tangan. Katakan kepada orangnya apa yang tersimpan dan mengapa.

**Yang di luar aplikasi** tidak tersentuh: percakapan WhatsApp, email, file di komputer, dan pesanan di marketplace. Hapus sendiri.

**Pelanggan lama:** daftar "dua tahun tanpa pesanan" adalah usulan. Tidak ada yang dihapus sendiri.

## 5. Cadangan

Cadangan lama masih memuat orang itu sampai masa simpannya habis: 14 hari dan 8 minggu di server. Di samping setiap cadangan ada daftar siapa yang sudah dihapus,
tanpa nama.

- **Server, `scripts/server.sh pulihkan`:** memakai cadangan terbaru. Yang dihapus sebelum cadangan itu tetap terhapus. Permintaan yang dikerjakan sesudahnya terbuka lagi
  di halaman Data Pribadi; kerjakan ulang.
- **Memulihkan cadangan yang lebih tua** (orang teknis): ulangi semua penghapusan dari semua daftar yang ada:

```bash
cat backups/kbt-*.erased.jsonl | docker compose exec -T api python -m app.cli privacy-reapply --list /dev/stdin
```

  Jawabannya menghitung yang dihapus lagi, yang sudah terhapus, dan yang gagal. Di server daftarnya bernama `dihapus.jsonl` di dalam setiap cadangan.

## 6. Data bocor

Ikuti `INCIDENT_RESPONSE.md`. [Kemungkinan Besar] UU 27/2022 pasal 46 meminta pemberitahuan tertulis kepada orangnya dan kepada lembaga yang berwenang dalam
3 × 24 jam: data apa, kapan dan bagaimana bocornya, dan apa yang dilakukan. Halaman Data Pribadi bisa menyebut data apa yang tersimpan tentang seseorang. Hubungi
ahli hukum pada hari yang sama.

## 7. Untuk pengembang

- Kolom baru yang bisa memuat nama atau kontak orang membuat `tests/integration/test_privacy_columns.py` gagal sampai diputuskan: ikut dihapus, ikut salinan, atau
  disebut sebagai yang tertinggal.
- Penghapusan satu transaksi di `privacy/erasure.py`. Baris yang sudah dihapus dikunci trigger untuk setiap peran database.
- Jejak klien pada pekerjaan AI dihapus fungsi database `app.erase_client_traces`, yang menolak selama kliennya belum dihapus.
- Audit menyimpan id dan jenisnya saja: `privacy.request_recorded`, `privacy.identity_checked`, `privacy.copy_made`, `privacy.request_closed`,
  `privacy.person_erased`, `privacy.person_erased_again`.

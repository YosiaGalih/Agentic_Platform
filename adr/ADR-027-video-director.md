# ADR-027 - Sutradara: rencana, adegan, satu putaran pemeriksaan, revisi parsial

- Status: Accepted (Phase 7)
- Date: 2026-12-29
- Terkait: `docs/phase-7/DESIGN.md` bagian 5.1-5.3, 5.5, 6, 10 dan 21; IMPLEMENTATION_PLAN Task 4-8;
  `backend/app/domains/video/`, `backend/app/video_cli.py`; migrasi `0009_video_generation`; ADR-008 (satu panggilan per
  rencana agent), ADR-011 (penyedia, antrean, budget; lihat addendumnya), ADR-013, ADR-026.

## Context

Satu video terdiri dari sampai 12 adegan, dan satu adegan butuh 4-15 KB data. Satu panggilan untuk semuanya terpotong, mengulang
semuanya bila satu bagian salah, dan membuat perbaikan kecil semahal video baru. Pemilik ingin memperbaiki dengan kalimat biasa
sampai final, dengan biaya yang terkendali.

## Decision

1. **Sutradara bukan agent.** Ia tidak punya tool, tidak membaca data lain, tidak punya giliran berulang, dan tidak bisa
   menerbitkan apa pun. Setiap panggilan punya satu tugas (`PLAN`, `SYMBOLS`, `SCENE`, `REVIEW`, `REVISE`), batas keluaran,
   dan batas waktu. Jawabannya data tidak tepercaya yang diperiksa kode.

2. **Satu langkah, satu panggilan, satu baris di antrean PostgreSQL** (`video_steps`), dengan lease seperti ADR-011. Langkah
   yang selesai disimpan bersama biayanya dalam transaksi yang sama, dan "Coba lagi" hanya mengerjakan yang belum selesai.
   Paling banyak tiga langkah berjalan bersamaan, di jalur sendiri di worker agent, jadi run agent biasa tidak menunggu.
   Satu pengecualian sejak 2026-12-31: langkah `SYMBOLS` bertanya beberapa kali, empat gambar per panggilan, dan tetap satu
   baris. Hasil tiap panggilan disimpan bersama biayanya (lihat "Perubahan" di bawah).

3. **Tokoh dan benda bersama digambar sekali** sebagai simbol, lalu setiap adegan menyebut namanya. Warna juga bernama. Jadi
   "bajunya merah" tidak menulis ulang adegan mana pun.

4. **Satu koreksi per langkah.** Jawaban yang tidak lolos pemeriksaan diminta ulang sekali dengan daftar kesalahannya, tanpa
   mengirim kembali jawaban yang ditolak. Gagal lagi berarti versi gagal dengan pesan yang jelas. Gangguan jaringan diulang
   paling banyak tiga kali. Penolakan model tidak diulang.

5. **Satu putaran pemeriksaan gambar.** Sandbox menggambar tiga cuplikan per adegan dan memeriksanya; model melihat satu
   lembar itu sekali; adegan yang ditandai ditulis ulang sekali. Yang masih tersisa menjadi catatan. **Versi yang sudah dibayar
   tidak pernah gagal karena penilaian**, baik oleh model maupun oleh pemeriksaan gambar.

6. **Revisi adalah daftar tindakan dari pilihan tetap** (`UBAH`, `TAMBAH`, `HAPUS`, `PINDAH`, `UBAH_DURASI`, `UBAH_WARNA`,
   `UBAH_SIMBOL`). Adegan yang tidak disebut disalin apa adanya. Hasilnya selalu versi baru; versi lama tetap ada.

7. **Status dan pemisahan tugas dijaga database.** API hanya memulai, membatalkan, dan mengulang; worker agent menulis
   rencana, simbol, dan adegan; media worker menulis cuplikan, file, dan `READY`. Trigger menolak perpindahan status di luar
   tabel, perubahan pada versi yang selesai, dan pekerjaan media selain dua jenis gambar dari worker agent.

8. **Satu mesin per versi.** Versi yang dimulai simulator tidak pernah dilanjutkan model asli, dan sebaliknya.

9. **Izin diperiksa di setiap langkah.** Bila orang yang meminta kehilangan izin, versinya berhenti sebelum panggilan
   berikutnya. Kill switch membuat video **menunggu**, bukan gagal, dan menolak permintaan baru.

10. **Biaya dibatasi sebelum dipakai:** US$5 per versi, US$8 per hari WIB, 10 versi per orang per jam (addendum ADR-011).

11. **M1 dipakai lewat terminal** (`python -m app.cli video ...`) atas nama orang yang disebut. Perintah itu memakai layanan dan
    izin yang sama dengan API nanti, mencatat `system.acted_as_user`, dan karena terminal tidak punya faktor kedua, wewenang
    Owner dan Administrator tidak berlaku di sana.

## Consequences

- (+) Worker yang mati di tengah kehilangan paling banyak panggilan yang sedang berjalan, dan panggilan itu tercatat penuh.
- (+) Perbaikan satu adegan membayar tiga panggilan kecil, bukan satu video.
- (+) Seluruh alur bisa dicoba gratis dengan simulator, dan diuji di CI tanpa kunci.
- (-) Video yang gagal bisa baru dilaporkan setelah adegan yang sedang ditulis selesai (paling lama ±20 menit), karena jawaban
  yang sudah dibayar tidak dibuang.
- (-) Tidak ada batas jumlah perbaikan selain biaya.
- (-) Perkiraan biaya sebelum 20 video pertama hanyalah tabel tebakan. Batas kerasnya tetap berlaku.
- (-) Video yang dijeda kill switch terlihat seperti sedang berjalan sampai layar M2 menjelaskannya.
- (-) Unggahan lain menunggu di antrean media selama satu video digambar (biasanya 2-6 menit, paling lama 15).

## Perubahan 2026-12-31: gambar bersama empat per panggilan

Uji mutu pertama dengan 10 adegan gagal. Semua gambar bersama diminta dalam satu jawaban, jadi panjangnya tumbuh bersama jumlah
adegan, persis alasan adegan dulu dipisah. Jawabannya terpotong di 40.000 token dan koreksinya terpotong lagi: US$0,77 terpakai
tanpa satu gambar pun tersimpan [Kemungkinan Besar, dihitung dari biaya yang tercatat].

- Satu panggilan menggambar paling banyak empat, menurut urutan rencana (`drawings.py`). Panggilan berikutnya menerima yang sudah
  jadi supaya gayanya sama.
- Kode membagi ruang 48 KB: satu panggilan tidak bisa menghabiskan ruang gambar yang belum dibuat.
- Koreksi atas jawaban yang terpotong memakai effort `low`.
- (-) Lebih banyak panggilan berurutan: beberapa menit dan kira-kira US$0,2-0,3 lebih per video yang gambarnya banyak [Menebak].
- (-) Gaya dijaga dengan memperlihatkan gambar yang sudah jadi, bukan dijamin kode.

Ditolak: menaikkan batas keluaran saja (gagal lagi pada naskah yang lebih panjang, dan sekali gagal lebih mahal), serta satu baris
antrean per kelompok (butuh migrasi, padahal yang sudah jadi sudah tersimpan di versi).

## Alternatif yang ditolak

- **Semua adegan dalam satu panggilan** dan **agent dengan giliran berulang sampai puas**: biaya tanpa batas atas, dan satu
  kesalahan mengulang semuanya.
- **Berhenti meminta persetujuan daftar adegan**: pemilik meminta "tinggal masukkan naskah". Daftar adegan tampil lebih dulu
  dan bisa dibatalkan.
- **Antrean terpisah untuk menggambar**: satu proses lagi untuk pemakaian kurang dari 30 video per bulan.

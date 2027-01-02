# Runbook - Knowledge Base

- **Lingkup:** menulis, menyetujui, mencari, dan menghentikan dokumen perusahaan, dan bagaimana AI membacanya.
- **Terkait:** `docs/phase-9/DESIGN.md` bagian 6, ADR-031, `security/THREAT_MODEL_PHASE9.md`, `AGENT_OPERATIONS.md`.

## 1. Yang harus dipahami dulu

- **Knowledge Base kosong tidak berguna.** Hasil AI berubah hanya sejauh dokumen yang Anda tulis dan setujui.
- **Dokumen yang cocok dikirim ke penyedia AI** bersama permintaannya. Jangan menulis kata sandi, nomor rekening, data pelanggan, atau apa pun yang
  tidak boleh dibaca seluruh unit.
- **Menempel teks dari internet berisiko:** teks itu bisa memuat perintah untuk AI. AI tidak bisa berbuat lebih dari menulis draf, tetapi drafnya bisa
  menyesatkan. Baca dulu, baru setujui.
- **PDF dan Word tidak dibaca.** Salin teksnya.

## 2. Siapa mengerjakan apa

| Pekerjaan | Role |
|---|---|
| Membaca dan mencari yang berlaku | semua role, di unitnya |
| Menulis, mengirim, menarik, membuang draf | Owner, Administrator, operator (termasuk Sales/CS) di unitnya |
| Menyetujui, mengembalikan, menghentikan | Owner, Administrator; bukan salah satu penulis atau pengirimnya; dengan verifikasi ulang |
| Dokumen "Semua unit" | ditulis Owner dan Administrator, disetujui Owner |

Yang boleh memutuskan mendapat pemberitahuan saat draf dikirim, para penulisnya saat diputuskan. Dokumen "Semua unit" tidak mengirim pemberitahuan: lihat
jumlah "draf menunggu persetujuan" di halaman depan Knowledge Base.

## 3. Dokumen pertama

1. **Knowledge Base > Tulis dokumen.** Satu dokumen untuk satu hal: "Cara membalas keluhan", bukan "Semua SOP".
2. Judulnya memakai kata yang orang ketik di task. Judul menentukan apakah AI menemukannya.
3. Bagi dengan judul bagian (`# Takaran`). Dokumen pendek (kira-kira satu halaman) dibaca AI seutuhnya; dari yang panjang hanya bagian yang cocok, jadi
   setiap bagiannya harus bisa dimengerti sendiri.
4. **Simpan draf**, baca lagi, **Kirim untuk disetujui**. Orang lain menyetujuinya.
5. Mengubah: **Tulis versi baru**. Yang lama tetap berlaku sampai versi baru disetujui dan tanggalnya tiba.
6. Ada versi yang sudah disetujui tetapi belum tiba tanggalnya? Versi baru dimulai dari teks itu. Bila Anda memilih tanggal yang lebih awal, versi yang
   menunggu itu tidak akan pernah berlaku; halaman mengatakannya sebelum disimpan dan sebelum disetujui.

Mulai dengan yang paling sering salah di draf AI: sapaan dan penutup kiriman, hal yang tidak boleh dijanjikan ke klien, aturan judul video stock.

## 4. Bila tertahan

| Kode | Arti | Tindakan |
|---|---|---|
| `VERSION_CONFLICT` | orang lain mengubah drafnya sesudah Anda membukanya | **Muat yang terbaru**, bandingkan, simpan lagi; tulisan Anda tetap ada |
| `INVALID_KNOWLEDGE_TRANSITION` | drafnya sudah dikirim, ditarik, atau diputuskan | **Muat yang terbaru**; bila Anda sedang menulis, salin dulu tulisannya |
| `SELF_APPROVAL` | Anda pernah menulis di draf ini atau mengirimnya | minta Owner atau Administrator lain |
| `DOCUMENT_HAS_DRAFT` | dokumen yang mau dihentikan masih punya draf | buang drafnya dulu |
| `DOCUMENT_RETIRED` | dokumennya sudah dihentikan | tulis dokumen baru |

- **Dokumen tidak ditemukan padahal ada:** masih draf, belum tiba tanggalnya, atau milik unit lain. Pencarian mencocokkan kata, bukan makna.
- **Salah menyetujui:** tulis versi baru yang benar, atau **Berhenti dipakai**. Tidak ada tombol batal.

## 5. AI tidak mengikuti sebuah dokumen

1. Buka run-nya: **Dokumen yang dibaca AI**. Bila dokumennya tidak ada di sana, AI tidak pernah melihatnya.
2. Tidak ada di sana? Periksa: berlaku hari itu; unitnya sama dengan task atau "Semua unit"; pemohonnya boleh membaca Knowledge Base di unit itu; ada satu
   kata task di judulnya atau di judul bagiannya, atau dua kata task di bagian yang sama.
3. Paling banyak tiga dokumen yang ikut, bersama-sama sepanjang tiga bagian penuh (kira-kira 3.600 huruf). Bila permintaannya sangat
   panjang, bagian yang paling lemah dilepas agar biayanya tetap di bawah `AGENT_RUN_BUDGET_USD`, tanpa pemberitahuan; Owner di unit Kopi dengan semua daftar penuh paling cepat mengalaminya. Pendekkan uraian task-nya.
4. Otomasi mingguan dan harian tidak membaca dokumen.
5. Ada di sana, tetapi tidak diikuti? Tulis aturannya lebih pendek dan tegas, atau perbaiki drafnya dan beri nilai "tidak dipakai".

## 6. Kotak pencarian kantor

- Mencari nama, judul, dan nomor di task, aset, pesanan, pelanggan, klien, proyek, invoice, dan item stock, juga tag aset dan isi dokumen yang
  berlaku. Semua kata harus ada. Bila yang cocok nama klien, tag, atau nama asetnya, itu tertulis di baris kedua hasilnya.
- **"Tidak ada yang cocok" padahal ada:** lihat baris "Dicari di". Modul yang tidak disebut di sana tidak boleh dibuka orang itu; periksa role-nya.
- Nomor telepon, catatan, jumlah uang, isi kiriman, penawaran, dan produk tidak dicari. Itu disengaja.
- Hanya lima per bagian. Tulis lebih lengkap, atau buka modulnya.

## 7. Halaman Integrasi

- **Simulasi:** jawabannya buatan aplikasi sendiri, tidak ada yang keluar. **Dengan tangan:** orang yang mengerjakannya di situs aslinya, aplikasi mencatat.
  **Tersambung:** aplikasi benar-benar berbicara dengan layanan itu.
- **Claude "tidak diketahui":** tidak ada worker yang melapor. `make worker-logs`, lalu `AGENT_OPERATIONS.md`.
- **Claude "belum terbukti":** kuncinya terpasang, tetapi panggilan terakhir tidak dijawab atau belum pernah ada. Sekali bisa berarti Claude sedang
  sibuk; terus-menerus berarti kunci salah, dicabut, atau saldonya habis: `make worker-logs`, lalu periksa di Anthropic Console. Kunci dipasang
  lewat `make anthropic-key`, tidak pernah lewat halaman ini. Keadaannya kembali "tersambung" sesudah jawaban berikutnya.

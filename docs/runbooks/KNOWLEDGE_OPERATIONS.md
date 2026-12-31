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
| Menyetujui, mengembalikan, menghentikan | Owner, Administrator; bukan penulis atau pengirimnya; dengan verifikasi ulang |
| Dokumen "Semua unit" | ditulis Owner dan Administrator, disetujui Owner |

## 3. Dokumen pertama

1. **Knowledge Base > Tulis dokumen.** Satu dokumen untuk satu hal: "Cara membalas keluhan", bukan "Semua SOP".
2. Judulnya memakai kata yang orang ketik di task. Judul menentukan apakah AI menemukannya.
3. Bagi dengan judul bagian (`# Takaran`). AI menerima bagian, bukan seluruh dokumen; setiap bagian harus bisa dimengerti sendiri.
4. **Simpan draf**, baca lagi, **Kirim untuk disetujui**. Orang lain menyetujuinya.
5. Mengubah: **Tulis versi baru**. Yang lama tetap berlaku sampai versi baru disetujui dan tanggalnya tiba.

Mulai dengan yang paling sering salah di draf AI: sapaan dan penutup kiriman, hal yang tidak boleh dijanjikan ke klien, aturan judul video stock.

## 4. Bila tertahan

| Kode | Arti | Tindakan |
|---|---|---|
| `VERSION_CONFLICT` | orang lain mengubah drafnya sesudah Anda membukanya | **Muat yang terbaru**, bandingkan, simpan lagi; tulisan Anda tetap ada |
| `INVALID_KNOWLEDGE_TRANSITION` | drafnya sudah dikirim, ditarik, atau diputuskan | muat ulang |
| `SELF_APPROVAL` | Anda penulis atau pengirimnya | minta Owner atau Administrator lain |
| `DOCUMENT_HAS_DRAFT` | dokumen yang mau dihentikan masih punya draf | buang drafnya dulu |
| `DOCUMENT_RETIRED` | dokumennya sudah dihentikan | tulis dokumen baru |

- **Dokumen tidak ditemukan padahal ada:** masih draf, belum tiba tanggalnya, atau milik unit lain. Pencarian mencocokkan kata, bukan makna.
- **Salah menyetujui:** tulis versi baru yang benar, atau **Berhenti dipakai**. Tidak ada tombol batal.

## 5. AI tidak mengikuti sebuah dokumen

1. Buka run-nya: **Dokumen yang dibaca AI**. Bila dokumennya tidak ada di sana, AI tidak pernah melihatnya.
2. Tidak ada di sana? Periksa: berlaku hari itu; unitnya sama dengan task atau "Semua unit"; pemohonnya boleh membaca Knowledge Base di unit itu; ada satu
   kata task di judulnya, atau dua kata task di bagian yang sama.
3. Paling banyak tiga bagian yang ikut. Bila permintaannya sangat panjang, bagian yang paling lemah dilepas agar biayanya tetap di bawah
   `AGENT_RUN_BUDGET_USD`; Owner di unit Kopi dengan semua daftar penuh paling cepat mengalaminya. Pendekkan uraian task-nya.
4. Otomasi mingguan dan harian tidak membaca dokumen.
5. Ada di sana, tetapi tidak diikuti? Tulis aturannya lebih pendek dan tegas, atau perbaiki drafnya dan beri nilai "tidak dipakai".

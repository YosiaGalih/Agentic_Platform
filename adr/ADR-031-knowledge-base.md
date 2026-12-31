# ADR-031 - Knowledge Base: dokumen berversi yang dicari kode dan dibaca AI sebagai data

- Status: Accepted (Phase 9, M2)
- Date: 2026-12-31
- Terkait: `docs/phase-9/DESIGN.md` bagian 6, `docs/phase-9/BUILD_RULINGS.md` nomor 40-57; `backend/app/domains/knowledge/`,
  `backend/app/domains/agents/knowledge.py`; migrasi `0017_knowledge`; ADR-008 (satu panggilan model per run), ADR-011 (budget), ADR-023
  (evaluasi), ADR-029 (gaya bahasa).

## Context

Cara kerja, aturan merek, dan syarat layanan ada di kepala orang. AI menulis draf tanpa mengetahuinya, dan orang memperbaiki kesalahan yang
sama setiap kali. Dokumen perusahaan sekaligus jalan masuk yang berbahaya: siapa pun yang bisa menulisnya bisa mencoba memberi perintah
kepada AI (aturan 6 di `CLAUDE.md`).

## Decision

1. **Dokumen berversi.** Draf -> Menunggu -> Disetujui. Versi yang disetujui tidak pernah berubah; perubahan adalah versi baru. Database menjaga
   perpindahannya, pemisahan penulis dan penyetuju, dan siapa yang melihat draf, untuk setiap role.
2. **"Berlaku" dihitung, tidak disimpan:** versi disetujui dengan nomor tertinggi yang tanggalnya sudah tiba, dari dokumen yang masih dipakai.
3. **Pencarian memakai PostgreSQL** dengan kamus `indonesian`, atas potongan (paling panjang 1.200 huruf) yang dibuat saat disetujui. Setiap potongan
   adalah bagian persis dari teks yang disetujui; trigger memeriksanya. Judul dokumen paling berat, lalu judul bagian, lalu isinya.
4. **AI tidak mencari sendiri.** Sebelum satu-satunya panggilan model, kode mencari dengan kata-kata task dan menaruh paling banyak tiga potongan ke
   prompt. Hanya yang berlaku, hanya unit task dan "Semua unit", hanya bila pemohon memegang `knowledge.read` di sana.
5. **Potongan adalah data.** Ia berdiri di dalam pagar `<company_documents trust="untrusted">` dengan tanda baca yang di-escape, tanpa karakter tak
   terlihat. Prompt menyebutnya bahan bacaan. Yang sebenarnya menjaga adalah kodenya: tool yang ditawarkan, izin pemohon, validasi, dan
   persetujuan manusia tidak bergantung pada isi prompt.
6. **Run mencatat apa yang dibacanya,** dan halamannya menunjukkan dokumen dan versinya.
7. **Prompt `orchestrator.v8`** sama kata demi kata dengan v7 bila tidak ada potongan. Bila reservasi terburuk tidak muat dalam budget run, potongan
   paling lemah dilepas dulu; run tidak pernah ditolak karena dokumen.

## Alternatives considered

- **Tool `search_knowledge` seperti di desain:** butuh putaran kedua, jadi mengubah ADR-008 dan melipatgandakan biaya terburuk. Ditolak.
- **Pencarian berdasarkan makna (embedding):** butuh penyedia AI kedua yang menerima isi dokumen. Ditolak untuk sekarang, sesuai desain.
- **Mengirim seluruh dokumen:** 20.000 huruf per dokumen tidak muat dan membayar teks yang tidak relevan. Ditolak.
- **Menyimpan status "berlaku":** butuh pekerjaan tengah malam yang bisa terlambat. Ditolak.
- **Markdown atau HTML:** permukaan serangan di browser untuk sedikit manfaat. Ditolak; judul dan daftar cukup.

## Consequences

- (+) Draf mengikuti aturan yang disetujui, dan orang bisa memeriksa aturan mana.
- (+) Dokumen jahat paling jauh menghasilkan draf yang jelek: ia tidak menambah tool, izin, atau unit.
- (-) Pencarian mencocokkan kata, bukan makna: "biji sangrai" tidak menemukan "roasting".
- (-) Kamus Indonesia PostgreSQL sederhana; kata berimbuhan kadang tidak dipangkas dengan benar.
- (-) Isi dokumen yang cocok dikirim ke penyedia model. Jangan menulis rahasia, kata sandi, atau data pribadi di Knowledge Base.
- (-) Apakah model asli benar-benar mengikuti dokumen belum diuji; suite `company_documents` menunggu izin biaya.

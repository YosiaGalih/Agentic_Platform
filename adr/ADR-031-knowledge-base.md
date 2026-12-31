# ADR-031 - Knowledge Base: dokumen berversi yang dicari kode dan dibaca AI sebagai data

- Status: Accepted (Phase 9, M2)
- Date: 2026-12-31
- Terkait: `docs/phase-9/DESIGN.md` bagian 6, `docs/phase-9/BUILD_RULINGS.md` nomor 40-67; `backend/app/domains/knowledge/`,
  `backend/app/domains/agents/knowledge.py`; migrasi `0017_knowledge`; ADR-008 (satu panggilan model per run), ADR-011 (budget), ADR-023
  (evaluasi), ADR-029 (gaya bahasa).

## Context

Cara kerja, aturan merek, dan syarat layanan ada di kepala orang. AI menulis draf tanpa mengetahuinya, dan orang memperbaiki kesalahan yang
sama setiap kali. Dokumen perusahaan sekaligus jalan masuk yang berbahaya: siapa pun yang bisa menulisnya bisa mencoba memberi perintah
kepada AI (aturan 6 di `CLAUDE.md`).

## Decision

1. **Dokumen berversi.** Draf -> Menunggu -> Disetujui. Versi yang disetujui tidak pernah berubah; perubahan adalah versi baru. Database menjaga
   perpindahannya, mengingat semua orang yang menulis di sebuah draf (`writers`), dan menolak persetujuan dari penulis atau pengirimnya kecuali
   baris itu sendiri mengakuinya (`own_request`). Bahwa hanya Owner yang boleh begitu, dan siapa yang melihat draf, diperiksa API.
2. **"Berlaku" dihitung, tidak disimpan:** versi disetujui dengan nomor tertinggi yang tanggalnya sudah tiba, dari dokumen yang masih dipakai.
3. **Pencarian memakai PostgreSQL** dengan kamus `indonesian`, atas potongan (paling panjang 1.200 huruf) yang dibuat saat disetujui. Setiap potongan
   adalah bagian persis dari teks yang disetujui; trigger memeriksanya. Yang diindeks adalah kata yang terlihat orang: "WhatsApp/Instagram" dua kata.
   Bagi orang yang mencari, bagian dengan kata terbanyak didahulukan.
4. **AI tidak mencari sendiri.** Sebelum satu-satunya panggilan model, kode mencari dengan kata-kata task dan menaruh bagian dari **paling banyak tiga
   dokumen** ke prompt, bersama-sama tidak lebih panjang dari tiga bagian penuh. Kata di judul dokumen didahulukan, lalu di judul bagian, lalu di
   isinya, dan kata yang ada di banyak dokumen bernilai kecil. Dokumen pendek tentang pokok task ikut utuh, supaya aturan tidak pernah datang tanpa
   larangannya. Hanya yang berlaku, hanya unit task dan "Semua unit", hanya bila pemohon memegang `knowledge.read` di sana.
5. **Potongan adalah data.** Ia berdiri di dalam pagar `<company_documents trust="untrusted">` dengan tanda baca yang di-escape, tanpa karakter tak
   terlihat. Prompt menyebutnya bahan bacaan. Yang sebenarnya menjaga adalah kodenya: tool yang ditawarkan, izin pemohon, validasi, dan
   persetujuan manusia tidak bergantung pada isi prompt.
6. **Run mencatat apa yang dibacanya,** dan halamannya menunjukkan dokumen dan versinya.
7. **Prompt `orchestrator.v8`** sama kata demi kata dengan v7 bila tidak ada potongan. Bila reservasi terburuk tidak muat dalam budget run, potongan
   paling lemah dilepas dulu; run tidak pernah ditolak karena dokumen. Halaman run hanya menunjukkan yang ikut, bukan yang dilepas.
8. **Yang perlu bertindak diberi tahu:** penyetuju saat draf dikirim, penulis dan pengirim saat diputuskan; hanya judulnya, di dalam aplikasi.

## Alternatives considered

- **Tool `search_knowledge` seperti di desain:** butuh putaran kedua, jadi mengubah ADR-008 dan melipatgandakan biaya terburuk. Ditolak.
- **Pencarian berdasarkan makna (embedding):** butuh penyedia AI kedua yang menerima isi dokumen. Ditolak untuk sekarang, sesuai desain.
- **Mengirim seluruh dokumen:** 20.000 huruf per dokumen tidak muat dan membayar teks yang tidak relevan. Ditolak, kecuali dokumennya pendek.
- **Paling banyak tiga potongan, satu per dokumen (rancangan pertama):** panduan pendek dengan lima judul hanya terbaca bagian pembukanya. Diganti.
- **Menyimpan status "berlaku":** butuh pekerjaan tengah malam yang bisa terlambat. Ditolak.
- **Markdown atau HTML:** permukaan serangan di browser untuk sedikit manfaat. Ditolak; judul dan daftar cukup.

## Consequences

- (+) Draf mengikuti aturan yang disetujui, dan orang bisa memeriksa aturan mana.
- (+) Dokumen jahat paling jauh menghasilkan draf yang jelek: ia tidak menambah tool, izin, atau unit.
- (-) Pencarian mencocokkan kata, bukan makna: "biji sangrai" tidak menemukan "roasting".
- (-) Kamus Indonesia PostgreSQL sederhana; kata berimbuhan kadang tidak dipangkas dengan benar.
- (-) Isi dokumen yang cocok dikirim ke penyedia model. Jangan menulis rahasia, kata sandi, atau data pribadi di Knowledge Base.
- (-) Apakah model asli benar-benar mengikuti dokumen belum diuji; suite `company_documents` menunggu izin biaya.
- (-) Dokumen "Semua unit" tidak mengirim pemberitahuan, karena pemberitahuan selalu milik satu unit; halaman depan Knowledge Base menyebut jumlahnya.

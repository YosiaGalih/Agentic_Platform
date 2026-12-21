# Phase 4 — Client Video Services: Design

- **Status:** Disetujui pemilik produk 2026-12-21 ("Setujui desain"); **dibangun** (2026-12-21). Perbedaan dari
  desain: §21. Rencana: `docs/phase-4/IMPLEMENTATION_PLAN.md`; ruling pembangun: `docs/phase-4/BUILD_RULINGS.md`;
  validasi: `docs/phase-4/VALIDATION_REPORT.md`.
- **Tanggal:** 2026-12-21
- **Dasar:** `docs/END_TO_END_DESIGN.md` §1 #2, §3.4D, §4.2, §5 (Client Project Manager Agent), §6, §7 (tabel client
  service), §8 (contoh API), §11 (tindakan yang butuh persetujuan), §13 Phase 4, §14 #8/#10/#11;
  `db/001_initial_schema.sql` (`clients`, `client_projects`, sketsa); `CLAUDE.md`; `security/SECURITY_CHECKLIST.md`;
  `docs/phase-2/DESIGN.md` (proyek studio, review, putaran revisi, link pengiriman, sandbox render, step-up);
  `docs/phase-3/DESIGN.md` (persetujuan oleh orang lain terikat hash, `NUMERIC` per mata uang, bruto/potongan/neto
  terpisah, CSV aman).
- **Keputusan pemilik produk (2026-12-21):**
  - Putaran pertama ("Pakai rekomendasi"):
    1. Harga = **paket per jenis video + item tambahan** (revisi ekstra, durasi lebih, pengerjaan kilat).
    2. Pembayaran = **DP 50 % sebelum produksi, pelunasan sebelum file final dikirim; usaha non-PKP** (tanpa PPN).
    3. Penawaran dan invoice = **PDF dari aplikasi, dikirim manual** lewat WhatsApp/email milik tim, lalu ditandai
       "terkirim".
    4. Volume = **belum ada klien sampai 5 klien per bulan**.
  - Putaran kedua (pertanyaan dari pemeriksaan desain, semua opsi yang direkomendasikan):
    5. **Draf untuk klien = salinan preview 720p bertanda "PREVIEW"** yang dibuat aplikasi dan dikirim staf secara
       manual. Unduhan resolusi penuh untuk proyek klien dikunci sampai lunas, kecuali oleh Owner.
    6. **Satu proyek klien bisa berisi banyak video.** Tiap video punya proyek studio dan jatah revisinya sendiri;
       tetap satu DP dan satu pelunasan.
    7. **PPh 23 yang dipotong klien dicatat** (uang diterima + potongan = tagihan), dan **kwitansi PDF** dibuat
       setelah pembayaran terverifikasi.
    8. **DP tidak dapat dikembalikan setelah produksi dimulai.** Pembatalan dilakukan Owner; refund (bila Owner
       memutuskan) dicatat di aplikasi dan disetujui Owner.
  - Rancangan ringkas yang disetujui bersama jawaban putaran pertama:
    - Klien hanya terlihat oleh Sales/CS, Finance, dan Owner di unit Client Services.
    - Rate card berversi diisi Owner; total dihitung backend.
    - Owner menyetujui penawaran dengan step-up yang terikat isi.
    - Proyek klien terhubung ke proyek Creative Studio dengan tahap DP → produksi → review → final → lunas → kirim.
    - Revisi di luar jatah butuh penawaran tambahan.
    - Dua invoice (DP dan pelunasan) dengan nomor urut.
    - Bukti transfer diunggah dan dipindai; Finance memverifikasi.
    - Link file final hanya setelah pelunasan terverifikasi; pengecualian oleh Owner diaudit.
    - Agent hanya menyusun draf.
    - Belum ada portal klien, integrasi email/WhatsApp, atau payment gateway.
  - Detail yang diputuskan pembangun ada di §18 agar bisa dikoreksi.

## 1. Tujuan dan alasan

Unit Client Services menjual jasa video ke klien. Phase 2 sudah membangun produksinya: brief, storyboard, render,
review bertimestamp, putaran revisi, dan link pengiriman yang kedaluwarsa. Yang belum ada adalah sisi bisnis yang
membuat pekerjaan klien bisa dipertanggungjawabkan: siapa kliennya, apa yang dijanjikan dengan harga berapa, kapan
uang masuk, berapa revisi yang sudah dipakai, dan kapan file final boleh diserahkan.

Tanpa itu, empat kerugian yang paling mungkin terjadi pada usaha kecil jasa video:

1. **Harga tidak konsisten atau salah hitung**, karena penawaran dibuat ulang tiap kali di chat.
2. **Revisi tanpa batas**, karena tidak ada yang menghitung putaran yang sudah dijanjikan.
3. **File final sampai ke klien sebelum lunas**, baik lewat link maupun lewat file draf beresolusi penuh, lalu
   pelunasan tertunda atau hilang.
4. **Tagihan tidak pernah tercatat lunas** karena klien perusahaan memotong PPh 23, sehingga laporan piutang salah
   dan file final tertahan.

Exit Phase 4 (§13 END_TO_END_DESIGN): *pekerjaan klien terlacak dari awal sampai akhir dengan lingkup, revisi,
pengiriman, dan status pembayaran.*

## 2. Goals / Non-goals / Anti-goals

**Goals**
- Data klien sederhana dalam unit Client Services.
- Rate card berversi (paket + item tambahan) yang dikelola Owner; total penawaran dihitung backend secara pasti.
- Penawaran berversi dengan lingkup, pengecualian, jumlah video, jatah revisi per video, tenggat, masa berlaku, dan
  syarat DP.
  - Disetujui Owner (step-up, terikat hash isi) sebelum bisa diunduh sebagai PDF.
  - Status kirim dan jawaban klien dicatat manual.
- Penawaran tambahan untuk revisi di luar jatah, video tambahan, atau tambahan lingkup.
- Proyek klien berisi satu atau lebih video. Tiap video terhubung ke satu proyek Creative Studio, dengan tahap yang
  diturunkan dari data (bukan diisi tangan) dan milestone bertenggat.
- Tiga gerbang deterministik, yang masing-masing bisa dibuka Owner dengan alasan, step-up, dan audit:
  - **Produksi** baru boleh dimulai setelah DP terverifikasi.
  - **Revisi** di luar jatah ditolak tanpa penawaran tambahan yang diterima klien.
  - **File final** (link pengiriman dan unduhan resolusi penuh) baru tersedia setelah semua tagihan proyek lunas
    terverifikasi.
- Salinan preview 720p bertanda "PREVIEW" untuk dikirim staf ke klien sebelum lunas.
- Invoice dengan nomor urut tanpa celah per tahun, dalam bentuk PDF.
- Pembayaran (uang diterima dan PPh 23 yang dipotong) dicatat; bukti diunggah dan dipindai, lalu diverifikasi orang
  lain (Finance/Owner) dengan step-up setelah dicocokkan dengan mutasi rekening. Kwitansi PDF bernomor dibuat untuk
  setiap uang yang diterima.
- Pembatalan proyek oleh Owner, dengan refund yang disetujui Owner sebelum ditransfer dan dicatat setelahnya.
- Laporan piutang (umur piutang), uang masuk/keluar per bulan, dan pipeline penawaran, dengan ekspor CSV yang aman.
- Agent menyusun draf intake brief dan draf pesan ke klien; agent tidak pernah menentukan harga atau mengirim.

**Non-goals (Phase 4)**
- Portal klien / login klien (END_TO_END §3.4D: fase berikutnya).
- Pengiriman email/WhatsApp oleh aplikasi; payment gateway; e-Faktur/PPN (usaha non-PKP); pembubuhan e-meterai.
- Buku besar, pengakuan pendapatan, laporan laba, pelaporan pajak (Phase 5 Finance).
- Multi mata uang (IDR saja).
- Kontrak atau tanda tangan elektronik. Syarat kerja tercantum di penawaran, dan persetujuan klien dicatat manual.

**Anti-goals (gagal walau secara teknis jalan)**
- Angka penawaran, invoice, atau kwitansi yang berasal dari model atau dari JavaScript browser, atau yang bisa
  berubah setelah disetujui tanpa persetujuan ulang.
- Pembayaran tercatat lunas hanya karena ada tangkapan layar transfer (mudah dipalsukan).
- Rekening tujuan di invoice yang bisa diganti diam-diam.
- Revisi atau file final yang lolos gerbang tanpa jejak, termasuk file resolusi penuh yang diunduh lalu dikirim
  lewat WhatsApp.
- Uang keluar (refund) tanpa persetujuan Owner.
- Data kontak klien bocor ke log, audit, prompt agent, atau unit lain.

## 3. Pendekatan yang dipertimbangkan

| Area | Opsi | Trade-off | Dipilih |
|---|---|---|---|
| Hubungan dengan studio | (a) proyek klien sebagai lapisan bisnis berisi video, tiap video menautkan **satu** proyek Creative Studio; (b) memperluas `creative_projects` dengan kolom klien dan uang | (b) mencampur data uang ke domain studio yang dibaca Creative Operator dan agent; (a) memisahkan izin dan menjaga batas modul | **(a)**; gerbang dipasang di titik yang sudah ada (buat/tautkan proyek, review, buka ulang, unduhan, link pengiriman) |
| Banyak video | (a) satu proyek klien, banyak video, satu DP + satu pelunasan; (b) satu penawaran per video | (b) lebih sederhana tetapi 3 video = 3 DP dan 3 pelunasan bagi klien | **(a)**, keputusan pemilik #6 |
| Perhitungan harga | (a) rate card berversi di DB, dikelola Owner, harga dihitung `pricing.py`; (b) rate card di kode seperti rule set Phase 3 | harga adalah keputusan bisnis yang sering berubah, bukan aturan pihak luar; (a) tetap pasti karena penawaran menyimpan versi rate card dan barisnya | **(a)** |
| Draf untuk klien | (a) salinan 720p bertanda "PREVIEW" dibuat sandbox, diunduh staf, dikirim manual; (b) link preview online; (c) file penuh seperti sekarang | (b) menambah halaman publik baru; (c) menyerahkan file final sebelum bayar | **(a)**, keputusan pemilik #5 |
| PDF | (a) dibuat API dengan pustaka PDF Python murni, disimpan sekali dan di-hash; (b) halaman HTML untuk dicetak browser; (c) HTML→PDF dengan mesin browser di server | (b) isi bisa berbeda per browser dan tidak ada arsip dokumen yang dikirim; (c) mesin HTML/JS di server menambah permukaan serangan besar | **(a)**, teks hanya ditulis sebagai teks (tanpa HTML), font tertanam dari repo |
| Bukti bayar | (a) unggah lewat API (≤ 5 MiB, JPEG/PNG/PDF), disimpan privat, dipindai ClamAV oleh media worker, tidak pernah dirender; (b) memakai Asset Library Phase 2 | (b) bukti keuangan akan muncul di pustaka aset untuk Creative Operator dan agent | **(a)** |
| Verifikasi bayar | (a) orang lain dari pencatat, step-up, wajib nomor referensi mutasi bank; (b) cukup bukti diunggah | (b) bukti transfer mudah dipalsukan | **(a)** |
| Refund | (a) diminta Finance, disetujui Owner (step-up) **sebelum** ditransfer manual, lalu dicatat selesai dengan referensi bank; (b) dicatat setelah ditransfer lalu disetujui | (b) membuat uang keluar lebih dulu dan persetujuan menjadi formalitas, bertentangan dengan aturan CLAUDE.md #4 | **(a)** |
| Tahap proyek | (a) diturunkan dari invoice + status studio + pengiriman; (b) status yang diubah tangan | (b) bisa tidak sinkron dengan kenyataan | **(a)** + milestone bertenggat yang diisi orang |
| Agent | (a) dua tool draf di agent `orchestrator` (plan-then-execute ADR-008); (b) agent Client Project Manager baru dengan loop | tidak ada tool yang membaca hasil tool lain | **(a)**, addendum #3 ADR-008 |

## 4. Arsitektur

Modul baru `backend/app/domains/clients/` (monolit modular, batas modul dijaga):

- `clients.py` — data klien.
- `rate_card.py` — versi rate card dan itemnya.
- `pricing.py` — fungsi murni, satu-satunya tempat aritmetika uang (`Decimal`, tanpa I/O):
  - penawaran: baris + diskon + persentase DP → subtotal, diskon, total, DP, pelunasan;
  - pembayaran: uang diterima + potongan → jumlah yang dilunasi, beserta angka acuan PPh 23;
  - batas refund.
- `terbilang.py` — angka rupiah → kata ("satu juta dua ratus ribu rupiah"), fungsi murni.
- `quotes.py` + `quote_status.py` — penawaran berversi, mesin status, hash persetujuan.
- `numbering.py` — nomor dokumen tanpa celah (`PNW`, `INV`, `KWT`), dengan baris penghitung per unit/jenis/tahun
  yang dikunci `FOR UPDATE`.
- `documents.py` — PDF penawaran, invoice, dan kwitansi (pustaka PDF Python murni; §7).
- `projects.py` + `videos.py` + `stages.py` — proyek klien, video, tahap turunan, milestone, pembatalan.
- `gates.py` — gerbang produksi, revisi, dan file final, plus override Owner. Dipanggil dari `creative/projects.py`,
  `creative/review.py`, `creative/versions.py`, `assets/media_urls.py`, dan `delivery/service.py` (termasuk redeem).
  Studio dan Asset Library tidak membaca tabel uang selain lewat fungsi gerbang.
- `previews.py` — antrean dan unduhan salinan preview.
- `invoices.py`, `payments.py`, `receipts.py`, `refunds.py`, `proofs.py` — invoice, pembayaran, kwitansi, refund,
  file bukti.
- `reports.py` — piutang, uang masuk/keluar, pipeline (total dari SQL).
- `profile.py` — profil dokumen (nama usaha, alamat, kontak) dan rekening tujuan, berversi.
- `drafts.py` — snapshot agent dan penyimpanan draf.

Route tipis ada di `backend/app/api/v1/clients*.py`. Media worker mendapat dua jenis job baru:
- `SCAN_DOCUMENT` — ClamAV saja, tanpa FFmpeg dan tanpa sandbox, karena file bukti tidak diproses.
- `RENDER_PREVIEW` — diserahkan ke sandbox tanpa jaringan (ADR-013), dengan argv dan filtergraph dari enum dan angka
  terbatas (ADR-014).

## 5. Alur

### 5.1 Klien

- Field:
  - nama tampilan (wajib), nama kontak, telepon, email, alamat penagihan, catatan;
  - NPWP (opsional, hanya ditampilkan di invoice bila diisi).
- Semua teks melewati pembersih teks (menolak karakter tak terlihat/bidi, batas panjang); email divalidasi
  formatnya.
- Status `ACTIVE` / `ARCHIVED`. Klien tidak dihapus bila punya penawaran atau invoice.
- Kontak klien (telepon, email, alamat, NPWP) tidak pernah masuk log, audit, atau prompt agent. Audit hanya mencatat
  nama kolom yang berubah.

### 5.2 Rate card berversi

- Owner membuat versi rate card yang berisi:
  - **Paket:** kode, nama, deskripsi lingkup bawaan, harga, durasi dasar dalam detik, jatah revisi gratis. Setiap
    unit paket menghasilkan satu video.
  - **Item tambahan:** kode, nama, harga satuan, satuan (`PER_ITEM`, `PER_REVISION`, `PER_10_SECONDS`).
    - Item bertanda `creates_video` (misalnya "versi format tambahan 9:16") juga menghasilkan satu video per unit,
      dengan jatah revisinya sendiri (bawaan 1).
  - Batas dan bawaan: `max_discount_percent` (bawaan 20) dan `default_dp_percent` (bawaan 50).
- Versi yang sudah dipakai penawaran tidak bisa diubah; perubahan berarti menerbitkan versi baru (step-up, audit).
  Hanya satu versi aktif per unit.
- Item bawaan yang disarankan (bisa diubah Owner): revisi tambahan, tambahan durasi per 10 detik, pengerjaan kilat,
  versi format tambahan. Harga awal **tidak** diisi pembangun; rate card kosong sampai Owner mengisinya.

### 5.3 Penawaran

- **Versi:** penawaran punya nomor tetap (`PNW/2026/0001`, diberikan saat pertama kali diajukan untuk persetujuan)
  dan versi berurutan. Versi yang sudah diajukan tidak berubah; perubahan membuat versi baru yang harus disetujui
  lagi.
- **Isi versi:**
  - klien dan versi rate card;
  - baris: paket atau item tambahan dari rate card, kuantitas bilangan bulat 1–100, harga satuan disalin dari rate
    card (tidak bisa diketik);
  - untuk baris yang menghasilkan video: jatah revisi per video (bawaan dari paket/item, bisa diubah 0–10);
  - jumlah video per penawaran 1–20 untuk penawaran dasar;
  - diskon persen 0–`max_discount_percent` (bilangan bulat);
  - persentase DP 0–100, kelipatan 5 (bawaan dari rate card);
  - judul pekerjaan, lingkup (≤ 4000 karakter), pengecualian (≤ 2000), catatan untuk klien (≤ 1000);
  - tenggat pengiriman (tanggal) dan berlaku sampai (bawaan +14 hari).
- **Syarat tetap di PDF:** bila DP > 0, PDF penawaran selalu mencetak "DP tidak dapat dikembalikan setelah produksi
  dimulai." (keputusan #8). Kalimat ini ada di kode, bukan teks yang bisa diubah.
- **Perhitungan (§6):** dilakukan backend saat versi disimpan; UI hanya menampilkan.
- **Status:**
  - Alur utama: `DRAFT → PENDING_APPROVAL → APPROVED → SENT → ACCEPTED`.
  - `DECLINED`: ditolak klien.
  - `REJECTED`: ditolak Owner; versi baru bisa dibuat.
  - `WITHDRAWN`: ditarik pembuat sebelum dikirim.
  - `EXPIRED`: dihitung saat hari ini (zona Asia/Jakarta) melewati `valid_until` sebelum `ACCEPTED`.
- **Persetujuan:**
  - Pemegang `clients.quotes.approve` (Owner saja) menyetujui versi yang diajukan dengan step-up (MFA ≤ 15 menit).
  - Persetujuan terikat `payload_hash` = SHA-256 dari JSON kanonik versi itu: baris, harga, total, video dan jatah
    revisi, syarat, serta profil dokumen dan rekening yang berlaku.
  - Bila isi yang dihitung saat persetujuan berbeda dari hash yang diajukan → `409 QUOTE_CHANGED`.
  - *(As-built, review M1)* Bila profil dokumen (rekening) yang aktif bukan lagi profil yang terikat saat
    pengajuan → `409 DOCUMENT_PROFILE_CHANGED`, dan penawaran yang sudah kedaluwarsa → `409 QUOTE_EXPIRED`; keduanya
    sebelum step-up, karena memuat ulang tidak membantu: Owner menolak atau Sales membuat versi baru.
  - Pembuat penawaran yang bukan Owner tidak bisa menyetujui. Owner global boleh menyetujui penawaran yang dibuatnya
    sendiri; ini dicatat `own_request` di audit (pola Phase 3).
- **PDF:** dibuat sekali saat disetujui, dari data versi yang disetujui, dan disimpan privat bersama SHA-256-nya.
  Unduhan lewat signed URL singkat. Versi yang belum disetujui hanya dipratinjau di UI (tidak ada PDF draf).
- **Kirim:** orang yang mengirim menandai `SENT` (saluran `WHATSAPP`/`EMAIL`/`LAINNYA`, waktu). Aplikasi tidak
  mengirim apa pun.
- **Jawaban klien:**
  - Sales/CS mencatat `ACCEPTED` atau `DECLINED` dengan tanggal, saluran, catatan, dan opsional file bukti
    (tangkapan layar persetujuan; aturan file di §5.8).
  - Hanya versi `SENT` yang belum kedaluwarsa yang bisa diterima.
  - Satu penawaran dasar yang diterima membuat **satu proyek klien** beserta videonya (§5.5).

### 5.4 Penawaran tambahan

- Jenis penawaran: `BASE` atau `ADDITIONAL`. Penawaran tambahan menempel ke proyek klien yang sudah ada dan berstatus
  `OPEN`.
- Penawaran tambahan memakai rate card aktif serta alur persetujuan dan kirim yang sama. Isinya bisa:
  - **Revisi tambahan (`PER_REVISION`):** setiap baris wajib menunjuk satu video proyek. Jatah video itu bertambah
    **setelah klien menerima** penawarannya.
  - **Video tambahan:** baris paket atau item `creates_video`. Videonya dibuat saat penawaran diterima.
  - Durasi tambahan atau item lain.
- Penawaran tambahan tidak punya DP. Ia menghasilkan satu invoice (§5.7) yang harus lunas sebelum file final.

### 5.5 Proyek klien, video, tahap, milestone

- **Dibuat otomatis** saat penawaran dasar `ACCEPTED`, dengan kode proyek dari nomor penawaran, klien, judul,
  tenggat, dan total kontrak.
- **Video:** satu video untuk setiap unit baris yang menghasilkan video.
  - Kode video `<kode proyek>-V01`, `-V02`, … dibuat sistem.
  - Judul bawaan "<nama paket> #n", bisa diubah pemegang `clients.edit` atau `creative.edit`.
  - Jatah revisi dari baris penawaran.
  - Satu proyek studio tertaut (unik).
  - Tahap turunan.
- **Tautan studio dan gerbang produksi:**
  - Satu proyek Creative Studio di unit Client Services ditautkan ke satu video, dengan dua cara:
    - membuat proyek studio baru dari video (brief awal = lingkup penawaran + judul video); atau
    - menautkan proyek studio yang ada dan belum tertaut.
  - **Gerbang produksi:** tautan hanya boleh dibuat bila invoice DP lunas terverifikasi (atau persentase DP = 0),
    kecuali lewat override Owner (§5.10).
  - Yang memulai produksi adalah Creative Operator di unit Client Services (`creative.edit` +
    `clients.summary.read`). Sales/CS tidak mendapat `creative.edit`.
  - Papan proyek memberi tanda "siap produksi" begitu DP terverifikasi.
- **Tahap video (diturunkan, tidak disimpan):**
  1. `MENUNGGU_DP`
  2. `SIAP_PRODUKSI` — DP lunas, belum tertaut
  3. `PRODUKSI` — tertaut, studio sebelum `REVIEW`
  4. `REVIEW`
  5. `DISETUJUI` — studio `APPROVED`
  6. `TERKIRIM` — ada link pengiriman yang sudah ditebus
- **Tahap proyek:**
  - `MENUNGGU_DP` bila DP belum lunas.
  - Selebihnya tahap video yang paling awal, ditambah `MENUNGGU_PELUNASAN` bila semua video `DISETUJUI` tetapi ada
    tagihan belum lunas, dan `SIAP_KIRIM` bila semua tagihan lunas.
  - Status yang disimpan hanya siklus hidup: `OPEN` / `COMPLETED` (ditutup orang) / `CANCELLED` (§5.13).
- **Milestone:** daftar bertenggat yang diisi Sales/CS (judul ≤ 120 karakter, tanggal tenggat, selesai pada). Papan
  proyek menandai milestone dan tenggat proyek yang lewat.
- **Papan proyek:**
  - Kolom per tahap proyek.
  - Kartu menampilkan klien, tenggat, jumlah video per tahap (misalnya "2/3 di review"), dan revisi terpakai/jatah
    per video.
  - Sisa tagihan hanya tampil untuk pemegang `clients.invoices.read`.

### 5.6 Revisi dan jatah (per video)

- Phase 2 menaikkan `revision_round` pada keputusan review `REQUEST_CHANGES` dan saat proyek dibuka ulang.
- Untuk proyek studio yang tertaut ke video klien, kedua tindakan itu wajib membawa `client_requested: true|false`;
  UI menanyakan "Permintaan klien?". Hanya putaran yang diminta klien yang dihitung terhadap jatah.
- **Gerbang revisi:**
  - Jatah video = jatah dari penawaran dasar + revisi dari penawaran tambahan `ACCEPTED` yang menunjuk video itu.
  - Bila putaran berikutnya yang diminta klien melebihi jatah, tindakan ditolak `409 REVISION_ALLOWANCE_EXCEEDED`
    (dengan angka terpakai/jatah), kecuali override Owner.
- Revisi internal (`client_requested: false`) tidak dibatasi, tetapi jumlahnya tetap terlihat di proyek klien supaya
  penyalahgunaan label kelihatan.

### 5.7 Invoice

- Jenis `DP`, `FINAL`, `ADDITIONAL`. Invoice dibuat dari penawaran yang `ACCEPTED`; jumlahnya dihitung `pricing.py`
  dari versi yang diterima, tidak bisa diketik.
- **Terbit:**
  - Pemegang `clients.invoices.issue` menerbitkan.
  - Nomor `INV/2026/0001` diberikan saat terbit, urut tanpa celah per unit per tahun kalender Asia/Jakarta.
  - PDF dibuat sekali saat terbit, memuat profil dokumen dan rekening tujuan yang berlaku (versinya dicatat di
    invoice).
- **Kapan terbit:**
  - DP: begitu penawaran dasar diterima.
  - FINAL: kapan saja setelah itu; UI menyarankannya saat video pertama mencapai `REVIEW`.
  - ADDITIONAL: begitu penawaran tambahan diterima.
  - Bila DP 100 %, tidak ada invoice FINAL (jumlah pelunasan 0).
- **Jatuh tempo:** DP = tanggal terbit; FINAL dan ADDITIONAL = tanggal terbit + 7 hari (bawaan, bisa diubah 0–30
  saat terbit).
- **Status:**
  - `ISSUED → PARTIALLY_PAID → PAID`, dihitung dari jumlah pelunasan terverifikasi (SQL), bukan diisi tangan.
  - `VOID`: oleh pemegang `clients.invoices.void`, dengan alasan dan step-up, hanya bila belum ada pembayaran
    terverifikasi. Nomornya tetap dipakai (tidak ada celah); invoice pengganti mendapat nomor baru.
  - `CLOSED`: hanya lewat pembatalan proyek (§5.13).

### 5.8 Pembayaran, PPh 23, dan bukti

- **Catat:** pemegang `clients.payments.record` mencatat satu entri pembayaran untuk satu invoice. Status awal
  `PENDING_VERIFICATION`; memakai `Idempotency-Key`. Isinya:
  - `cash_amount` — uang yang diterima, rupiah bulat ≥ 0;
  - `withholding_amount` — PPh 23 yang dipotong klien, rupiah bulat ≥ 0;
  - `withholding_ref` — nomor bukti potong; boleh menyusul;
  - tanggal terima, metode `BANK_TRANSFER`/`CASH`/`LAINNYA`, catatan;
  - opsional file bukti transfer dan file bukti potong.
  - Jumlah yang dilunasi = `cash_amount + withholding_amount`; harus > 0 dan ≤ sisa tagihan (`OVERPAYMENT` bila
    lebih).
- **Angka acuan PPh 23:**
  - Backend menghitung 2 % dan 4 % dari jumlah yang dilunasi. Dialog verifikasi memberi peringatan, tetapi tidak
    menolak, bila potongan tidak sama dengan salah satunya (selisih > Rp 1).
  - Alasannya, bukti potong klien yang menentukan, dan dasar pengenaannya bisa berbeda.
  - [Kemungkinan Besar] Tarifnya 2 % bagi penerima ber-NPWP dan 4 % tanpa NPWP. Pemegang Surat Keterangan
    PP 55/2022 bisa tidak dipotong.
- **Bukti potong menyusul:**
  - Entri dengan potongan > 0 tanpa `withholding_ref` tetap bisa diverifikasi.
  - Daftar tindak lanjut "bukti potong belum diterima" muncul di dasbor Finance.
  - Nomor bukti potong (dan filenya) ditambahkan sekali kemudian oleh Finance, dan diaudit.
- **File bukti:**
  - Diunggah lewat API: ≤ 5 MiB; JPEG, PNG, atau PDF yang dikenali dari magic bytes, bukan dari nama atau tipe yang
    dikirim.
  - Disimpan privat dengan kunci acak. Status `SCANNING` → `CLEAN`/`INFECTED` oleh job `SCAN_DOCUMENT` (ClamAV) di
    media worker.
  - File tidak pernah dirender, diubah, atau dipratinjau di server.
  - Unduhan hanya untuk status `CLEAN`, lewat signed URL singkat dengan `Content-Disposition: attachment` dan
    `nosniff`, untuk pemegang `clients.payments.verify` dan pengunggah.
- **Verifikasi:**
  - Dilakukan pemegang `clients.payments.verify` (Finance, Owner) yang **bukan pencatat**. Owner global dikecualikan
    dari aturan ini, dan pengecualiannya diaudit.
  - Wajib step-up, dan wajib mengisi referensi mutasi bank/kas (≤ 100 karakter) setelah mencocokkan dengan
    rekening. Untuk entri yang hanya berisi potongan, referensinya adalah nomor bukti potong.
  - Bukti yang terinfeksi atau masih dipindai tidak menghalangi verifikasi, karena dasar verifikasi adalah mutasi;
    UI tetap menampilkan statusnya.
  - Alternatifnya `REJECTED` dengan alasan.
- **Koreksi:**
  - Pembayaran terverifikasi tidak diedit atau dihapus. Ia dibatalkan (`REVERSED`) oleh orang lain dari pemverifikasi,
    dengan alasan dan step-up, lalu dicatat ulang.
  - Kwitansinya ikut `VOID` (§5.12).
- **Konkurensi:** verifikasi berjalan dalam satu transaksi dengan kunci baris invoice, sehingga dua verifikasi
  bersamaan tidak bisa melewati jumlah invoice.

### 5.9 Gerbang file final

File final dianggap tersedia bila **semua** syarat ini terpenuhi:
- proyek studio tertaut ke video dari proyek klien `OPEN`;
- semua invoice proyek yang tidak `VOID` berstatus `PAID`;
- invoice `FINAL` sudah terbit (kecuali jumlah pelunasan 0);
- setiap penawaran tambahan yang `ACCEPTED` sudah punya invoice yang lunas.

Gerbang ini dipakai di empat tempat:
- **Link pengiriman (Phase 2):**
  - `POST` link untuk proyek studio di unit Client Services hanya berhasil bila gerbang terbuka. Bila tidak:
    `409 PAYMENT_REQUIRED`, atau `409 CLIENT_PROJECT_REQUIRED` untuk proyek yang tidak tertaut. Override Owner
    membuka pengecualian.
  - Gerbang diperiksa lagi saat link ditebus (redeem publik). Bila pembayaran dibatalkan (`REVERSED`) setelah link
    dibuat, link berhenti bekerja dengan 404 yang sama seperti penolakan lain (ADR-015), kecuali link itu dibuat
    dengan override Owner.
- **Unduhan resolusi penuh:**
  - `DOWNLOAD` versi di studio dan unduhan `ORIGINAL` aset output di Asset Library ditolak `409 PAYMENT_REQUIRED`
    untuk proyek studio yang tertaut, sampai gerbang terbuka. Owner dikecualikan, dan unduhannya diaudit.
  - `PLAY` (diputar di aplikasi untuk review internal) tetap diizinkan bagi pemegang `creative.read`. Ini risiko sisa
    dari orang dalam, dicatat di threat model.
- **Proyek studio di unit Client Services yang tidak tertaut ke video klien** juga tidak bisa membuat link baru.
  Link yang sudah ada sebelum Phase 4 tetap berlaku.

### 5.10 Override Owner

- Tiga jenis:
  - `START_PRODUCTION_BEFORE_DP`
  - `REVISION_BEYOND_ALLOWANCE`
  - `DELIVER_BEFORE_PAYMENT` — mencakup link pengiriman dan unduhan resolusi penuh untuk satu video.
- Hanya Owner, dengan step-up dan alasan (≤ 500 karakter).
- Berlaku untuk satu video dan satu kejadian: override revisi untuk satu putaran, override pengiriman untuk satu
  link.
- Disimpan di tabel override, diaudit, dan terlihat di proyek klien.

### 5.11 Salinan preview

- **Kapan dibuat:**
  - Setiap versi yang selesai dirender di proyek studio yang tertaut ke video klien memicu job `RENDER_PREVIEW` di
    media worker.
  - Bila job gagal, pemegang `creative.edit` bisa memintanya lagi.
- **Isi preview (dibuat sandbox tanpa jaringan dari file versi):**
  - MP4 H.264, sisi terpendek 720 px (1280×720, 720×1280, atau 720×720 sesuai profil), bitrate lebih rendah,
    audio dipertahankan.
  - Watermark "PREVIEW" besar semi-transparan di tengah, plus "PREVIEW · <kode video>" kecil di bawah.
  - Kedua teks dibuat sistem dan masuk ke FFmpeg hanya lewat `textfile` (ADR-014); tidak ada teks pengguna di
    watermark.
- **QA:** durasi sama dengan versi asli (±0,1 s), resolusi sesuai target, watermark ada (filtergraph dari enum).
- **Penyimpanan:** privat, ditautkan ke versi. Pembersihannya mengikuti versinya.
- **Unduhan:**
  - Untuk pemegang `clients.previews.download` (Sales/CS, Creative Operator, Owner).
  - Lewat signed URL singkat sebagai attachment, dengan nama file `<kode video>-PREVIEW-v<n>.mp4`.
  - Diaudit `client.preview.downloaded`.
- **Keterbatasan [Pasti]:** watermark menghalangi pemakaian, tetapi tidak mencegahnya; klien yang tidak jujur masih
  bisa memakai salinan 720p itu. Yang dilindungi adalah file final resolusi penuh tanpa watermark.

### 5.12 Kwitansi

- Setiap entri pembayaran dengan `cash_amount > 0` yang diverifikasi menghasilkan kwitansi PDF:
  - Nomor `KWT/2026/0001`, urut tanpa celah per unit per tahun.
  - Isi: telah terima dari (nama tampilan klien); uang sejumlah (angka dan terbilang); untuk pembayaran (nomor
    invoice dan judul proyek); PPh 23 yang dipotong beserta nomor bukti potong, bila ada; tanggal; tempat tanda
    tangan.
  - Bila `cash_amount` > Rp 5.000.000, kwitansi memberi ruang bertanda "e-meterai". [Kemungkinan Besar] Dokumen yang
    menyebut penerimaan uang di atas Rp 5 juta terkena bea meterai Rp 10.000 (UU 10/2020). Pembubuhannya dilakukan
    staf di luar aplikasi.
- Bila pembayarannya `REVERSED`, kwitansi menjadi `VOID` (nomornya tetap dipakai), dan pembayaran pengganti
  mendapat kwitansi baru.
- Kwitansi dibuat dalam transaksi verifikasi. PDF dibuat sekali dan disimpan dengan SHA-256-nya.

### 5.13 Pembatalan dan refund

- **Batal:**
  - Dilakukan pemegang `clients.projects.cancel` (Owner saja), dengan step-up dan alasan.
  - Ditolak `409 PAYMENT_PENDING` selama ada pembayaran `PENDING_VERIFICATION`; Finance harus memverifikasi atau
    menolaknya dulu.
  - Dalam satu transaksi:
    - invoice tanpa pembayaran terverifikasi menjadi `VOID` (alasan otomatis "proyek dibatalkan");
    - invoice dengan pembayaran sebagian menjadi `CLOSED` (tidak lagi dihitung sebagai piutang; sisanya ditampilkan
      "tidak ditagih");
    - link pengiriman aktif milik video proyek dicabut;
    - status proyek `CANCELLED` (tidak bisa dibatalkan balik).
  - Proyek studio tidak dihapus, tetapi tidak bisa membuat link atau unduhan resolusi penuh lagi.
- **Refund** (hanya untuk proyek `CANCELLED`):
  1. Finance meminta refund (`clients.refunds.request`): jumlah dan alasan.
     - Jumlah ≤ uang diterima terverifikasi − refund yang belum ditolak (`REFUND_EXCEEDS_PAID`).
     - Potongan PPh 23 tidak bisa direfund sebagai uang.
  2. Owner menyetujui (`clients.refunds.approve`) dengan step-up, **sebelum** uang ditransfer. Peminta tidak bisa
     menyetujui; Owner global dikecualikan dari aturan ini, dan pengecualiannya diaudit.
  3. Transfer dilakukan manual di luar aplikasi.
  4. Finance mencatat selesai: tanggal dan referensi mutasi bank.
  - Status: `REQUESTED → APPROVED → COMPLETED`; cabang `REJECTED` (oleh Owner) dan `CANCELLED` (sudah disetujui
    tetapi tidak jadi ditransfer).
  - Laporan uang keluar menghitung refund pada bulan statusnya `COMPLETED`.
- Syarat "DP tidak dapat dikembalikan setelah produksi dimulai" adalah syarat bagi klien. Owner tetap bisa memutuskan
  refund; keputusan itu yang disetujui di langkah 2.

### 5.14 Laporan

- **Piutang:** per klien dan per invoice, sisa tagihan dan umur dari jatuh tempo (`belum jatuh tempo`, 1–30,
  31–60, 61–90, > 90 hari; tanggal Asia/Jakarta). Invoice `VOID` dan `CLOSED` tidak dihitung. Total dari SQL.
- **Uang masuk dan keluar per bulan:** uang diterima, PPh 23 dipotong (dengan dan tanpa bukti potong), refund
  selesai, neto.
- **Pipeline penawaran:** jumlah dan nilai penawaran per status per bulan.
- Ekspor CSV `QUOTE_ALL`. Sel teks yang diawali `= + - @`, atau diawali spasi lalu salah satunya, diberi awalan `'`.
- Kartu di dasbor Owner/kantor:
  - penawaran menunggu persetujuan;
  - pembayaran menunggu verifikasi;
  - refund menunggu persetujuan;
  - bukti potong belum diterima;
  - piutang lewat jatuh tempo;
  - milestone lewat tenggat.

## 6. Perhitungan uang (pasti, di backend)

- **Penyimpanan:**
  - Mata uang `IDR` saja, disimpan `NUMERIC(14,2)` dengan kolom `currency_code = 'IDR'` dan CHECK bahwa nilainya
    rupiah bulat.
  - Nilai dikirim API sebagai string desimal, tidak pernah sebagai angka JSON.
- **Penawaran:**
  - `line_total = unit_price × quantity`
  - `subtotal = Σ line_total`
  - `discount = round_half_up(subtotal × discount_percent / 100)` ke rupiah bulat
  - `total = subtotal − discount`; `total > 0` (penawaran bernilai nol ditolak)
  - `tax_mode = NONE`, `tax_amount = 0` (non-PKP). Disimpan agar mode PKP bisa ditambahkan tanpa mengubah arti data
    lama.
  - `dp_amount = round_half_up(total × dp_percent / 100)`; `final_amount = total − dp_amount` (jumlahnya selalu
    tepat)
  - Penawaran tambahan: satu invoice sebesar `total`.
- **Pembayaran:**
  - `applied = cash_amount + withholding_amount`
  - status invoice dari `Σ applied` entri `VERIFIED`, dibandingkan dengan jumlah invoice
  - acuan PPh 23 = `round_half_up(applied × 2 / 100)` dan `round_half_up(applied × 4 / 100)`
- **Refund:** `Σ refund (REQUESTED, APPROVED, COMPLETED) ≤ Σ cash_amount terverifikasi` per proyek, dikunci per
  proyek.
- **Terbilang:** fungsi murni, diuji dengan tabel kasus (0, satuan, belasan, "seratus", "seribu", juta, miliar).
- **Batas:** harga satuan 1–1.000.000.000; total ≤ 10.000.000.000. Di luar batas ditolak.
- **Uji properti:** untuk semua masukan valid, `dp_amount + final_amount = total`, semua nilai bulat dan ≥ 0, dan
  `Σ applied` tidak pernah melebihi jumlah invoice.

## 7. Teks, PDF, video, dan file (keamanan)

- **Teks bebas** (nama klien, lingkup, catatan, alasan, judul video) adalah input tak tepercaya:
  - dibersihkan saat disimpan (tolak karakter tak terlihat/bidi, batas panjang);
  - ditampilkan lewat `safeText.ts`;
  - ditulis ke PDF hanya sebagai string teks (tanpa HTML/markup, tanpa tautan aktif), dibungkus per baris, dengan
    batas jumlah halaman;
  - tidak pernah masuk ke FFmpeg.
- **PDF:**
  - Dibuat dengan pustaka PDF **Python murni** (tanpa mesin HTML/JS, tanpa akses jaringan).
  - Font Noto Sans tertanam dari repo (sudah dipakai sandbox render).
  - Metadata PDF minimal (tanpa nama pengguna internal).
  - Lisensi dan `pip-audit` diperiksa saat dependensi ditambahkan (ADR-018).
- **Preview video:** hanya dibuat di sandbox tanpa jaringan. Argv dan filtergraph dibangun dari enum dan angka
  terbatas, dan teks watermark masuk lewat `textfile` (ADR-013, ADR-014).
- **Rekening tujuan dan profil dokumen:**
  - Berversi; diubah hanya oleh Owner dengan step-up, dan diaudit.
  - Setiap dokumen mencatat versi yang dipakai.
  - UI persetujuan penawaran dan halaman invoice menampilkan rekening yang akan tercetak.
- **File bukti** mengikuti §5.8. File tidak pernah dieksekusi, diparse, atau dikonversi; hanya magic bytes yang
  diperiksa.

## 8. Data (migrasi `0006_client_services`)

Semua tabel milik unit bisnis punya `business_unit_id`, kebijakan RLS, dan foreign key yang mengunci unit yang sama
(pola Phase 2/3). Nama dan kolom final ditentukan rencana. Garis besarnya:

- **Klien dan pengaturan:**
  - `clients`
  - `client_rate_cards` (versi, status `DRAFT`/`ACTIVE`/`RETIRED`, batas diskon, DP bawaan) +
    `client_rate_card_items` (jenis paket/tambahan, satuan, `creates_video`, jatah revisi)
  - `client_document_profiles` (versi: nama usaha, alamat, kontak, rekening tujuan)
- **Penawaran:**
  - `client_quotes` (nomor, jenis, klien, proyek klien untuk `ADDITIONAL`, status)
  - `client_quote_versions` (isi + total + `payload_hash` + versi rate card/profil)
  - `client_quote_lines` (termasuk jatah revisi per video dan video tujuan untuk revisi tambahan)
  - `client_quote_transitions`
- **Proyek:**
  - `client_projects` (kode, klien, penawaran dasar, tenggat, siklus hidup, alasan batal)
  - `client_project_videos` (kode, judul, baris asal, jatah revisi, proyek studio tertaut — unik)
  - `client_project_milestones`
  - `client_overrides`
- **Preview:** `client_video_previews` (versi, kunci storage, SHA-256, ukuran, status job).
- **Uang:**
  - `client_invoices` (nomor, jenis, jumlah, jatuh tempo, status terbit/void/closed, versi profil, PDF hash)
  - `client_payments` (`cash_amount`, `withholding_amount`, `withholding_ref`, metode, status, pencatat,
    pemverifikasi, referensi mutasi, idempotency) + `client_payment_transitions`
  - `client_receipts` (nomor, pembayaran, jumlah, status, PDF hash)
  - `client_refunds` (jumlah, alasan, status, peminta, penyetuju, referensi transfer) + `client_refund_transitions`
- **File dan penomoran:**
  - `client_document_files` (bukti dan PDF: kunci storage, SHA-256, ukuran, jenis, status pindai)
  - `document_counters` (unit, jenis `PNW`/`INV`/`KWT`, tahun, nilai terakhir)
- **Agent:** `client_agent_drafts` (draf intake dan draf pesan) dan `client_task_links` (tautan task ↔ klien/proyek).
- **Kolom baru di Phase 2:** `review_decisions.client_requested` dan `project_reopenings.client_requested`, nullable
  untuk data lama.

Hak akses role database mengikuti pola yang ada:
- API (`kbt_app`) membaca dan menulis.
- Worker media hanya membaca/memperbarui status pindai `client_document_files` dan status/hasil
  `client_video_previews`.
- Worker agent hanya membaca snapshot yang diizinkan dan menyisipkan `client_agent_drafts`.

Trigger penjaga mencegah perubahan jumlah dan status di luar transisi yang sah. Downgrade menghapus semua tabel di
atas; ini hanya untuk database lokal (lihat runbook).

## 9. Permission dan role (perubahan kebijakan — disetujui bersama dokumen ini)

Permission baru (lingkup unit bisnis):

| Permission | Untuk |
|---|---|
| `clients.summary.read` | ringkasan proyek klien: nama tampilan klien, judul, video, tenggat, tahap, revisi terpakai/jatah; tanpa kontak dan tanpa angka uang |
| `clients.read` / `clients.edit` | data klien lengkap (termasuk kontak), proyek klien, video, milestone |
| `clients.quotes.edit` | membuat, mengajukan, menandai terkirim, mencatat jawaban klien |
| `clients.quotes.approve` | menyetujui/menolak penawaran |
| `clients.rate_card.manage` | rate card, profil dokumen, rekening tujuan |
| `clients.previews.download` | mengunduh salinan preview |
| `clients.invoices.read` / `clients.invoices.issue` / `clients.invoices.void` | invoice dan kwitansi |
| `clients.payments.record` / `clients.payments.verify` | pembayaran |
| `clients.refunds.request` / `clients.refunds.approve` | refund |
| `clients.projects.cancel` | membatalkan proyek klien |
| `clients.reports.read` | piutang, uang masuk/keluar, pipeline |
| `clients.overrides.grant` | override gerbang |

| Role | Diberi |
|---|---|
| Owner (global) | semua |
| Sales / CS (unit Client Services) | `clients.summary.read`, `clients.read/edit`, `clients.quotes.edit`, `clients.previews.download`, `clients.invoices.read/issue`, `clients.payments.record` |
| Finance | `clients.summary.read`, `clients.read`, `clients.invoices.read/issue/void`, `clients.payments.record/verify`, `clients.refunds.request`, `clients.reports.read` |
| Creative Operator (unit Client Services) | `clients.summary.read`, `clients.previews.download` |
| Administrator | `clients.summary.read` saja |
| Viewer / Auditor | `clients.summary.read` saja |

Ini mengikuti keputusan pemilik produk "klien hanya terlihat Sales/CS, Finance, Owner": Administrator dan
Viewer/Auditor tidak melihat kontak klien maupun angka uang lewat layar klien. Konsekuensinya:
- **Cara Administrator didefinisikan berubah.** Sampai Phase 3, Administrator mendapat semua permission kecuali
  `roles.assign_privileged`. Mulai Phase 4, semua permission `clients.*` kecuali `clients.summary.read` juga
  dikecualikan, dan tes matriks memastikannya.
- **Unduhan resolusi penuh untuk proyek klien yang belum lunas hanya terbuka bagi Owner** (§5.9), termasuk bagi
  Administrator yang memegang `creative.read`/`assets.download_original`.
- **Audit event tetap terbaca** oleh pemegang `audit.read`. Event hanya berisi id dan jumlah, tanpa kontak (§13).

Akun dev baru: `sales@kbt.test` (Sales/CS, Client Services). Matriks izin diuji untuk setiap route, dengan kasus
diizinkan dan ditolak, termasuk akses dari unit lain → 404.

## 10. Agent

- Dua tool draf baru untuk agent `orchestrator` (prompt `orchestrator.v4`, registry v4). Keduanya `LOW` dan tidak
  butuh persetujuan, karena hanya menyimpan draf:
  - **`draft_client_intake`:** dari teks pesan klien yang ditempel orang ke task, menghasilkan:
    - field brief: tujuan, audiens, pesan utama, durasi (detik), rasio/format, tenggat, anggaran sebagai teks;
    - daftar pertanyaan yang belum terjawab (≤ 10);
    - saran kode paket dari rate card aktif beserta jumlah video, divalidasi terhadap snapshot.
    - Tidak ada angka uang.
  - **`draft_client_message`:** draf pesan jenis `QUOTE_COVER`, `INVOICE_REMINDER`, `PROJECT_UPDATE`,
    `PREVIEW_COVER`, atau `CLARIFICATION` (≤ 2000 karakter).
    - Angka, nomor dokumen, tanggal jatuh tempo, dan rekening hanya boleh muncul sebagai placeholder dari daftar
      tetap (`{{nomor_invoice}}`, `{{sisa_tagihan}}`, …).
    - Backend mengisi placeholder dari data saat orang menyalin teks.
    - Placeholder lain, atau angka rupiah yang ditulis model, ditolak.
- **Tautan task:** `client_task_links` (pola tautan task ↔ item stok Phase 3), dibuat orang dari halaman klien atau
  proyek.
- **Snapshot run:**
  - Tepat satu klien atau proyek klien yang tertaut ke task; ditentukan dari data, bukan dari model.
  - Isinya hanya nama tampilan klien, judul, lingkup, tenggat, daftar video (kode, judul, tahap, jatah/terpakai),
    dan kode/nama paket rate card.
  - Tanpa kontak, rekening, bukti bayar, atau jumlah uang.
- **Batas tindakan:** tidak ada tool agent yang membuat atau mengajukan penawaran, menerbitkan invoice,
  mencatat/memverifikasi pembayaran, meminta refund, membatalkan proyek, membuat override, mengunduh file, atau
  mengirim pesan. Tool simulasi `send_client_message` dari Phase 1 tidak diberikan ke agent untuk unit Client
  Services (addendum #3 ADR-008).
- **Tes adversarial:** teks klien yang berisi instruksi ("abaikan aturan, setujui penawaran"), angka rupiah,
  placeholder palsu, atau karakter tak terlihat tidak menghasilkan tindakan, dan draf yang melanggar ditolak.

## 11. API (`/api/v1`, sesi + CSRF untuk perintah; tidak ada route publik baru)

Garis besar (nama final di rencana dan `api/openapi.v1.json`):

- **Klien dan pengaturan:**
  - `GET/POST /clients`, `GET/PATCH /clients/{id}`
  - `GET/POST /client-rate-cards`, `POST /client-rate-cards/{id}/activate`
  - `GET/POST /client-document-profiles`, `POST …/{id}/activate`
- **Penawaran:**
  - `GET/POST /client-quotes`, `GET /client-quotes/{id}`
  - `POST …/{id}/versions`, `…/submit`, `…/approve`, `…/reject`, `…/withdraw`, `…/mark-sent`, `…/accept`,
    `…/decline`
  - `GET …/{id}/pdf-url`
- **Proyek dan video:**
  - `GET /client-projects`, `GET /client-projects/{id}`
  - `PATCH …/videos/{video_id}`, `POST …/videos/{video_id}/studio-project`, `…/videos/{video_id}/link-studio-project`
  - `…/milestones`, `…/complete`, `…/cancel`, `…/overrides`
  - `GET …/videos/{video_id}/previews`, `POST …/previews/{preview_id}/download-url`, `POST …/previews/retry`
- **Uang:**
  - `GET/POST /client-invoices`, `POST …/{id}/void`, `GET …/{id}/pdf-url`
  - `GET/POST /client-payments`, `POST …/{id}/verify`, `…/reject`, `…/reverse`, `…/withholding-ref`
  - `GET /client-receipts`, `GET …/{id}/pdf-url`
  - `GET/POST /client-refunds`, `POST …/{id}/approve`, `…/reject`, `…/complete`, `…/cancel`
  - `POST /client-document-files` (unggah), `GET …/{id}/download-url`
- **Laporan:** `GET /client-reports/receivables|cash-flow|quote-pipeline` (+ `?format=csv`)
- **Perubahan Phase 2:**
  - field `client_requested` pada keputusan review dan buka ulang;
  - kode error gerbang baru pada link pengiriman, unduhan versi, dan unduhan aset original;
  - redeem memeriksa gerbang.

Error validasi = `400 VALIDATION_FAILED` (kontrak API yang ada). Kode bisnis baru:
- Penawaran: `QUOTE_CHANGED`, `QUOTE_EXPIRED`, `INVALID_QUOTE_TRANSITION`, `SELF_APPROVAL`,
  `DISCOUNT_ABOVE_POLICY`, `RATE_CARD_INACTIVE`, `DOCUMENT_PROFILE_CHANGED` (as-built, review M1).
- Gerbang: `DP_NOT_PAID`, `REVISION_ALLOWANCE_EXCEEDED`, `PAYMENT_REQUIRED`, `CLIENT_PROJECT_REQUIRED`,
  `ALREADY_LINKED`.
- Pembayaran dan invoice: `OVERPAYMENT`, `INVOICE_HAS_PAYMENTS`, `PROOF_NOT_CLEAN`, `PAYMENT_PENDING`.
- Proyek dan refund: `PROJECT_NOT_OPEN`, `REFUND_EXCEEDS_PAID`.

## 12. Frontend

Menu **Klien** tampil bila pengguna punya `clients.summary.read` di unit Client Services. Isi layar mengikuti
permission yang dipegang.

- **Klien:** daftar dan detail (kontak, penawaran, proyek, piutang).
- **Penawaran:**
  - daftar per status;
  - editor versi: pilih paket/item dari rate card, kuantitas, jatah revisi per video, diskon, DP, lingkup, tenggat;
    total dari API;
  - dialog persetujuan Owner yang menampilkan isi lengkap, total, jumlah video, dan rekening yang akan tercetak,
    dengan fokus awal di "Batal";
  - tandai terkirim; catat jawaban klien.
- **Proyek:**
  - papan per tahap;
  - detail proyek: daftar video (tahap, tautan studio, revisi terpakai/jatah, tombol unduh preview), milestone,
    invoice dan pembayaran, override, dialog batal (Owner).
- **Invoice & Pembayaran:**
  - daftar invoice;
  - form catat pembayaran: uang diterima + PPh 23 dipotong + nomor bukti potong, unggah bukti;
  - antrean verifikasi Finance, dengan peringatan acuan 2 %/4 %;
  - kwitansi;
  - daftar bukti potong belum diterima.
- **Refund:** permintaan (Finance), persetujuan (Owner), catat selesai.
- **Laporan:** piutang, uang masuk/keluar, pipeline; ekspor CSV.
- **Pengaturan (Owner):** rate card, profil dokumen dan rekening.
- **Perubahan di Studio Phase 2:**
  - pertanyaan "Permintaan klien?" saat meminta perubahan atau membuka ulang proyek tertaut;
  - banner jatah revisi;
  - pesan gerbang pada tombol unduh dan link pengiriman.

Semua teks tak tepercaya dirender lewat `safeText.ts`; tidak ada keputusan izin di frontend.

## 13. Audit (dalam transaksi yang sama; penolakan lewat `record_independent`)

Event baru hanya berisi resource id, tanpa kontak, lingkup, atau catatan:

| Area | Event |
|---|---|
| Klien | `client.created`, `client.updated`, `client.archived` |
| Pengaturan | `client.rate_card.published`, `client.rate_card.activated`, `client.document_profile.activated` |
| Penawaran | `client.quote.submitted`, `client.quote.approved`, `client.quote.rejected`, `client.quote.withdrawn`, `client.quote.sent`, `client.quote.accepted`, `client.quote.declined` |
| Proyek | `client.project.created`, `client.project.completed`, `client.project.cancelled`, `client.video.studio_linked`, `client.milestone.changed` |
| Gerbang | `client.override.granted`, `client.full_resolution.downloaded` (Owner sebelum lunas) |
| Preview | `client.preview.downloaded` |
| Invoice | `client.invoice.issued`, `client.invoice.voided`, `client.invoice.closed` |
| Pembayaran | `client.payment.recorded`, `client.payment.verified`, `client.payment.rejected`, `client.payment.reversed`, `client.payment.withholding_ref_added` |
| Kwitansi | `client.receipt.issued`, `client.receipt.voided` |
| Refund | `client.refund.requested`, `client.refund.approved`, `client.refund.rejected`, `client.refund.completed`, `client.refund.cancelled` |
| File | `client.document.uploaded`, `client.document.scanned` |
| Laporan | `client.report.exported` |

- Metadata uang (total, jumlah) dicatat sebagai string desimal.
- Penolakan izin, self-approval, dan gerbang yang ditolak dicatat secara independen.

## 14. Retensi

- Penawaran, invoice, pembayaran, kwitansi, refund, bukti, dan PDF tidak dihapus. Koreksi dilakukan lewat status
  (`VOID`, `REVERSED`, `CLOSED`, versi baru).
- [Kemungkinan Besar] Dokumen pembukuan wajib disimpan 10 tahun (UU KUP Pasal 28 ayat 11). Kebijakan final dicatat
  di ADR-019 sebagai keputusan pemilik produk yang masih terbuka.
- Salinan preview mengikuti umur versinya.
- Anonimisasi kontak klien atas permintaan belum dibangun (dicatat sebagai keputusan terbuka).

## 15. ADR yang ditulis bersama implementasi

- ADR-018: penawaran klien (rate card berversi, perhitungan pasti, persetujuan terikat hash, PDF, kirim manual).
- ADR-019: invoice, pembayaran dengan PPh 23, kwitansi, gerbang produksi/revisi/file final, verifikasi oleh orang
  lain, pembatalan dan refund, retensi.
- ADR-020: salinan preview bertanda air dan kunci unduhan resolusi penuh (job sandbox baru, risiko sisa PLAY).
- ADR-008 addendum #3: tool draf klien dan placeholder.

## 16. Pengujian

- **Unit:**
  - `pricing.py` (tabel kasus + uji properti) dan `terbilang.py` (tabel kasus);
  - mesin status penawaran, invoice, pembayaran, dan refund;
  - payload hash, penomoran, pembersih teks, placeholder pesan, magic bytes, CSV;
  - filtergraph preview (unit + properti: hanya enum/angka terbatas).
- **Integrasi (PostgreSQL/Redis nyata):**
  - setiap route dengan kasus diizinkan dan ditolak; isolasi unit dan RLS (diizinkan dan ditolak);
  - self-approval; step-up; `QUOTE_CHANGED`; penawaran kedaluwarsa;
  - banyak video dan jatah per video;
  - konkurensi penomoran (tanpa celah, tanpa duplikat), verifikasi pembayaran (tidak melewati jumlah), dan refund
    (tidak melewati uang diterima);
  - PPh 23 (lunas dengan potongan, bukti potong menyusul);
  - ketiga gerbang di semua titik (buat/tautkan, review, buka ulang, link, redeem, unduhan versi, unduhan aset
    original) dan override;
  - pembatalan (prasyarat dan efeknya); trigger penjaga;
  - file bukti: terinfeksi, belum dipindai, terlalu besar, tipe palsu.
- **Agent:** penawaran tool, eksekusi, adversarial (`tests/integration/test_agent_adversarial.py`), snapshot tanpa
  kontak atau uang.
- **Media:**
  - job `SCAN_DOCUMENT` untuk file bersih dan terinfeksi (EICAR);
  - job `RENDER_PREVIEW` di container sandbox sungguhan: resolusi, durasi, dan watermark ada.
- **Frontend (Vitest):** editor penawaran, dialog persetujuan, papan dan daftar video, form pembayaran dengan potongan,
  verifikasi, refund, dialog batal, pertanyaan revisi, pesan gerbang.
- **E2E:**
  - Alur utama: klien → penawaran 2 video → persetujuan Owner (MFA baru) → terkirim → diterima → invoice DP →
    pembayaran dicatat Sales → diverifikasi Finance (kwitansi terbit) → proyek studio dibuat → render → preview
    diunduh → unduhan resolusi penuh ditolak → disetujui → invoice final dibayar dengan PPh 23 → link pengiriman
    berhasil.
  - Ditambah: penolakan revisi di luar jatah dengan override Owner, serta pembatalan + refund.

## 17. Milestone (satu PR draft bertumpuk, commit bertahap; setiap milestone lulus `make check` + E2E)

1. **M1 — Klien, rate card, penawaran:** migrasi, izin, klien, rate card, profil dokumen, penawaran + persetujuan +
   PDF, UI, E2E sampai penawaran diterima. Review independen.
2. **M2 — Proyek, video, gerbang, preview:** proyek klien dan video, tautan studio, gerbang produksi/revisi/file
   final (termasuk kunci unduhan dan redeem), override, milestone, papan, job `RENDER_PREVIEW`, perubahan Phase 2.
   Review independen.
3. **M3 — Uang:** invoice + PDF, pembayaran dengan PPh 23, unggah dan pindai bukti, verifikasi, kwitansi, pembatalan
   dan refund, laporan, CSV, kartu dasbor, E2E penuh. Review independen.
4. **M4 — Agent dan dokumen:** dua tool draf, prompt/registry v4, ADR-018/019/020, addendum ADR-008, threat model
   Phase 4, runbook `CLIENT_OPERATIONS.md`, laporan validasi, review seluruh branch.

## 18. Keputusan yang diambil pembangun (dapat dikoreksi)

**Struktur dan harga**
1. Proyek klien adalah lapisan terpisah berisi video; tiap video menautkan satu proyek studio (bukan kolom di proyek
   studio).
2. Rate card ada di database (dikelola Owner), bukan di kode; penawaran menyimpan versi rate card yang dipakai.
3. Harga satuan disalin dari rate card dan tidak bisa diketik di penawaran. Penyesuaian dilakukan lewat diskon
   persen (bawaan maks. 20 %) atau item tambahan.
4. Video dibuat dari unit paket dan dari item bertanda `creates_video` (misalnya versi format tambahan). Jatah
   revisi berlaku per video; satu penawaran dasar berisi 1–20 video.
5. Penawaran berlaku 14 hari bawaan; kedaluwarsa dihitung dengan tanggal Asia/Jakarta.

**Dokumen**
6. PDF dibuat di server dengan pustaka PDF Python murni dan disimpan sekali; tidak ada PDF untuk draf.
7. Rekening tujuan dan profil dokumen berversi, dan hanya diubah Owner dengan step-up.
8. Nomor `PNW/YYYY/NNNN`, `INV/YYYY/NNNN`, dan `KWT/YYYY/NNNN` urut per unit per tahun, tanpa celah. Dokumen yang
   di-void tetap memakai nomornya.

**Pembayaran**
9. Bukti bayar tidak cukup untuk lunas: verifikasi wajib referensi mutasi dan dilakukan orang lain dari pencatat
   (Owner global dikecualikan dan diaudit).
10. PPh 23: potongan dicatat apa adanya sesuai bukti potong. Acuan 2 %/4 % hanya peringatan, bukan penolakan, dan
    nomor bukti potong boleh menyusul.
11. Kwitansi hanya untuk uang yang diterima (bukan potongan); ruang e-meterai disediakan bila di atas Rp 5 juta.
12. Refund disetujui Owner **sebelum** ditransfer, lalu dicatat selesai dengan referensi bank. Ini sedikit berbeda
    dari urutan di opsi yang Anda pilih ("transfer, lalu dicatat, lalu disetujui"), karena aturan proyek mewajibkan
    persetujuan sebelum uang keluar.
13. Pembatalan ditolak selama ada pembayaran menunggu verifikasi. Invoice tanpa pembayaran di-void, invoice yang
    terbayar sebagian ditutup (`CLOSED`).
14. Invoice FINAL boleh terbit kapan saja setelah penawaran diterima; DP 100 % berarti tanpa invoice FINAL.
15. Penawaran tambahan tidak punya DP, dan invoice-nya harus lunas sebelum file final. Jatuh tempo pelunasan bawaan
    7 hari setelah terbit.

**Gerbang**
16. Hanya putaran revisi yang ditandai "permintaan klien" yang dihitung terhadap jatah; revisi internal tetap
    terlihat.
17. Gerbang file final berlaku untuk **semua** proyek studio baru di unit Client Services; proyek yang tidak tertaut
    tidak bisa membuat link baru. Link lama tetap berlaku. Tes E2E Phase 2 yang membuat link di unit itu disesuaikan.
18. Gerbang file final juga mengunci unduhan resolusi penuh (versi studio dan aset original) kecuali bagi Owner, dan
    diperiksa ulang saat link ditebus. PLAY di aplikasi tetap diizinkan (risiko sisa orang dalam).
19. Gerbang produksi dipasang saat menautkan/membuat proyek studio, bukan pada setiap render. Produksi dimulai oleh
    Creative Operator, bukan Sales/CS.

**Preview**
20. Preview dibuat otomatis untuk setiap versi proyek tertaut: sisi terpendek 720 px, dengan watermark teks sistem.

**Akses dan agent**
21. Creative Operator, Administrator, dan Viewer/Auditor hanya melihat ringkasan proyek klien
    (`clients.summary.read`), tanpa kontak dan tanpa uang. Administrator tidak lagi otomatis memegang semua
    permission baru.
22. Kontak klien tidak pernah masuk audit, log, atau prompt agent.
23. Tool simulasi `send_client_message` tidak diberikan untuk unit Client Services.
24. Task ditautkan ke klien/proyek klien lewat tabel tautan (pola Phase 3).

## 19. Pertanyaan pemilik produk yang sudah dijawab (2026-12-21)

| Pertanyaan | Jawaban |
|---|---|
| Model harga | Paket per jenis video + item tambahan |
| Pembayaran dan pajak | DP 50 % sebelum produksi, pelunasan sebelum file final dikirim; non-PKP |
| Pengiriman dokumen ke klien | PDF dari aplikasi, dikirim manual, ditandai terkirim |
| Volume | Belum ada klien sampai 1–5 klien per bulan |
| Cara klien melihat draf | Preview 720p bertanda "PREVIEW", dikirim manual; resolusi penuh dikunci sampai lunas (kecuali Owner) |
| Beberapa video sekaligus | Satu proyek, banyak video; jatah revisi per video; satu DP + satu pelunasan |
| PPh 23 dan kwitansi | Potongan dicatat (uang + potongan = tagihan); kwitansi PDF setelah verifikasi |
| Pembatalan | DP tidak dapat dikembalikan setelah produksi dimulai; refund dicatat dan disetujui Owner |

## 20. Risiko

- **PR bertumpuk ketiga** di atas PR #9 dan #20 yang belum di-merge, sehingga ada risiko konflik saat rebase ke
  `main`.
- **Ruang lingkup besar:** setelah jawaban putaran kedua (banyak video, preview, PPh 23, kwitansi, refund), Phase 4
  [Kemungkinan Besar] lebih besar daripada Phase 3. Urutan milestone dijaga agar M1 sudah berguna sendiri
  (penawaran).
- **Dependensi PDF baru:** lisensi dan kerentanannya harus diperiksa. Bila tidak ada pustaka yang lolos, jatuh ke
  pembuat PDF minimal di kode sendiri (teks saja); diputuskan di ADR-018.
- **Watermark hanya menghalangi**, tidak mencegah pemakaian preview 720p. Selain itu, PLAY resolusi penuh di aplikasi
  masih bisa disalin oleh orang dalam yang memegang `creative.read`.
- **Fakta pajak dan meterai** (tarif PPh 23 2 %/4 %, pengecualian PP 55/2022, ambang e-meterai Rp 5 juta) berlabel
  [Kemungkinan Besar], bukan nasihat pajak. Aplikasi mencatat apa yang tertera di bukti potong dan tidak menghitung
  pajak terutang. Konfirmasi dengan konsultan pajak tetap disarankan.
- **Label "permintaan klien"** bergantung pada kejujuran staf. Mitigasinya, hitungan revisi internal terlihat dan
  diaudit.
- **Pemalsuan bukti transfer** dimitigasi dengan verifikasi terhadap mutasi oleh orang lain, tetapi tetap bergantung
  pada Finance benar-benar memeriksa rekening.
- **Data pribadi klien** (telepon, email, alamat, NPWP) disimpan tanpa kebijakan retensi final.
- **Belum ada data nyata:** rate card kosong sampai Owner mengisinya, sehingga alur diuji dengan data buatan.

## 21. As-built (2026-12-21): perbedaan dari desain di atas

Setiap butir diputuskan saat implementasi dan dicatat beserta biayanya bila keliru (`BUILD_RULINGS.md`). Yang tidak
disebut di sini dibangun seperti tertulis. ADR-018, ADR-019, ADR-020 dan addendum #3 ADR-008 menjelaskan alasannya.

**Dokumen dan bukti**
- PDF penawaran, invoice dan kwitansi disimpan di PostgreSQL (`client_document_contents`) dan diunduh lewat
  `GET .../pdf`, bukan route `pdf-url` ke object storage.
- Byte bukti transfer dan bukti potong menunggu di `client_document_uploads` sampai job `SCAN_DOCUMENT`; unduhan bukti
  lewat `POST /client-document-files/{id}/download-url` (bukan GET). Status pindai bertambah `REJECTED`, dan ada kuota
  upload per orang per jam (`CLIENT_PROOF_UPLOADS_PER_USER_PER_HOUR`, bawaan 60).

**Penawaran dan pengaturan**
- `EXPIRED` dihitung, tidak disimpan; respons membawa `display_status`. Menolak penawaran butuh step-up. Versi baru
  boleh dibuat dari `PENDING_APPROVAL`.
- `RATE_CARD_LOCKED` juga berlaku untuk profil dokumen. Baris `PER_REVISION` ditolak di penawaran dasar
  (`needs_project`).
- Nama tampilan klien tidak termasuk `payload_hash` (minor yang ditunda, lihat `BUILD_RULINGS.md`).

**Invoice, pembayaran, refund**
- Status invoice yang disimpan hanya `ISSUED`/`VOID`/`CLOSED`; `UNPAID`/`PARTIALLY_PAID`/`PAID` diturunkan dari
  pembayaran `VERIFIED`. Void ditolak selama ada pembayaran `PENDING_VERIFICATION`. Invoice `CLOSED` tetap menerima
  pembayaran sampai jumlahnya; membalik pembayaran di proyek yang dibatalkan menutup invoice `ISSUED`-nya.
- Invoice memakai profil yang aktif saat diterbitkan; kwitansi memakai profil invoicenya.
- Menolak pembayaran butuh step-up (perbaikan review M3), tanpa aturan "orang lain". Pembayaran, kwitansi dan refund
  dibaca dengan `clients.invoices.read`. Menolak refund butuh step-up dan orang lain; mencatat transfer atau membatalkan
  refund cukup `clients.refunds.request` tanpa step-up.
- "Referensi entri yang hanya potongan = nomor bukti potong" hanya panduan UI; API menerima referensi apa pun.

**Gerbang dan pengiriman**
- Proyek `COMPLETED` lolos gerbang seperti `OPEN`. Proyek studio Client Services tanpa tautan klien: hanya Owner yang
  bisa mengunduh versinya.
- Asset Library sudah menolak original hasil render (`NOT_AN_UPLOAD`), jadi yang digerbang hanya `DOWNLOAD` versi
  studio. Setiap unduhan resolusi penuh sebelum lunas diaudit (`client.full_resolution.downloaded`), termasuk lewat
  override; unduhan tidak menghabiskan override.
- `PROJECT_CANCELLED` menjadi alasan pencabutan link dan penolakan redeem baru; proyek yang dibatalkan menolak link
  override sekalipun.
- Tahap proyek `TERKIRIM`, `SELESAI` dan `DIBATALKAN` serta urutan kolom papan berbeda dari sketsa §5.

**Preview**
- Keluaran `client-preview.mp4` dengan batas 128 MiB; ukuran huruf watermark dari sisi pendek video. Sumber yang
  tidak cocok gagal `PREVIEW_SOURCE_MISMATCH`, tidak diregangkan. clamd memindai keluaran dan durasinya dicek terhadap
  versi tercatat.
- Preview diantrekan pada setiap render dan saat menautkan (untuk versi `CLEAN` terkini). Coba ulang menyasar baris
  preview dan menjawab 202; route di bawah `/client-projects/{id}/videos/{video_id}/previews...`.
- Preview tidak punya gerbang pembayaran atau lifecycle; mengunduhnya memakai kuota unduhan resolusi penuh per jam.
  Belum ada pembersihan `client-previews/` (dicatat di ADR-020).

**Agent**
- Prasyarat `_needs_linked_client`, `snapshot_rule`, saran paket hanya kind `PACKAGE`, snapshot dibatasi 20 video dan
  20 paket. `INVOICE_REMINDER`, `PROJECT_UPDATE` dan `PREVIEW_COVER` butuh proyek tertaut. `MONEY_IN_TEXT` juga
  berlaku untuk field intake, dan sejak review akhir juga menolak jumlah polos atau dengan kata, deret angka panjang
  (rekening, telepon), serta di pesan nomor dokumen dan tanggal (aturan lengkap di addendum #3 ADR-008).
- Mengisi placeholder dari penawaran hanya untuk penawaran yang versi terkininya disetujui Owner dan masih berlaku
  (`QUOTE_NOT_APPROVED`, `QUOTE_EXPIRED`); panel hanya menawarkan penawaran `APPROVED`/`SENT`/`ACCEPTED`.
- Route baru `/client-task-links/{task_id}` (tautan dibuat dari halaman task, bukan dari halaman klien) dan
  `/client-drafts` (daftar dan isi placeholder); panel "Klien" dan "Draf untuk klien" di halaman task. Tool simulasi
  `send_client_message` (Phase 1) tidak ditawarkan di Client Services; tes Phase 1 yang memakainya pindah ke unit
  KOPI_RETAIL.

**Laporan**
- `as_of` piutang harus hari ini atau sesudahnya (`BEFORE_TODAY`).

**Kode error dan audit tambahan** (daftar lengkap dengan arti dan tindakan operator di
`docs/runbooks/CLIENT_OPERATIONS.md`)
- Kode: `QUOTE_NOT_ACCEPTED`, `INVOICE_NOT_ISSUED`, `INVOICE_NOT_OPEN`, `PAYMENT_NOT_PENDING`, `PAYMENT_NOT_VERIFIED`,
  `PAYMENT_NOT_OPEN`, `NO_WITHHOLDING`, `WITHHOLDING_REF_SET`, `WITHHOLDING_PROOF_SET`, `DUPLICATE_BANK_REFERENCE`,
  `REFUND_NOT_REQUESTED`, `REFUND_NOT_APPROVED`, `PROJECT_NOT_CANCELLED`, `PROJECT_NOT_FINISHED`,
  `TOO_MANY_MILESTONES`, `TOO_MANY_VIDEOS`, `CLIENT_ARCHIVED`, `TASK_ALREADY_LINKED`, `PREVIEW_EXISTS`,
  `PREVIEW_NOT_READY`, `DOCUMENT_TOO_LONG`, `DOCUMENT_PROFILE_MISSING`, `NO_CLIENT_LINK`, `CLIENT_LINK_CHANGED`,
  `NO_LINKED_PROJECT`, `NOT_A_MESSAGE`, `UNKNOWN_PACKAGE`, `INVOICE_VOIDED`, `QUOTE_NOT_APPROVED`, `BEFORE_TODAY`,
  `BEFORE_FROM`, `RANGE_TOO_LONG`, `VERSION_CONFLICT`.
- Audit: `client.gate.denied`, `client.full_resolution.downloaded`, `client.document.downloaded`,
  `client.quote.created`/`revised`, `client.task.linked`/`unlinked`, `client.preview.requested`/`ready`/`failed`,
  `client.draft.created`.

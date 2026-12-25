# Runbook - Operasi Client Video Services (Phase 4)

- **Lingkup:** rate card dan profil dokumen, penawaran dan kirim manual, proyek klien dan gerbang, invoice,
  verifikasi pembayaran, PPh 23 dan bukti potong, kwitansi dan e-meterai, override Owner, pembatalan dan refund,
  preview, job `SCAN_DOCUMENT`, tautan task dan draf agent, laporan. Berlaku untuk lokal (Docker Compose). Bagian
  produksi ditandai **[PRODUKSI]**.
- **Terkait:** `docs/phase-4/DESIGN.md`, ADR-018, ADR-019, ADR-020, addendum #3 ADR-008,
  `security/THREAT_MODEL_PHASE4.md`, `MEDIA_OPERATIONS.md`, `AGENT_OPERATIONS.md`, `INCIDENT_RESPONSE.md`.
- **Halaman:** `/clients` (daftar klien) dan `/clients/{id}`, `/clients/quotes` dan `/clients/quotes/{id}`,
  `/clients/projects` (papan) dan `/clients/projects/{id}`, `/clients/invoices`, `/clients/payments`,
  `/clients/refunds`, `/clients/reports`, `/clients/settings` (rate card dan profil dokumen); panel klien di halaman
  task; studio (`/studio/{id}`) untuk produksi, review, dan unduhan.

Semua angka uang dihitung backend (rupiah bulat, string desimal di API). Jangan pernah menghitung total, DP, atau
sisa tagihan di luar aplikasi lalu mengetiknya: tidak ada field untuk itu.

## 1. Persiapan pertama: profil dokumen dan rate card

Hanya Owner (`clients.rate_card.manage`), dengan MFA <= 15 menit (step-up). Tanpa profil dokumen aktif, penawaran
tidak bisa diajukan dan invoice tidak bisa diterbitkan (`409 DOCUMENT_PROFILE_MISSING`).

1. **Profil dokumen** (`/clients/settings`): nama usaha, alamat, nama bank, nomor rekening, dan nama pemilik
   rekening wajib; telepon, email, dan NPWP opsional. Nomor rekening ditulis **hanya angka, 6-20 digit**; titik,
   spasi, atau tanda hubung ditolak (`invalid_bank_account`), tidak dibuang. Yang Anda ketik adalah yang tercetak.
2. Simpan sebagai draf, baca ulang rekeningnya digit demi digit terhadap buku tabungan atau internet banking, lalu
   **Aktifkan** (step-up). Profil aktif lama otomatis pensiun.
3. Versi profil tidak pernah diedit, juga drafnya; mengaktifkan ulang versi aktif atau pensiun ditolak
   `409 RATE_CARD_LOCKED` (kodenya sama untuk profil). Untuk koreksi, buat draf baru dan aktifkan. Penawaran yang
   sudah diajukan dengan profil lama akan ditolak saat disetujui (`DOCUMENT_PROFILE_CHANGED`) dan harus dibuat versi
   baru; invoice yang sudah terbit tetap mencetak profil lamanya.
4. **Rate card** (`/clients/settings`): minimal satu paket (`PACKAGE`, `PER_PACKAGE`) dengan durasi dasar dan jatah
   revisi; add-on (`ADDON`) `PER_ITEM`, `PER_REVISION`, atau `PER_10_SECONDS`. 1-50 item, kode unik per versi
   (`[A-Z0-9_]`), harga rupiah bulat 1 sampai 1.000.000.000. Atur diskon maksimum (bawaan 20 %) dan DP bawaan
   (bawaan 50 %, kelipatan 5). Draf boleh diganti utuh berkali-kali; aktifkan dengan step-up. Versi aktif terkunci.
5. **[PRODUKSI]** Setiap aktivasi profil dokumen diaudit (`client.document_profile.activated`). Finance memeriksa
   rekening yang tercetak setiap kali ada aktivasi baru; aktivasi yang tidak diharapkan diperlakukan sebagai
   insiden (akun Owner mungkin diambil alih; `INCIDENT_RESPONSE.md`).

## 2. Penawaran: susun, ajukan, setujui, kirim manual, jawaban klien

1. **Klien** (`/clients`, Sales/CS dengan `clients.edit`): nama tampilan wajib; kontak, telepon, email, alamat,
   NPWP opsional. Teks dengan karakter tak terlihat atau bidi ditolak, tidak dirapikan diam-diam.
2. **Susun** (`clients.quotes.edit`): pilih item rate card aktif lewat kodenya dan kuantitas (1-100); harga
   disalin sistem. Jatah revisi per video 0-10, diskon 0 sampai batas rate card, DP kelipatan 5, berlaku sampai
   (bawaan +14 hari, paling lama +365), tenggat. Total tampil setelah disimpan; yang tampil adalah hitungan
   backend.
3. **Ajukan** (`submit`): memberi nomor `PNW/YYYY/NNNN` (sekali) dan mengikat profil dokumen aktif. Bila rate card
   draf sudah pensiun: `RATE_CARD_INACTIVE`; simpan ulang draf (harga dihitung ulang dari rate card aktif) lalu
   ajukan lagi.
4. **Setujui** (Owner, `clients.quotes.approve`, step-up): dialog menampilkan baris, total, DP, dan rekening yang
   akan tercetak. Periksa rekening. Persetujuan mengirim `payload_hash` yang dilihat; bila isi berubah sejak itu:
   `QUOTE_CHANGED`, muat ulang dan periksa lagi. PDF dibuat sekali saat disetujui (`GET /client-quotes/{id}/pdf`);
   lingkup yang terlalu panjang untuk 10 halaman ditolak `DOCUMENT_TOO_LONG`, persingkat lalu buat versi baru.
   Owner juga bisa menolak dengan alasan (step-up).
5. **Kirim manual:** unduh PDF, kirim lewat WhatsApp/email/cara lain dari perangkat Anda sendiri. Aplikasi tidak
   mengirim apa pun. Lalu tandai **terkirim** (`mark-sent`) dengan saluran (`WHATSAPP`/`EMAIL`/`LAINNYA`) dan tanggal
   (bawaan hari ini, tidak boleh di masa depan).
6. **Jawaban klien:** catat **diterima** (`accept`, dengan tanggal, saluran, catatan, dan opsional tangkapan layar
   persetujuan sebagai bukti `ACCEPTANCE_PROOF`) atau **ditolak** (`decline`). Hanya versi `SENT` yang berlaku dan
   belum kedaluwarsa. Menerima penawaran dasar langsung membuat proyek klien `PNW-YYYY-NNNN` dengan video
   `...-V01` dst.
7. **Perubahan setelah diajukan** = versi baru (`POST /client-quotes/{id}/versions`), bisa dari `PENDING_APPROVAL`,
   `APPROVED`, `SENT`, `REJECTED`, atau `DECLINED`. Versi baru harus disetujui lagi.
8. **Kedaluwarsa:** penawaran terbuka yang lewat `valid_until` (tanggal Jakarta) tampil `EXPIRED`; tidak bisa
   disetujui, dikirim, atau diterima (`QUOTE_EXPIRED`). Buat versi baru dengan tanggal berlaku baru. Tanggal jawaban
   tidak bisa dimundurkan untuk menghidupkannya.
9. **Penawaran tambahan** (`ADDITIONAL`) untuk proyek `OPEN`: revisi tambahan (`PER_REVISION`, wajib menunjuk satu
   video; jatah bertambah setelah klien menerima), video tambahan, atau item lain. Tanpa DP; satu invoice
   `ADDITIONAL` yang harus lunas sebelum file final.

## 3. Proyek klien, produksi, dan revisi

- Papan `/clients/projects`: kolom tahap diturunkan dari uang, status studio, dan link yang sudah ditebus
  (`MENUNGGU_DP`, `SIAP_PRODUKSI`, `PRODUKSI`, `REVIEW`, `DISETUJUI`, `MENUNGGU_PELUNASAN`, `SIAP_KIRIM`, `TERKIRIM`,
  `SELESAI`, `DIBATALKAN`). Tidak ada tahap yang diisi tangan; yang disimpan hanya `OPEN`/`COMPLETED`/`CANCELLED`.
- **Mulai produksi** (Creative Operator unit Client Services: `creative.edit` + `clients.summary.read`): buat proyek
  studio baru dari video (brief draf dari judul video dan lingkup penawaran) atau tautkan proyek studio yang belum
  tertaut. Ditolak `DP_NOT_PAID` sampai invoice DP lunas terverifikasi (atau DP 0 %), kecuali override Owner.
- **Revisi:** pada proyek studio yang tertaut, setiap "Minta perubahan" dan buka ulang menanyakan **"Permintaan
  klien?"**. Jawab jujur: hanya putaran permintaan klien yang dihitung terhadap jatah; putaran internal tidak
  dibatasi tetapi terlihat di proyek klien. Melebihi jatah: `REVISION_ALLOWANCE_EXCEEDED` ("used X of Y"). Jalan
  keluarnya penawaran tambahan revisi (klien membayar) atau override Owner (satu putaran).
- **Milestone** (`clients.edit`): paling banyak 50 per proyek (`TOO_MANY_MILESTONES`), judul <= 120 karakter.
- **Tutup proyek** (`complete`, `clients.edit`): hanya bila setiap video `DISETUJUI`/`TERKIRIM` dan semua tagihan
  lunas (`PROJECT_NOT_FINISHED`). Proyek `COMPLETED` tetap bisa mengirim file final.

## 4. Invoice

- Terbitkan dari halaman proyek (`clients.invoices.issue`): `DP` dan `FINAL` dari penawaran dasar, `ADDITIONAL` dari
  penawaran tambahan. Jumlah tidak diketik. DP jatuh tempo pada tanggal terbit; FINAL dan ADDITIONAL bawaan +7 hari
  (0-30). UI menyarankan FINAL saat video pertama masuk `REVIEW`; boleh terbit kapan saja setelah penawaran
  diterima. DP 100 % berarti FINAL bernilai nol (`NOTHING_TO_INVOICE`); DP 0 % berarti tidak ada invoice DP.
- Nomor `INV/YYYY/NNNN` saat terbit, PDF sekali dengan profil dokumen aktif saat itu
  (`GET /client-invoices/{id}/pdf`). Kirim manual seperti penawaran.
- **Void** (Finance/Owner, `clients.invoices.void`, alasan + step-up): hanya invoice `ISSUED` tanpa pembayaran yang
  menunggu atau terverifikasi (`INVOICE_HAS_PAYMENTS`; tolak atau batalkan pembayarannya dulu). Nomornya tetap
  terpakai; terbitkan pengganti (nomor baru). PDF invoice `VOID` masih bisa diunduh dan **tidak** bertanda VOID:
  periksa status sebelum mengirim ulang PDF ke klien.

## 5. Memverifikasi pembayaran terhadap mutasi bank

Dasar lunas adalah **mutasi rekening**, bukan bukti transfer. Bukti transfer hanya petunjuk dan bisa dipalsukan.

1. **Catat** (`clients.payments.record`; Sales/CS, Finance, Owner): invoice, `cash_amount` (uang yang masuk),
   `withholding_amount` (PPh 23 yang dipotong, bila ada), tanggal terima (tidak di masa depan), metode
   (`BANK_TRANSFER`/`CASH`/`LAINNYA`), catatan, dan opsional file bukti transfer yang Anda unggah sendiri. Jumlah
   uang + potongan harus > 0 dan tidak melebihi sisa tagihan (`OVERPAYMENT`). Status: `PENDING_VERIFICATION`.
2. **Verifikasi** (`clients.payments.verify`, Finance/Owner, **bukan pencatatnya**; Owner global dikecualikan dan
   tercatat `own_request`). Di `/clients/payments`:
   1. Buka mutasi rekening yang tercetak di invoice (bukan rekening dari pesan klien).
   2. Cocokkan jumlah `cash_amount`, tanggal, dan nama pengirim. Untuk tunai: buku kas.
   3. Isi referensi mutasi persis seperti di mutasi (1-100 karakter). Untuk entri yang hanya berisi potongan,
      isi nomor bukti potong (panduan; API menerima referensi apa pun).
   4. Step-up, lalu verifikasi. Kwitansi terbit otomatis bila `cash_amount > 0` (bagian 7).
3. **`DUPLICATE_BANK_REFERENCE`** (detail: nomor invoice lain): referensi itu sudah dipakai pembayaran terverifikasi
   lain di unit (tanpa beda huruf besar dan spasi). Bila memang transfer yang sama tercatat dua kali, **tolak**
   entri baru. Hanya bila satu transfer sah membayar dua invoice (atau bank memakai referensi yang sama), centang
   "bukan duplikat" (`acknowledge_duplicate_reference`). Ingat: referensi yang diketik berbeda tidak terdeteksi.
4. **Tolak** (`reject`): pemegang verify, alasan, step-up. Pencatat boleh menolak entrinya sendiri. Entri ditolak
   tidak dihitung.
5. **Koreksi setelah verifikasi:** tidak ada edit. Orang lain dari pemverifikasinya membatalkan (`reverse`) dengan
   alasan dan step-up; kwitansinya menjadi `VOID`. Lalu catat ulang yang benar. Pada proyek batal, reversal ditolak
   `REFUND_EXCEEDS_PAID` bila refund yang sudah diminta akan melebihi uang yang tersisa: tolak/batalkan refund itu
   dulu.
6. Bukti yang masih dipindai atau terinfeksi tidak menahan verifikasi; UI tetap menampilkan statusnya. Jangan buka
   bukti yang `INFECTED` (memang tidak bisa diunduh).

## 6. PPh 23 dan bukti potong yang menyusul

- Klien yang memotong PPh 23 mentransfer lebih sedikit. Catat `cash_amount` = uang yang masuk dan
  `withholding_amount` = potongan sesuai bukti potong (atau keterangan klien). Uang + potongan melunasi invoice.
- Dialog verifikasi menampilkan acuan 2 % dan 4 % dari jumlah yang dilunasi. Selisih > Rp 1 hanya **peringatan**,
  bukan penolakan: yang menentukan adalah bukti potong. [Kemungkinan Besar] 2 % bila penerima ber-NPWP, 4 % bila
  tidak; pemegang Surat Keterangan PP 55/2022 bisa tidak dipotong. Bukan nasihat pajak: tanyakan konsultan pajak
  untuk kasus yang ragu.
- **Bukti potong menyusul:** entri dengan potongan tanpa nomor tetap bisa diverifikasi. Daftar "bukti potong belum
  diterima" ada di `/clients/payments` (API `GET /client-payments?withholding_ref_missing=true`) dan kartu dasbor.
  Saat bukti potong datang, Finance menambahkan nomornya (dan file, diunggah orang yang sama) **sekali**
  (`withholding-ref`). Nomor yang sudah ada tidak bisa diganti (`WITHHOLDING_REF_SET`): bila salah, batalkan
  pembayaran itu (bagian 5.5) dan catat ulang.
- **Entri potongan saja:** bila uang sudah tercatat dan potongan baru diketahui kemudian, catat entri baru dengan
  `cash_amount = 0` dan `withholding_amount` = potongan; entri ini tidak menghasilkan kwitansi.
- Kwitansi tidak dicetak ulang saat nomor bukti potong menyusul; nomor itu ada di data pembayaran.
- Laporan uang masuk memisahkan potongan dengan dan tanpa nomor bukti potong. Potongan bukan uang dan tidak masuk
  neto.

## 7. Kwitansi dan e-meterai

- Terbit otomatis saat verifikasi bila `cash_amount > 0`: nomor `KWT/YYYY/NNNN`, isi dari profil dokumen invoice-nya,
  jumlah dalam angka dan terbilang, nomor invoice, PPh 23 dan nomor bukti potong bila ada. PDF:
  `GET /client-receipts/{id}/pdf`.
- Bila uang diterima **lebih dari** Rp 5.000.000, PDF memuat kotak "e-meterai". [Kemungkinan Besar] Bea meterai
  Rp 10.000 (UU 10/2020). Pembubuhan e-meterai dilakukan staf **di luar aplikasi** pada PDF yang diunduh, lalu
  dikirim ke klien. Aplikasi tidak menyimpan file yang sudah bermeterai; simpan arsipnya sesuai kebijakan Finance.
- Pembayaran yang dibatalkan membuat kwitansinya `VOID` (nomor tetap terpakai); pembayaran pengganti mendapat
  kwitansi baru. PDF kwitansi `VOID` tidak bertanda VOID: periksa status sebelum mengirim ulang.

## 8. Pengiriman file final dan preview

- **Preview 720p** bertanda "PREVIEW" dibuat otomatis untuk setiap versi render proyek studio yang tertaut (dan saat
  menautkan proyek yang sudah punya versi). Sales/CS, Creative Operator, dan Owner (`clients.previews.download`)
  mengunduhnya di halaman proyek klien sebagai `<kode video>-PREVIEW-v<n>.mp4` dan mengirimnya manual. Setiap unduhan
  diaudit dan memakai kuota URL per jam (429 bila habis; tunggu jam berikutnya).
- **File final** (link pengiriman atau `DOWNLOAD` versi studio) hanya setelah **semua** tagihan lunas: DP, FINAL
  (kecuali nol), dan setiap penawaran tambahan yang diterima. Sebelum itu: `PAYMENT_REQUIRED`. Owner boleh mengunduh
  (diaudit); orang lain butuh override `DELIVER_BEFORE_PAYMENT` (bagian 9).
- Proyek studio di unit Client Services yang tidak tertaut ke video klien tidak bisa membuat link
  (`CLIENT_PROJECT_REQUIRED`) dan hanya Owner yang bisa mengunduh versinya. Tautkan dulu ke video klien.
- Link yang dibuat lalu kehilangan syaratnya (pembayaran dibatalkan) berhenti bekerja saat ditebus, dengan 404 yang
  sama seperti penolakan lain; link override tetap bekerja kecuali proyek dibatalkan.
- `PLAY` di studio (review internal) tetap terbuka bagi pemegang `creative.read`; jangan merekam layar atau
  meneruskan URL putar ke klien.

## 9. Override Owner

- Owner (`clients.overrides.grant`), step-up, alasan 1-500 karakter, satu video proyek `OPEN`:
  - `START_PRODUCTION_BEFORE_DP`: satu kali mulai produksi sebelum DP;
  - `REVISION_BEYOND_ALLOWANCE`: satu putaran revisi klien di luar jatah;
  - `DELIVER_BEFORE_PAYMENT`: satu link pengiriman sebelum lunas; selama belum dipakai link, pemegangnya juga boleh
    mengunduh resolusi penuh video itu (setiap unduhan diaudit).
- Alasan terlihat oleh semua yang bisa membuka proyek klien (`clients.summary.read`), tetapi tidak masuk audit.
  Tulis alasan bisnis, bukan data pribadi.
- Override tidak kedaluwarsa; override pengiriman yang hanya dipakai untuk unduhan tetap terbuka sampai ada link yang
  memakainya. Beri override hanya saat dibutuhkan.

## 10. Pembatalan dan refund

1. **Batalkan proyek** (Owner, `clients.projects.cancel`, alasan + step-up). Ditolak `PAYMENT_PENDING` selama ada
   pembayaran `PENDING_VERIFICATION`: Finance memverifikasi atau menolaknya dulu.
2. Hasilnya dalam satu transaksi: invoice tanpa pembayaran terverifikasi `VOID` ("proyek dibatalkan"); invoice
   terbayar sebagian `CLOSED` (tidak lagi ditagih); invoice lunas tetap `ISSUED`; link pengiriman aktif dicabut
   (`PROJECT_CANCELLED`); proyek `CANCELLED` permanen. Proyek studio tetap ada, tetapi tidak bisa membuat link atau
   unduhan penuh lagi; putaran revisi klien ditolak.
3. Uang yang masih datang setelah pembatalan tetap dicatat dan diverifikasi pada invoice `CLOSED` (sampai jumlah
   invoice), agar bisa direfund.
4. **Refund** (hanya proyek `CANCELLED`):
   1. Finance meminta (`clients.refunds.request`): jumlah dan alasan. Batasnya uang terverifikasi dikurangi refund
      yang masih hidup (`REFUND_EXCEEDS_PAID`, detail `refundable`). PPh 23 yang dipotong klien tidak direfund.
   2. Owner menyetujui atau menolak (`clients.refunds.approve`, step-up) **sebelum** uang ditransfer. Peminta tidak
      memutuskan refund-nya sendiri (Owner global tercatat `own_request`).
   3. Transfer dilakukan manual di luar aplikasi, **hanya setelah** status `APPROVED`.
   4. Finance mencatat selesai (`complete`): tanggal bayar (tidak di masa depan, tidak sebelum persetujuan) dan
      referensi bank. Bila tidak jadi ditransfer: batalkan (`cancel`) dengan alasan.
5. Syarat "DP tidak dapat dikembalikan setelah produksi dimulai" mengikat klien, bukan Owner: Owner tetap bisa
   memutuskan refund di langkah 2.

## 11. Preview gagal

Gejala: video di proyek klien menampilkan preview `FAILED`, atau tidak ada preview setelah render selesai.

```bash
docker compose logs -f media-worker | grep -E 'media_preview|media_readiness_changed'
PGPASSWORD="$(cat .secrets/postgres_password)" docker compose exec -T -e PGPASSWORD postgres psql -U postgres -d kbt \
  -c "SELECT id, status, error_code, created_at, updated_at FROM app.client_video_previews ORDER BY created_at DESC LIMIT 20;"
```

| Kode | Arti | Tindakan |
|---|---|---|
| `PREVIEW_UNAVAILABLE`, `PREVIEW_ERROR` | job mati setelah percobaan habis: gangguan sementara yang tidak pulih (sandbox, spool, storage) atau galat tak terduga | perbaiki sandbox/spool (`MEDIA_OPERATIONS.md` bagian 2-5), lalu minta ulang |
| `PREVIEW_SOURCE_INVALID` | versi bukan render `CLEAN` dengan file, durasi, dan profil | periksa versi di studio; render ulang bila perlu |
| `PREVIEW_SOURCE_MISSING` | file versi hilang dari storage | insiden storage (`BACKUP_RESTORE.md`); jangan minta ulang sebelum file kembali |
| `PREVIEW_SOURCE_INTEGRITY_FAILED` | ukuran/SHA-256 file versi berbeda dari yang tercatat | **insiden**: file tersimpan berubah (`INCIDENT_RESPONSE.md`); jangan minta ulang |
| `PREVIEW_SOURCE_MISMATCH` | versi tidak berukuran profilnya atau berotasi | tidak terjadi untuk render normal; laporkan sebagai bug |
| `PREVIEW_DURATION_MISMATCH`, `SANDBOX_RESULT_INVALID` | hasil sandbox tidak sesuai job (durasi, codec, ukuran) | minta ulang sekali; bila berulang, periksa image sandbox (`MEDIA_OPERATIONS.md` bagian 10) |
| `PREVIEW_OUTPUT_INFECTED`, `PREVIEW_OUTPUT_UNSCANNABLE` | clamd menandai atau tidak bisa memindai output | **insiden** bila terinfeksi; periksa signature clamd (`MEDIA_OPERATIONS.md` bagian 6) |

- **Minta ulang:** pemegang `creative.edit` di halaman proyek klien (API
  `POST /client-projects/{id}/videos/{video_id}/previews/retry` dengan `asset_version_id`, 202). Preview `FAILED`
  bersifat final; permintaan ulang membuat baris baru. `PREVIEW_EXISTS` berarti sudah ada preview `QUEUED`/`READY`
  untuk versi itu.
- Preview `QUEUED` yang tidak akan dikerjakan job mana pun digagalkan otomatis oleh reclaim worker (log
  `media_preview_stranded`).

## 12. Job `SCAN_DOCUMENT` macet

Gejala: bukti tetap `SCANNING` lebih dari beberapa menit. Bukti tidak menahan verifikasi pembayaran (bagian 5.6),
jadi ini tidak menghentikan uang masuk; yang tertunda hanya unduhan bukti.

1. Periksa kesiapan: `docker compose logs media-worker | grep media_readiness_changed`. Worker mengklaim
   `SCAN_DOCUMENT` selama clamd menjawab, walaupun sandbox atau spool tidak siap (kesiapan `SCAN_ONLY`). Bila clamd
   mati, tidak ada bukti yang diklaim: `docker compose ps clamav`, tunggu signature termuat atau restart
   (`MEDIA_OPERATIONS.md` bagian 4 dan 6).
2. Lihat antrean:

   ```bash
   PGPASSWORD="$(cat .secrets/postgres_password)" docker compose exec -T -e PGPASSWORD postgres psql -U postgres -d kbt \
     -c "SELECT kind, status, attempts, last_error_code, run_after FROM app.media_jobs WHERE kind = 'SCAN_DOCUMENT' ORDER BY created_at DESC LIMIT 20;"
   ```

3. Setelah clamd pulih, job berjalan sendiri. Job yang habis percobaannya membuat bukti `REJECTED` (kode di audit
   `client.document.scanned`: `SCAN_UNAVAILABLE` atau `SCAN_ERROR`); bukti yang tertinggal tanpa job ditolak oleh
   reclaim (log `media_document_stranded`).
4. Bukti `REJECTED` (termasuk `SCAN_LIMIT_EXCEEDED`, `SCAN_SOURCE_MISSING`, `SCAN_SOURCE_INTEGRITY_FAILED`) tidak
   pernah diserahkan. Minta pengunggah mengunggah ulang (file baru); pembayaran yang sudah tercatat tidak bisa
   diganti buktinya, jadi lampirkan bukti baru pada pencatatan berikutnya atau simpan di catatan Finance.
5. Bukti `INFECTED` tidak disimpan di mana pun. Hubungi pengirimnya lewat saluran lain dan perlakukan sebagai insiden
   bila berasal dari klien (`INCIDENT_RESPONSE.md`).

## 13. Tautan task ke klien dan draf agent

- **Tautkan** (halaman task, panel "Klien"; butuh `clients.edit` + `tasks.update`): ke klien `ACTIVE`
  (`PUT /client-task-links/{task_id}`) atau ke proyek klien `OPEN`. Satu task satu tautan; tautan lain ditolak
  `TASK_ALREADY_LINKED` (lepas dulu). Klien yang diarsipkan: `CLIENT_ARCHIVED`.
- **Draf agent** (`AGENT_OPERATIONS.md`): agent `orchestrator` hanya ditawari `draft_client_intake` dan
  `draft_client_message` bila task ada di unit Client Services, tertaut ke klien, dan peminta memegang
  `clients.edit`. Agent tidak pernah mengirim pesan, membuat penawaran, atau menyentuh uang. Model hanya melihat nama
  tampilan klien, data proyek, dan kode/nama paket; tidak ada kontak atau angka uang.
- **Isi placeholder** dan **Salin teks** (panel "Draf untuk klien"): pilih subjek (penawaran, invoice, atau video),
  lalu backend mengisi `{{nama_klien}}`, `{{nomor_invoice}}`, `{{sisa_tagihan}}`, dan lainnya **sesuai izin Anda**;
  placeholder yang tidak boleh Anda lihat tetap tertulis dan disebut belum terisi. Teks yang berisi karakter
  tersembunyi tidak disalin. Kirim pesannya sendiri dari perangkat Anda.
- Run gagal `PLAN_REJECTED_BY_POLICY` dengan `invalid_arguments:<KODE>` (`MONEY_IN_TEXT`, `UNKNOWN_PLACEHOLDER`,
  `INVISIBLE_CHARACTER`, `EMPTY`, `TOO_LONG`, `DUPLICATE_PACKAGE`, `INVALID_PACKAGE_CODE`, `TOO_MANY`): model menulis
  angka uang, placeholder di luar daftar, atau karakter tersembunyi. Tidak ada yang tertulis; jalankan ulang, atau
  tulis sendiri. `MONEY_IN_TEXT` sengaja ketat: anggaran yang disebut klien tidak bisa dikutip, dan di pesan setiap
  deret 4 angka atau lebih (jumlah, rekening, telepon, tahun), nomor `PNW`/`INV`/`KWT`, dan tanggal ditolak; itu
  semua diisi lewat placeholder. Angka kecil (versi 2, 3 hari, jam 15.00) dan persen boleh.
- Penolakan `business_rule:<kode>`: `not_a_client_task` / `no_linked_client` (task bukan Client Services, peminta
  tanpa `clients.edit`, atau belum tertaut), `no_linked_project` (pengingat invoice, kabar proyek, atau pengantar
  preview butuh tautan ke proyek), `unknown_package` (paket tidak ada di rate card aktif), `client_services_task`
  (`send_client_message` tidak berlaku di Client Services), `client_link_changed` / `no_client_link` (tautan task
  berubah atau dilepas di antara rencana dan eksekusi: jalankan ulang).

## 14. Laporan dan dasbor

- `/clients/reports` (`clients.reports.read`: Finance, Owner): piutang (umur `NOT_DUE`, `D1_30`, `D31_60`, `D61_90`,
  `D90_PLUS` dari jatuh tempo, tanggal Jakarta), uang masuk/keluar per bulan (paling banyak 36 bulan), dan pipeline
  penawaran. `as_of` piutang tidak boleh sebelum hari ini (`BEFORE_TODAY`): saldo adalah saldo sekarang, tidak ada
  piutang historis. Invoice `VOID` dan `CLOSED` bukan piutang.
- Ekspor `?format=csv`: UTF-8 dengan BOM, setiap sel dikutip, sel teks berawalan formula diberi `'`. Diaudit
  `client.report.exported` tanpa isi. File berisi data klien: jangan dibagikan di luar Finance/Owner.
- Kartu dasbor kantor: penawaran menunggu persetujuan, pembayaran menunggu verifikasi, refund menunggu persetujuan,
  bukti potong belum diterima, piutang lewat jatuh tempo, milestone lewat tenggat; masing-masing hanya tampil bagi
  pemegang izin yang menindaklanjutinya.

## 15. Retensi dan pembersihan

- Penawaran, invoice, pembayaran, kwitansi, refund, bukti, dan PDF tidak dihapus; trigger database menolak
  perubahan jumlah dan riwayat status. Koreksi selalu lewat status (`VOID`, `REVERSED`, `CLOSED`, versi baru).
- **[PRODUKSI]** Masa simpan final masih keputusan terbuka pemilik produk (ADR-019): [Kemungkinan Besar] 10 tahun
  (UU KUP Pasal 28 ayat 11) untuk dokumen pembukuan. Anonimisasi kontak klien atas permintaan belum dibangun.
- Unggahan bukti yang tidak pernah ditautkan ke pembayaran tetap di PostgreSQL (tidak ada purge; dibatasi kuota
  per orang per jam). **[PRODUKSI]** Tetapkan kebijakan pembersihan sebelum volume tumbuh.
- Preview disimpan selama versinya ada; tidak ada job pembersihan preview.
- Backup database dan storage berisi data pribadi klien dan dokumen keuangan (`BACKUP_RESTORE.md`).

## 16. Kode error

Error validasi selalu `400 VALIDATION_FAILED` dengan field dan kode per field. Kode umum: `401 STEP_UP_REQUIRED`
(ulang MFA lalu ulangi aksi), `403 PERMISSION_DENIED` (diaudit; minta peran yang tepat), `404 NOT_FOUND` (tidak ada,
atau milik unit lain), `409 IDEMPOTENCY_KEY_REUSED` (kunci yang sama untuk isi lain: buka ulang dialog),
`409 VERSION_CONFLICT` (data diubah orang lain: muat ulang), `409 NOT_A_CLIENT_UNIT` (unit bukan
`CLIENT_SERVICES`), `413 PAYLOAD_TOO_LARGE` (bukti > 5 MiB), `415 UNSUPPORTED_MEDIA_TYPE` (bukan JPEG/PNG/PDF atau
berisi markup), `429 RATE_LIMITED` (kuota unggah bukti atau URL per jam habis), `503 SERVICE_UNAVAILABLE` (Redis
untuk kuota tidak tersedia; gagal tertutup).

**Penawaran dan pengaturan**

| Kode | Arti | Tindakan |
|---|---|---|
| `409 QUOTE_CHANGED` | isi yang dihitung ulang berbeda dari `payload_hash` yang dilihat penyetuju atau yang disimpan saat pengajuan | muat ulang, periksa baris dan rekening, setujui lagi |
| `409 QUOTE_EXPIRED` | tanggal Jakarta melewati `valid_until`; tidak bisa disetujui, dikirim, atau diterima | Sales membuat versi baru; Owner boleh menolak versi lama |
| `409 INVALID_QUOTE_TRANSITION` | langkah status tidak sah (mis. menerima yang belum `SENT`, versi baru dari `ACCEPTED`/`WITHDRAWN`) | muat ulang dan lihat status sekarang |
| `409 SELF_APPROVAL` | orang yang sama mengajukan dan memutuskan (penawaran, verifikasi, reversal, refund) | minta orang lain yang memegang izinnya; Owner global dikecualikan |
| `409 DISCOUNT_ABOVE_POLICY` | diskon melebihi batas rate card | turunkan diskon, atau Owner menerbitkan rate card baru |
| `409 RATE_CARD_INACTIVE` | rate card draf sudah pensiun, atau unit tanpa rate card aktif | simpan ulang draf (dihargai ulang), atau Owner mengaktifkan rate card |
| `409 DOCUMENT_PROFILE_CHANGED` | profil dokumen (rekening) yang aktif bukan yang terikat saat pengajuan | Owner menolak, Sales membuat versi baru |
| `409 DOCUMENT_PROFILE_MISSING` | tidak ada profil dokumen aktif | Owner mengaktifkan profil (bagian 1) |
| `409 DOCUMENT_TOO_LONG` | PDF melebihi 10 halaman | persingkat lingkup/pengecualian/catatan, buat versi baru |
| `409 RATE_CARD_LOCKED` | rate card atau profil dokumen yang aktif/pensiun tidak bisa diubah | buat draf baru |
| `409 CLIENT_ARCHIVED` | klien diarsipkan: tidak ada penawaran atau tautan task baru | pakai klien aktif |
| `409 PROOF_NOT_CLEAN` | bukti `INFECTED` atau `REJECTED`; untuk unduhan: bukti belum `CLEAN` | unggah bukti lain; tunggu pindai selesai |
| `409 TOO_MANY_VIDEOS` | proyek akan melebihi 99 video | pecah menjadi proyek lain |

**Proyek, gerbang, dan preview**

| Kode | Arti | Tindakan |
|---|---|---|
| `409 DP_NOT_PAID` | produksi sebelum DP lunas terverifikasi | verifikasi DP, atau override Owner |
| `409 REVISION_ALLOWANCE_EXCEEDED` | putaran klien melebihi jatah ("used X of Y") | penawaran tambahan revisi, atau override Owner |
| `400 client_requested` `required` | proyek studio tertaut butuh jawaban "Permintaan klien?" | jawab pertanyaannya |
| `409 PAYMENT_REQUIRED` | file final (link/unduhan) sebelum semua tagihan lunas | selesaikan pembayaran, atau override Owner |
| `409 CLIENT_PROJECT_REQUIRED` | proyek studio Client Services tidak tertaut ke video klien | tautkan ke video klien |
| `409 ALREADY_LINKED` | video atau proyek studio sudah tertaut | pilih proyek studio lain |
| `409 PROJECT_NOT_OPEN` | proyek `CANCELLED` (atau bukan `OPEN` untuk perubahan) | tidak ada; proyek batal permanen |
| `409 PROJECT_NOT_FINISHED` | menutup proyek sebelum semua video disetujui dan semua tagihan lunas | selesaikan dulu |
| `409 TOO_MANY_MILESTONES` | lebih dari 50 milestone | gabungkan milestone |
| `409 TASK_ALREADY_LINKED` | task sudah tertaut ke klien/proyek lain | lepas tautan lama dulu |
| `409 PREVIEW_EXISTS` | sudah ada preview `QUEUED`/`READY` untuk versi itu | tunggu atau unduh yang ada |
| `409 PREVIEW_NOT_READY` | preview belum `READY` | tunggu; bila `FAILED`, bagian 11 |
| `409 NOT_AN_UPLOAD` | Asset Library tidak menyajikan file asli output render (Phase 2) | unduh dari studio (bergerbang) |
| `404 DELIVERY_UNAVAILABLE` | link ditebus tetapi ditolak (belum lunas, dicabut, proyek batal, dll.; jawaban sama) | staf memeriksa link dan status uang di aplikasi |

**Uang**

| Kode | Arti | Tindakan |
|---|---|---|
| `409 QUOTE_NOT_ACCEPTED` | invoice dari penawaran yang belum `ACCEPTED` | catat jawaban klien dulu |
| `409 NOTHING_TO_INVOICE` | jumlah nol (FINAL saat DP 100 %, DP saat DP 0 %) | tidak perlu invoice itu |
| `409 INVOICE_EXISTS` | jenis itu sudah punya invoice yang tidak `VOID` | pakai yang ada, atau void lalu terbitkan pengganti |
| `409 INVOICE_HAS_PAYMENTS` | void invoice yang punya pembayaran menunggu atau terverifikasi | tolak/batalkan pembayarannya dulu |
| `409 INVOICE_NOT_ISSUED` | void invoice yang bukan `ISSUED` | tidak ada |
| `409 INVOICE_NOT_OPEN` | invoice `VOID` tidak menerima atau memverifikasi pembayaran | catat ke invoice pengganti |
| `409 OVERPAYMENT` | uang + potongan melebihi sisa tagihan (pembayaran terverifikasi) | periksa jumlah; tolak entri yang berlebih |
| `409 DUPLICATE_BANK_REFERENCE` | referensi sudah dipakai pembayaran terverifikasi lain (detail `invoice_numbers`) | bagian 5.3 |
| `409 PAYMENT_NOT_PENDING` | verifikasi/tolak entri yang tidak menunggu | muat ulang |
| `409 PAYMENT_NOT_VERIFIED` | membatalkan entri yang belum terverifikasi | tolak saja |
| `409 PAYMENT_NOT_OPEN` | menambah bukti potong pada entri ditolak/dibatalkan | catat ulang entrinya |
| `409 NO_WITHHOLDING` | menambah bukti potong pada entri tanpa potongan | tidak perlu |
| `409 WITHHOLDING_REF_SET` | nomor bukti potong sudah ada | bagian 6 (koreksi = batalkan dan catat ulang) |
| `409 WITHHOLDING_PROOF_SET` | file bukti potong sudah ada dan file lain dikirim | kirim nomor saja |
| `409 PAYMENT_PENDING` | pembatalan proyek selama ada pembayaran menunggu | verifikasi/tolak dulu |
| `409 PROJECT_NOT_CANCELLED` | refund untuk proyek yang tidak batal | batalkan proyek dulu (Owner) |
| `409 REFUND_EXCEEDS_PAID` | refund (atau reversal pada proyek batal) melebihi uang yang tersisa (detail `refundable`) | turunkan jumlah, atau tolak/batalkan refund lain |
| `409 REFUND_NOT_REQUESTED` | menyetujui/menolak refund yang bukan `REQUESTED` | muat ulang |
| `409 REFUND_NOT_APPROVED` | mencatat selesai/membatalkan refund yang belum `APPROVED` | tunggu persetujuan Owner |

**Laporan dan draf**

| Kode | Arti | Tindakan |
|---|---|---|
| `400 as_of` `BEFORE_TODAY` | tanggal piutang sebelum hari ini | pakai hari ini atau sesudahnya |
| `400 to` `BEFORE_FROM` / `RANGE_TOO_LONG` | rentang bulan terbalik atau lebih dari 36 bulan | perbaiki rentang |
| `409 NOT_A_MESSAGE` | mengisi placeholder pada draf intake | hanya draf pesan yang punya placeholder |
| `409 INVOICE_VOIDED` | mengisi placeholder dengan invoice `VOID` | pilih invoice pengganti |
| `409 QUOTE_NOT_APPROVED` | mengisi placeholder dengan penawaran yang versi terkininya belum disetujui Owner (draf, menunggu, ditolak, ditarik, atau versi baru) | minta persetujuan Owner dulu; panel hanya menawarkan penawaran yang disetujui |
| `409 QUOTE_EXPIRED` (isi placeholder) | penawaran yang disetujui sudah lewat tanggal berlaku | buat versi baru dengan tanggal berlaku baru dan minta persetujuan |
| `business_rule:<kode>` (run) | lihat bagian 13 | jalankan ulang setelah memperbaiki tautan |

Kode field 400 lain yang sering muncul: `in_future` (tanggal setelah hari ini Jakarta), `before_approval` (refund
dibayar sebelum disetujui), `nothing_paid` (uang + potongan nol), `not_found`/`wrong_purpose` (bukti bukan milik
pencatat atau salah jenis), `invalid_bank_account` (rekening bukan 6-20 digit), `no_package` (rate card tanpa
paket), `needs_project` (`PER_REVISION` di penawaran dasar), `no_video`/`too_many_videos` (penawaran dasar harus 1-20
video), dan kode harga `price_out_of_range`, `quantity_out_of_range`, `bad_percent`, `total_out_of_range`,
`zero_total` pada field `lines`.

## 17. Database lokal dengan migrasi `0006` lama

`0006_client_services` diubah di tempat selama Phase 4 karena belum dirilis (kolom pembatalan, trigger riwayat,
grant, dan lainnya). Database lokal yang menerapkan versi lama gagal di tengah alur (misalnya 500 saat menerima
penawaran karena kolom pembatalan tidak ada). **Hanya untuk database lokal:** downgrade menghapus semua tabel klien
beserta isinya; di lingkungan lain, backup dulu (`BACKUP_RESTORE.md`) dan jangan downgrade data uang.

```bash
docker compose run --rm --no-deps migrate alembic downgrade 0005_stock_video
docker compose run --rm --no-deps migrate     # alembic upgrade head
```

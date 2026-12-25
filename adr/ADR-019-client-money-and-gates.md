# ADR-019 - Uang dan gerbang klien: invoice, PPh 23, kwitansi, file final, pembatalan, refund, retensi

- Status: Accepted (Phase 4)
- Date: 2026-12-21
- Terkait: `docs/phase-4/DESIGN.md` bagian 5.5-5.10, 5.12, 5.13, 6, 13, 14 dan 18 (#9-#19); IMPLEMENTATION_PLAN
  Task 7, 8, 11, 12 dan 13; `backend/app/domains/clients/` (`invoices.py`, `money.py`, `payments.py`, `receipts.py`,
  `proofs.py`, `gates.py`, `overrides.py`, `video_service.py`, `cancellation.py`, `refunds.py`);
  `backend/app/domains/media/documents.py` (job `SCAN_DOCUMENT`); ADR-012, ADR-015 (penolakan delivery 404),
  ADR-017 (posting oleh orang lain), ADR-018, ADR-020.

## Context

Setelah penawaran diterima (ADR-018), uang mulai bergerak: DP sebelum produksi, pelunasan sebelum file final,
kadang potongan PPh 23 oleh klien, kadang pembatalan dan pengembalian uang. Usaha ini non-PKP dan volumenya kecil
(1-5 klien per bulan), tetapi setiap kesalahan langsung menjadi uang hilang: bukti transfer palsu, pembayaran yang
dihitung dua kali, file final terkirim sebelum lunas, atau refund yang keluar tanpa keputusan Owner. CLAUDE.md
mewajibkan angka dari layanan pasti (aturan 5), persetujuan manusia sebelum refund atau pembayaran (aturan 4), dan
fail closed bila status tidak pasti (aturan 12). Aplikasi tidak terhubung ke bank: kebenaran ada di mutasi rekening
yang dibaca manusia.

## Decision

1. **Invoice dihitung, diberi nomor, dan tidak diedit.**
   - Jenis `DP`, `FINAL`, `ADDITIONAL`. Pemegang `clients.invoices.issue` (Sales/CS, Finance, Owner) menerbitkan dari
     penawaran `ACCEPTED` milik proyek `OPEN`. Jumlahnya `dp_amount`, `final_amount`, atau `total` versi yang
     diterima, tidak pernah diketik. Penolakan: `QUOTE_NOT_ACCEPTED`, `PROJECT_NOT_OPEN`, `NOTHING_TO_INVOICE`
     (jumlah nol, misalnya FINAL saat DP 100 %), `INVOICE_EXISTS` (jenis itu sudah punya invoice yang tidak `VOID`).
   - Nomor `INV/YYYY/NNNN` saat terbit (`numbering.py`, ADR-018). Jatuh tempo: DP pada tanggal terbit; FINAL dan
     ADDITIONAL `due_in_days` setelah terbit (bawaan 7, 0-30). `Idempotency-Key` membuat retry mengembalikan
     invoice yang sama tanpa nomor baru.
   - PDF dibuat sekali dengan profil dokumen yang **aktif saat terbit** (id-nya disimpan di invoice;
     `DOCUMENT_PROFILE_MISSING` bila tidak ada) dan disajikan lewat `GET /client-invoices/{id}/pdf`.
   - Status yang disimpan hanya `ISSUED`/`VOID`/`CLOSED`. Status bayar (`UNPAID`, `PARTIALLY_PAID`, `PAID`),
     `paid_amount`, dan `outstanding` dihitung SQL dari pembayaran `VERIFIED` (uang + potongan). Hanya `ISSUED` yang
     dihitung sebagai tagihan.
   - Void oleh pemegang `clients.invoices.void` (Finance, Owner): hanya `ISSUED` (`INVOICE_NOT_ISSUED`), tanpa
     pembayaran `PENDING_VERIFICATION` atau `VERIFIED` (`INVOICE_HAS_PAYMENTS`), dengan alasan (<= 500 karakter)
     dan step-up. Nomornya tetap terpakai; pengganti mendapat nomor baru. Audit `client.invoice.voided` tanpa alasan.
   - Jumlah uang di invoice, pembayaran, kwitansi, refund, dan versi penawaran tidak bisa diubah oleh role mana pun,
     termasuk superuser (trigger `guard_client_*`; tes `test_amounts_never_change_for_any_role`).

2. **Status uang proyek dari satu query (`money.py`).** `dp_paid` = DP 0 atau invoice DP lunas. `all_paid` =
   `dp_paid` dan setiap invoice `ISSUED` lunas dan FINAL sudah terbit (kecuali `final_amount = 0`) dan setiap
   penawaran tambahan `ACCEPTED` punya invoice yang lunas. Status yang hilang (RLS, data tak terbaca) menolak, tidak
   menebak.

3. **Pembayaran: PPh 23 dicatat, tidak dihitung.**
   - Pemegang `clients.payments.record` (Sales/CS, Finance, Owner) mencatat satu entri untuk satu invoice `ISSUED`
     atau `CLOSED`, dengan `Idempotency-Key`, berstatus `PENDING_VERIFICATION`. `cash_amount` (uang diterima) dan
     `withholding_amount` (PPh 23 yang dipotong klien) disimpan terpisah; jumlahnya (`applied`) harus > 0
     (`nothing_paid`) dan tidak melebihi sisa tagihan menurut pembayaran `VERIFIED` (`409 OVERPAYMENT`).
     `received_on` tidak boleh setelah hari ini di Jakarta (`in_future`).
   - Angka acuan: 2 % dan 4 % dari `applied`, dibulatkan half-up (`withholding_reference`). `matches` bernilai
     benar bila potongan berselisih <= Rp 1 dari salah satunya, `null` bila tidak ada potongan. Selisih hanya
     peringatan, tidak pernah penolakan: bukti potong klien yang menentukan. [Kemungkinan Besar] Tarifnya 2 % bagi
     penerima ber-NPWP dan 4 % tanpa NPWP, dan pemegang Surat Keterangan PP 55/2022 bisa tidak dipotong. Ini bukan
     nasihat pajak.
   - Nomor bukti potong boleh menyusul. Finance (pemegang `clients.payments.verify`) menambahkannya sekali lewat
     `POST /client-payments/{id}/withholding-ref` (`WITHHOLDING_REF_SET` bila sudah ada; `NO_WITHHOLDING` bila tidak
     ada potongan; `PAYMENT_NOT_OPEN` untuk entri ditolak/dibatalkan; `WITHHOLDING_PROOF_SET` bila file sudah ada
     dan file lain dikirim). Daftar "bukti potong belum diterima": `GET /client-payments?withholding_ref_missing=true`
     dan kartu dasbor.

4. **Bukti: unggah, pindai, tidak pernah dirender.**
   - `POST /client-document-files` menerima byte mentah (`application/octet-stream`, <= 5 MiB, `PROOF_MAX_BYTES`).
     Hanya JPEG, PNG, atau PDF yang dikenali dari magic bytes; markup HTML/SVG di awal file ditolak 415. Kuota per
     orang per jam (`CLIENT_PROOF_UPLOADS_PER_USER_PER_HOUR`, bawaan 60; 429, atau 503 tanpa Redis; replay gratis).
   - API tidak berada di jaringan storage (ADR-012): byte menunggu di `client_document_uploads` (PostgreSQL, RLS)
     sampai job `SCAN_DOCUMENT` di media worker (clamd saja, tanpa sandbox) memindainya. `CLEAN` diunggah ke bucket
     media privat `client-documents/<unit>/<id>`; `INFECTED` tidak disimpan di mana pun; `REJECTED` untuk file di
     luar batas pemindai, byte staging yang hilang atau tidak cocok, atau job yang mati. Setiap putusan menghapus
     baris staging; audit `client.document.scanned`.
   - File yang ditautkan ke pembayaran harus diunggah orang yang mencatat, di unit itu, dengan tujuan yang benar
     (`not_found`/`wrong_purpose`); `INFECTED`/`REJECTED` ditolak `409 PROOF_NOT_CLEAN`; `SCANNING` boleh. Satu bukti
     transfer dan satu bukti potong per pembayaran.
   - Unduhan hanya `CLEAN`, lewat `POST /client-document-files/{id}/download-url`: signed URL 5 menit sebagai
     attachment, untuk pengunggah dan pemegang `clients.payments.verify`, memakai kuota file asli per jam, diaudit
     `client.document.downloaded`. PDF buatan aplikasi bukan bukti (404 di route ini).

5. **Verifikasi oleh orang lain, dengan step-up dan referensi bank.**
   - Pemegang `clients.payments.verify` (Finance, Owner) yang **bukan pencatat** (`409 SELF_APPROVAL`, dicatat
     independen; Owner global dikecualikan, audit `own_request`), dengan step-up dan referensi mutasi bank/kas
     (1-100 karakter). Status bukti (masih dipindai atau terinfeksi) tidak menahan verifikasi: dasarnya mutasi.
   - Transaksi mengunci baris invoice (`FOR NO KEY UPDATE`), lalu pembayaran, lalu kwitansi; void invoice memakai
     kunci invoice yang sama. Dua verifikasi bersamaan tidak bisa melewati jumlah invoice (`OVERPAYMENT` diperiksa
     ulang di bawah kunci).
   - Referensi yang sudah dipakai pembayaran `VERIFIED` lain di unit yang sama (dibandingkan tanpa beda huruf besar
     dan tanpa spasi; tanda hubung tetap berarti) ditolak `409 DUPLICATE_BANK_REFERENCE` dengan
     `details.invoice_numbers`, kecuali pemverifikasi menyatakan `acknowledge_duplicate_reference`. Pemeriksaan
     diserialkan dengan `pg_advisory_xact_lock(hashtextextended('client-payment-reference:<unit>:<kunci>'))`.
   - Tolak (`reject`): pemegang verify, status `PENDING_VERIFICATION` (`PAYMENT_NOT_PENDING`), alasan, step-up.
     Pencatat boleh menolak entrinya sendiri (tidak ada uang yang bergerak); audit mencatat `own_request`.
   - Batalkan (`reverse`): pembayaran `VERIFIED` (`PAYMENT_NOT_VERIFIED`), oleh orang lain dari pemverifikasinya
     (Owner dikecualikan), dengan alasan dan step-up. Kwitansinya menjadi `VOID` dan nomornya tetap terpakai.
     Pembayaran terverifikasi tidak pernah diedit atau dihapus; koreksi = batalkan lalu catat ulang.
   - Audit `client.payment.recorded|verified|rejected|reversed|withholding_ref_added`: nomor, jumlah sebagai string
     desimal, dan flag; tidak pernah referensi, catatan, atau alasan.

6. **Kwitansi.** Setiap verifikasi dengan `cash_amount > 0` menerbitkan kwitansi `KWT/YYYY/NNNN` dalam transaksi
   yang sama, dengan profil dokumen invoice-nya (bukan profil aktif), jumlah dalam angka dan terbilang, nomor
   invoice, PPh 23 dan nomor bukti potong bila ada. Entri yang hanya berisi potongan tidak mendapat kwitansi. Bila
   uang diterima lebih dari Rp 5.000.000 (`E_METERAI_ABOVE`, perbandingan `>`), PDF memberi kotak "e-meterai".
   [Kemungkinan Besar] Dokumen penerimaan uang di atas Rp 5 juta terkena bea meterai Rp 10.000 (UU 10/2020);
   pembubuhannya dilakukan staf di luar aplikasi. PDF lewat `GET /client-receipts/{id}/pdf`. Kwitansi tidak dicetak
   ulang saat bukti potong menyusul.

7. **Gerbang produksi, revisi, dan file final di server (`gates.py`).**
   - **Produksi** (`require_production`, saat membuat atau menautkan proyek studio, `video_service.py`): proyek
     harus `OPEN` dan DP lunas terverifikasi (atau DP 0), selain itu `409 DP_NOT_PAID`, kecuali override
     `START_PRODUCTION_BEFORE_DP`. Yang memulai produksi adalah pemegang `creative.edit` + `clients.summary.read`.
   - **Revisi** (`check_revision`, di keputusan review `REQUEST_CHANGES` dan buka ulang proyek studio): untuk proyek
     tertaut, `client_requested` wajib (400). Putaran permintaan klien dihitung terhadap jatah video (jatah penawaran
     dasar + revisi dari penawaran tambahan `ACCEPTED`); melebihi jatah -> `409 REVISION_ALLOWANCE_EXCEEDED` (pesan
     "used X of Y"), kecuali override `REVISION_BEYOND_ALLOWANCE`. Putaran internal tidak dibatasi tetapi tetap
     terlihat; putaran lama tanpa label dihitung internal. Proyek `CANCELLED` menolak putaran klien
     (`PROJECT_NOT_OPEN`).
   - **File final** (`require_final_file`, tujuan `LINK` dan `DOWNLOAD`) untuk proyek studio di unit
     `CLIENT_SERVICES`:
     - tidak tertaut ke video klien: hanya Owner yang boleh `DOWNLOAD` (diaudit); selain itu
       `409 CLIENT_PROJECT_REQUIRED`;
     - proyek klien `CANCELLED`: `409 PROJECT_NOT_OPEN`, juga bagi Owner;
     - `all_paid`: lolos (`COMPLETED` diperlakukan seperti `OPEN`);
     - `DOWNLOAD` sebelum lunas: Owner, atau orang lain selama ada override `DELIVER_BEFORE_PAYMENT` yang belum
       terpakai; keduanya diaudit `client.full_resolution.downloaded`, dan unduhan tidak memakai override;
     - `LINK` sebelum lunas: memakai (consume) satu override `DELIVER_BEFORE_PAYMENT`, selain itu
       `409 PAYMENT_REQUIRED`.
   - Gerbang dipanggil di `delivery/service.py` (membuat link), `delivery/links.py` dan `delivery/redeem.py`
     (`redeem_refusals`), `creative/review.py`, `creative/projects.py` (buka ulang), `creative/versions.py`
     (`DOWNLOAD` saja), dan `clients/video_service.py`. Saat link ditebus, proyek `CANCELLED` menolak semua link
     (termasuk link override), link override melewati pemeriksaan uang, dan link lain butuh `all_paid`; semua
     penolakan adalah 404 `DELIVERY_UNAVAILABLE` yang sama (ADR-015). Link proyek studio yang tidak tertaut tidak
     terpengaruh.
   - Setiap penolakan gerbang dicatat `client.gate.denied` lewat `record_independent` (gerbang, tujuan, video,
     proyek studio, `reason_code`).

8. **Override Owner.** Pemegang `clients.overrides.grant` (Owner) dengan step-up dan alasan 1-500 karakter, untuk
   satu video proyek `OPEN`, dengan `Idempotency-Key`. Tiga jenis (`OverrideKind`): `START_PRODUCTION_BEFORE_DP`,
   `REVISION_BEYOND_ALLOWANCE`, `DELIVER_BEFORE_PAYMENT`. Setiap override dipakai sekali oleh gerbang yang dibukanya
   (yang tertua dulu); override pengiriman dipakai oleh satu link. Daftar override beserta alasannya terlihat oleh
   pemegang `clients.summary.read` di proyek; audit `client.override.granted` tanpa alasan.

9. **Pembatalan.** Pemegang `clients.projects.cancel` (Owner) dengan `Idempotency-Key`, alasan, dan step-up. Urutan:
   izin (403) -> replay -> siklus hidup (`PROJECT_NOT_OPEN`) -> pembayaran menunggu (`409 PAYMENT_PENDING`) ->
   alasan (400) -> step-up (401). Dalam satu transaksi: invoice tanpa pembayaran terverifikasi menjadi `VOID`
   ("proyek dibatalkan"), invoice terbayar sebagian menjadi `CLOSED`, invoice lunas tetap `ISSUED`; link pengiriman
   aktif video proyek dicabut dengan alasan `PROJECT_CANCELLED`; proyek menjadi `CANCELLED` dan tidak bisa dibuka
   lagi. Audit `client.project.cancelled`, `client.invoice.voided`, `client.invoice.closed`,
   `delivery.link.revoked`. Proyek studio tidak dihapus, tetapi gerbang menolak link dan unduhan penuhnya.
   Pembayaran yang masih datang untuk invoice `CLOSED` tetap bisa dicatat sampai jumlah invoice; pembatalan
   pembayaran pada proyek batal menutup invoice `ISSUED`-nya (`client.invoice.closed` dengan `reversal: true`).

10. **Refund disetujui sebelum transfer.**
    - Diminta pemegang `clients.refunds.request` (Finance, Owner) hanya untuk proyek `CANCELLED`
      (`PROJECT_NOT_CANCELLED`), dengan jumlah, alasan, dan `Idempotency-Key`. Batasnya: uang `VERIFIED` proyek
      dikurangi refund `REQUESTED`/`APPROVED`/`COMPLETED`, dihitung SQL di bawah kunci baris proyek
      (`409 REFUND_EXCEEDS_PAID` dengan `details.refundable`). PPh 23 yang dipotong bukan uang yang diterima dan
      tidak direfund.
    - Disetujui atau ditolak pemegang `clients.refunds.approve` (Owner) dengan step-up, **sebelum** uang keluar;
      peminta tidak memutuskan refund-nya sendiri (`SELF_APPROVAL`; Owner global dikecualikan, `own_request`).
    - Transfer dilakukan manual di luar aplikasi. Finance lalu mencatat selesai (`complete`: tanggal bayar tidak di
      masa depan dan tidak sebelum tanggal persetujuan, referensi bank 1-100 karakter) atau membatalkan refund yang
      disetujui tetapi tidak jadi ditransfer (`cancel`, dengan alasan). Keduanya memakai `clients.refunds.request`
      tanpa step-up. Refund yang ditolak atau dibatalkan membebaskan jumlahnya.
    - Status hanya `REQUESTED -> APPROVED -> COMPLETED` dengan cabang `REJECTED` dan `CANCELLED` (trigger yang sama di
      database). Membatalkan pembayaran proyek batal ditolak bila refund yang diminta akan melebihi uang yang tersisa.
    - Audit `client.refund.requested|approved|rejected|completed|cancelled`, tanpa alasan atau referensi bank.

11. **Retensi.** Penawaran, invoice, pembayaran, kwitansi, refund, bukti, dan PDF tidak dihapus; koreksi lewat
    status (`VOID`, `REVERSED`, `CLOSED`, versi baru), dan trigger menolak penulisan ulang riwayat.
    [Kemungkinan Besar] 10 tahun (UU KUP Pasal 28 ayat 11) untuk dokumen pembukuan. **Keputusan pemilik produk yang
    masih terbuka:** masa simpan final, penghapusan atau anonimisasi kontak klien atas permintaan (belum dibangun),
    dan pembersihan unggahan bukti yang tidak pernah ditautkan ke pembayaran (belum ada; dibatasi kuota per orang).
    Salinan preview mengikuti umur versinya (ADR-020).

## Alternatives considered

- **Menghitung PPh 23 otomatis dari tarif.** Ditolak: dasar pengenaan dan status NPWP/SK klien bisa berbeda; yang
  mengikat adalah bukti potong. Aplikasi mencatat dan memberi acuan.
- **Menyimpan status bayar di invoice dan memperbaruinya.** Ditolak: dua sumber kebenaran bisa menyimpang. SQL atas
  pembayaran `VERIFIED` selalu benar dan tidak butuh sinkronisasi.
- **Bukti transfer sebagai dasar lunas.** Ditolak: tangkapan layar mudah dipalsukan. Dasar lunas adalah mutasi bank
  yang diperiksa orang lain.
- **Pencatat yang sama boleh memverifikasi dengan step-up.** Ditolak untuk uang masuk, mengikuti pola dua orang
  ADR-017. Owner global dikecualikan karena usaha kecil kadang hanya punya Owner, dan pengecualian itu diaudit.
- **Gerbang hanya di UI.** Ditolak (aturan 3 dan 12): setiap jalur server (link, redeem, unduhan, review, buka
  ulang) memanggil gerbang yang sama.
- **Refund dicatat setelah transfer, lalu disetujui** (urutan yang awalnya dipilih pemilik produk). Ditolak karena
  aturan 4 mewajibkan persetujuan sebelum uang keluar (DESIGN bagian 18 #12).
- **Mengedit pembayaran atau invoice yang salah.** Ditolak: koreksi lewat void/reverse dan entri baru menjaga jejak
  audit dan nomor tanpa celah.
- **Menulis bukti langsung ke object storage dari API.** Tidak mungkin tanpa melanggar ADR-012; staging di
  PostgreSQL + job pemindai dipilih.

## Consequences

- (+) Tidak ada angka uang yang diketik atau dihitung di browser atau model; status bayar selalu konsisten dengan
  pembayaran terverifikasi.
- (+) Uang masuk butuh dua orang (kecuali Owner, diaudit); refund butuh keputusan Owner sebelum transfer.
- (+) File final resolusi penuh tidak keluar sebelum lunas lewat jalur server mana pun, kecuali Owner atau override
  yang diaudit.
- (+) Bukti tidak pernah dirender server dan hanya diserahkan setelah `CLEAN`.
- (-) Bergantung pada Finance yang benar-benar membuka mutasi bank; referensi yang diketik ulang berbeda lolos dari
  deteksi duplikat (heuristik, bukan rekonsiliasi bank).
- (-) PPh 23, bea meterai, dan PP 55/2022 berlabel [Kemungkinan Besar]; aplikasi tidak memeriksa kebenaran pajak.
- (-) Invoice dan kwitansi `VOID` terunduh seperti dokumen sah (PDF tanpa tanda VOID; minor yang ditunda); orang
  harus melihat statusnya di aplikasi.
- (-) Label "permintaan klien" bergantung pada kejujuran staf; mitigasinya hanya visibilitas putaran internal.
- (-) `PLAY` resolusi penuh di aplikasi tetap terbuka bagi pemegang `creative.read` (ADR-020).
- (-) Unggahan bukti yang tidak ditautkan menumpuk di PostgreSQL sampai ada kebijakan pembersihan.

## Catatan as-built (beda dari DESIGN.md)

- Status invoice yang disimpan `ISSUED`/`VOID`/`CLOSED`; `UNPAID`/`PARTIALLY_PAID`/`PAID` adalah `payment_status`
  turunan, bukan alur `ISSUED -> PARTIALLY_PAID -> PAID`.
- Void invoice juga ditolak selama ada pembayaran `PENDING_VERIFICATION`, bukan hanya yang terverifikasi.
- Invoice `CLOSED` tetap menerima pembayaran sampai jumlahnya; reversal di proyek batal menutup invoice `ISSUED`.
- Tolak pembayaran: step-up wajib, tetapi tanpa aturan orang lain.
- Pembayaran, kwitansi, dan refund dibaca dengan `clients.invoices.read` (tidak ada `clients.payments.read`); Sales
  ikut membaca refund.
- Tolak refund butuh step-up dan orang lain; selesai dan batal refund cukup `clients.refunds.request` tanpa step-up.
- Bukti: status pindai `REJECTED` ditambahkan; byte menunggu di `client_document_uploads`; unduhan lewat `POST`, bukan
  `GET`; ada kuota unggah per orang per jam.
- PDF invoice dan kwitansi lewat `GET .../pdf`, bukan `pdf-url`. Kwitansi memakai profil invoice-nya.
- Gerbang file final: `COMPLETED` lolos seperti `OPEN`; proyek studio Client Services yang tidak tertaut hanya bisa
  diunduh Owner; Asset Library sudah menolak `ORIGINAL` untuk output render sejak Phase 2 (`NOT_AN_UPLOAD`), jadi
  unduhan penuh yang digerbang hanya `DOWNLOAD` versi studio.
- Setiap unduhan penuh sebelum lunas diaudit, termasuk non-Owner di bawah override; override tidak terpakai oleh
  unduhan.
- Alasan pencabutan link dan penolakan redeem baru: `PROJECT_CANCELLED`.
- Aturan "untuk entri yang hanya potongan, referensinya nomor bukti potong" hanya panduan UI; API menerima referensi
  apa pun.
- Kode tambahan: `QUOTE_NOT_ACCEPTED`, `INVOICE_NOT_ISSUED`, `INVOICE_NOT_OPEN`, `PAYMENT_NOT_PENDING`,
  `PAYMENT_NOT_VERIFIED`, `PAYMENT_NOT_OPEN`, `NO_WITHHOLDING`, `WITHHOLDING_REF_SET`, `WITHHOLDING_PROOF_SET`,
  `DUPLICATE_BANK_REFERENCE`, `REFUND_NOT_REQUESTED`, `REFUND_NOT_APPROVED`, `PROJECT_NOT_CANCELLED`,
  `PROJECT_NOT_FINISHED`, `TOO_MANY_MILESTONES`.
- Audit tambahan: `client.gate.denied`, `client.full_resolution.downloaded`, `client.document.downloaded`.

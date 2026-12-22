# Laporan Validasi — Phase 4 (Client Video Services)

- **Tanggal:** 2026-12-21; diperbarui 2026-12-22 (push, CI pertama, pengecualian audit Pillow).
- **Kode yang divalidasi:** branch `phase-4` di atas `7ebeb31` (kepala PR #20, Phase 3, yang bertumpu pada PR #9):
  21 commit kode sampai `d9f1438`, commit dokumentasi `2df1d67`, commit perbaikan review akhir `c33a76d`, commit
  laporan `75d936f`, dan commit pengecualian audit Pillow. Di GitHub sebagai `claude/phase-4-client-services`, PR #21
  (§8). Angka tes di laporan ini berasal dari kode `c33a76d`, kecuali disebut lain.
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan disebut
  di §7. Label keyakinan: **[Pasti]** berarti ada output perintah, **[Kemungkinan Besar]** berarti inferensi kuat,
  **[Menebak]** berarti asumsi.

## 0. Hal yang perlu diketahui lebih dulu

1. **Phase 4 ada di GitHub sebagai PR #21 (draft), bertumpuk di atas PR #20 (draft) dan PR #9 (belum di-merge).**
   CI pertama (`75d936f`) merah hanya di langkah audit dependensi backend (butir 7); tes backend dan E2E belum
   dijalankan CI. Hasil CI untuk commit perbaikan ada di PR #21, tidak di laporan ini (§8).
2. **Tidak ada email, WhatsApp, bank, atau payment gateway.** PDF penawaran, invoice, kwitansi dan preview dikirim
   manusia lalu dicatat; pembayaran dicatat dari mutasi rekening dan diverifikasi orang lain (ADR-018, ADR-019).
   Belum ada uji dengan transfer bank nyata atau klien nyata.
3. **Teks hukum dan pajak di PDF belum ditinjau ahli.** Kalimat PPh 23, "bukan faktur pajak", ambang e-meterai,
   klausul DP hangus, dan masa simpan dokumen 10 tahun adalah keputusan pemilik produk (ADR-019, runbook
   `CLIENT_OPERATIONS.md`). PPh 23 dicatat dari bukti potong klien, tidak dihitung sistem.
4. **Model Anthropic tidak dipanggil di Phase 4.** Tool `draft_client_intake` dan `draft_client_message` hanya diuji
   dengan provider `scripted` dan provider palsu di tes. Mutu draf dari model nyata belum diketahui.
5. **Kunci Anthropic yang pernah ditempel di percakapan belum terkonfirmasi dicabut.**
6. **Nama klien non-Latin (CJK, emoji) tercetak kosong di PDF** tanpa peringatan (minor yang ditunda, §6). Nama
   Latin dengan diakritik tercetak benar.
7. **`pip-audit` mengabaikan satu advisory Pillow (keputusan pemilik, 2026-12-22).** GHSA-rr9w-vmjp-9cg9
   (CVE-2026-137940) terbit setelah validasi 2026-12-21; belum ada versi Pillow yang memperbaikinya. Pillow masuk
   lewat reportlab dan tidak pernah diberi gambar. Pengecualian dijaga tes `test_pillow_exposure.py` dan berakhir
   saat Pillow berubah versi (ADR-018, bagian "Pengecualian audit dependensi").

## 1. Ringkasan

| Area | Status | Bukti utama |
|---|---|---|
| Klien, profil dokumen dengan rekening bank, rate card berversi di database (versi aktif atau pensiun tidak berubah) | selesai | `test_clients.py`, `test_client_settings.py`; E2E `phase4.spec.ts` M1 |
| Uang: rupiah bulat `numeric(14, 2)`, aritmetika hanya di `pricing.py`, terbilang, nomor `PNW`/`INV`/`KWT` tanpa celah per unit dan tahun Jakarta | selesai | unit `test_client_pricing.py`, `test_terbilang.py`; `test_document_numbering.py` |
| PDF penawaran, invoice, kwitansi (reportlab canvas, disimpan di PostgreSQL) | selesai | unit `test_client_documents.py`; unduhan PDF di E2E |
| Penawaran: versi, persetujuan orang lain dengan step-up terikat `payload_hash`, kirim manual, jawaban klien, proyek klien terbuka | selesai | `test_client_quotes.py`; E2E M1 |
| Proyek klien banyak video, milestone, tahap proyek dan video | selesai | `test_client_projects.py`, unit `test_client_stages.py` |
| Gerbang: produksi menunggu DP, putaran revisi klien dihitung, file final dan link pengiriman menunggu lunas, override Owner sekali pakai | selesai | `test_client_gates.py`, `test_studio_client_link.py`; E2E M2 |
| Preview 720p bertanda air dari sandbox tanpa jaringan | selesai | unit `test_preview_filtergraph.py`, `test_preview_result.py`; `test_media_preview.py`, `test_client_previews.py`; E2E M2 |
| Invoice bernomor, pembayaran, verifikasi orang lain dengan step-up, PPh 23 dari bukti potong, bukti di-scan sebelum dipakai, kwitansi | selesai | `test_client_invoices.py`, `test_client_payments.py`, `test_client_files.py`, `test_media_documents.py`; E2E M3 |
| Pembatalan proyek (DP hangus) dan refund yang disetujui sebelum transfer | selesai | `test_client_cancellation.py`, `test_client_refunds.py`; E2E M3 |
| Laporan pipeline, piutang dan arus kas, ekspor CSV (total dari SQL) | selesai | `test_client_reports.py`, unit `test_client_report_csv.py` |
| Tool agent `draft_client_intake` dan `draft_client_message`, placeholder diisi dengan izin pembaca | selesai, hanya diuji dengan provider `scripted` | `test_agent_client_tools.py`, tes adversarial, unit `test_client_placeholders.py`; E2E tes terakhir `phase4.spec.ts` |
| Gate lokal penuh | lulus | `make check` exit 0; E2E 69/69 (§3, §4) |

**[Pasti]** semua gate di §3 dijalankan pada kode `c33a76d` dan lulus. **[Pasti]** CI GitHub pertama untuk Phase 4
berhenti di audit dependensi sebelum tes backend (§8). **[Kemungkinan Besar]** alur klien siap dipakai lokal dari
penawaran sampai pelunasan dan pembatalan;
yang belum terbukti adalah pemakaian dengan klien dan rekening nyata, teks hukum, dan mutu draf dari model nyata
(§0, §7).

## 2. Lingkungan uji lokal

- Sama dengan Phase 3 (`docs/phase-3/VALIDATION_REPORT.md` §2): Docker Compose project `kbt-office`, PostgreSQL 18,
  Redis 8, VersityGW, ClamAV, sandbox media tanpa jaringan; container tes terpisah untuk pytest.
- Image dibangun ulang dari kode yang divalidasi (`make build EXTRA_CA_FILE=…`) dan semua container dibuat ulang
  (`--force-recreate`) sebelum E2E. Migrasi menjalankan `sync-rbac` (51 permission, 180 role_permission, 8 peran) dan
  `sync-agents`.
- **[Pasti]** database stack di revisi `0006_client_services`; perbandingan skema ORM dengan database stack (cara yang
  sama dengan `test_orm_mappings_match_the_migrated_schema`, dijalankan pada kode `d9f1438`; perbaikan `c33a76d` tidak
  mengubah skema): 0 perbedaan. Ini memeriksa pelajaran Phase 3 (database lokal basi).
- **[Pasti]** hash berkas Python di container `api`, `worker`, `media-worker` sama dengan `backend/app` di repo pada
  `c33a76d`; hash `app/media_sandbox` di sandbox stack, sandbox tes dan repo sama (diperiksa pada `d9f1438`; sandbox
  tidak berubah sesudahnya).
- Worker agent memakai provider `scripted` (tanpa kunci, tanpa egress). Tanda tangan ClamAV tidak diperbarui karena
  jaringan sesi ini tertutup (peringatan `clamav_signatures_stale`, §4).

## 3. Gate otomatis (lokal)

`make check` penuh dijalankan dua kali pada kode Task 16 **[Pasti]**: run pertama exit 2 (ruff E501 pada dua baris tes,
diperbaiki di `d9f1438`), run kedua exit 0 (4202 tes backend, coverage 95,35 %, Vitest 593). Lalu sekali lagi pada
kode perbaikan review akhir `c33a76d`, exit 0; angka di tabel dari run terakhir ini:

| Gate | Hasil |
|---|---|
| ruff (lint + format) | `All checks passed!`, 378 file sudah terformat |
| mypy strict | `no issues found in 216 source files` (+ 1 file tools) |
| pytest backend (PostgreSQL + Redis nyata) | **4248 passed** dalam 1333 s; coverage **95,36 %** (gate 85 %) |
| pytest dev-idp | 36 passed |
| eslint `--max-warnings=0`, `tsc --noEmit` | lulus |
| Vitest | **39 file, 594 tes** lulus |
| pip-audit / npm audit | 2026-12-21: `No known vulnerabilities found` / `found 0 vulnerabilities`; 2026-12-22: `No known vulnerabilities found, 1 ignored` (§0 butir 7) |
| bandit | tidak ada temuan |
| Bundle canary | 2594 file build dipindai untuk 4 nilai canary; 199 file sumber untuk `NEXT_PUBLIC_*`: bersih |
| gitleaks | 132 commit dipindai, `no leaks found` |
| Pemindai Unicode tersembunyi | `no hidden Unicode characters in source files` |
| `nginx -t` (konfigurasi edge) | lulus |

E2E Playwright (`--trace off`) terhadap stack yang dibangun ulang dari kode yang sama **[Pasti]**: **69 passed**
(3,3 menit; juga 69/69 pada `d9f1438`), termasuk 25 tes `phase4.spec.ts`: rate card, penawaran dua video,
persetujuan dengan MFA, gerbang DP, produksi, preview 720p, putaran revisi dan override, invoice final dengan PPh 23,
pengiriman ke klien tanpa akun, pembatalan, refund, laporan arus kas, dan draf agent yang diisi lalu disalin oleh
Sales.

## 4. Pemeriksaan operasional (manual, tercatat)

- **Rantai audit** **[Pasti]**: `make audit-verify` → `entries_checked 4686, first_bad_seq null, ok true` setelah E2E.
- **Readiness** **[Pasti]**: `/readyz` di dalam container `api` →
  `{"status":"ready","checks":{"database":true,"redis":true,"rbac_mirror":true,"agent_registry":true}}`.
- **Antrean** **[Pasti]**: `agent_jobs` DONE 100, `media_jobs` DONE 226 (render, preview, scan dokumen), tidak ada yang
  tertahan, gagal atau dead-letter.
- **Log** **[Pasti]**: 9481 baris dari `api`, `worker`, `media-worker`, `media-sandbox`, `web` dan `edge`. Tidak ada
  `X-Amz-Signature`, `X-Amz-Credential`, `Signature=`, `sk-ant`, `authorization:`, alamat email klien E2E, nomor
  rekening E2E, nama pemilik rekening, nama klien E2E, atau teks draf pesan. Level: info 1524, warning 23, error 0.
  Warning: `clamav_signatures_stale` 15 (jaringan tertutup), `login_failed` 2, `login_unknown_identity` 1 dan
  `csrf_rejected` 1 (tes negatif E2E), `rate_limited` 3, `media_readiness_changed` 1 (start-up).
- **Login per menit** **[Pasti]**: E2E 69/69 dalam satu run. Suite masuk lebih dari 20 kali per menit; tiga kali batas
  login (dua di `login`, satu di `oidc_callback`) menolak, dan helper `signIn` menunggu jendela menit berikutnya lalu
  mencoba lagi, seperti dirancang. Batasnya tidak dinaikkan untuk tes.

## 5. Bukti bahwa pemeriksaan bisa gagal (non-vakum)

| Pemeriksaan | Kegagalan yang terjadi |
|---|---|
| Penjaga database klien (Task 1) | tes ditulis setelah migrasi `0006`, jadi diuji dengan mutasi: jumlah invoice dihapus dari trigger penjaga dan kolom telepon ditambahkan ke grant agent; masing-masing membuat tes yang cocok gagal |
| Nomor dokumen per tahun Jakarta (review M1) | `test_the_quote_number_follows_the_jakarta_year` gagal bila penomoran memakai tanggal UTC |
| Status uang dan putaran revisi (Task 7) | mutasi `dp_paid` dihapus, `PENDING` dihitung, `VOID` dihitung, tambahan draf dihitung, putaran NULL dikenai: masing-masing satu tes gagal; batas milestone off-by-one, cabang tautan khusus klien, cek proyek terbuka, kursor `<=`: masing-masing tertangkap |
| Gerbang (Task 8) | 14 tes `test_client_gates.py` gagal sebelum route ada; cabang "belum lunas" pada link pengiriman dimatikan → tes "menunggu semuanya" gagal |
| Pembayaran (Task 12, review M3 B5) | tanpa lock baris invoice, verifikasi paralel membayar lebih dari invoice; tanpa normalisasi referensi atau advisory lock referensi, satu transfer terverifikasi dua kali; tes memakai `released_together` agar kedua permintaan benar-benar tumpang tindih |
| Staging bukti (Task 12) | badan trigger penjaga dibuat no-op → 3 tes staging gagal |
| Refund (Task 13) | tanpa lock proyek, dua permintaan refund serentak sama-sama `201` melebihi uang yang diterima |
| Review M1 Important 3 | Vitest "menolak diskon, DP atau jumlah yang bukan bilangan bulat" gagal: "10%", "12,5", "2x" tersimpan sebagai 0 |
| Review M3 (B3, B4, F1, F3, F4, F6) | tiap perbaikan diawali tes yang gagal: pembalikan setelah pembatalan, kuota unggah bukti, angka "500000.00" terbaca ×100, panel basi, muat-lagi daftar pembayaran, alasan yang tidak ditampilkan |
| Tool agent klien (Task 16) | integrasi RED 21 gagal (route 404, tool belum ada) sebelum implementasi; Vitest panel task RED 6 dari 8 |
| Review akhir I-1 (filter teks draf) | unit `test_client_placeholders.py` RED 31 gagal (jumlah polos, dengan kata, rekening, telepon, nomor dokumen, tanggal lolos); tiga kasus adversarial baru gagal dengan filter lama (draf tertulis), lulus dengan filter baru |
| Penjaga pengecualian Pillow (2026-12-22) | tes audit gagal sebelum `--ignore-vuln` ada di Makefile dan CI; `from PIL import ImageMath` disisipkan sementara ke `documents.py` → ketiga tes penjaga gagal; versi Pillow di `uv.lock` diubah sementara ke 13.0.1 → tes kedaluwarsa gagal dengan pesan untuk mencabut pengecualian |
| Review akhir I-2 (isi dari penawaran belum disetujui) | `test_fill_names_only_a_quote_the_owner_approved_that_is_still_valid` RED (penawaran `DRAFT` terisi 200); Vitest panel RED (5 penawaran ditawarkan, seharusnya 1) |

## 6. Temuan review dan statusnya

1. **Review independen M1** (Task 1–6, `e5b8ac2..2aaf503`): 0 Critical, 3 Important, 12 Minor. Diperbaiki di
   `bab73c3`: rekening bank baru membuat penawaran tertunda buntu setelah MFA (sekarang
   `409 DOCUMENT_PROFILE_CHANGED` sebelum step-up), penawaran kedaluwarsa bisa disetujui (Minor dinaikkan;
   `409 QUOTE_EXPIRED`), tes penolakan perintah penawaran yang kurang, "10%"/"12,5"/"2x" tersimpan sebagai 0, dan
   trigger penjaga riwayat status (Minor dinaikkan).
2. **Review independen M2** (Task 7–10, `bab73c3..f029ce9`): 0 Critical, 2 Important, 11 Minor. Diperbaiki di
   `18fb3c8`: penolakan gerbang kini diaudit `client.gate.denied`; unduhan file final proyek studio yang belum
   ditautkan di unit Client Services ditolak (ruling Task 8 dibalik); tiga Minor dinaikkan (batas alasan override
   1000 vs 500, teks dialog tentang audit, kartu papan tanpa putaran revisi).
3. **Review independen M3** (Task 11–15, `18fb3c8..0956970`, dua reviewer backend dan frontend): 0 Critical,
   Important F1 (angka bertitik), B2/F2 (nomor bukti potong tidak bisa ditambahkan), B1 (tolak pembayaran tanpa
   step-up), B3 (proyek batal buntu), B4 (kuota unggah bukti), B5 (tes konkurensi tanpa lock), F3 (panel basi), F4
   (tanpa muat-lagi), F6 (alasan tersembunyi, Minor dinaikkan), dan celah §12 (detail klien tanpa proyek dan piutang).
   Semua diperbaiki dengan tes yang gagal lebih dulu, di `934a669`.
4. **Review independen seluruh branch** (`7ebeb31..2df1d67`, reviewer baru tanpa konteks sesi): 0 Critical,
   2 Important, 8 Minor; putusan "merge with fixes". Kedua Important diperbaiki dengan tes yang gagal lebih dulu
   (§5) dalam satu commit perbaikan:
   - **I-1:** filter teks draf meloloskan jumlah yang ditulis model tanpa format (`15000000 rupiah`), dengan kata
     (`lima juta`), nomor rekening, nomor invoice, dan tanggal jatuh tempo. Sekarang `MONEY_IN_TEXT` menolak mata
     uang, besaran, deret angka panjang, nomor `PNW`/`INV`/`KWT`, dan tanggal di pesan; di intake tanggal dan tahun
     tetap boleh (ruling di `BUILD_RULINGS.md`).
   - **I-2:** "Isi placeholder" mengisi nomor dan total dari penawaran yang belum disetujui Owner atau sudah lewat
     tanggal berlaku. Sekarang ditolak `QUOTE_NOT_APPROVED`/`QUOTE_EXPIRED`, dan panel hanya menawarkan penawaran
     `APPROVED`/`SENT`/`ACCEPTED`.
   - Dokumen yang keliru dikoreksi: addendum #3 ADR-008 dan T-PII-03 kini menyebut grant kolom `kbt_agent_worker`
     yang tidak dipakai.

**Minor yang ditunda** (dari review M1–M3 dan review akhir; tidak ada celah eskalasi):
- (M1) hash persetujuan tidak memuat nama tampilan/kontak klien yang tercetak di PDF; pemeriksaan persetujuan sendiri
  hanya membandingkan pengaju; status rate card dibaca tanpa `FOR SHARE` saat submit; cabang `_answered_version`
  untuk versi lama tanpa tes sendiri; nama klien non-Latin kosong di PDF; pembaca ringkasan (Admin, Auditor,
  Creative Operator) melihat tautan ke halaman yang menjawab 403; galat field baris bisa tampil dua kali; tab ditolak
  di field multi-baris penawaran.
- (M2) turunan render 480p tanpa tanda air (`assets.read`, tanpa audit) adalah salinan bersih kecil sebelum lunas
  (perilaku Phase 2; dicatat di `THREAT_MODEL_PHASE4.md` sebagai risiko sisa); teks "3 dari 2 putaran" setelah
  override; preview gagal lama masih menawarkan coba lagi, "tautkan yang ada" hanya 50 proyek studio pertama; tidak
  ada tes konkurensi dua pemakai satu override (penjaga database menutupnya) dan tidak ada kasus 404/403 untuk daftar
  override; putaran override dihitung "terpakai" (catatan produk untuk pemilik). Dua minor M2 lain (putaran revisi dan
  alasan blokir link pada proyek batal) sudah diselesaikan di Task 13 (`PROJECT_NOT_OPEN`, `PROJECT_CANCELLED`).
- (M3) bukti penerimaan `REJECTED` masih bisa ditautkan (tidak bisa diunduh siapa pun); penolakan
  `DUPLICATE_BANK_REFERENCE` tidak diaudit; indeks referensi bank pada kolom mentah; `withholding_ref` kosong
  diperlakukan berbeda saat potongan 0 dan > 0; total laporan di atas Rp 99.999.999.999 gagal validasi respons;
  `Idempotency-Key` pembatalan tidak unik antar proyek, urutan cek status vs persetujuan sendiri, indeks tanggal, dua
  kode yang berarti sama; field alasan multi-baris di UI tetapi satu baris di API; teks penolakan void/reverse yang
  kurang tepat; bukti terlalu besar tetap mengirim form tanpa bukti; PDF invoice/kwitansi `VOID` tanpa tanda VOID;
  fokus dan teks dialog verifikasi; DP 100 % atau 0 % meninggalkan tombol yang selalu ditolak; beberapa keadaan
  memuat/kosong/galat; tes dialog yang belum ada; "Unduh PDF" tanpa status sibuk dan batas catatan pembayaran 500 vs
  1000.
- (review akhir) invoice `CLOSED`/lunas masih bisa jadi subjek isi (menampilkan "sisa Rp 0"); draf kabar proyek dan
  pengingat invoice masih dibuat untuk proyek batal/selesai; draf tetap ada setelah tautan dilepas lalu dipasang lagi
  (isi untuk proyek lama menjawab 404); "Salin teks" menyalin placeholder yang belum terisi dengan peringatan saja;
  grant kolom `kbt_agent_worker` yang tidak dipakai; tanpa kebijakan `INSERT` restriktif di `client_agent_drafts`;
  `Rp{{total_penawaran}}` (kini ditolak aturan mata uang I-1); `DUPLICATE_BANK_REFERENCE` hanya mengabaikan huruf
  besar/kecil dan spasi (`TRF-123` ≠ `TRF123`).

Semua keputusan pembangun dan minor yang ditunda tercatat di `docs/phase-4/BUILD_RULINGS.md`.

## 7. Belum divalidasi atau belum dikerjakan

- **Pencabutan kunci Anthropic** yang pernah ditempel di percakapan (belum dikonfirmasi).
- **CI GitHub lengkap** (tes backend dan E2E) untuk Phase 4, dan merge PR #9, #20, #21 berurutan (§8).
- **Pemakaian nyata:** penawaran ke klien sungguhan, transfer bank, bukti potong PPh 23 asli, kwitansi yang diterima
  klien.
- **Teks hukum dan pajak** di PDF dan keputusan masa simpan dokumen (keputusan pemilik; §0).
- **Mutu draf klien dari model nyata** dan biayanya.
- **Belum dibangun:** anonimisasi data klien yang diminta dihapus, dan pembersihan bukti unggahan yang tidak pernah
  ditautkan ke pembayaran (tercatat terbuka di ADR-019 dan runbook `CLIENT_OPERATIONS.md`).
- **Produksi:** sama dengan Phase 2 §7 (hosting, IdP dengan MFA nyata, PITR, storage terkelola, egress proxy, WAF,
  alerting), ditambah pembaruan tanda tangan ClamAV.
- **Dari Phase 3:** daftar kategori marketplace (`helpx.adobe.com`, `submit.shutterstock.com` diblokir di sesi ini),
  laporan royalti asli, dan ketidaksesuaian OpenAPI Phase 2 (422 diiklankan, API menjawab 400).

## 8. Status GitHub

- **[Pasti]** per 2026-12-22: PR #9 (Phase 2) terbuka, belum di-merge, bisa di-merge, bukan draft, kepala `5316ec4`;
  PR #20 (Phase 3) draft, terbuka, kepala `7ebeb31`, base `claude/vibrant-wozniak-5rf6hg`. `main` di `179196b`.
- **[Pasti]** Phase 4 di-push ke `claude/phase-4-client-services` (persetujuan pemilik, 2026-12-22); PR #21 draft, head
  `claude/phase-4-client-services`, base `claude/phase-3-stock-video`.
- **[Pasti]** CI pertama pada `75d936f`: secret scan (gitleaks, seluruh riwayat), dev identity provider, dan frontend
  (lint, tipe, tes, build, bundle check) lulus; backend lulus ruff, mypy strict, dan bandit lalu gagal di
  `pip-audit --strict` (advisory Pillow, §0 butir 7), sehingga tes backend dilewati dan E2E tidak dijalankan.
  Commit pengecualian audit memicu CI ulang; hasilnya dibaca di PR #21.
- Setelah PR #9 di-merge: branch kerja dipindah ke `main` terbaru, `phase-3` dan `phase-4` di-rebase, PR #20 lalu
  PR #21 diarahkan ke `main`.

## 9. Cara mengulang validasi

```bash
make build              # di balik proxy TLS: make build EXTRA_CA_FILE=/path/ca.crt
make up                 # stack + worker scripted + media worker + sandbox
make check              # lint, tipe, tes, scan, bundle canary, gitleaks, pemindai Unicode
make e2e                # di lingkungan ini: PW_CHROMIUM_PATH=/opt/pw-browsers/chromium make e2e
make audit-verify
```

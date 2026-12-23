# Laporan Validasi — Phase 5 (KOPI BUKA TUTUP Operations)

- **Tanggal:** 2026-12-23.
- **Kode yang divalidasi:** branch `phase-5` di atas `e2be434` (kepala PR #21, Phase 4, yang bertumpu pada PR #20 dan
  PR #9): commit desain `9ddedab` dan rencana `753ab3c`, Task 1 sampai Task 15 dengan perbaikan review M1 `b933392`,
  M2 `b76baea` (+ `872408a`), M3 `d7b6e2b`, perbaikan review akhir `1276523`, perbaikan teks promo `c4636f7`, dan commit
  dokumentasi Task 16 yang memuat laporan ini. Angka `make check` berasal dari kode `1276523`; `c4636f7` hanya mengubah
  satu kalimat di `KopiSettings.tsx` dan tesnya, dan diperiksa terpisah (§3).
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan disebut
  di §7. Label keyakinan: **[Pasti]** berarti ada output perintah, **[Kemungkinan Besar]** berarti inferensi kuat,
  **[Menebak]** berarti asumsi.
- **Persetujuan:** pemilik produk menyetujui desain dengan "Setuju hingga selesai" (2026-12-23), yang juga mengizinkan
  menjalankan rencana sampai selesai, push branch `claude/phase-5-kopi-retail`, dan PR draft. Rencana
  `docs/phase-5/IMPLEMENTATION_PLAN.md` tidak ditinjau terpisah oleh pemilik.

## 0. Hal yang perlu diketahui lebih dulu

1. **Phase 5 bertumpuk di atas tiga PR yang belum di-merge** (#21 → #20 → #9). Urutan merge: #9, #20, #21, lalu
   Phase 5 (§8).
2. **Tidak ada egress marketplace, pembayaran, atau pesan.** Pesanan aplikasi pesan-antar diketik kasir, pencairan
   marketplace dan mutasi QRIS/transfer dicatat tangan (ADR-022). Belum ada uji dengan transaksi atau pencairan nyata.
3. **Toko belum memungut pajak** (jawaban pemilik). Tidak ada PPN atau PB1 di harga, struk, maupun laporan. Bila toko
   kelak wajib memungut pajak, itu perubahan aturan bisnis baru, bukan konfigurasi.
4. **Model Anthropic tidak dipanggil di Phase 5.** `request_hpp_preview` dan `draft_kopi_daily_summary` hanya diuji
   dengan provider `scripted` dan provider palsu di tes. Mutu ringkasan dari model nyata dan biayanya belum diketahui.
5. **Kunci Anthropic yang pernah ditempel di percakapan belum terkonfirmasi dicabut.**
6. **Dengan peran bawaan, hanya Owner yang bisa meminta draf agent Kopi.** Finance memegang `kopi.costs.read` dan
   `kopi.reports.read`, tetapi tidak `tasks.create`/`agent.runs.create`; kasir tidak memegang keduanya. Finance bisa
   membaca dan mengisi draf. Memberi Finance hak menjalankan agent adalah keputusan pemilik produk (ADR-008
   addendum #4), tidak diubah diam-diam.
7. **E2E `phase5.spec.ts` menutup hari bisnis tempat ia berjalan**, jadi hanya bisa dijalankan sekali per hari bisnis
   per database; untuk mengulang, reset data Kopi dev (`docs/runbooks/KOPI_OPERATIONS.md` §16). Tes yang melintasi jam
   batas 04.00 WIB bisa gagal `ORDER_DAY_PASSED` (minor yang ditunda, §6).
8. **Masa simpan catatan 10 tahun** **[Kemungkinan Besar]** (UU KUP) dan anonimisasi pelanggan belum ditetapkan ahli
   (ADR-022, `THREAT_MODEL_PHASE5.md` §6).

## 1. Ringkasan

| Area | Status | Bukti utama |
|---|---|---|
| Katalog, harga per kanal, resep berversi dengan grup pilihan, komisi dan promo kanal, kebijakan diskon, jam batas hari bisnis | selesai | `test_kopi_catalog.py`, `test_kopi_recipes.py`, unit `test_kopi_business_day.py`; E2E tes 1 |
| Persediaan sebagai buku pergerakan: rata-rata bergerak, stok negatif diizinkan, penerimaan dengan konfirmasi kedua, produksi, waste, opname diputuskan orang lain dengan step-up, `kopi-verify-stock` | selesai | `test_kopi_inventory.py`, `test_kopi_receipts.py`, `test_kopi_production.py`, `test_kopi_stock_counts.py`, unit `test_kopi_costing.py`, `test_kopi_stock_rules.py`; E2E tes 2–3 |
| HPP dan uang: `Decimal`/`ROUND_HALF_UP` dengan presisi di `costing.py`, HPP disnapshot per baris saat konfirmasi | selesai | unit `test_kopi_costing.py` (termasuk properti 1000 kasus acak); E2E tes 7 |
| Pesanan: harga dari daftar harga, `expected_total` klien harus cocok, nomor per hari bisnis tanpa celah, diskon di atas kebijakan menunggu Owner | selesai | `test_kopi_orders.py`, `test_kopi_order_confirm.py`, `test_kopi_numbering.py`, `test_kopi_discounts.py`, unit `test_kopi_order_status.py`; E2E tes 4–6 |
| Pembayaran tunai/QRIS/transfer dengan kunci idempotensi, pembalikan, refund diputuskan sebelum uang keluar | selesai | `test_kopi_payments.py`, `test_kopi_refunds.py`, unit `test_kopi_refund_status.py`; E2E tes 4–6 |
| Pelanggan (nama dan telepon, telepon hanya untuk peran yang perlu) | selesai | `test_kopi_customers.py` |
| Kas laci, tutup hari dengan selisih dan catatan, hari tertutup dibekukan untuk setiap peran (`ensure_open` + trigger) | selesai | `test_kopi_cash.py`, `test_kopi_day_close.py`, `test_kopi_db_security.py`; E2E tes 8–9 |
| Pencairan marketplace terhadap yang seharusnya dibayar | selesai | `test_kopi_payouts.py`; E2E tes 11 |
| Laporan harian dan periode (total dari SQL), CSV aman, kartu kantor | selesai | `test_kopi_reports.py`, unit `test_kopi_report_csv.py`; E2E tes 10 |
| Tool agent `request_hpp_preview` dan `draft_kopi_daily_summary`, angka diisi dengan izin pembaca | selesai, hanya diuji dengan provider `scripted` | `test_agent_kopi_tools.py`, tes adversarial, unit `test_kopi_placeholders.py`, `test_kopi_drafts.py`; Vitest `kopiTaskPanel.test.tsx` |
| Gate lokal penuh | lulus | `make check` sampai `bundle-check` lulus, sisanya di checkout utama (§3); E2E 80/80 (§3, §4) |

**[Pasti]** E2E 80/80 dan pemeriksaan operasional (§4) lulus pada stack yang dibangun ulang dari kode terakhir.
**[Kemungkinan Besar]** alur toko siap dipakai lokal dari katalog sampai tutup hari dan pencairan; yang belum terbukti
adalah pemakaian dengan data toko dan transaksi nyata, beban 300 pesanan per hari, dan mutu draf dari model nyata
(§0, §7).

## 2. Lingkungan uji lokal

- Sama dengan Phase 4 (`docs/phase-4/VALIDATION_REPORT.md` §2): Docker Compose project `kbt-office`, PostgreSQL 18,
  Redis 8, VersityGW, ClamAV, sandbox media tanpa jaringan; container tes terpisah untuk pytest. `make check` dijalankan
  di worktree bersih terpisah pada `1276523` dengan PostgreSQL/Redis tes sendiri.
- Image `api` dibangun ulang dari `1276523` dan image `web` dari `c4636f7`; semua container dibuat ulang
  (`--force-recreate`) sebelum E2E. Data Kopi dev di-reset (`alembic downgrade 0006`, `upgrade head`), lalu `sync-rbac`
  (66 permission, 214 role_permission, 8 peran), `sync-agents` (1 agent), `seed-dev`, dan `audit-verify`
  (6582 entri, ok).
- **[Pasti]** database stack di revisi `0007_kopi_retail`. Hash semua berkas Python di container `api`, `worker`, dan
  `media-worker` sama dengan `backend/app` di repo (`a2187287ed00826d…`); backend tidak berubah sejak `1276523`.
- Worker agent memakai provider `scripted` (tanpa kunci, tanpa egress). Tanda tangan ClamAV tidak diperbarui karena
  jaringan sesi ini tertutup (peringatan `clamav_signatures_stale`, §4).

## 3. Gate otomatis (lokal)

`make check` penuh pada kode perbaikan review akhir `1276523` **[Pasti]**: setiap langkah sebelum `bundle-check` lulus (exit `make` 2 hanya
karena `bundle-check`, lihat di bawah tabel).

| Gate | Hasil |
|---|---|
| ruff (lint + format) | `All checks passed!`, 455 file sudah terformat (+ 2 file dev-idp) |
| mypy strict | `no issues found in 262 source files` (+ 1 file dev-idp) |
| pytest backend (PostgreSQL + Redis nyata) | **4882 passed** dalam 2224 s; coverage **95,49 %** (gate 85 %) |
| pytest dev-idp | 36 passed |
| eslint `--max-warnings=0`, `tsc --noEmit` | lulus |
| Vitest | **52 file, 736 tes** lulus |
| bandit | tidak ada temuan (hanya peringatan `nosec` B104 yang sudah ada di `app/core/config.py`) |
| pip-audit / npm audit | `No known vulnerabilities found, 1 ignored` (pengecualian Pillow Phase 4) / `found 0 vulnerabilities` |
| Bundle canary (checkout utama, `c4636f7`) | 3166 file build dipindai untuk 4 nilai canary; 268 file sumber untuk `NEXT_PUBLIC_*`: bersih |
| gitleaks (checkout utama) | 160 commit dipindai, `no leaks found` |
| Pemindai Unicode tersembunyi | `no hidden Unicode characters in source files` |
| `nginx -t` (konfigurasi edge) | lulus |

`bundle-check` gagal di worktree bersih hanya karena `node_modules` di sana berupa symlink (Turbopack menolaknya),
seperti di setiap run Phase 5; karena itu `make bundle-check secret-scan unicode-scan edge-check` dijalankan di checkout
utama pada `c4636f7` (backend sama dengan `1276523`): exit 0 **[Pasti]**.

Perbaikan teks promo `c4636f7` **[Pasti]**: Vitest `kopiCatalog.test.tsx` RED (1 gagal) lalu GREEN 11/11, seluruh
Vitest **52 file, 737 tes** lulus pada kepala branch, `tsc --noEmit` dan `eslint --max-warnings=0` bersih.

E2E Playwright (`--trace off`) terhadap stack yang dibangun ulang **[Pasti]**: **80 passed** (4,0 menit), termasuk
11 tes `phase5.spec.ts`:

1. Owner mengatur jam batas dan kanal, membangun katalog dan resepnya.
2. Sales/CS mencatat penerimaan setelah konfirmasi kedua, dua batch produksi, dan stock opname.
3. Finance menyetujui opname dengan MFA baru; kartu stok menunjukkan penyesuaian.
4. Sales/CS menerima pesanan di layar kasir dan meminta refund.
5. Owner menyetujui diskon dan refund dengan MFA baru.
6. Sales/CS mengonfirmasi diskon yang disetujui dan mencatat refund sudah dibayar.
7. Harga susu naik; laporan pesanan yang sudah dikonfirmasi tetap memakai HPP-nya.
8. Sales/CS mencatat modal awal dan kas keluar di Kas Laci.
9. Finance menutup hari bisnis dengan kekurangan kas dan catatan.
10. Finance membaca laporan harian Final, yang cocok dengan angka yang dihitung tangan.
11. Finance mencatat pencairan Pesan antar terhadap yang seharusnya dibayar pesanannya.

Narasi agent Kopi tidak ada di E2E; ia dicakup tes integrasi, adversarial, dan Vitest panel task.

## 4. Pemeriksaan operasional (manual, tercatat)

- **Rantai audit** **[Pasti]**: `make audit-verify` → `entries_checked 6916, first_bad_seq null, ok true` setelah E2E.
- **Readiness** **[Pasti]**: `/readyz` di dalam container `api` →
  `{"status":"ready","checks":{"database":true,"redis":true,"rbac_mirror":true,"agent_registry":true}}`.
- **Antrean** **[Pasti]**: `agent_jobs` DONE 138; `media_jobs` INGEST 143, PURGE 31, RENDER 81, RENDER_PREVIEW 56,
  SCAN_DOCUMENT 26, semuanya DONE; `render_jobs` SUCCEEDED 81. Tidak ada yang tertahan, gagal, atau dead-letter (angka
  kumulatif database dev, termasuk run phase sebelumnya; reset Kopi tidak menyentuh tabel ini).
- **Log** **[Pasti]**: 12539 baris dari `api`, `worker`, `media-worker`, `media-sandbox`, `web`, dan `edge` (40 menit
  terakhir, mencakup seluruh E2E). Tidak ada `X-Amz-Signature`, `X-Amz-Credential`, `Signature=`, `sk-ant`,
  `authorization:`, `Traceback`, dan tidak ada satu pun teks bebas yang diketik E2E Phase 5 (alasan pembatalan, alasan
  waste, catatan selisih kas). Level: info 1854, warning 22, error 0. Warning: `clamav_signatures_stale` 15 (jaringan
  tertutup), `login_failed` 2, `login_unknown_identity` 1, dan `csrf_rejected` 1 (tes negatif E2E), `rate_limited` 2
  (batas login per menit; helper `signIn` menunggu jendela berikutnya seperti di Phase 4), `media_readiness_changed` 1
  (start-up). E2E Phase 5 tidak mencatat pelanggan, jadi log ini tidak membuktikan apa pun tentang nama atau telepon
  pelanggan; itu dibuktikan tes `test_archiving_a_customer_is_audited_by_id_only` dan
  `test_finance_sees_the_name_but_never_the_phone_number`.

## 5. Bukti bahwa pemeriksaan bisa gagal (non-vakum)

| Pemeriksaan | Kegagalan yang terjadi |
|---|---|
| Penjaga database Kopi (Task 1) | migrasi `0007` ditulis sebelum tesnya, jadi diuji dengan mutasi: trigger append-only dan kebijakan insert dihapus → 11 tes gagal |
| Pengaturan dan navigasi Kopi (Task 7) | ditulis sebelum tesnya; mutasi syarat menu stock opname dan penjaga diskon → 3 tes gagal |
| Laporan (Task 13) | tes ditulis sebelum kode tetapi pertama dijalankan sesudahnya; mutasi filter pembayaran terverifikasi, filter stok pembatalan, dan filter belum lunas per tanggal → masing-masing satu tes gagal |
| Review M1 | ketuk dua kali "Ajukan opname" menjawab `[201, 409]` sebelum perbaikan; penerimaan barang jadi `PRODUK_JADI` diterima API sebelum perbaikan; teks `IDEMPOTENCY_KEY_REUSED` (Vitest) |
| Review M2 | draf yang diskonnya kemudian perlu persetujuan macet `409 INVALID_ORDER_TRANSITION`; kasir mengikuti status, bukan `needs_discount_approval`; kasir tidak pernah membaca ulang menu; urutan antrean refund; nama kanal dan pelanggan tanpa `visibleText`; catatan pesanan terhapus oleh PUT: masing-masing tes gagal lebih dulu |
| Review M3 | kartu diskon menghitung draf yang sudah diputuskan (`5 == 2`); entri kas tanpa batas atas (`100000001` diterima 201); tutup hari lebih awal tanpa penjelasan (Vitest); daftar laporan terpotong 200 baris tanpa tanda (`KeyError 'truncated'`) |
| Review akhir I-1 (filter ringkasan) | `test_numerals_that_are_not_decimal_digits_are_refused` dan `test_number_words_and_percentages_are_refused` RED, 13 gagal (①②, ½, Ⅷ, 三十, "dua puluh persen", "seratus", "Duabelas" lolos); tiga kasus adversarial baru `circled-digits`, `percent-in-words`, `two-in-a-choose-one-group` |
| Review akhir I-2 (pilihan mustahil) | `test_an_hpp_preview_keeps_to_the_option_group_rules_it_was_shown` RED (dua pilihan di grup Pilih satu tersimpan); tes snapshot integrasi gagal tanpa `groups` |
| Teks promo | Vitest "says the store pays for a channel promo…" RED (teks "ditanggung platform") |

Penambahan tes perlombaan di review M2 (ulang bayar) dan M3 (penulis yang masih terbuka saat tutup hari dimulai) adalah
cakupan perilaku yang sudah ada, tidak RED; ledger mencatatnya begitu.

## 6. Temuan review dan statusnya

1. **Review independen M1** (Task 1–7, `753ab3c..c7f73fb`, reviewer baru pada model paling mampu): "with fixes",
   0 Critical. Diperbaiki di `b933392`: ketuk dua kali opname, penerimaan barang jadi, teks kunci idempotensi, dan stok
   awal dari opname pertama yang masuk Rp 0 (Minor dinaikkan: opname di atas nol untuk barang tanpa rata-rata dan tanpa
   penerimaan ditolak). 9 Minor ditunda.
2. **Review independen M2** (Task 8–11, sampai `38693c0`): "with fixes", 0 Critical. Diperbaiki di `b76baea` dan
   `872408a`: draf diskon yang macet (backend dan kasir), menu yang tidak dibaca ulang, urutan antrean refund,
   `visibleText` di kepala pesanan, catatan pesanan di kasir (tiga terakhir Minor dinaikkan). 10 Minor ditunda.
3. **Review independen M3** (Task 12–14, `872408a..b97e037`): "with fixes", 0 Critical, 5 Important. Diperbaiki di
   `d7b6e2b`: kartu diskon, batas atas kas laci, peringatan tutup hari lebih awal, tanda daftar laporan terpotong, dan tes
   perlombaan tutup hari. 11 Minor ditunda.
4. **Review independen seluruh branch** (reviewer baru pada model paling mampu; M4 baris per baris dan lintas M1–M3):
   "with fixes", 0 Critical, 3 Important.
   - **I-1:** filter ringkasan agent meloloskan angka yang bukan digit desimal (①, ½, Ⅷ, 三十) dan bilangan atau persen
     dengan kata. Sekarang `MONEY_IN_TEXT` menolak setiap karakter bernilai angka, kata bilangan dan persen Indonesia
     ("salah satu" dan kata urutan tetap boleh), `%`, dan pola uang (`1276523`).
   - **I-2:** pratinjau HPP bisa menyimpan pilihan yang tidak dijual resep (dua pilihan di grup Pilih satu), lalu selalu
     terisi `DRAFT_STALE`. Sekarang snapshot memuat aturan grup (kode, aturan, `max_select`), prompt menampilkan pilihan
     di dalam `<group>`, dan tool menolak `option_selection_invalid`. Worker tetap tidak membaca tabel grup (ruling:
     dari snapshot saja; resep yang berubah setelah run diminta tetap berakhir `DRAFT_STALE`, dipin tes integrasi).
   - **I-3:** dokumentasi Task 16 (ADR-021, ADR-022, addendum #4 ADR-008, threat model, runbook, laporan ini).
   - Penulis runbook menemukan teks panel promo "ditanggung platform" padahal promo dipotong dari total dan penjualan
     bersih toko; diperbaiki di `c4636f7` dengan tes yang gagal lebih dulu.
   - 8 Minor ditunda.

**Minor yang ditunda** (38, dari review M1–M3 dan review akhir; tidak ada celah eskalasi), dikelompokkan:
- **Persediaan dan biaya (M1):** delta pilihan default yang negatif lolos aktivasi; watermark opname membandingkan jam
  dinding; biaya satuan dan jumlah resep tanpa batas gabungan (input mustahil berakhir 500); barang arsip yang masih
  bersaldo tersembunyi; ganti nama produk STOK tidak mengganti barang `PJ_`; teks `ITEM_IN_USE`; daftar penerimaan,
  waste, dan batch berhenti di 200 tanpa filter periode; `cost_jump` sebagai oracle faktor 3 bagi yang tidak membaca
  biaya; konfirmasi kedua hanya menampilkan biaya per satuan dasar.
- **Pesanan dan kasir (M2):** jawaban konfirmasi yang hilang lalu "Batal" menjawab 400; jawaban bayar yang hilang lalu
  jumlah diubah menjawab `IDEMPOTENCY_KEY_REUSED` sampai muat ulang; draf yatim setelah create yang hilang; "Tunda,
  pesanan baru" aktif dengan perubahan belum tersimpan; OptionPanel mengizinkan tambahan null dan grup Pilih satu tanpa
  default; daftar pelanggan tanpa batas dan tanpa penjaga duplikat; jenis pergerakan stok dipilih per barang;
  pelanggan arsip memberi `VALIDATION_FAILED` umum; argumen `today=` yang tidak dipakai; `test_migrations.py` tidak
  menyebut tabel M2.
- **Kas, tutup hari, pencairan, laporan (M3):** ketuk dua kali pencairan memberi 409 ke permintaan kedua;
  `closed_by_recorder` mengabaikan refund; keputusan diskon pada draf hari tertutup berakhir galat bukan `DAY_CLOSED`;
  referensi pencairan 1–64 bukan 1–100 karakter; HPP per baris CSV yang dibulatkan tidak selalu menjumlah ke ringkasan;
  teks "200 entri pertama" vs batas API 500; laporan Final menghitung ulang angka harapan; `?close=1` tanpa cek
  `canClose`; pencairan N+1 dan daftar berhenti di 200; penolakan hari tertutup belum diuji untuk produksi, persetujuan
  opname, penyelesaian, dan pembayaran pesanan lama; tes yang melintasi jam batas 04.00 WIB.
- **Agent (review akhir M-1…M-8):** perubahan biaya pada barang yang tidak dipakai diam-diam tidak berefek; barang yang
  belum pernah diterima dihitung biaya 0; `{{stok_menipis}}` stok saat ini juga untuk hari lalu; ringkasan yang terisi
  tidak menyebut apakah hari sudah ditutup; `new_price` mengabaikan harga kanal; kode galat huruf kecil vs besar; isi
  bisa menjawab 400 `in_future` setelah jam batas diubah; satu kueri harga per kanal.

Semua keputusan pembangun (240 ruling) dan minor yang ditunda tercatat di `docs/phase-5/BUILD_RULINGS.md`.

## 7. Belum divalidasi atau belum dikerjakan

- **Pencabutan kunci Anthropic** yang pernah ditempel di percakapan (belum dikonfirmasi).
- **CI GitHub** untuk Phase 5, dan merge PR #9, #20, #21, lalu Phase 5 berurutan (§8).
- **Pemakaian nyata:** data toko sungguhan, transaksi QRIS/transfer dan pencairan marketplace asli, laci kas sungguhan,
  dan beban sekitar 300 pesanan per hari per outlet.
- **Mutu draf Kopi dari model nyata** dan biayanya (`make up-anthropic`).
- **Keputusan pemilik:** hak Finance menjalankan agent (§0 butir 6); masa simpan dan anonimisasi pelanggan; ganti
  pengguna cepat di tablet bersama (DESIGN §20).
- **Belum dibangun:** penjadwalan `kopi-verify-stock` dengan alarm, pemeriksaan `avg_cost`, void penerimaan (koreksi
  lewat opname), dan penjaga perubahan jam batas di tengah hari (ruling; runbook memberi aturan kerja).
- **Produksi:** sama dengan Phase 2–4 §7 (hosting, IdP dengan MFA nyata, PITR, storage terkelola, egress proxy, WAF,
  alerting), ditambah pembaruan tanda tangan ClamAV.
- **Dari phase sebelumnya:** daftar kategori marketplace (`helpx.adobe.com`, `submit.shutterstock.com` diblokir di sesi
  ini), laporan royalti asli, teks hukum dan pajak PDF Phase 4 yang belum ditinjau ahli.

## 8. Status GitHub

- **[Pasti]** per 2026-12-23: PR #9 (Phase 2) terbuka, bukan draft, kepala `5316ec4`; PR #20 (Phase 3) draft, kepala
  `7ebeb31`; PR #21 (Phase 4) draft, kepala `e2be434`, CI hijau. `main` di `179196b`.
- Phase 5 di-push ke `claude/phase-5-kopi-retail` setelah commit laporan ini, dengan PR draft berbase
  `claude/phase-4-client-services` (persetujuan pemilik "Setuju hingga selesai"). Hasil CI dibaca di PR itu.
- Setelah PR #9 di-merge: branch kerja dipindah ke `main` terbaru, `phase-3`, `phase-4`, dan `phase-5` di-rebase
  berurutan, dan PR-nya diarahkan ulang.

## 9. Cara mengulang validasi

```bash
make build              # di balik proxy TLS: make build EXTRA_CA_FILE=/path/ca.crt
make up                 # stack + worker scripted + media worker + sandbox
make check              # lint, tipe, tes, scan, bundle canary, gitleaks, pemindai Unicode
make e2e                # di lingkungan ini: PW_CHROMIUM_PATH=/opt/pw-browsers/chromium make e2e
make audit-verify
```

E2E Phase 5 menutup hari bisnisnya: sebelum menjalankannya lagi di hari bisnis yang sama, reset data Kopi dev menurut
`docs/runbooks/KOPI_OPERATIONS.md` §16.

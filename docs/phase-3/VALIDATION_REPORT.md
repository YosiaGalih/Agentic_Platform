# Laporan Validasi — Phase 3 (Stock Video Business)

- **Tanggal:** 2026-12-20.
- **Kode yang divalidasi:** branch lokal `phase-3` di atas `5316ec4` (kepala PR #9, Phase 2), 19 commit kode sampai
  `2b7538c`, ditambah commit dokumentasi yang memuat laporan ini. Branch ini belum di-push karena PR #9 belum di-merge (§8). Angka tes di laporan ini berasal dari kode
  terakhir, kecuali disebut lain.
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan
  disebut di §7. Label keyakinan: **[Pasti]** berarti ada output perintah, **[Kemungkinan Besar]** berarti
  inferensi kuat, **[Menebak]** berarti asumsi.

## 0. Hal yang perlu diketahui lebih dulu

1. **Phase 3 belum ada di GitHub.** Branch dibangun di atas PR #9 yang belum di-merge. Setelah PR #9 di-merge,
   branch dipindah ke `main` terbaru dan PR draft Phase 3 dibuka; CI GitHub baru berjalan saat itu.
2. **Tidak ada integrasi marketplace.** Upload ke Adobe Stock dan Shutterstock dilakukan manusia; status
   marketplace dicatat manual (ADR-016). Belum ada klip yang benar-benar diajukan ke marketplace.
3. **Daftar kategori marketplace belum terverifikasi.** Jaringan sesi pembangunan menolak `helpx.adobe.com` dan
   `submit.shutterstock.com`. Adobe: kategori dipilih di portal. Shutterstock: belum bisa diaktifkan.
4. **Format laporan royalti asli belum diuji.** Parser diuji dengan fixture buatan yang meniru ekspor CSV; laporan
   asli dari akun kontributor belum ada (portofolio belum ada).
5. **Model Anthropic tidak dipanggil di Phase 3.** Tool agent stock hanya diuji dengan provider `scripted` dan
   provider palsu di tes. Mutu draf metadata dari model nyata belum diketahui.
6. **Kunci Anthropic yang pernah ditempel di percakapan belum terkonfirmasi dicabut.**

## 1. Ringkasan

| Area | Status | Bukti utama |
|---|---|---|
| Katalog stock: ide, item dari upload bersih atau render yang disetujui, fakta konten, gerbang hak (`OWN`/`AI_GENERATED` saja) | selesai | `test_stock_ideas.py`, `test_stock_items.py`, unit `test_stock_rights.py`; E2E `phase3.spec.ts` M1 |
| Metadata berversi dan checklist per marketplace dari rule set berversi di kode | selesai | unit `test_stock_rules.py`, `test_stock_checklist.py`, `test_stock_text.py`; `test_stock_metadata.py` |
| Pengajuan: persetujuan orang lain dengan step-up terikat `payload_hash`, paket file dan CSV, status manual, takedown | selesai | `test_stock_submissions.py`; E2E M2 |
| Royalti: pemetaan, parser ketat, pratinjau, posting dan void oleh orang lain dengan step-up, pencocokan | selesai | `test_royalties.py`, unit `test_royalty_parser.py`; E2E M3 |
| Laporan performa dan ekspor CSV (total dari SQL, per mata uang) | selesai | `test_stock_reports.py`; E2E M3 |
| Tool agent `create_stock_idea_draft` dan `draft_stock_metadata` | selesai, hanya diuji dengan provider `scripted` | `test_agent_stock_tools.py`, tes adversarial |
| Gate lokal penuh | lulus | `make check` exit 0; E2E 44/44 (§3, §4) |

**[Pasti]** semua gate di §3 dijalankan pada kode `2b7538c` dan lulus. **[Pasti]** Phase 3 belum berjalan di CI
GitHub (§8). **[Kemungkinan Besar]** alur stock siap dipakai lokal untuk klip pertama; yang belum terbukti adalah
format laporan royalti asli dan mutu draf dari model nyata (§0, §7).

## 2. Lingkungan uji lokal

- Sama dengan Phase 2 (`docs/phase-2/VALIDATION_REPORT.md` §2): Docker Compose project `kbt-office`, PostgreSQL 18,
  Redis 8, VersityGW, ClamAV, sandbox media tanpa jaringan; container tes terpisah untuk pytest.
- Database stack di migrasi `0005_stock_video`; image dibangun ulang dari kode yang divalidasi
  (`make build EXTRA_CA_FILE=…`) dan semua container dibuat ulang (`--force-recreate`) sebelum E2E.
- Worker agent memakai provider `scripted` (tanpa kunci, tanpa egress).

## 3. Gate otomatis (lokal)

`make check` penuh dijalankan dua kali, exit 0 keduanya **[Pasti]**: pada kode `2b7538c` sebelum di-commit, lalu pada
commit `c6f59ae` (kode yang sama ditambah dokumentasi): 3249 passed dalam 930 s, coverage 94,93 %, Vitest 458.
Angka run pertama:

| Gate | Hasil |
|---|---|
| ruff (lint + format) | `All checks passed!`, 295 file sudah terformat |
| mypy strict | `no issues found in 167 source files` (+ 1 file tools) |
| pytest backend (PostgreSQL + Redis nyata) | **3249 passed** dalam 937 s; coverage **94,93 %** (gate 85 %) |
| pytest dev-idp | 36 passed |
| eslint `--max-warnings=0`, `tsc --noEmit` | lulus |
| Vitest | **31 file, 458 tes** lulus |
| pip-audit / npm audit | `No known vulnerabilities found` / `found 0 vulnerabilities` |
| bandit | tidak ada temuan |
| Bundle canary | 2182 file build dipindai untuk 4 nilai canary; 133 file sumber untuk `NEXT_PUBLIC_*`: bersih |
| gitleaks | 105 commit dipindai, `no leaks found` |
| Pemindai Unicode tersembunyi | `no hidden Unicode characters in source files` |

E2E Playwright (`--trace off`) terhadap stack yang dibangun ulang dari kode yang sama **[Pasti]**: **44 passed**
(2,0 menit), tiga kali (§4 menjelaskan run pertama yang 43/44).

## 4. Pemeriksaan operasional (manual, tercatat)

- **Rantai audit** **[Pasti]**: `make audit-verify` → `entries_checked 2140, first_bad_seq null, ok true` setelah
  E2E terakhir (1983 sebelum run itu).
- **Readiness** **[Pasti]**: `/readyz` di dalam container `api` →
  `{"status":"ready","checks":{"database":true,"redis":true,"rbac_mirror":true,"agent_registry":true}}`.
- **Antrean** **[Pasti]**: `agent_jobs` DONE 60, `media_jobs` DONE 10, tidak ada yang tertahan, gagal atau
  dead-letter.
- **Log** **[Pasti]**: di `api`, `worker`, `media-worker`, `media-sandbox`, `web` dan `edge` tidak ada
  `X-Amz-Signature`, `X-Amz-Credential`, `Signature=`, `sk-ant` atau `authorization:`; 0 event error setelah
  perbaikan di bawah.
- **Temuan: database stack lokal basi.** Pemindaian log setelah dua run E2E pertama menemukan 10
  `unhandled_exception` pada `GET /api/v1/creative-projects/{id}/reopenings`: `relation "app.project_reopenings"
  does not exist`. **[Pasti]** Tabel itu ditambahkan ke `0003_creative_studio` di tempat (commit `bfa523b`, Phase 2)
  dan hanya tabel itu yang hilang dari 24 tabel migrasi 0003–0005. **[Kemungkinan Besar]** database lokal ini
  dimigrasi sebelum `bfa523b`; database baru (tes integrasi) sudah punya tabelnya. Perbaikan: downgrade ke
  `0002_agents` lalu migrasi ulang (hanya data lokal); setelah itu E2E 44/44 dan 0 error. Langkahnya ada di
  `docs/runbooks/STOCK_OPERATIONS.md` §10. UI tidak macet karena kegagalan itu, jadi E2E tidak menangkapnya; hanya
  pemindaian log yang menangkapnya.
- **E2E dan batas login** **[Pasti]**: run pertama 43/44; tes terakhir (`phase3.spec.ts:505`) dialihkan ke
  `/login?error=rate_limited` karena suite melewati 20 login per menit per IP. Run ulang setelah 65 detik: 44/44.
  **[Kemungkinan Besar]** suite yang tumbuh akan lebih sering menabrak batas ini; perlu login bersama per peran
  atau batas khusus lingkungan tes, bukan menaikkan batas produksi.

## 5. Bukti bahwa pemeriksaan bisa gagal (non-vakum)

| Pemeriksaan | Kegagalan yang terjadi |
|---|---|
| Advisory lock penomoran metadata (Task 13) | dengan `lock_numbering` dijadikan no-op, kedua tes "waits" gagal: draf agent `TOOL_FAILED` dan simpanan manusia `409 CONFLICT` (unique violation) |
| Advisory lock posting royalti (Task 10) | versi pertama tes konkurensi lulus walau lock dihapus; tes diganti agar kedua persetujuan benar-benar tumpang tindih, lalu gagal 3/3 tanpa lock dan lulus dengannya |
| Pembersih teks (review M1) | `test_joiners_and_blank_letters_are_refused_like_other_invisible_characters` gagal 7 kasus (U+200C/U+200D, pengisi Hangul) sebelum perbaikan |
| Void dan duplikat lanjutan (review M3) | tanpa klausa impor ketiga, `test_a_posted_import_names_the_later_lines_a_void_would_leave_counted_nowhere` gagal (3 ≠ 2) |
| Angka dengan grup ribuan berawalan 0 (review M3) | `test_amounts_that_are_refused[0,123|01,234|0.123,45]` gagal pada parser lama (dibaca 123) |
| UI katalog (Task 5) | `AGENT_IDEA_LABEL`, `CHECKLIST_DISCLAIMER`, dan pemeriksaan unit stock di permission dirusak satu per satu: 3 tes Vitest gagal seperti seharusnya |
| Tool agent stock (Task 13) | file tes integrasi gagal `ImportError numbering_lock_key`; tes adversarial gagal (`<stock_item` 0 kali; `tool_not_allowed` di tempat `extra_forbidden`/`invalid_arguments:<KODE>`) sebelum implementasi |
| Provider `scripted` (Task 13) | `make check` pertama: `test_agent_flow` 2 gagal dan `test_agent_controls_api` 1 gagal karena provider mengusulkan ide stock untuk setiap task stock; tes unit baru gagal sebelum ide dibatasi pada task yang memintanya |

## 6. Temuan review dan statusnya

1. **Review independen M1** (Task 1–5): 2 Important + 3 Minor yang dinaikkan menjadi Important (rule set basi tanpa
   peringatan, picker ide 100 terbaru, tes penolakan yang kurang). Semua diperbaiki dengan tes di `43054e9`
   (pembersih menolak joiner, `PUT /stock/items/{id}/task`, peringatan aturan basi, picker ide per status).
2. **Review independen M2** (Task 6–8): 2 Important + 7 Minor yang dinaikkan (takedown saat `SUBMITTED`/
   `UNDER_REVIEW`, tombol setujui bagi peminta non-Owner, `SELF_APPROVAL` tanpa audit, fokus awal dialog,
   CSV massal tanpa nama yang memblokir, `PLATFORM_DISABLED` saat paket). Semua diperbaiki di `1126575`.
3. **Review independen M3** (Task 9–12): 4 Important (I1 CSV longgar, I2 pesan `DUPLICATES_CHANGED`, I3 void
   menjatuhkan duplikat lanjutan, I4 duplikat berbasis himpunan) + 3 Minor yang dinaikkan (grup ribuan berawalan 0,
   pesan `ENCODING`, pencocokan ulang di UI). Semua diperbaiki di `55d0be6`.
4. **Review independen seluruh branch:** agent terpisah pada model paling mampu, hanya-baca, atas
   `5316ec4..8a471f5`: 0 Critical, 3 Important (I1: baris dengan referensi transaksi tidak dianggap duplikat dari
   baris terposting tanpa referensi, jadi bisa terhitung dua kali; I2: pengunggah impor bisa me-void impornya sendiri;
   I3: dokumen Task 14 belum di-commit) dan 5 Minor. M1 (persetujuan tidak membandingkan versi rule set) dinaikkan
   menjadi Important karena ADR-016, DESIGN §21 dan runbook menjanjikan `RULES_CHANGED`. I1, I2 dan M1 diperbaiki
   dengan tes yang gagal lebih dulu, di `2b7538c`; I3 selesai dengan commit dokumentasi ini. Sisanya ditunda (di
   bawah).

**Minor yang ditunda** (dari review M1–M3, tidak ada celah eskalasi):
- entri manual royalti menerima pemisah ribuan ("15.000" dibaca 15 dengan desimal titik);
- nama header tidak dinormalisasi NFC;
- trigger `app.guard_royalty_line_update` membandingkan dengan `<>`, perubahan dari NULL lolos;
- nomor baris salah bila ada baris kosong sebelum header;
- penjaga formula CSV laporan tidak membuang spasi di depan `= + - @`;
- fallback nama file hanya untuk baris tanpa ID aset;
- picker pencocokan menampilkan paling banyak 100 pengajuan diterima dan 100 diturunkan;
- (M1) `changeable_stock_row` mengambil lock baris sebelum pemeriksaan izin; setelah `ITEM_EXISTS` UI tidak menautkan
  item yang ada; `_probe_video` memercayai JSON probe tersimpan tanpa validasi ulang;
- (M2) dialog persetujuan menampilkan kategori teks bebas yang tidak dikirim CSV Adobe; `CHECKLIST_FAILED` saat
  persetujuan menampilkan teks umum; `EXTERNAL_ID_TAKEN` untuk setiap `IntegrityError` pada `ACCEPTED`;
  "Tandai ditolak/diturunkan" tanpa konfirmasi; beberapa tes integrasi tambahan; hitungan takedown dari 100 baris
  pertama per status.
- (review akhir) baris total dengan label di kolom tanggal dibaca `BAD_DATE` dan memblokir impor; `DUPLICATE` yang
  keliru (referensi yang dipakai ulang marketplace) tidak bisa dibatalkan selain dengan pemetaan ulang atau entri
  manual; `1,234` (pemisah `.`) dan `1.234` (pemisah `,`) dibaca 1234, dan DD/MM tertukar dengan MM/DD bila semua
  tanggal ≤ 12; `match_line` dan `approve_posting` bisa deadlock pada impor yang menunggu (satu permintaan 500).

Semua keputusan pembangun (178 ruling) dan 23 minor yang ditunda tercatat di `docs/phase-3/BUILD_RULINGS.md`.

## 7. Belum divalidasi atau belum dikerjakan

- **Pencabutan kunci Anthropic** yang pernah ditempel di percakapan (belum dikonfirmasi).
- **Merge PR #9** dan CI GitHub untuk Phase 3 (§8).
- **Daftar kategori marketplace** dari halaman resmi; mengaktifkan Shutterstock.
- **Laporan royalti asli** dari marketplace untuk menguji pemetaan pertama.
- **Mutu draf metadata dari model nyata** dan biayanya.
- **Produksi:** sama dengan Phase 2 §7 (hosting, IdP dengan MFA nyata, PITR, storage terkelola, egress proxy, WAF,
  alerting).
- **Keputusan yang terbuka:** masa simpan file CSV royalti mentah; kurs dan pembukuan (Phase 5); integrasi API/SFTP
  marketplace (ADR terpisah bila volume naik).
- **Batas login di E2E** (§4): suite mendekati 20 login per menit per IP.
- **Ketidaksesuaian OpenAPI dari Phase 2** (422 diiklankan, API menjawab 400) belum diperbaiki.

## 8. Status GitHub

- **[Pasti]** per 2026-12-20: PR #9 (Phase 2) terbuka, belum di-merge, bisa di-merge, bukan draft; kepala `5316ec4`.
  `main` di `179196b`.
- Branch `phase-3` hanya ada lokal. Setelah PR #9 di-merge: branch kerja dipindah ke `main` terbaru, `phase-3`
  di-rebase (`git rebase --onto origin/main 5316ec4 phase-3` bila PR #9 di-squash), di-push, lalu PR draft Phase 3
  dibuka dan CI GitHub dijalankan. Sampai itu terjadi, semua bukti di laporan ini berasal dari lingkungan lokal.

## 9. Cara mengulang validasi

```bash
make build              # di balik proxy TLS: make build EXTRA_CA_FILE=/path/ca.crt
make up                 # stack + worker scripted + media worker + sandbox
make check              # lint, tipe, tes, scan, bundle canary, gitleaks, pemindai Unicode
make e2e                # di lingkungan ini: PW_CHROMIUM_PATH=/opt/pw-browsers/chromium make e2e
make audit-verify
```

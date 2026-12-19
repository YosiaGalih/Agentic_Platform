# Laporan Validasi — Phase 2 (Creative Studio & Asset Library)

- **Tanggal:** 2026-12-19.
- **Kode yang divalidasi:** branch `claude/vibrant-wozniak-5rf6hg` (PR #9), 41 commit di atas `main` sampai
  `0c86c84`, ditambah perbaikan dari review seluruh branch (§6 butir 4) dan commit dokumen Task 17. Angka tes di
  laporan ini berasal dari kode terakhir, kecuali disebut lain.
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan
  disebut di §7. Label keyakinan: **[Pasti]** berarti ada output perintah, **[Kemungkinan Besar]** berarti
  inferensi kuat, **[Menebak]** berarti asumsi.

## 0. Hal yang perlu diketahui lebih dulu

1. **Belum ada lingkungan produksi.** Semua hasil di laporan ini berasal dari stack Docker Compose lokal dan CI
   GitHub. Object storage-nya VersityGW lokal, tanpa CDN, lifecycle rule, atau replikasi. Prasyarat produksi
   (hosting, IdP dengan MFA, PITR database, storage S3 terkelola, egress proxy, alerting) belum dikerjakan
   (§7).
2. **Model Anthropic tidak dipanggil di Phase 2.** Tool agent kreatif (`draft_creative_brief`,
   `draft_storyboard`) hanya diuji dengan provider `scripted` yang deterministik. Mutu brief dan storyboard dari
   model nyata, serta biaya run kreatif yang sebenarnya, belum diketahui. Angka reservasi ±US$0,56–0,91 per
   panggilan berasal dari estimasi batas atas, bukan dari tagihan (addendum ADR-011).
3. **Video belum dibuat oleh AI.** Sesuai keputusan pemilik produk (opsi C), draf video dirakit FFmpeg dari aset
   yang di-upload. Generasi video AI eksternal menunggu keputusan blueprint §14 #6.
4. **Kunci Anthropic dari smoke test Phase 1 belum terkonfirmasi dirotasi.** Kunci itu pernah ditempel di
   percakapan (Phase 1 §7) dan harus dicabut di Console.

## 1. Ringkasan

| Area | Hasil |
|---|---|
| Exit criteria Phase 2 (upload aset, scan, library; proyek, brief, storyboard, render + QA; review dan persetujuan; delivery ke klien tanpa akun) | terpenuhi di E2E (§3.3, §3.5) **[Pasti]** |
| Backend: ruff, format, mypy strict, bandit, pip-audit | lulus **[Pasti]** |
| Backend: tes unit + integrasi terhadap PostgreSQL 18, Redis 8, VersityGW, ClamAV, dan sandbox media nyata | **2493 lulus**, branch coverage **94,23 %** (gate ≥ 85 %) **[Pasti]** |
| Dev IdP: lint, tipe, tes | 36 tes lulus; lint dan tipe lulus **[Pasti]** |
| Frontend: eslint, tsc, Vitest, build dengan canary secret, npm audit | lulus; **361 tes Vitest** di 26 file **[Pasti]** |
| E2E: Playwright (16 skenario Phase 0/1 + 17 Phase 2) terhadap stack Compose yang dibangun ulang dari kode terakhir | **33 lulus** dalam 1,4 menit **[Pasti]** |
| `make check` sebagai satu perintah | `exit=0` pada working tree yang kodenya sama dengan `f35d871` (2493 + 36 + 361 tes, coverage 94,23 %, gitleaks 73 commit) **[Pasti]** |
| Rantai audit setelah E2E (`make audit-verify`) | ok, 685 entri (kumulatif semua putaran E2E pada database stack yang sama) **[Pasti]** |
| Sandbox media tanpa jaringan | terbukti: `network=none`, hanya `lo`, DNS gagal, IP publik *unreachable* **[Pasti]** |
| Backup dan restore drill object storage (2026-12-13) | 63 dari 63 objek identik; dua uji negatif gagal sesuai harapan (§4) **[Pasti]** |
| Review independen | M1: 3 reviewer, 6 kelompok temuan; M2: 1 Important, 2 Minor, 5 rekomendasi; M3: 7 Minor, 3 catatan rencana; seluruh branch: 1 Important, 5 Minor. Status per temuan di §6 **[Pasti]** |
| CI GitHub | 5 job hijau pada `0c86c84`; 5 job hijau pada `77d6805` (kode perbaikan review seluruh branch) **[Pasti]** |

## 2. Lingkungan uji lokal

- Container Linux; Docker Compose project `kbt-office`. Image `kbt-api:dev` (api, worker, media-worker),
  `kbt-web:dev`, `kbt-dev-idp:dev`, `kbt-media-sandbox:dev`, dan image storage dibangun ulang dari kode yang
  divalidasi (`make build EXTRA_CA_FILE=…`, CA proxy lokal sebagai build secret).
- PostgreSQL 18.7, Redis 8.12.2, VersityGW v1.12.0 (S3), ClamAV 1.5.5, nginx 1.30.9 (edge).
- Container tes terpisah untuk pytest: `kbt-test-pg` (127.0.0.1:55432), `kbt-test-redis` (127.0.0.1:56379),
  `kbt-test-s3` (127.0.0.1:57070/57071), `kbt-test-clamav` (127.0.0.1:53310), dan `kbt-test-sandbox` (spool
  `/tmp/kbt-test-spool`).
- Python 3.13 + uv (lockfile beku), Node.js dengan `npm ci`, Chromium bawaan lingkungan
  (`PW_CHROMIUM_PATH=/opt/pw-browsers/chromium`; CI memasang browsernya sendiri).
- Worker agent memakai provider `scripted` (tanpa kunci, tanpa egress).
- Catatan lingkungan: setelah `make build`, `make up` tidak membuat ulang container sandbox, storage, dan dev-idp
  yang tag image-nya berpindah ke image dari cache build, sehingga container itu masih berjalan dengan image
  lama. Semua container lalu dibuat ulang dengan `--force-recreate` sebelum E2E. Penyebabnya belum diselidiki
  **[Menebak: perbandingan image oleh Compose]**.

## 3. Gate otomatis (lokal)

### 3.1 Backend

| Perintah | Hasil |
|---|---|
| `ruff check app migrations tests` | `All checks passed!` |
| `ruff format --check app migrations tests` | `243 files already formatted` |
| `mypy` (strict) | `Success: no issues found in 137 source files` |
| `bandit -q -r app -c pyproject.toml` | exit 0 (hanya peringatan lama `nosec B104` tanpa temuan di `app/core/config.py`) |
| `pip-audit --strict` | `No known vulnerabilities found` |
| `pytest --cov --cov-fail-under=85` | `2493 passed in 541.61s (0:09:01)`; `Required test coverage of 85% reached. Total coverage: 94.23%` (sebelum perbaikan review seluruh branch, pada `0c86c84`: 2479 lulus, 94,24 %) |

Tes baru Phase 2 (jumlah fungsi tes menurut `grep "def test_"`; kasus parametrik tidak dihitung terpisah):

| Area | File (fungsi) | Isi utama |
|---|---|---|
| Upload dan storage | `test_uploads_api.py` (19), `test_storage.py` (19), `unit/test_upload_declarations.py` (18), `unit/test_storage_admin.py` (7), `unit/test_content_disposition.py` (7) | upload intent dengan deklarasi yang ditandatangani, batas ukuran/tipe, kuota setelah pemeriksaan proyek, matriks akses akun storage per bucket, nama file di `Content-Disposition` |
| Ingest, scan, purge | `test_media_ingest.py` (25), `test_media_jobs.py` (9), `test_media_purge.py` (14), `unit/test_media_ingest_units.py` (20), `unit/test_media_scanner.py` (17), `unit/test_media_magic.py` (9), `unit/test_media_config.py` (13) | ClamAV dengan signature uji, karantina, isi file yang tidak sesuai nama, job mati dan versi terdampar, sisa objek, purge `kbt-incoming` 24 jam, konfigurasi fail closed |
| Sandbox media | `test_sandbox_container.py` (13), `test_render_sandbox.py` (3), `unit/test_sandbox_runner.py` (57), `unit/test_sandbox_probe.py` (27), `unit/test_sandbox_protocol.py` (14), `unit/test_media_spool.py` (48), `unit/test_sandbox_selfcheck.py` (10), `unit/test_sandbox_decode.py` (4), `unit/test_sandbox_imports.py` (2) | container tanpa jaringan dan tanpa secret, batas dari isi hasil decode, job yang ditinggalkan dilepas, protokol spool, import modul terbatas |
| Asset Library | `test_assets_api.py` (11), `test_asset_rights.py` (11), `test_media_urls.py` (13), `unit/test_media_url_issue.py` (2), `unit/test_pagination.py` (7) | baca/arsip/metadata, hak pakai (konfirmasi, cabut, reset), URL bertanda tangan per versi CLEAN, cursor rusak → 400 |
| Creative Studio | `test_creative_projects.py` (28), `test_storyboards.py` (17), `test_agent_creative_tools.py` (7), `unit/test_storyboard_spec.py` (17), `unit/test_creative_rules.py` (5), `unit/test_project_status.py` (6) | proyek, seleksi aset, brief berversi, persetujuan brief, storyboard bertipe dan validasi bisnis, tool agent draf, mesin status |
| Render dan QA | `test_renders.py` (15), `test_media_render.py` (13), `test_versions_api.py` (9), `unit/test_render_builder.py` (19), `unit/test_render_property.py` (2), `unit/test_render_protocol.py` (15), `unit/test_render_qa.py` (34), `unit/test_render_runner.py` (18), `unit/test_media_render_units.py` (21) | argv dan filtergraph hanya dari enum dan angka terbatas (property test), QA hitam/beku/diam/durasi, satu render aktif per proyek, versi dan `version_inputs`, render gagal kembali ke `REVIEW` bila versi terakhir belum diputuskan |
| Review dan delivery | `test_review.py` (25), `test_delivery.py` (16), `test_delivery_public.py` (14), `unit/test_delivery_tokens.py` (5) | komentar bertimestamp, keputusan dengan step-up, buka kembali, pencabutan `SUPERSEDED`, link dengan hash rahasia, redeem publik dengan 404 seragam, rate limit dan lockout, `blocked_reason` |
| Role database | `test_media_db_roles.py` (29) | grant role media dan agent, policy INSERT restrictive, trigger perpindahan status per role, akses baca terbatas ke `review_decisions` |

File Phase 0/1 yang diperbarui antara lain `test_policy.py` (matriks permission Phase 2), `test_api_surface.py`,
`test_route_inventory.py` (route publik redeem), `test_migrations.py` (round-trip `0003`/`0004` dan rollback guard
`0004`), dan `test_agent_adversarial.py` (tool kreatif).

### 3.2 Dev IdP dan frontend

| Perintah | Hasil |
|---|---|
| dev IdP: `pytest`, `ruff check`, `ruff format --check`, `mypy` | `36 passed`; `All checks passed!`; `2 files already formatted`; `no issues found in 1 source file` |
| frontend: `npx vitest run` | `Test Files 26 passed (26)`, `Tests 361 passed (361)` |
| frontend: `npx tsc --noEmit` | exit 0 |
| frontend: `npm run lint` (`eslint --max-warnings=0 .`) | exit 0 |
| `make bundle-check` (build dengan canary secret) | `scanned 1869 build files for 4 canary value(s) and 87 source files for NEXT_PUBLIC_* references` → `OK` |
| `npm audit --omit=dev` | `found 0 vulnerabilities` |

Tes Vitest baru Phase 2: `assets.test.tsx` (22), `assetDetail.test.tsx` (26), `upload.test.ts` (13),
`media.test.ts` (2), `studio.test.tsx` (7), `studioProject.test.tsx` (15), `studioProduction.test.tsx` (16),
`storyboardDraft.test.ts` (12, termasuk skema storyboard terhadap OpenAPI), `videoPlayer.test.tsx` (13),
`studioReview.test.tsx` (27), `redeem.test.tsx` (10), `focus.test.tsx` (4), `sidebar.test.tsx` (6).

### 3.3 End-to-end (`PW_CHROMIUM_PATH=/opt/pw-browsers/chromium npx playwright test --trace off`)

`33 passed (1.4m)` terhadap stack yang dibangun ulang dari kode terakhir, dengan database di migrasi `0004` (putaran sebelumnya, 2026-12-18 pada `0c86c84`: 33 lulus).

| Skenario Phase 2 | Yang dibuktikan |
|---|---|
| Creative Op meng-upload video; worker memindai; pratinjau dan unduhan dari storage privat | status "Diproses" → "Siap"; thumbnail dari origin aplikasi dengan `nosniff`, CSP `sandbox`, `no-store`; PUT ke URL itu 405, tanda tangan yang diubah atau dihapus 403; durasi 0:02 dan 320 × 240 dari probe; pratinjau `video/mp4` diputar ±2 detik; unduhan file asli bernama `clip_a.mp4` |
| File yang isinya tidak sesuai nama ditolak worker | status "Ditolak" dengan pemberitahuan; tombol "Unduh file asli" tidak ada; API URL file asli → 409 |
| Owner meng-upload foto ke KOPI BUKA TUTUP dan mengonfirmasi hak pakainya | status "Siap", resolusi 64 × 48 dari hasil probe; hak pakai "Belum dikonfirmasi" → "Dikonfirmasi oleh Owner Demo" dengan catatan |
| Marketing Op melihat aset KOPI tanpa file asli, dan tidak melihat unit lain | foto KOPI tampil, video Stock tidak; tanpa panel upload, tombol unduh asli, dan form hak pakai; API: URL file asli 403, aset unit lain 404, daftar unit klien 403 |
| Owner menemukan unduhan asli dan penolakannya di audit | baris audit unduhan asli dan baris `authz.denied` yang menyebut percobaannya, difilter per aksi |
| Halaman aset, thumbnail, dan pemutar berjalan di bawah CSP nonce | tanpa pelanggaran CSP |
| Creative Op membuat proyek, memilih dua klip dan musik, menambah foto klien, menulis brief | foto klien terikat ke proyek (`CLIENT_PROVIDED`); 4 aset terpilih; brief v1 berstatus Draf; Creative Op tidak punya tombol setujui dan API approve → 403 |
| Owner menyetujui brief | status BRIEF_APPROVED |
| Storyboard dua klip, foto, dan musik; render lulus QA dan bisa diputar untuk review | storyboard 3 adegan, perkiraan 4,5 detik; render 202 dengan `Idempotency-Key`; QA "Lulus semua pemeriksaan QA."; status Review; 4 input dengan hak pakai 0 dari 4; diputar dari URL same-origin |
| Versi yang dijeda meminta URL baru sebelum seek di akhir umur URL | `page.clock` maju 5 menit; seek mendarat di posisi yang diminta |
| Operator berkomentar pada satu momen dan pada keseluruhan versi, tetapi tidak bisa memutuskan | komentar bertimestamp; tombol keputusan tidak ada |
| Owner melompat ke momen yang dikomentari dan menyetujui versi | step-up, status APPROVED |
| Delivery menunggu hak pakai setiap input; Owner mengonfirmasi lalu membuat link yang ditampilkan sekali | tombol link terkunci sampai semua input CONFIRMED; rahasia hanya tampil sekali |
| Klien mengunduh versi yang disetujui dengan link, tanpa akun | redeem publik, unduhan MP4 |
| Storage menolak unduhan: halaman tetap dan menawarkan coba lagi | URL ber-signature salah tidak memindahkan halaman |
| Rekan yang masuk juga bisa memakai link; pencabutan langsung menghentikannya | redeem 200, daftar menampilkan "2 dari 3 unduhan"; setelah dicabut: `REVOKED` "dicabut manual", redeem 404 dan halaman "Link ini tidak dapat dipakai." |
| Unit lain tidak melihat proyek maupun versinya | proyek tidak ada di daftar Creative Studio; API proyek, versi, delivery, dan keputusan → 404 |

Skenario Phase 0 dan Phase 1 tetap lulus.

### 3.4 Secret dan karakter tersembunyi

| Pemeriksaan | Hasil |
|---|---|
| `python3 scripts/check-hidden-unicode.py` | `no hidden Unicode characters in source files` |
| gitleaks (riwayat Git penuh) | `73 commits scanned` … `no leaks found` |
| Commit perbaikan dipindai sebelum commit (`gitleaks git --pre-commit --staged`) | `no leaks found` untuk kedua commit perbaikan (`f35d871`, `77d6805`) |
| Tanda tangan URL storage di log stack setelah E2E | 0 kemunculan `X-Amz-Signature`, `X-Amz-Credential`, `Signature=`, `sk-ant`, atau `authorization:` di log edge (2.800 baris, termasuk 122 request `/kbt-media/`), api, worker, media-worker, web, storage, dan sandbox |

### 3.5 Pemetaan exit criteria

| Kriteria (DESIGN §2) | Bukti |
|---|---|
| Aset di-upload, dipindai, disimpan privat, tampil di library per unit | E2E skenario 1–6; `test_media_ingest.py`, `test_uploads_api.py`, `test_storage.py` |
| Proyek dengan brief yang disetujui manusia | E2E skenario 7–8; `test_creative_projects.py` |
| Storyboard bertipe dirender di sandbox dan lolos QA | E2E skenario 9; `test_render_sandbox.py`, `test_media_render.py`, `test_render_property.py` |
| Review bertimestamp dan persetujuan dengan step-up | E2E skenario 11–12; `test_review.py` |
| Delivery ke klien tanpa akun, dengan hak pakai diperiksa di setiap redeem | E2E skenario 13–16; `test_delivery.py`, `test_delivery_public.py` |
| Isolasi unit bisnis | E2E skenario 4 dan 17; `test_business_unit_isolation.py`, `test_media_db_roles.py` |
| Jejak audit | E2E skenario 5; `make audit-verify` ok |

## 4. Pemeriksaan operasional (manual, tercatat)

| Pemeriksaan | Perintah | Hasil |
|---|---|---|
| Stack dengan image baru | `make build EXTRA_CA_FILE=…`, lalu `docker compose up -d --no-build --force-recreate --wait` | 11 layanan `healthy`; `migrate` dan `storage-init` exited 0; database di revisi `0004_review_after_failed_render`; role `kbt_media` punya `SELECT` pada `review_decisions.version_id` |
| Readiness | `GET /readyz` di dalam container api | `{"status":"ready","checks":{"database":true,"redis":true,"rbac_mirror":true,"agent_registry":true}}` |
| Isolasi sandbox media | `docker inspect` dan `socket.create_connection` dari dalam sandbox | `network=none`, root filesystem read-only, user `10100:10100`, `cap_drop ALL`, `pids_limit 64`; hanya interface `lo`; `api.anthropic.com`, `storage`, `postgres` → `gaierror` (DNS gagal), `1.1.1.1` → `Network is unreachable`; tidak ada variabel lingkungan rahasia |
| Antrean setelah E2E | query di `app.media_jobs`, `app.agent_jobs`, `app.asset_versions`, `app.render_jobs` (cara akses: MEDIA_OPERATIONS §4) | `media_jobs`: INGEST 46, PURGE 13, RENDER 7, semuanya `DONE`; `agent_jobs`: PLAN 18, EXECUTE 6, semuanya `DONE`; tidak ada job `DEAD`; versi CLEAN 47, REJECTED 6, tidak ada yang tertahan di `SCANNING`; render SUCCEEDED 7 (kumulatif beberapa putaran E2E pada database stack yang sama) |
| Umur signature ClamAV | log media-worker | `clamav_signatures_stale`, `age_days` 20,2: image ClamAV yang dipatok sudah 20 hari. Di lokal ini hanya peringatan; di staging/produksi setiap ingest akan ditolak (`CLAMAV_SIGNATURES_STALE`) sampai image dinaikkan atau freshclam lewat egress proxy diaktifkan (§7) |
| Integritas audit | `make audit-verify` | `{"entries_checked": 685, "first_bad_seq": null, "ok": true}` |
| Backup object storage (2026-12-13) | `make backup-storage` | arsip 9.809.920 byte, 121 entri, mode 0600, ±0,6 detik |
| Restore drill storage (2026-12-13) | `make storage-restore-drill` | 3 bucket, 63 objek, 63 identik dengan live, 0 berubah, 0 baru; volume drill terhapus |
| Restore in-place storage (2026-12-13) | BACKUP_RESTORE §7.3 | setelah `buckets/` dihapus dan di-restore: 63 dari 63 objek identik; seluruh E2E saat itu lulus (32 passed) |

## 5. Bukti bahwa pemeriksaan bisa gagal (non-vakum)

| Pemeriksaan | Kegagalan yang terjadi |
|---|---|
| Restore drill storage | arsip tanpa `--xattrs` → exit 1 dengan 83 masalah; satu byte diubah di dalam arsip → exit 1, "differs from the live object with the same ETag" |
| Policy INSERT restrictive (review M1) | sebelum policy dipasang, 9 dari 10 bentuk baris yang hanya boleh ditulis worker diterima role API |
| Purge `kbt-incoming` (review M1) | tes baru di `test_media_purge.py` gagal pada kode lama: objek yang di-PUT ulang setelah ingest tidak pernah dihapus |
| Cursor rusak (review M1) | kode lama menjawab 500 untuk id bukan string, waktu di luar tahun 1–9999, dan `seq` di atas `bigint` |
| Log tanda tangan (review M1) | config nginx lama menulis tanda tangan URL dan kode OIDC ke error log; tes DEBUG botocore gagal pada kode lama |
| Sandbox (review M1) | kode lama berhenti dengan `FileNotFoundError` bila direktori job hilang tepat setelah klaim |
| Render gagal saat `REVIEW` (review seluruh branch) | dengan `render.py` lama, `test_a_render_requested_in_review_that_fails_qa_puts_the_project_back_in_review` dan `…_fails_before_qa_…` gagal (proyek tertahan di `EDITING`); `test_project_status.py` gagal 2 kasus sebelum `EDITING → REVIEW` ditambahkan; trigger 0003 menolak `EDITING → REVIEW` untuk role media |
| `blocked_reason` (review seluruh branch) | 4 tes backend dan 1 tes Vitest gagal sebelum implementasi |
| Rollback migration `0004` | `test_0004_rolls_back_to_the_0003_project_guard` membandingkan `pg_get_functiondef` byte demi byte; versi pertama migration gagal karena baris kosong dan spasi di akhir berbeda |

## 6. Temuan review dan statusnya

1. **Review independen M1** (2026-12-12, tiga reviewer: API, upload/storage, media; rincian di
   IMPLEMENTATION_PLAN setelah Task 7). Enam kelompok temuan, semuanya diperbaiki dengan tes:
   frontend Asset Library, batas media dari isi file, pemulihan worker dan sandbox, purge `kbt-incoming`, temuan
   API (cursor, scope, 403 teraudit, skema PATCH), serta log dan upload (tanda tangan di log, kuota, policy RLS
   restrictive). **Satu temuan di luar cakupan belum dikerjakan:** OpenAPI mengiklankan 422
   `HTTPValidationError`, padahal API menjawab 400 `VALIDATION_FAILED` (§7).
2. **Review independen M2** (Task 8–13): Important "role worker agent lebih longgar dari dokumentasi" →
   diperbaiki di database (trigger `trg_creative_projects_guard`, policy INSERT restrictive). Rekomendasi 4
   (spec tersimpan yang tidak valid membuat daftar 500) → diperbaiki. Minor 1, Minor 2, Rekomendasi 3 (URL
   pemutar) → diperbaiki. Rekomendasi 5 (kuota render) → ditunda, keputusan produk (§7). Enam catatan lain
   diterima dengan alasan tertulis.
3. **Review independen M3** (`c8605fe..1726444`): 7 Minor dan 3 catatan rencana, diperbaiki di `0c86c84`.
   Tersisa: kunci rate limit per /64 untuk IPv6 (tindak lanjut, juga berlaku untuk login) dan keputusan produk
   membatalkan "buka kembali" (§7).
4. **Review independen seluruh branch** (2026-12-19, `179196b..0c86c84`, 41 commit, 274 file; vonis "With
   fixes", tanpa Critical):

   | # | Temuan | Status | Tes |
   |---|---|---|---|
   | Important | Dokumen yang di-commit menunjuk ADR-015 dan laporan ini, yang belum di-commit | diperbaiki dengan commit dokumen Task 17 | — |
   | Minor 1 | Render ulang yang diminta saat `REVIEW` lalu gagal membuat proyek tertahan di `EDITING` dengan versi yang belum diputuskan tetapi tidak bisa diputuskan | diperbaiki: migration `0004_review_after_failed_render`, `_status_after_failure`, transisi `EDITING → REVIEW` | `test_a_render_requested_in_review_that_fails_qa_puts_the_project_back_in_review`, `test_a_render_requested_in_review_that_fails_before_qa_puts_the_project_back_in_review`, `test_a_failed_render_after_a_decision_leaves_the_project_in_editing`, `test_media_worker_puts_a_project_in_review_only_with_a_version_to_review`, `test_media_role_reads_only_which_versions_were_decided`, `test_0004_rolls_back_to_the_0003_project_guard` |
   | Minor 2 | Daftar link menampilkan ACTIVE padahal hak pakai input memblokir setiap redeem | diperbaiki: `blocked_reason` dan label "Tertahan" | `test_the_list_says_what_stops_an_active_link`, `test_the_first_block_the_redeem_meets_is_the_one_listed`, Vitest `says when an active link cannot be used yet, and why` |
   | Minor 3–5 + catatan | Output render di Asset Library, redeem membaca hak pakai tanpa lock, invarian lintas baris di service, aset diarsipkan tetap CONFIRMED, upload `CLIENT_PROVIDED` ke proyek yang disetujui, tanpa upload versi baru | ditunda dengan sadar, tanpa celah eskalasi menurut reviewer (DESIGN §21 butir 14) | — |

## 7. Belum divalidasi atau belum dikerjakan

- **Rotasi kunci Anthropic dari smoke test Phase 1** (belum dikonfirmasi).
- **Produksi:** hosting, IdP dengan MFA nyata, PITR database, storage S3 terkelola dengan lifecycle rule
  (`kbt-incoming`), CDN, egress proxy dengan allowlist host, WAF, alerting (antrean media menumpuk, karantina,
  signature ClamAV basi, render gagal beruntun), scan CVE image container, satu sandbox per job.
- **Signature ClamAV:** image yang dipatok membawa signature berumur 20 hari (§4). Staging dan produksi menolak
  ingest dengan signature basi, jadi sebelum go-live harus ada image yang dinaikkan berkala atau freshclam lewat
  egress proxy (MEDIA_OPERATIONS §6).
- **Perilaku model nyata** untuk tool kreatif, dan biaya run kreatif pada volume nyata.
- **Ketidaksesuaian OpenAPI:** 422 `HTTPValidationError` diiklankan di 69 dari 83 operasi, padahal API menjawab 400
  `VALIDATION_FAILED`; `TaskUpdate.title` diiklankan nullable. Klien yang dibangkitkan dari OpenAPI akan salah
  menangani error validasi.
- **Rate limit IPv6:** kunci per alamat, bukan per /64; satu klien IPv6 bisa memakai banyak alamat (redeem,
  login, middleware).
- **Batas mutu render yang diketahui:** font overlay tanpa CJK, Arab, dan emoji; `freezedetect` bisa
  menggagalkan klip yang memang diam; ambang hitam untuk footage gelap.
- **Objek yatim setelah restore** dump + arsip storage yang tidak sepasang (BACKUP_RESTORE §7.4); belum ada alat
  rekonsiliasi.
- **Uji beban:** render bersamaan, antrean media, dan redeem publik di bawah beban.
- **Keputusan produk yang terbuka:** membatalkan "buka kembali" yang keliru; kuota render per pengguna/unit;
  font overlay; menaikkan `AGENT_RUN_BUDGET_USD` ke 2,00 bila run kreatif dipakai rutin.

## 8. Status GitHub

- PR #9 (Phase 2): CI hijau pada `0c86c84` dan `77d6805` (backend, frontend, dev IdP, secret scan, E2E); `mergeable_state` `clean`. Dikeluarkan dari draft setelah commit laporan ini. Belum di-merge: merge adalah keputusan pemilik produk.
- `main` = branch default; **belum diproteksi** (`GET /branches/main/protection` → 404 "Branch not protected").
- PR Dependabot #1, #2, #3, #6 menargetkan branch lama; perlu ditutup atau dibuat ulang terhadap `main`.

## 9. Cara mengulang validasi

```bash
make build              # di balik proxy TLS: make build EXTRA_CA_FILE=/path/ca.crt
make up                 # stack + worker scripted + media worker + sandbox
make check              # lint, tipe, tes, scan, bundle canary, gitleaks, pemindai Unicode
make e2e                # di lingkungan ini: PW_CHROMIUM_PATH=/opt/pw-browsers/chromium make e2e
make audit-verify
make backup-storage && make storage-restore-drill
```

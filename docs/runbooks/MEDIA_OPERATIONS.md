# Runbook — Operasi media (Phase 2)

- **Lingkup:** media worker (`python -m app.media_worker`), sandbox FFmpeg (`media-sandbox`), clamd (`clamav`),
  volume spool (`mediaspool`), dan purge retensi. Berlaku untuk lokal (Docker Compose). Bagian produksi ditandai
  **[PRODUKSI]** dan belum tervalidasi karena belum ada lingkungan produksi. Review dan link delivery ada di
  §11–§12. Backup dan restore object storage ada di `BACKUP_RESTORE.md` §7.
- **Terkait:** `docs/phase-2/DESIGN.md` §4–§8 dan §15, as-built Task 4–5, 11, 12, 14, dan 15 di
  `docs/phase-2/IMPLEMENTATION_PLAN.md`, `INCIDENT_RESPONSE.md`, `SECRET_MANAGEMENT.md`.

## 1. Komponen

| Komponen | Peran | Secret |
|---|---|---|
| `media-worker` | Mengklaim job `INGEST`/`RENDER`/`PURGE`, dan sejak Phase 7 `DRAW_STILLS`/`DRAW_VIDEO`/`FINALIZE_VIDEO` (video otomatis, `VIDEO_OPERATIONS.md`) (lease 600 s, diperbarui tiap 60 s). Ingest: mengunduh upload ke spool, memeriksa ukuran, SHA-256, magic, dan markup, lalu meminta clamd memindai dan sandbox menjalankan probe, decode, dan derivatif. Render: menyalin file asli input ke spool, meminta sandbox merender, clamd memindai hasilnya, dan sandbox menjalankan QA dan derivatif (§10). Menyimpan hasil ke `kbt-media` atau `kbt-quarantine`, lalu menulis status, audit, dan notifikasi. | `media_database_url` (role `kbt_media`, dipasang sebagai `database_url`), `storage_media_credentials`, `audit_hmac_keys` |
| `media-sandbox` | Menjalankan ffprobe/FFmpeg, dan program gambar Skia, untuk job di spool. Tanpa jaringan, tanpa secret, uid 10100. | — |
| `clamav` | clamd (INSTREAM). Signature berasal dari image yang dipatok; freshclam tidak berjalan. | — |

Hanya boleh ada **satu media worker per spool**. Saat start, worker menghapus semua direktori job miliknya di
spool. Job yang terputus diklaim ulang setelah lease-nya habis. Sandbox melepas job yang direktorinya dihapus
worker dalam sekitar satu detik (`sandbox.job_abandoned`): tool-nya dihentikan dan tidak ada hasil yang ditulis.

Akses storage akun `media` (DESIGN §4): baca/hapus `kbt-incoming`, tulis/baca/hapus `kbt-media`, tulis/hapus
`kbt-quarantine`. `storage-init` menerapkan ulang policy setiap `make up`, jadi perubahan matriks berlaku setelah
`make up` berikutnya.

## 2. Menjalankan dan membaca log

```bash
make up                                     # termasuk media-worker, media-sandbox, clamav
docker compose logs -f media-worker         # log JSON media worker
docker compose logs -f media-sandbox        # log JSON sandbox (event sandbox.*)
docker compose ps media-worker media-sandbox clamav
```

Upload atau unduhan yang gagal di edge tidak muncul di error log edge. nginx menulis request line lengkap,
termasuk tanda tangan di query string, ke setiap pesan error, jadi error di `/kbt-incoming/` dan `/kbt-media/`
tidak dicatat. Cari status dan `upstream_status` request itu di access log (`docker compose logs edge`, path
tanpa query), lalu penyebabnya di `docker compose logs storage`.

Healthcheck:
- `media-worker` menulis `/tmp/media-worker-heartbeat` tiap 5 s, dan dianggap unhealthy bila file itu lebih
  tua dari 60 s.
- `media-sandbox` menyentuh `/spool/sandbox-heartbeat`, dan dianggap unhealthy bila file itu lebih tua dari
  30 s.

## 3. Sinyal di log

| Event | Arti | Tindakan |
|---|---|---|
| `media_worker_started` | Worker hidup. `spool_wiped` = jumlah direktori job lama yang dihapus. | — |
| `media_readiness_changed` | `sandbox_jobs: false` berarti upload dan render tidak diklaim. Field `clamd`, `sandbox`, dan `spool` menunjukkan penyebabnya. | §4 |
| `spool_permissions_weak` | Izin spool lebih lemah dari tata letak yang benar (volume lama). | §5 |
| `clamav_signatures_stale` | Signature lebih tua dari `CLAMAV_MAX_SIGNATURE_AGE_DAYS`. Di lokal/test hanya peringatan. | §6 |
| `ingest_done` | Satu upload selesai: `outcome` CLEAN/QUARANTINED/REJECTED, plus `code`. | — |
| `ingest_failed` | Job mati, dan versinya menjadi REJECTED (`INGEST_UNAVAILABLE` atau `INGEST_FAILED`). | §7 |
| `sandbox_result_invalid` (error) | Sandbox melanggar protokol, jadi mungkin sudah disusupi. Untuk render, field `render_id` menyebut rendernya. | §7, `INCIDENT_RESPONSE.md` |
| `media_job_lease_expired` | Worker mati di tengah job, dan job diantrikan ulang. | Cek kenapa worker restart. |
| `media_fail_target_error` (error) | Target job yang mati gagal ditutup (biasanya database): versi upload tidak ditolak, atau render tidak digagalkan. Reclaim berikutnya, paling lama sekitar 60 s kemudian, menutupnya lewat sweep. | Bila berulang, periksa database. |
| `media_version_stranded` | Reclaim menemukan versi upload yang masih `SCANNING` tanpa job INGEST aktif, lalu menolaknya `INGEST_UNAVAILABLE`. | Cari `media_fail_target_error` sebelumnya dan `last_error_code` job-nya (§4). |
| `media_render_stranded` | Reclaim menemukan render aktif tanpa job RENDER yang hidup, lalu menggagalkannya `RENDER_UNAVAILABLE` (proyek kembali ke `EDITING`). | Sama dengan `media_version_stranded` (§10). |
| `media_leftovers_kept` | Storage tidak terjangkau saat menghapus sisa objek versi REJECTED/QUARANTINED. Objek di `prefix` tetap ada. | §8 |
| `render_done` | Satu render selesai: `outcome` SUCCEEDED/QA_FAILED/FAILED/SKIPPED (render sudah tidak aktif), plus `code`. | Bila gagal → §10 |
| `render_failed` | Job render mati, dan rendernya digagalkan (`RENDER_UNAVAILABLE` atau `RENDER_ERROR`). `applied: false` berarti render itu sudah selesai lebih dulu. | §10 |
| `render_input_missing`, `render_input_integrity_failed` (error) | File asli sebuah input hilang dari `kbt-media`, atau byte-nya berbeda dari yang diterima saat ingest (`version_id`). | §10 |
| `render_output_detected` (error) | clamd mendeteksi sesuatu di video hasil render (`signature`). Inputnya bersih, jadi sandbox mungkin disusupi, atau ini false positive. | Perlakukan seperti `sandbox_result_invalid`. |
| `render_plan_invalid` (error) | Storyboard yang lolos validasinya ditolak protokol sandbox yang lebih ketat. | Bug: laporkan dengan `render_id`. |
| `render_leftovers_kept` | Storage tidak terjangkau saat menghapus objek render yang gagal. Objek di `prefix` tetap ada. | §10 |
| `storyboard_unreadable` (API) | Versi storyboard tersimpan tidak lagi memenuhi aturan storyboard saat ini (`storyboard_id`, `errors` = jumlah kesalahan). | §10 |
| `sandbox.job_abandoned` | Sandbox melepas job yang direktorinya dihapus worker (timeout, lease hilang, worker restart). | Sesekali wajar. Bila sering, cari `media_job_transient_failure` di log worker. |
| `sandbox.claim_failed`, `sandbox.result_not_written` | Sandbox tidak bisa mengklaim job atau menulis hasilnya. Field `error` berisi nama errno, misalnya `ENOSPC`. Worker menganggapnya timeout dan mencoba ulang. | Periksa ruang dan izin volume spool (§5). |
| `media_purge_done` | Hasil purge: jumlah per jenis, plus `errors`. | Bila `errors` tidak kosong → §8 |
| `incoming_purge_deferred` | Storage tidak terjangkau saat ingest menghapus objek incoming. Pass final purge menghapusnya 24 jam setelah complete. | — |

## 4. Upload tertahan di `SCANNING`

Worker hanya mengklaim `INGEST` dan `RENDER` bila tiga syarat terpenuhi: clamd menjawab `PING`, heartbeat
sandbox lebih muda dari 30 s, dan (di staging/production) izin spool aman. Bila salah satu gagal, hanya
`PURGE` yang berjalan. Upload tetap `SCANNING` dan tidak pernah dianggap bersih; render tetap `QUEUED`.

1. Cari komponen yang bermasalah: `docker compose logs media-worker | grep media_readiness_changed`.
2. clamd: periksa `docker compose ps clamav`. Setelah start, clamd butuh waktu untuk memuat signature
   (healthcheck memberi 180 s).
3. Sandbox: periksa `docker compose ps media-sandbox`. Bila heartbeat basi, jalankan
   `docker compose restart media-sandbox`.
4. Kegagalan sementara dicoba ulang sampai 3 kali dengan backoff. Setelah itu versi menjadi `REJECTED` dengan
   kode `INGEST_UNAVAILABLE`, dan pengunggah harus mengunggah ulang.
5. Versi yang job-nya sudah mati tetapi masih `SCANNING` (penolakannya gagal, `media_fail_target_error`) ditolak
   otomatis oleh reclaim berikutnya, sekitar satu menit setelah worker berjalan (`media_version_stranded`).
   Jadi upload yang tetap `SCANNING` selagi worker sehat selalu punya job `QUEUED` atau `RUNNING`: periksa
   antreannya dengan query di bawah. Job yang mati tidak perlu diantrikan ulang secara manual.

Untuk melihat antrean di lokal (psql sebagai superuser database lokal; nilai password tidak dicetak):

```bash
PGPASSWORD="$(cat .secrets/postgres_password)" docker compose exec -T -e PGPASSWORD postgres psql -U postgres -d kbt \
  -c "SELECT kind, status, attempts, last_error_code, run_after FROM app.media_jobs ORDER BY created_at DESC LIMIT 20;"
```

## 5. Volume spool dari sebelum tata letak sticky

Docker hanya menyalin `/spool` dari image ke volume ketika volume itu masih kosong. Volume yang dibuat sebelum
Task 5 tetap memakai mode lama: milik `10100:10100` dengan mode 2770, tanpa sticky bit. Dengan mode ini, sandbox
bisa mengganti nama direktori job buatan worker.

Gejalanya adalah `spool_permissions_weak` dengan kode seperti `SPOOL_NOT_STICKY_SETGID` atau `SPOOL_OWNER`. Di
staging/production, worker juga berhenti menerima upload.

Spool tidak menyimpan data yang harus bertahan: file asli tetap ada di `kbt-incoming` sampai job selesai.
Jadi volumenya cukup dibuat ulang:

```bash
docker compose stop media-worker media-sandbox
docker compose rm -f media-worker media-sandbox
docker volume rm kbt-office_mediaspool
make up
```

Hasilnya bisa dicek dengan `docker compose exec media-sandbox ls -lnd /spool /spool/jobs`. Keduanya harus
`drwxrws--T` milik `0 10100`.

## 6. Signature ClamAV

- Compose tidak menjalankan freshclam. Signature berasal dari image `clamav/clamav-debian` yang dipatok dengan digest
  di `docker-compose.yml`. Setiap versi aset mencatat engine, versi signature, dan tanggal signature.
- Untuk melihat versi yang sedang dimuat: `docker compose exec -T clamav sh -c 'echo VERSION | nc -w 3 127.0.0.1 3310'`.
  Pada 2026-12-28 hasilnya `ClamAV 1.5.5/28224/Mon Dec 28 06:25:39 2026`.
- Batas umur diatur `CLAMAV_MAX_SIGNATURE_AGE_DAYS` (bawaan 7). Di lokal/test, signature yang lebih tua hanya
  memicu peringatan. Di staging/production, ingest gagal-tertutup dengan `CLAMAV_SIGNATURES_STALE`: job dicoba
  ulang, lalu versinya menjadi `INGEST_UNAVAILABLE`.
- **[PRODUKSI]** Sebelum staging/production dipakai, pilih salah satu:
  - naikkan pin image setiap minggu (digest baru, lalu jalankan `make test-services` dan test media); atau
  - jalankan freshclam lewat egress proxy yang hanya mengizinkan mirror resmi ClamAV.

  Tanpa salah satunya, semua upload ditolak setelah signature berumur 7 hari.

## 7. Upload ditolak atau dikarantina

Kode alasan tersimpan di versi aset (`reason_code`) dan di audit (`asset.ingest.rejected` atau
`asset.scan.quarantined`).

- `UPLOAD_NOT_FOUND`, `UPLOAD_SIZE_MISMATCH`, `SHA256_MISMATCH`: file di storage berbeda dari yang dideklarasikan.
  Pengunggah perlu mengunggah ulang.
- `TYPE_MISMATCH`: isi file tidak sesuai ekstensinya. Contohnya PNG bernama `.mp4`, MOV tanpa `ftyp`, atau file
  EICAR utuh.
- `EMBEDDED_MARKUP`: ada HTML/SVG di 1445 byte pertama file.
- Kode dari probe atau decode (DESIGN §6.1 dan §6.2), misalnya `DECODE_FAILED`, `CODEC_NOT_ALLOWED`, atau
  `TOO_LONG`. Batas resolusi dan durasi juga berlaku pada isi file. `DECODE_FAILED` dengan
  `exceeds specified max pixel count` di log sandbox berarti ada gambar atau frame di dalam file yang lebih besar
  dari batas, walaupun header-nya kecil. `TOO_LONG` juga dipakai bila file diputar lebih lama dari yang diklaim
  header-nya. `MULTIPLE_IMAGES`: file PNG memuat lebih dari satu gambar.
- Kode langkah sandbox: `PROBE_*`, `DECODE_*` dan `DERIVATIVE_*` (`_FAILED`, `_TIMEOUT`, `_OUTPUT_TOO_LARGE`).
  `DERIVATIVE_TOO_LARGE` berarti thumbnail atau pratinjau melampaui plafon 8 MiB/64 MiB. Bila kode `_TIMEOUT`
  sering muncul untuk file yang wajar, periksa beban host sandbox sebelum menaikkan batas apa pun.
- `SANDBOX_RESULT_INVALID`: perlakukan sebagai insiden (`INCIDENT_RESPONSE.md`). Simpan log worker dan sandbox,
  buat ulang container sandbox (`docker compose up -d --force-recreate media-sandbox`), lalu periksa image-nya.
- `INGEST_UNAVAILABLE`: retry habis karena clamd, sandbox, atau storage tidak tersedia; atau versinya
  ditolak reclaim karena job-nya mati tanpa penolakan (§4 langkah 5). Penyebabnya ada di `last_error_code`
  job tersebut.
- `INGEST_FAILED`: bug di worker. Job menjadi `DEAD`, dan `last_error_code` berisi nama kelas exception. Baca log
  error worker.

File yang dikarantina disimpan di `kbt-quarantine/<unit>/<version>` selama 30 hari. Jangan unduh file itu ke
mesin kerja.

## 8. Retensi (purge)

Job `PURGE` berjalan saat start dan tiap jam. Hanya satu yang aktif pada satu waktu, dan purge tetap berjalan
walaupun clamd atau sandbox mati.

| Yang dibersihkan | Kapan | Setting |
|---|---|---|
| Upload intent `PENDING` yang kedaluwarsa | Menjadi `EXPIRED`, dan objek incoming-nya langsung dihapus | `UPLOAD_INTENT_TTL_SECONDS` (86400) |
| Objek incoming, pass final yang menandai intent (`incoming_purged_at`) | 24 jam setelah intent kedaluwarsa, atau setelah complete bila versinya sudah diputuskan | `MEDIA_INCOMING_RETENTION_HOURS` |
| File karantina | 30 hari. Status dan alasan versi tetap disimpan. | `MEDIA_QUARANTINE_RETENTION_DAYS` |
| Catatan unduhan delivery | 365 hari | `DELIVERY_DOWNLOAD_RETENTION_DAYS` |
| File versi video otomatis yang tidak menjadi final, beserta cuplikannya | 30 hari setelah proyeknya final, atau 90 hari setelah perubahan terakhir (`VIDEO_OPERATIONS.md` §7). Bisa digambar ulang tanpa biaya | — (di kode) |
| Direktori job basi di spool | Lebih tua dari `MEDIA_SANDBOX_TIMEOUT_SECONDS` + 10 menit | — |
| Objek `kbt-media` milik versi REJECTED/QUARANTINED (sisa percobaan yang hasilnya tidak tercatat), dan salinan karantina milik versi REJECTED | Saat keputusan dibuat, oleh worker, best effort (bukan job `PURGE`) | — |

Objek incoming dari versi yang masih `SCANNING` tidak pernah dihapus. Ingest menghapus objek incoming begitu
selesai, tetapi tidak menandai intent: URL upload masih berlaku sampai 5 menit, dan PUT yang dimulai tepat waktu
boleh selesai belakangan, jadi objek bisa muncul lagi. Pass final menghapusnya lagi dan baru menandai intent.
`incoming_removed` di audit menghitung pass final saja. Intent yang `incoming_purged_at`-nya masih kosong
selama 24 jam setelah complete itu wajar. Objek yang muncul setelah pass final hanya bisa berasal dari PUT yang
ditahan terbuka lebih dari sehari (DESIGN §15, risiko sisa). Hapus objek itu dengan kunci root storage bila
intent-nya tidak `PENDING`.

Setiap purge yang mengubah sesuatu menulis satu audit `media.purged` berisi jumlah per jenis. Bila storage tidak
terjangkau, purge menulis audit `FAILED` dengan `STORAGE_UNAVAILABLE`, dan purge berikutnya melanjutkan sisanya.
Pengecualiannya objek milik intent yang kedaluwarsa saat storage mati: objek itu baru dihapus oleh pass final.

Sisa objek versi REJECTED/QUARANTINED yang gagal dihapus (`media_leftovers_kept`) tidak diulang otomatis.
Objek itu privat dan tidak dirujuk versi mana pun, karena API hanya menandatangani URL untuk versi CLEAN. Bila
perlu dibersihkan, hapus `original.*`, `thumb.jpg`, dan `preview.mp4` di bawah `kbt-media/<prefix>/` (nilai
`prefix` ada di log) dengan kunci root storage. Jangan menghapus prefix milik versi CLEAN.

## 9. Database lokal dengan migrasi `0003` lama

`0003_creative_studio` diubah di tempat selama Phase 2, karena belum dirilis. Database lokal yang sudah
menerapkan versi lama tidak punya kolom atau policy barunya. Kolom yang hilang (misalnya
`upload_intents.incoming_purged_at`) membuat media worker gagal dengan galat "column does not exist". Policy yang
hilang (misalnya policy INSERT role API pada `assets` dan `asset_versions`, dari review M1) tidak menimbulkan
galat apa pun, jadi database lokal diam-diam berjalan tanpa penjagaan itu. Contoh lain: Task 10 menambah grant
worker agent pada tabel studio. Tanpa grant itu, tool `draft_creative_brief`/`draft_storyboard` gagal
`TOOL_FAILED` (log `tool_handler_failed`). Jalankan langkah ini setiap kali `0003` berubah (data Phase 2 lokal
akan hilang):

```bash
docker compose run --rm --no-deps migrate alembic downgrade 0002_agents
make up        # migrate menjalankan alembic upgrade head
```

## 10. Render dan QA di sandbox

Sandbox merender storyboard dan memeriksa hasilnya (Task 11, DESIGN §6.3, §7, §8 dan §19 #19–#20). Media
worker mengirim job render dan QA-nya (Task 12, DESIGN §5.2 as-built): satu job `RENDER` = satu job sandbox
render, lalu satu job sandbox QA (probe, decode, analisis, thumbnail, preview).

**Ruang spool.** Sebelum mengunduh input, worker memastikan spool muat semua file asli input ditambah ±3,14 GiB
(`RENDER_ROOM_BYTES`: video di `out/`, salinan worker, segmen di `work/`, derivatif). Bila tidak muat, job
menunggu dan dicoba ulang; setelah 3 kali render gagal `RENDER_UNAVAILABLE`. Volume spool di produksi perlu
minimal ±12 GiB (input maksimal 8 GiB per render) **[PRODUKSI]**.

**Batas waktu** (`s` = durasi timeline dalam detik): render `max(120, 60 + 5·s)`, decode `max(60, 3·s)`,
analisis QA `max(120, 60 + 3·s)`, masing-masing paling lama 7200 detik. Worker menunggu jumlah batas langkah
job + 60 detik, tetapi tidak lebih dari `MEDIA_SANDBOX_TIMEOUT_SECONDS` (bawaan 3600). Untuk timeline 180
detik: job render 1020 detik, job QA 2460 detik (probe 60, decode 540, analisis 600, thumbnail dan preview
masing-masing 600, ditambah 60). Jangan turunkan `MEDIA_SANDBOX_TIMEOUT_SECONDS` di bawah 2460: job QA render
yang panjang bisa dihentikan sebelum batas langkahnya sendiri, lalu dicoba ulang sampai `RENDER_UNAVAILABLE`.

**Render gagal** (kode di `render_jobs.failure_code`, notifikasi ke peminta, audit `creative.render.failed`):
proyek kembali ke `EDITING`. Pengecualiannya: bila render diminta saat proyek `REVIEW` dan versi terbarunya
belum diputuskan, proyek kembali ke `REVIEW`, dan reviewer tetap bisa memutuskan versi itu. `status_from` dan
`status_to` di metadata audit menunjukkan perpindahannya.

| Kode | Arti | Tindakan |
|---|---|---|
| `ASSET_UNAVAILABLE` | Input diarsip, ditolak, atau dikeluarkan dari seleksi proyek setelah request. | Tidak ada; perbarui storyboard. |
| `STORYBOARD_INVALID` | Storyboard melanggar batas yang diturunkan setelah request, atau profilnya berbeda dari render. | Tidak ada; perbarui storyboard. |
| `PROJECT_STATUS_CHANGED` | Proyek meninggalkan `EDITING`/`QA` selama render. | Tidak ada. |
| `INPUT_NOT_FOUND`, `INPUT_INTEGRITY_FAILED` | File asli input hilang dari `kbt-media`, atau byte-nya berbeda dari yang diterima. | Perlakukan sebagai insiden storage (`INCIDENT_RESPONSE.md`): cari siapa yang menulis ke kunci itu. Versi aset tetap `CLEAN` di database. |
| `RENDER_OUTPUT_INFECTED` | clamd mendeteksi sesuatu di hasil render (`render_output_detected`). | Seperti `SANDBOX_RESULT_INVALID` (§7). |
| `RENDER_OUTPUT_UNSCANNABLE` | clamd melaporkan batas scan terlampaui (`LIMIT_EXCEEDED`). Output maksimal 1 GiB dan batas clamd 2100M, jadi ini tidak seharusnya terjadi. | Periksa `infra/clamav/clamd.conf` (DESIGN §6.5). |
| `RENDER_PLAN_INVALID` | Rencana render ditolak protokol sandbox. | Bug (`render_plan_invalid`). |
| `SANDBOX_RESULT_INVALID` | Hasil render atau laporan QA tidak sesuai rencana atau ukurannya sendiri. | §7 (insiden). |
| `RENDER_UNAVAILABLE` | Retry habis (clamd, sandbox, storage, spool), atau render terdampar tanpa job. | Cari penyebabnya di `last_error_code` job (§4). |
| `RENDER_ERROR` | Bug di worker: job `DEAD`, `last_error_code` = nama kelas exception. | Baca log error worker. |
| Kode langkah sandbox (`RENDER_*`, `OUTPUT_INVALID`, `PREVIEW_FAILED`, …) | Lihat tabel di bawah. Kegagalan QA berakhir `QA_FAILED` dengan laporan. | — |

Render yang gagal menghapus objek di kuncinya (`<unit>/<aset>/<versi>/{output.mp4,thumb.jpg,preview.mp4}` di
`kbt-media`). Bila storage tidak terjangkau saat itu (`render_leftovers_kept`), objek tetap ada dan tidak
dirujuk versi mana pun; hapus dengan kunci root storage seperti §8. Versi hasil render tidak pernah `SCANNING`,
jadi tidak ada versi render yang tertahan; render aktif tanpa job digagalkan reclaim (`media_render_stranded`).

**Storyboard yang tidak lagi terbaca.** Versi storyboard tidak pernah diubah. Rilis yang memperketat aturan
storyboard bisa membuat versi lama melanggar aturan baru. API tetap mendaftarkan versi itu dengan `spec: null`
(log `storyboard_unreadable`, tanpa isi storyboard), editor tidak membukanya, dan request render-nya ditolak
409 `STORYBOARD_UNREADABLE` sebelum job dibuat. Pengguna cukup menyimpan versi baru. Lonjakan
`storyboard_unreadable` setelah rilis berarti rilis itu mengubah aturan tanpa memperhitungkan versi lama.
Perbaiki di rilis berikutnya (migrasi data yang membuat versi baru, atau aturan yang tetap membaca versi lama).
Jangan ubah baris `storyboards` dengan tangan: `spec_hash` dan render yang sudah ada merujuk isinya.

Untuk melihat render terakhir di lokal:

```bash
PGPASSWORD="$(cat .secrets/postgres_password)" docker compose exec -T -e PGPASSWORD postgres psql -U postgres -d kbt \
  -c "SELECT id, status, failure_code, created_at, finished_at FROM app.render_jobs ORDER BY created_at DESC LIMIT 20;"
```

**File sebuah render:**
- `work/` di direktori job (spool): H.264 mentah dan PCM per segmen, lalu hasil sambungannya. Dihapus begitu
  render selesai, apa pun hasilnya.
- Filtergraph dan teks overlay: direktori `render-*` di tmpfs sandbox (`/tmp`, 64 MB; ganti dengan
  `SANDBOX_SCRATCH_DIR`). Ukurannya beberapa KB per render. Dihapus begitu render selesai.
- Output: `out/render.mp4`, maksimal 1 GiB.

**Kode langkah render** (di `result.json`, field `report` berisi detailnya):

| Kode | Arti | Tindakan |
|---|---|---|
| `INPUT_MISSING` | Input yang disebut storyboard tidak ada di `in/` atau bukan file biasa. `report.inputs` menyebut namanya. | Worker menganggapnya masalah spool dan mencoba ulang; retry habis → `RENDER_UNAVAILABLE`. Bila berulang: bug dispatcher atau spool yang diubah. |
| `OUTPUT_INVALID` | `out/render.mp4` atau `work/` sudah ada sebelum render, atau output bukan file biasa milik sendiri. | Sisa run lama atau spool yang diubah. `work/` lama tidak disentuh; hapus direktori job-nya. |
| `RENDER_FAILED` | Satu proses FFmpeg gagal, atau hasilnya tidak sesuai rencana (frame, ukuran PCM, file segmen yang ditukar). `report.segment` (nomor atau `mux`) dan `report.error`. | Baris error FFmpeg ada di `error`. Error berulang pada input yang sama: periksa versi asetnya. |
| `RENDER_TIMEOUT` | Waktu langkah (`timeout_s`) habis. | Lihat waktu terukur di DESIGN §19 #19 sebelum menaikkan batas. |
| `RENDER_OUTPUT_TOO_LARGE` | Output mencapai 1 GiB. | Tidak terjadi dengan batas bitrate saat ini; perlakukan sebagai bug. |

**Kode QA** (`QA_*`, DESIGN §8 as-built). `QA_PROBE_*`, `QA_ANALYSIS_*`, dan `QA_TIMEOUT` berarti
pemeriksaannya sendiri gagal, bukan hasil render. Bila berulang untuk render yang wajar, periksa beban host
sandbox. `QA_TOO_MUCH_FROZEN` bisa salah untuk shot yang memang diam (kamera terkunci, pola uji): orang yang
meninjau memutuskan. `QA_LOUDNESS_OUT_OF_RANGE` hanya peringatan.

**Memeriksa render secara manual** (layanan tes, `make test-services`):

```bash
cd backend && uv run --frozen pytest tests/integration/test_render_sandbox.py
```

Tes yang sama menunjukkan cara mengambil satu frame dari render di dalam sandbox (`docker exec … ffmpeg … -f
rawvideo`) ke `out/` job-nya. Jangan memutar render dari spool produksi di mesin kerja.

## 11. Review, persetujuan, dan buka kembali

Aturan lengkapnya ada di DESIGN §5.2–§5.4 (as-built Task 14).

**Link klien berhenti bekerja setelah versi baru disetujui.** Itu disengaja: persetujuan mencabut link aktif
ke versi lain dengan alasan `SUPERSEDED`, satu event audit `delivery.link.revoked` per link. Buat link baru ke
versi yang disetujui. Untuk memastikan alasannya:

```bash
PGPASSWORD="$(cat .secrets/postgres_password)" docker compose exec -T -e PGPASSWORD postgres psql -U postgres -d kbt \
  -c "SELECT resource_id, occurred_at, safe_metadata FROM app.audit_logs WHERE action = 'delivery.link.revoked' ORDER BY seq DESC LIMIT 20;"
```

Membuka kembali proyek tidak mencabut link: proyek tetap menamai versi yang disetujui sampai versi lain
disetujui.

**Alasan proyek dibuka kembali** ada di `app.project_reopenings` (bukan di audit, yang tidak pernah memuat teks
yang ditulis orang). Riwayatnya juga tersedia di `GET /api/v1/creative-projects/{id}/reopenings`.

**Kode 409 dari keputusan dan buka kembali:**

| Kode | Arti | Tindakan |
|---|---|---|
| `PROJECT_NOT_IN_REVIEW` | Proyek tidak di `REVIEW`, misalnya keputusan lain lebih dulu masuk atau render baru sedang berjalan. | Muat ulang proyek. |
| `VERSION_NOT_LATEST` | Ada versi yang lebih baru; hanya versi terbaru yang diputuskan. | Tinjau versi terbaru. |
| `PROJECT_NOT_FINALIZED` | Hanya proyek `APPROVED`/`DELIVERED` yang dibuka kembali. | Tidak ada. |
| `REVISION_LIMIT` | Proyek sudah memakai 1000 ronde revisi. | Mulai proyek baru. Jangan ubah `revision_round` dengan tangan. |
| `VERSION_ALREADY_DECIDED` | Versi yang sedang ditinjau sudah punya keputusan. Mesin status tidak pernah menghasilkan keadaan ini. | Perlakukan sebagai insiden (`INCIDENT_RESPONSE.md`): cari siapa yang mengubah status proyek di luar API. |

## 12. Link delivery

Aturan lengkapnya ada di DESIGN §5.4 (as-built Task 15). Rahasia link hanya ditampilkan sekali saat link
dibuat. Database hanya menyimpan hash SHA-256-nya, jadi **link yang hilang tidak bisa dipulihkan**: cabut lalu
buat link baru.

Link dibuat dan dicabut di tab Delivery proyek (DESIGN §13, as-built Task 16). Tombol "Buat link delivery"
nonaktif selama checklist hak pakai versi yang disetujui belum lengkap; setiap input yang belum terkonfirmasi
menautkan ke halaman asetnya. Klien membuka link di halaman `/d/<link_id>` dan harus menekan "Unduh video".
Membuka atau mempratinjau link tidak memakai jatah unduhan. "Unduh lagi" dalam ±5 menit memakai URL unduhan
yang sama tanpa memakai jatah; sesudahnya setiap unduhan memakai satu jatah.

Pesan yang dilihat klien di halaman itu:

| Pesan | Jawaban API | Tindakan |
|---|---|---|
| "Link ini tidak dapat dipakai…" | 404 `DELIVERY_UNAVAILABLE` | Cari sebabnya di audit (di bawah). |
| "Terlalu banyak percobaan…" | 429 | Lihat **429 saat redeem**. |
| "Permintaan ditolak oleh pemeriksaan keamanan…" | 403 CSRF | Halaman dibuka dari host selain `APP_BASE_URL` (mis. alamat IP atau domain lain), atau proxy/ekstensi browser membuang header `Origin`. Minta klien membuka URL persis seperti yang dikirim. |
| "Layanan unduhan sedang tidak tersedia…" | 5xx | Lihat **503 saat redeem** dan log API. |
| "Alamat link tidak lengkap atau tidak valid…" | (tidak ada request) | Bagian setelah `#` hilang atau terpotong saat disalin, atau klien memuat ulang halaman (halaman menghapus rahasia dari address bar begitu dibuka). Minta klien membuka lagi URL dari pesannya, atau buat link baru bila URL-nya sudah tidak ada. |

**Klien melapor link tidak bisa dipakai.** Klien selalu melihat jawaban yang sama
(`DELIVERY_UNAVAILABLE`). Periksa dulu tab Delivery: link aktif yang tetap ditolak diberi label "Tertahan"
beserta alasannya (`blocked_reason`: versi tidak lagi disetujui, file tidak tersedia, atau hak pakai input
belum dikonfirmasi). Sebab penolakan yang sebenarnya ada di audit:

```bash
PGPASSWORD="$(cat .secrets/postgres_password)" docker compose exec -T -e PGPASSWORD postgres psql -U postgres -d kbt \
  -c "SELECT occurred_at, reason_code FROM app.audit_logs WHERE action = 'delivery.link.redeem_denied' AND resource_id = '<link_id>' ORDER BY seq DESC LIMIT 20;"
```

| `reason_code` | Arti | Tindakan |
|---|---|---|
| `wrong_secret` | Rahasia tidak cocok, misalnya URL terpotong saat disalin. | Minta klien menyalin URL lengkap, termasuk bagian setelah `#`. |
| `locked` | 10 rahasia salah; link terkunci untuk selamanya. Id link ada di path URL, jadi orang yang tidak memegang rahasia pun bisa menguncinya. | Buat link baru. Bila banyak link terkunci, perlakukan sebagai insiden (`INCIDENT_RESPONSE.md`). |
| `expired`, `used_up` | Masa berlaku atau jatah unduhan habis. | Buat link baru. |
| `revoked` | Dicabut manual, atau `SUPERSEDED` karena versi lain disetujui (§11). | Buat link ke versi yang disetujui. |
| `superseded` | Versi link bukan lagi versi yang disetujui, tetapi link belum tercabut. Persetujuan selalu mencabutnya, jadi ini tidak terjadi lewat API. | Perlakukan sebagai insiden: cari siapa yang mengubah `approved_version_id` di luar API. |
| `rights_not_confirmed` | Hak pakai salah satu input dicabut atau di-reset setelah link dibuat. | Pemegang `creative.approve` meninjau hak pakai input versi itu. Link langsung bekerja lagi begitu semua input `CONFIRMED`. |
| `not_ready` | File versi tidak lagi `CLEAN`. | Periksa versi itu seperti upload yang dikarantina (§7). |

Redeem untuk id link yang tidak ada **tidak** masuk audit (siapa pun bisa mengirim id acak). Cari di log API:
`docker compose logs api | grep delivery_redeem_refused | grep unknown_link`. Bila klien melaporkan link yang
tidak bekerja dan audit di atas kosong, kemungkinan besar id di URL-nya terpotong atau salah ketik.

**Unduhan gagal setelah redeem berhasil.** Halaman tetap di tempat dan browser menampilkan unduhan yang gagal
(mis. storage menolak URL-nya). Klien menekan "Unduh lagi": selama URL unduhan masih berlaku, halaman memakainya
lagi tanpa memakai jatah; sesudahnya halaman me-redeem ulang dan memakai satu jatah. Periksa log `storage` dan
`edge` (§2) bila ini terjadi berulang.

**429 saat redeem.** Batasnya 30 percobaan per IP dan 30 per link, masing-masing per 10 menit
(`DELIVERY_REDEEM_RATE_LIMIT_PER_IP`, `DELIVERY_REDEEM_RATE_LIMIT_PER_LINK`, 1–300). Batas ini dicatat di log
(`rate_limited`, bucket `delivery_redeem_ip` atau `delivery_redeem_link`), bukan di audit. Jangan menaikkannya
untuk satu klien: tunggu jendela berikutnya (`Retry-After`).

**503 saat redeem** berarti Redis tidak terjangkau. Redeem sengaja gagal-tertutup; pulihkan Redis.

**Mencabut link** (`DELETE /api/v1/creative-projects/{id}/deliveries/{link_id}`) berlaku seketika dan tidak
butuh step-up. URL unduhan yang sudah diterbitkan sebelum pencabutan tetap berlaku sampai habis (maksimal 5
menit).

**Privasi.** `app.delivery_downloads` hanya menyimpan jaringan klien (/24 IPv4, /48 IPv6) dan dihapus setelah
satu tahun (§8). Audit menyimpan IP lengkap untuk setiap event, termasuk redeem. Masa simpan dan pseudonimisasinya
masih keputusan terbuka (ADR-005).

## 13. Salinan foto dan video untuk kiriman (`COPY_PHOTO`, `COPY_VIDEO`)

Foto di sebuah kiriman tidak pernah keluar sebagai file aslinya. Sandbox menggambarnya ulang menjadi JPEG polos (tanpa lokasi, kamera, dan
gambar kecil di dalamnya), ClamAV memindai hasilnya, lalu salinan itu disimpan di `kbt-media` di bawah `photo-copies/`. Pekerjaannya dibuat
saat foto dipilih dan memakai jalur yang sama dengan ingest: percobaan ulang, sewa, dan pembersihannya ada di §3 dan §4.

| Kode | Arti | Tindakan |
|---|---|---|
| `PHOTO_SOURCE_MISSING` | file aslinya tidak ada di penyimpanan | cek retensi (§8); unggah ulang fotonya |
| `PHOTO_SOURCE_INTEGRITY_FAILED` | isi file tidak sama dengan saat diunggah | **perlakukan sebagai insiden**: jangan dipakai, periksa akses penyimpanan |
| `PHOTO_SOURCE_INVALID` | bukan foto yang bisa dibaca, atau melewati batas ukuran | simpan ulang sebagai JPEG atau PNG biasa, lalu unggah |
| `PHOTO_OUTPUT_INFECTED`, `PHOTO_OUTPUT_UNSCANNABLE` | hasilnya ditolak pemindai | seperti karantina di §7 |
| `PHOTO_UNAVAILABLE` | ClamAV, sandbox, atau penyimpanan tidak siap berkali-kali | hidupkan layanannya, lalu pilih ulang fotonya di kiriman |
| `PHOTO_ERROR` | kegagalan yang tidak dikenal | baca log `kbt.media.copies` dengan `copy_id` itu |

Memilih ulang foto yang sama di kiriman membuat salinan yang gagal dikerjakan lagi. Log yang normal: `photo_copy_done`.

**Video** (sejak Phase 10): gambar dan suaranya disalin apa adanya ke file baru, tanpa lokasi, merek HP, waktu, nama trek, dan jalur data
tambahan. Worker lalu membaca hasilnya kotak demi kotak dan menolak apa pun yang tidak dikenalnya. Salinannya di bawah `video-copies/` dan
**sebesar aslinya**, jadi setiap video kiriman memakai tempat dua kali. Kodenya sama dengan foto, dengan awalan `VIDEO_`, ditambah:

| Kode | Arti | Tindakan |
|---|---|---|
| `VIDEO_COPY_DIFFERS` | lama, ukuran, atau jenis gambarnya tidak sama dengan aslinya | ekspor ulang videonya dari aplikasi edit sebagai MP4 (H.264), lalu unggah |
| `VIDEO_PLACE_LEFT` | tertulis sebuah koordinat di dalam data gambarnya, tempat yang tidak bisa dibersihkan | ekspor ulang videonya dari aplikasi edit; jangan unggah aslinya |
| `VIDEO_HIDES_PICTURES` | videonya dipotong tanpa diekspor ulang, dan lebih dari 3 detik yang dibuang masih ada di dalam filenya | ekspor ulang videonya dari aplikasi edit, lalu unggah; jangan unggah aslinya |
| `OUTPUT_INVALID` | hasilnya bukan video yang dikenal | ekspor ulang seperti di atas; bila berulang untuk banyak video, periksa image sandbox |
| `VIDEO_FAILED`, `VIDEO_TIMEOUT` | FFmpeg menolak filenya, atau lebih dari 15 menit | ekspor ulang, dengan ukuran lebih kecil |

Sebabnya tertulis juga di halaman kirimannya, beserta langkahnya. Tombol **Buat lagi salinannya** hanya ada bila mencoba lagi bisa menolong
(`VIDEO_UNAVAILABLE`, `VIDEO_ERROR`, atau belum pernah dibuat): file yang sama gagal dengan cara yang sama. Selama salinannya belum ada, video
di kiriman juga tidak bisa ditonton dari halaman publikasinya, karena menonton pun memberikan filenya.

Yang **masih** tertinggal di salinan: potongan sampai 3 detik sebelum bagian yang terlihat (salinan harus mulai dari sebuah gambar
utuh), dan nama program pembuat video di kepala HEVC (misalnya "x265"; itu bukan orang, tempat, atau HP). Video HDR10+ keluar sebagai HDR10
biasa. Publikasi **Stock Video** tanpa kiriman tetap memakai file aslinya; halamannya mengatakan itu.

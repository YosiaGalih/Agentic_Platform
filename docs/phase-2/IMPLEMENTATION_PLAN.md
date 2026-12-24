# Phase 2 — Creative Studio & Asset Library Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.
> Eksekusi yang dipakai: **native** (satu sesi), satu reviewer independen di akhir setiap milestone (setelah
> Task 7, 13, 16) dan satu untuk seluruh branch sebelum PR keluar dari draft.
> Catatan status: checkbox Task 1–7 tidak dicentang saat dikerjakan. Status sebenarnya ada di commit
> masing-masing (pesan commit = baris "Commit" tiap task), catatan *as-built*, dan "Review independen M1" di
> Task 7. Checkbox itu tidak dicentang belakangan karena tiap tes tidak diperiksa ulang satu per satu.

**Goal:** Tim meng-upload media, menyusun brief dan storyboard (sendiri atau lewat agent), sistem merakit
draft video di sandbox terisolasi, memeriksanya, menyimpannya sebagai versi, Owner mereview dan menyetujui,
lalu versi yang disetujui dikirim lewat link yang kedaluwarsa, terbatas, dan bisa dicabut.

**Architecture:** Browser meng-upload langsung ke object storage lewat URL PUT bertanda tangan (ADR-012).
`media-worker` (dispatcher tepercaya, role DB `kbt_media`) mengklaim `media_jobs` (pola ADR-009), memindai
dengan `clamd`, dan menyerahkan setiap kerja FFmpeg ke `media-sandbox` (tanpa jaringan, tanpa secret) lewat
volume spool (ADR-013). Render dibangun deterministik dari storyboard bertipe (ADR-014). Delivery memakai link
ber-rahasia di fragment URL yang diperiksa ulang setiap redeem (ADR-015).

**Tech Stack:** FastAPI, SQLAlchemy 2.1 async, Alembic, PostgreSQL 18 (RLS), Redis 8, `boto3` (baru),
VersityGW v1.12.0, ClamAV 1.5.5 (`clamd`), FFmpeg 9.1 statis, Next.js 16 / React 19, `@noble/hashes` (baru),
Vitest, Playwright.

**Spec:** `docs/phase-2/DESIGN.md` (disetujui pemilik produk 2026-12-12) + ADR-008…011.

## Global Constraints

- Semua aturan `CLAUDE.md` (keamanan 1–12, engineering, definition of done) berlaku di setiap task.
- Image dipatok dengan digest: `versity/versitygw:v1.12.0`, `clamav/clamav:1.5.5`, `mwader/static-ffmpeg:9.1`
  (sumber `ffmpeg`/`ffprobe` di image sandbox). Font overlay: satu font OFL di-commit beserta `OFL.txt`.
- Bucket privat `kbt-incoming`, `kbt-media`, `kbt-quarantine`; semua kunci objek dibuat server dari UUID:
  `kbt-incoming/<intent_id>`, `kbt-media/<unit>/<asset>/<version>/{original.<ext>,thumb.jpg,preview.mp4,output.mp4}`,
  `kbt-quarantine/<unit>/<version>`.
- Kredensial storage per layanan persis §4 (api: Put incoming + Get media; media: Get/Delete incoming,
  Put/Get media, Put/Delete quarantine — Delete ditambahkan di Task 5 untuk purge karantina; root hanya
  `storage` + `storage-init`).
- URL bertanda tangan: PUT 300 s (`Content-Length` + `Content-Type` ditandatangani), GET 300 s. URL dan rahasia
  link tidak pernah masuk log, audit, pesan error, atau DB (hanya SHA-256 rahasia link).
- Batas §6 (default = plafon; konfigurasi hanya boleh menurunkan, divalidasi saat start): video MP4/MOV
  h264/hevc/prores + aac/pcm, ≤ 2 GiB, ≤ 600 s, ≤ 3840×2160, ≤ 60 fps, ≤ 1 video + ≤ 2 audio; gambar PNG/JPEG
  ≤ 50 MiB, ≤ 8192 px per sisi, ≤ 40 MP; audio MP3/WAV/M4A ≤ 200 MiB, ≤ 900 s; total input render ≤ 8 GiB.
- FFmpeg/ffprobe selalu `-nostdin -hide_banner -protocol_whitelist file -f <demuxer dipatok> -max_alloc
  268435456`, argv list tanpa shell, env kosong; tidak pernah input URL, playlist, `concat` demuxer, atau
  `image2` berpola. Filtergraph lewat `-/filter_complex <file>`; teks overlay hanya lewat
  `drawtext=textfile=…:expansion=none`.
- Output render §6.3: MP4 H.264 High `yuv420p` 30 fps, AAC 48 kHz stereo, `+faststart`; profil
  `landscape_1080p` 1920×1080, `vertical_1080p` 1080×1920, `square_1080` 1080×1080; ≤ 180 s.
- QA §8: durasi = rencana ± 0,1 s; decode penuh nol error; `blackdetect`/`freezedetect` gagal bila > 50%;
  `ebur128` peringatan di luar −23…−9 LUFS.
- Delivery: rahasia 256-bit, default 72 jam (maks 720 jam), default 5 unduhan (maks 20), ≤ 10 link aktif per
  proyek, terkunci setelah 10 percobaan gagal; redeem 30 per 10 menit per IP.
- URL resolusi penuh (render dan file asli): 60 per jam per user, Redis gagal-tertutup (503).
- Job media: `INGEST`/`RENDER`/`PURGE`, max_attempts 3 hanya untuk kegagalan transien, lease 600 s diperbarui
  tiap 60 s, backoff `min(60, 2^n) × U(0.5, 1.5)` s. `MEDIA_SANDBOX_CONCURRENCY=1`.
- Retensi §15: incoming/intent 24 jam, karantina 30 hari, `delivery_downloads` 1 tahun, aset terarsip tidak
  dihapus.
- Role DB baru `kbt_media`, `kbt_agent_worker` (grant per kolom, diuji allowed dan denied). Setiap tabel baru
  ber-`business_unit_id` + RLS + FK komposit unit-sama, kecuali `media_jobs` (pengecualian seperti `agent_jobs`).
- Permission §10; Sales/CS dan Finance tidak mendapat permission baru.
- Setiap route baru bergantung pada principal kecuali `POST /api/v1/deliveries/{id}/redeem`; `api/openapi.v1.json`
  diregenerasi. Teks UI Bahasa Indonesia; teks tak tepercaya lewat `safeText.ts`.
- `0003_creative_studio` adalah satu-satunya migrasi Phase 2 dan boleh diubah sampai PR di-merge.
- Nama audit = `<domain>.<event §14>`: `asset.*` (mis. `asset.scan.clean`, `asset.rights_confirmed`,
  `asset.media_url_issued`), `creative.*` (mis. `creative.brief.approved`, `creative.project.reopened`),
  `delivery.*` (mis. `delivery.link.redeemed`, `delivery.link.redeem_denied`), dan `media.purged`.

## Review Focus

1. URL putar kedaluwarsa saat review (jeda > 5 menit, lalu seek) → pemutar meminta URL baru dan melanjutkan di
   posisi yang sama tanpa reload (test di Task 13).
2. Footage ponsel dengan metadata rotasi 90°, SAR ≠ 1, atau frame rate variabel → hasil render tegak dengan
   rasio benar; `FIT`/`FILL` dihitung dari dimensi tampil (Task 4 probe, Task 11 builder, Task 12 integrasi).
3. Upload ditinggal/putus di tengah, atau upload 2 GiB yang lebih lama dari 5 menit → upload yang dimulai
   sebelum URL kedaluwarsa tetap selesai dan bisa di-*complete* (jendela 24 jam); yang tak selesai tidak membuat
   aset dan dibersihkan purge (Task 2, 3, 5).
4. Dua orang memutuskan versi yang sama bersamaan, atau approve saat render baru mendarat → tepat satu keputusan
   menang (409 untuk yang lain); approve versi yang bukan terbaru → 409 `VERSION_NOT_LATEST` (Task 14).
5. Nama file berisi spasi, emoji, kutip, `;`, CR/LF, atau sangat panjang → tersimpan sebagai metadata; header
   unduhan aman (fallback ASCII + `filename*`), tanpa header injection (Task 2 helper, Task 6 API).

---

## M1 — Storage & Asset Library

### Task 1: Policy, konfigurasi, role DB, migrasi `0003_creative_studio`, ORM

**Files:** `backend/app/domains/identity/policy.py`, `backend/app/core/config.py`, `backend/migrations/env.py`,
`backend/migrations/versions/0003_creative_studio.py` (baru), `backend/app/infrastructure/models.py`,
`backend/tests/conftest.py`, `backend/tests/support/agents.py`, `infra/postgres/roles.sh` (baru, idempoten;
`initdb/10-roles.sh` memanggilnya), `docker-compose.yml` (one-shot `db-roles` sebelum `migrate`; `worker`
memakai `agent_worker_database_url`), `scripts/dev-secrets.sh`; tests `unit/test_policy.py`,
`unit/test_config.py`, `integration/test_db_security.py`, `integration/test_migrations.py`,
`integration/test_media_db_roles.py` (baru).

**Interfaces — Produces:**
- `Permission.{ASSETS_READ="assets.read", ASSETS_UPLOAD="assets.upload", ASSETS_ARCHIVE="assets.archive",
  ASSETS_DOWNLOAD_ORIGINAL="assets.download_original", CREATIVE_READ="creative.read",
  CREATIVE_EDIT="creative.edit", CREATIVE_APPROVE="creative.approve", DELIVERIES_MANAGE="deliveries.manage"}`,
  semuanya scope `BUSINESS_UNIT`.
- `BaseAppSettings`: `media_max_video_bytes`, `media_max_image_bytes`, `media_max_audio_bytes`,
  `media_max_video_seconds`, `media_max_audio_seconds`, `media_render_max_input_bytes`, properti
  `media_limits -> MediaLimits` (`app/domains/media/limits.py`, dibuat di task ini bersama konstanta §6).
- `Settings`: `storage_endpoint_url`, `storage_credentials: SecretStr` (`<access_key_id>:<secret>`),
  `storage_region="us-east-1"`, `signed_url_ttl_seconds=300`, `upload_intent_ttl_seconds=300`,
  `media_url_rate_limit_per_hour=60`, `delivery_redeem_rate_limit_per_ip=30`.
- `MediaWorkerSettings(BaseAppSettings)` + `load_media_worker_settings()`: `storage_endpoint_url`,
  `storage_credentials`, `clamd_host`, `clamd_port=3310`, `clamav_max_signature_age_days=7`,
  `media_spool_dir="/spool"`, `media_sandbox_timeout_seconds=3600`, `media_job_lease_seconds=600`,
  `media_worker_id`, `media_worker_heartbeat_file`, `media_poll_interval_seconds=2.0`.
- Alembic attributes `media_role` (`DB_MEDIA_ROLE`, default `kbt_media`) dan `agent_worker_role`
  (`DB_AGENT_WORKER_ROLE`, default `kbt_agent_worker`), divalidasi seperti `runtime_role`.
- Tabel §9 dengan nilai enum: `upload_intents.status` PENDING|COMPLETED|EXPIRED; `assets.kind`
  VIDEO|IMAGE|AUDIO|RENDER_OUTPUT; `assets.status` PROCESSING|READY|QUARANTINED|REJECTED (arsip lewat
  `archived_at`); `assets.source` OWN|CLIENT_PROVIDED|LICENSED|AI_GENERATED|RENDERED; `assets.rights_status`
  UNCONFIRMED|CONFIRMED|REVOKED; CHECK `(source = 'CLIENT_PROVIDED') = (bound_project_id IS NOT NULL)`;
  `asset_versions.scan_status` PENDING|SCANNING|CLEAN|QUARANTINED|REJECTED, `provenance` UPLOAD|RENDER;
  `creative_projects.status` DRAFT|BRIEF_APPROVED|PLANNED|GENERATING|EDITING|QA|REVIEW|APPROVED|DELIVERED,
  `task_id` unik bila tidak null, `approved_version_id`, `approved_brief_id`, `revision_round`;
  `creative_briefs.status` DRAFT|APPROVED; `media_jobs.kind` INGEST|RENDER|PURGE, `status`
  QUEUED|RUNNING|DONE|DEAD; `render_jobs.status` QUEUED|RENDERING|QA|SUCCEEDED|QA_FAILED|FAILED, satu aktif per
  proyek; `review_decisions.decision` APPROVE|REQUEST_CHANGES; `delivery_links.revoke_reason` MANUAL|SUPERSEDED.
- SQL `app.delivery_link_unit(uuid) RETURNS uuid` (SECURITY DEFINER, hanya unit link; EXECUTE untuk runtime).
- ORM: `UploadIntent, Asset, AssetVersion, VersionInput, CreativeProject, ProjectAsset, CreativeBrief,
  Storyboard, MediaJob, RenderJob, ReviewComment, ReviewDecision, DeliveryLink, DeliveryDownload`.
- `TestDatabase.media_url`, `TestDatabase.agent_worker_url`; `make_worker` memakai `Database(agent_worker_url)`.

- [ ] Test matriks: Owner/Admin semua 8; Creative Op dan Stock Op `assets.{read,upload,archive,
  download_original}` + `creative.{read,edit}`; Marketing Op dan Viewer/Auditor hanya `assets.read` +
  `creative.read`; Sales/CS dan Finance tidak satu pun; `creative.approve`/`deliveries.manage` hanya Owner/Admin.
- [ ] Test konfigurasi: `MEDIA_MAX_VIDEO_BYTES` di atas 2 GiB → masalah; `STORAGE_CREDENTIALS` kosong, tanpa
  `:`, atau placeholder di staging → masalah; `MediaWorkerSettings` valid dengan default.
- [ ] Test DB: RLS aktif di setiap tabel baru kecuali `media_jobs`; role media tidak bisa `SELECT users`,
  `UPDATE assets SET rights_status`, `INSERT delivery_links`, `UPDATE storyboards`; role agent worker tidak bisa
  `INSERT render_jobs`, `UPDATE creative_projects SET status`, membaca kunci storage `asset_versions`; runtime
  tidak bisa `UPDATE asset_versions SET sha256`, `UPDATE storyboards SET spec`, `DELETE delivery_downloads`.
- [ ] Test migrasi naik-turun-naik dan ORM sesuai skema; seluruh suite agent Phase 1 lulus dengan role
  `kbt_test_agent_worker` (`pytest tests/integration/test_agent_*.py`).
- [ ] Implementasi; `make up` dari volume lama membuat role baru lewat `db-roles` tanpa reset. Downgrade
  menghapus tabel dan grant; role tetap ada (dibuat `roles.sh`, migrator tidak punya CREATEROLE), dicatat di
  DESIGN §21.
- [ ] Commit `feat(phase-2): permissions, settings, worker roles and the creative studio schema`.

### Task 2: Object storage, edge, layanan compose dan layanan uji

**Files:** `backend/app/infrastructure/storage.py` (baru), `backend/app/container.py`, `backend/pyproject.toml`
+ `uv.lock` (`boto3`; dev `boto3-stubs[s3]`), `infra/storage/init.sh` + `infra/storage/policies/*.json` (baru),
`infra/clamav/clamd.conf` (baru), `infra/edge/nginx.conf`, `docker-compose.yml` (`storage`, `storage-init`,
`clamav`; jaringan internal `storage`, `scan`; secret `storage_root_credentials`, `storage_api_credentials`,
`storage_media_credentials`), `scripts/dev-secrets.sh`, `scripts/test-media-services.sh` (baru),
`Makefile` (`test-services` juga menjalankan skrip itu), `.github/workflows/ci.yml` (job backend);
tests `integration/test_storage.py`, `unit/test_content_disposition.py`.

**Interfaces — Produces:**
- `Buckets(incoming="kbt-incoming", media="kbt-media", quarantine="kbt-quarantine")`,
  `ObjectHead(size: int, content_type: str | None)`, `StorageUnavailable(Exception)`.
- `ObjectStorage(*, endpoint_url, public_base_url, credentials, region)` dengan
  `presign_put(bucket, key, *, size, content_type, expires_in) -> str`,
  `presign_get(bucket, key, *, expires_in, content_type, disposition: Literal["inline","attachment"],
  filename: str | None) -> str`, `async head(bucket, key) -> ObjectHead | None`,
  `async download(bucket, key, dest: Path, *, max_bytes) -> int`,
  `async upload(bucket, key, src: Path, *, content_type) -> None`, `async delete(bucket, key) -> None`.
  Presign memakai `public_base_url` (= `APP_BASE_URL`, path-style); I/O memakai `endpoint_url` internal;
  boto3 dengan `request_checksum_calculation="when_required"`.
- `content_disposition(disposition, filename) -> str` (fallback ASCII + `filename*=UTF-8''…`).
- Edge: `/kbt-incoming/` hanya PUT (lainnya 405), `client_max_body_size 2g`, `proxy_request_buffering off`;
  `/kbt-media/` hanya GET/HEAD, `proxy_buffering off`; keduanya menambah `X-Content-Type-Options: nosniff`,
  `Content-Security-Policy: default-src 'none'; sandbox`, `Cross-Origin-Resource-Policy: same-origin`,
  `Cache-Control: private, no-store` dan menyembunyikan header `x-amz-*`; `Host` diteruskan apa adanya.
- Layanan uji: `kbt-test-s3` 127.0.0.1:57070 (bucket + user + policy dari `init.sh`), `kbt-test-clamav`
  127.0.0.1:53310; env `TEST_S3_URL`, `TEST_CLAMD_ADDR`.

- [ ] Test (VersityGW uji): PUT bertanda tangan menerima ukuran dan tipe yang tepat; menolak body lebih besar,
  `Content-Type` lain, URL kedaluwarsa, kunci diubah; upload yang dimulai sebelum kedaluwarsa dan berjalan
  melewatinya tetap 200 (Review Focus 3); matriks kredensial api/media persis §4; GET anonim 403.
- [ ] Test `content_disposition` dengan `naïve "x";\r\nSet-Cookie: a.mp4` dan nama 400 karakter → tanpa CR/LF,
  fallback ASCII ≤ 150 karakter, `filename*` ter-encode (Review Focus 5).
- [ ] Implementasi; `make up` sehat dengan `storage` dan `clamav` (signature dari image, freshclam mati,
  tanpa egress; `StreamMaxLength`/`MaxScanSize`/`MaxFileSize` 2100M, `AlertExceedsMax yes`).
- [ ] Commit `feat(phase-2): private object storage, edge routes and media test services`.

### Task 3: Upload intent dan penyelesaian upload

**Files:** `backend/app/domains/media/{__init__,limits,declarations,jobs}.py`,
`backend/app/domains/assets/{__init__,uploads}.py`, `backend/app/api/v1/assets.py`, `backend/app/api/v1/__init__.py`,
`backend/app/api/v1/schemas.py`, `api/openapi.v1.json`; tests `unit/test_upload_declarations.py`,
`integration/test_media_jobs.py`, `integration/test_uploads_api.py`.

**Interfaces — Produces:**
- `MediaKind(StrEnum)` VIDEO|IMAGE|AUDIO; `FORMATS: Mapping[str, FormatSpec(kind, mime, demuxer)]` untuk
  `mp4, mov, png, jpg/jpeg, mp3, wav, m4a`; `MediaLimits` (Task 1).
- `validate_declaration(body: UploadIntentIn, limits: MediaLimits) -> UploadDeclaration` (ekstensi ↔ MIME ↔
  kind, ukuran, `sha256` 64 hex huruf kecil, nama file dibersihkan `clean_single_line` ≤ 255 + basename).
- Antrean: `MediaJobKind`, `ClaimedMediaJob(id, kind, business_unit_id, target_id, attempts, max_attempts,
  lease_token)`, `enqueue_media_job(session, *, kind, business_unit_id, target_id, now) -> uuid.UUID`,
  `claim_media_job(session, *, worker_id, now, lease_seconds) -> ClaimedMediaJob | None`,
  `renew_lease(session, job, *, now, lease_seconds) -> bool`, `finish`, `retry_or_bury`, `bury`,
  `reclaim_expired_media_leases` (semantik sama dengan `agents/jobs.py`).
- `UploadService(authorizer, storage, clock, settings)`: `create_intent(uow, principal, body, idempotency_key)
  -> UploadIntentOut{intent_id, upload_url, method="PUT", headers{"Content-Type"}, expires_at}`;
  `complete(uow, principal, intent_id) -> AssetOut`. Jendela complete 24 jam sejak intent dibuat.
  *As-built:* `UploadService(authorizer, storage, clock, settings, limiter)`;
  `create_intent(uow, principal, NewUpload) -> CreatedIntent(intent: UploadIntentView, replayed)`;
  `UploadIntentOut{id, upload_url, method, headers, upload_url_expires_at, expires_at, ...}`; kuota baru
  `UPLOAD_INTENTS_PER_USER_PER_HOUR` (default 120, Redis, gagal-tertutup; replay tidak dihitung).
- Route: `POST /api/v1/assets/upload-intents` (header `Idempotency-Key` wajib),
  `POST /api/v1/assets/upload-intents/{intent_id}/complete`.

- [ ] Test deklarasi: `.mp4` + `image/png` → `kind_mismatch`; 2 GiB + 1 → `too_large`; U+202E di nama →
  ditolak; `../../x.mp4` → `x.mp4`; ekstensi huruf besar diterima; sha256 salah format → `invalid`.
- [ ] Test API: Creative Op di unitnya → 201, URL ber-path `/kbt-incoming/<intent_id>`; Marketing Op → 403;
  unit lain → 403 `SCOPE_DENIED`; `CLIENT_PROVIDED` tanpa `project_id` → 400; proyek unit lain → 404; kunci
  idempotensi sama + body sama → intent sama; body beda → 409 `IDEMPOTENCY_KEY_REUSED`.
- [ ] Test complete: > 24 jam → 409 `UPLOAD_INTENT_EXPIRED`; user lain → 404; sukses → aset PROCESSING, versi
  SCANNING, satu job INGEST, audit `asset.upload_intent.created` + `asset.upload.completed`; complete ulang →
  aset yang sama. *As-built:* `complete` tidak melakukan `HEAD` (API tidak berada di jaringan storage dan
  akunnya tidak punya `GetObject` di incoming; Task 2), jadi objek yang belum ada atau berukuran lain ditolak
  oleh media worker (Task 5) sebelum discan atau disimpan.
- [ ] Test antrean: klaim SKIP LOCKED, lease diperbarui tidak diambil alih, lease basi diklaim ulang, DEAD
  setelah 3 kegagalan transien.
- [ ] Commit `feat(phase-2): upload intents, upload completion and the media job queue`.

### Task 4: Media sandbox — image, protokol spool, probe, derivatif, isolasi

**Files:** `backend/app/media_sandbox/{__init__,protocol,limits,probe,derivatives,runner,selfcheck}.py` (baru),
`backend/Dockerfile` (target `sandbox`: runtime + `ffmpeg`/`ffprobe` dari image dipatok), `docker-compose.yml`
(`media-sandbox`: `network_mode: none`, `read_only`, `cap_drop: [ALL]`, `no-new-privileges`, user 10001,
`pids_limit: 64`, memori 4 GiB, 2 CPU, tmpfs `/tmp`, volume `media-spool:/spool`, tanpa secret),
`scripts/test-media-services.sh` (build `kbt-media-sandbox:dev`, jalankan `kbt-test-sandbox` dengan spool
`$TEST_MEDIA_SPOOL_DIR` dan `--user $(id -u):$(id -g)`), `Makefile` (`build`), `.github/workflows/ci.yml` (job
e2e: `docker compose exec -T media-sandbox python -m app.media_sandbox.selfcheck`); tests
`unit/test_sandbox_protocol.py`, `unit/test_sandbox_probe.py`, `unit/test_sandbox_runner.py`,
`unit/test_sandbox_imports.py`, `integration/test_sandbox_container.py`.

**Interfaces — Produces:**
- Protokol versi 1 (`extra="forbid"`): `SafeName` (`^[a-z0-9][a-z0-9_.-]{0,63}$`, tanpa `..`),
  `SandboxLimits`, `ProbeStep(op="probe", input, demuxer, expected_kind)`, `DecodeStep(op="decode", input,
  demuxer, timeout_s)`, `DerivativesStep(op="derivatives", input, demuxer, kind)` (thumbnail JPEG ≤ 640 px; preview
  MP4 480p ≤ 30 s untuk video), `JobEnvelope(version=1, job_id, steps[1..4], limits)`,
  `StepResult(op, ok, code, report, outputs[OutputFile(name, size)])`, `JobResult(version=1, job_id, steps,
  tool_versions)`.
- `ProbeReport(format_name, duration_s, streams[...], display_width, display_height, rotation, fps, has_audio,
  hdr)` dan `check_probe(report, expected_kind, limits) -> list[str]` (kode alasan `[A-Z_]`); dimensi tampil
  memperhitungkan rotasi dan SAR (Review Focus 2).
- `process_job_dir(job_dir: Path, *, execute: Callable[[list[str], ProcessLimits], CompletedRun]) -> JobResult`
  (bisa diuji tanpa container); `main()` mengawasi `/spool/jobs/*/job.json`, klaim lewat `O_CREAT|O_EXCL`,
  menulis `result.json` atomik; setiap proses: rlimit CPU/AS 4 GiB/FSIZE 4 GiB/NPROC 64 + timeout.
- `selfcheck` keluar 0 hanya bila koneksi TCP keluar gagal, `/run/secrets` tidak ada, rootfs read-only, uid ≠ 0,
  dan tidak ada capability efektif.

*As-built (Task 4):*
1. Sandbox berjalan sebagai uid/gid **10100** (`kbt-sandbox` / grup `kbt-media-spool`), bukan 10001: RLIMIT_NPROC
   menghitung thread per uid nyata lintas container, dan 10001 dipakai bersama api, worker, dan storage. `/spool`
   dan `/spool/jobs` di image dimiliki 10100:10100 dengan mode setgid 2770. Runner memakai umask 007 (output 0660).
   Container uji: `--user 10100:10100 --group-add $(id -g)`; spool host dimiliki pemanggil, mode 2770.
   **Untuk Task 5:** media worker mendapat `group_add: ["10100"]`, dan image API harus membuat `/spool` yang
   identik (10100:10100, 2770, berisi `jobs/`), supaya volume yang tersalin dari image mana pun sama.
   *Diganti di Task 5 (as-built Task 5 butir 1): `/spool` dan `jobs/` milik `root:10100`, mode 3770.*
2. Stream data (`tmcd`, `mebx`, `gpmd`) **diabaikan** dengan peringatan `DATA_STREAMS_IGNORED`, tidak ditolak
   seperti tertulis di DESIGN §6.1. Alasannya: stream ini umum pada rekaman ponsel dan kamera, dan tidak pernah
   di-map atau di-decode (`-dn`). Attachment dan tipe stream tak dikenal tetap `STREAM_NOT_ALLOWED`; cover art
   (`attached_pic`) diabaikan. *Disetujui pemilik produk 2026-12-12; DESIGN §6.1 sudah diperbarui.*
3. `JobResult` punya `code` tingkat job: `OK`, `JOB_INVALID`, atau `SANDBOX_ERROR`.
4. Ada modul tambahan `commands.py`: path biner, prefix argv, dan opsi input bersama.
5. ffprobe 9.1 tidak mengenal `-nostdin`, jadi hanya ffmpeg yang memakainya. Stdin setiap proses adalah
   `/dev/null`.
6. Jumlah thread eksplisit: ffprobe `-threads 1`; ffmpeg `-filter_threads 2`, decoder dan encoder `-threads 2`.
   Tanpa ini, pool thread mengikuti jumlah CPU host dan bisa melampaui anggaran NPROC/pids 64.
7. Decode lulus hanya bila rc 0 **dan** stderr kosong (`-xerror -v error`).
8. Derivatif tidak memakai tonemapping HDR: zscale gagal pada klip tanpa tag transfer. Sumber HDR mendapat
   peringatan `HDR_SOURCE` (best effort, §6.2).
9. Selfcheck menganggap jalur keluar tertutup hanya bila ada galat "no route" seketika (ENETUNREACH,
   EHOSTUNREACH, EADDRNOTAVAIL) ke alamat TEST-NET. Timeout atau penolakan berarti tidak tertutup. `GPG_KEY`
   dikecualikan karena berisi fingerprint kunci publik dari image Python.
10. Toleransi FPS 0,5: jitter rata-rata klip VFR (mis. 60,02) diterima; 72, 90, 100, 119,88, 120 ditolak.
11. Venv sandbox hanya berisi pydantic dan 4 dependensinya (versi dan hash dari `uv.lock`). Build gagal bila paket
    membutuhkan lebih. Ukuran image sekitar 600 MB; ffmpeg dan ffprobe statis sekitar 300 MB.
12. Fixture media dan `scripts/make-test-media.sh` dipindah dari Task 5 ke sini, karena test container
    membutuhkannya. Ditambah `photo_rotated.jpg` (EXIF 6). Hasilnya identik byte per byte (bitexact, satu thread).
13. Volume compose bernama `mediaspool` (seperti volume lain), bukan `media-spool`.
14. `read_job` membuka dengan `O_NONBLOCK`, supaya FIFO bernama `job.json` tidak bisa menggantung runner.

- [ ] Test protokol: field ekstra, `version` lain, nama input `../a`, `/etc/passwd`, nama ber-spasi → ditolak.
- [ ] Test probe (fixture JSON ffprobe): stream `attachment`/`data` → `STREAM_NOT_ALLOWED`; 2 video →
  `TOO_MANY_VIDEO_STREAMS`; 3 audio → `TOO_MANY_AUDIO_STREAMS`; 4096×2160 → `RESOLUTION_TOO_HIGH`; 120 fps →
  `FPS_TOO_HIGH`; 601 s → `TOO_LONG`; codec `vp9` → `CODEC_NOT_ALLOWED`; PNG 9000 px → `IMAGE_TOO_LARGE`;
  1920×1080 rotasi 90 → tampil 1080×1920; SAR 4:3 → lebar tampil dikoreksi; stream subtitle diabaikan.
- [ ] Test runner (eksekutor palsu): argv tanpa shell dan selalu memuat opsi wajib Global Constraints; job
  tanpa `job.json` valid → `result.json` dengan `JOB_INVALID`; output symlink tidak pernah dilaporkan.
- [ ] Test impor: `app.media_sandbox` hanya mengimpor stdlib, `pydantic`, dan dirinya sendiri.
- [ ] Test container nyata: klip uji → probe + decode + thumbnail + preview 480p; playlist HLS dan daftar
  `concat` bernama `.mp4` → ditolak; MP4 terpotong → `DECODE_FAILED`; `selfcheck` di container → 0.
- [ ] Commit `feat(phase-2): network-less FFmpeg sandbox with a typed spool protocol`.

### Task 5: Media worker — ingest, scan, karantina, purge

**Files:** `backend/app/media_worker.py` (baru), `backend/app/domains/media/{magic,scanner,spool,ingest,purge,
context}.py` (baru), `docker-compose.yml` (`media-worker`: image `kbt-api:dev`, `python -m app.media_worker`,
jaringan `data`+`storage`+`scan`, volume `mediaspool`, `group_add: ["10100"]` (lihat as-built Task 4), secret
`media_database_url`→`database_url`,
`storage_media_credentials`→`storage_credentials`, `audit_hmac_keys`; healthcheck file heartbeat; `clamav`
memakai volume temp sendiri; fixture media sudah ada sejak Task 4); tests `unit/test_magic.py`,
`unit/test_scanner.py`, `unit/test_spool.py`,
`integration/test_ingest.py`, `integration/test_media_purge.py`.

**Interfaces — Produces:**
- `sniff(head: bytes) -> str | None` (mp4|mov|m4a|png|jpeg|mp3|wav).
- `ClamdClient(host, port, *, timeout)`: `async scan(path, *, max_bytes) -> ScanVerdict(kind:
  CLEAN|INFECTED|LIMIT_EXCEEDED, signature)`, `async version() -> ClamdVersion(engine, signatures,
  signature_date)`; `ScannerUnavailable` dan `SandboxUnavailable` turunan `TransientMediaError`.
- `SpoolClient(root, *, timeout_s)`: `async run(envelope, inputs: Mapping[str, Path]) -> SandboxRun(result,
  outputs_dir)`, `cleanup(job_id)`, `wipe_stale()`, `ensure_space(bytes_needed)` (kurang → `SpoolFull`,
  transien); memvalidasi `result.json` (job id sama, op sama, kode
  `[A-Z_]{1,60}`, laporan terbatas) dan setiap output (file biasa, `O_NOFOLLOW`, `st_nlink == 1`, ukuran ≤ batas).
- `MediaContext(database, audit, storage, clamd, spool, clock, settings, worker_id)`; `IngestProcessor.handle(job)`;
  `MediaWorker.run_forever(stop)` (klaim, renew lease tiap 60 s, breaker seperti `app/worker.py`);
  `PurgeService.sweep(now) -> PurgeReport` dijadwalkan sebagai job `PURGE` per jam.
- Urutan ingest §5.1; timeout decode `max(60, 3 × durasi)` s; versi menyimpan probe, versi ffmpeg/clamd,
  tanggal signature; signature lebih tua dari `CLAMAV_MAX_SIGNATURE_AGE_DAYS` → peringatan di local/test,
  `ScannerUnavailable` (gagal-tertutup) di staging/production; notifikasi ke pengunggah;
  retry habis → `REJECTED` kode `INGEST_UNAVAILABLE` (objek incoming dibiarkan untuk purge).

*As-built (Task 5):*
1. **Tata letak spool diganti** (menggantikan as-built Task 4 butir 1). `/spool` dan `/spool/jobs` milik
   `root:10100` dengan mode **3770** (sticky + setgid) di image `sandbox` dan `runtime`. Karena sticky bit, sandbox
   tidak bisa mengganti nama atau menghapus direktori job buatan worker. Per job: direktori 3770, `in/` 2750
   dengan input 0640 (sandbox hanya bisa membaca), `out/` 3770, `private/` 0700 (hanya worker). Worker memakai
   umask 007 dan mengakses semuanya lewat descriptor dengan `O_NOFOLLOW`. Nama yang bisa diubah sandbox tidak
   pernah diikuti.
2. **Salinan privat output.** Output diterima hanya bila berupa file biasa dengan `st_nlink == 1`, ukurannya
   sama dengan yang dilaporkan, dan 0 < ukuran ≤ batas (thumbnail 8 MiB, preview 256 MiB; sejak review M1
   64 MiB, sama dengan plafon sandbox). Output lalu disalin
   lewat descriptor ke `private/` dan dihapus dari `out/`. Jadi yang diunggah ke storage adalah yang sudah
   divalidasi, walaupun sandbox menulis ulang file sesudahnya.
3. **Heartbeat sandbox pindah ke spool** (`/spool/sandbox-heartbeat`; sebelumnya di `/tmp` container). Job
   `INGEST` hanya diklaim bila clamd menjawab `PING`, heartbeat berumur < 30 s, dan izin spool aman (butir 4).
   Bila tidak, worker hanya mengklaim `PURGE`. Status kesiapan di-cache 5 s.
4. **Izin spool diperiksa saat start** (`SpoolClient.permission_problems()`). Spool dan `jobs/` harus berupa
   direktori milik root (atau milik worker itu sendiri, bukan sandbox), sticky + setgid, dan tertutup bagi
   *others*. Volume yang dibuat sebelum tata letak ini tetap memakai mode lama (2770, milik 10100). Di
   staging/production, worker lalu tidak menerima upload sampai volume diperbaiki; purge tetap berjalan. Di
   local/test hanya muncul peringatan `spool_permissions_weak`. Cara memperbaiki ada di
   `docs/runbooks/MEDIA_OPERATIONS.md`.
5. **Timeout decode dihitung di sandbox** (`runner.decode_timeout()`), karena durasi baru diketahui setelah
   probe: `min(timeout_s langkah, max(60, ceil(3 × durasi)))`. Waktu tunggu worker untuk satu job = probe 60 s +
   batas decode (VIDEO 1800, AUDIO 2700, IMAGE 60) + derivatif (VIDEO 1200, IMAGE 600) + 60 s. Semuanya
   ≤ `MEDIA_SANDBOX_TIMEOUT_SECONDS` (3600).
6. **Uji karantina memakai signature khusus test, bukan EICAR.** clamd uji hanya mendeteksi EICAR sebagai file
   utuh [Pasti, dicoba]. EICAR di dalam atau sesudah header PNG, ID3, atau MP4 lolos sebagai CLEAN. File EICAR
   utuh sudah ditolak lebih dulu sebagai `TYPE_MISMATCH` oleh pemeriksaan magic (urutan §5.1). Karena itu uji
   karantina memakai `tests/fixtures/clamav/kbt-test.ndb` (`KBT.Test.QuarantineMarker-1`; clamd melaporkannya
   sebagai `KBT.Test.QuarantineMarker-1.UNOFFICIAL`). Signature ini hanya dipasang ke clamd uji
   (`scripts/test-media-services.sh`), tidak pernah ke compose. Test terpisah memastikan clamd nyata
   mendeteksi EICAR (`Eicar-Test-Signature`), dan EICAR bernama `.mp4` → `TYPE_MISMATCH`.
7. **Grant storage baru:** akun `media` mendapat `s3:DeleteObject` di `kbt-quarantine`, untuk menghapus file
   karantina setelah 30 hari (§15). DESIGN §4 sudah diperbarui.
8. **Migrasi `0003` diubah lagi di tempat** (belum dirilis): kolom `upload_intents.incoming_purged_at` + CHECK
   + indeks parsial. Role `kbt_media` hanya boleh `UPDATE (status, incoming_purged_at)` pada `upload_intents`;
   mengubah kolom lain atau `DELETE` ditolak (diuji). Database lokal yang sudah menerapkan `0003` lama harus
   turun ke `0002_agents` lalu naik lagi (data Phase 2 di dalamnya hilang); perintahnya ada di runbook.
9. **Purge**: `PurgeService.sweep() -> PurgeReport` (tanpa argumen `now`; memakai jam di konteks). Purge
   mencakup semua unit lewat konteks RLS, bekerja per batch 500, dan idempoten. Purge yang mengubah sesuatu
   menulis satu audit `media.purged`; purge tanpa perubahan tidak menulis audit. Gangguan storage → audit
   `FAILED` dengan `STORAGE_UNAVAILABLE`, lalu purge berikutnya menyelesaikannya. Objek incoming dari versi
   yang masih `SCANNING` tidak pernah dihapus. Catatan unduhan delivery > 365 hari ikut dihapus. Job `PURGE`
   diantrikan saat start dan tiap jam, dan hanya satu yang aktif.
10. **Job yang mati:** retry transien habis (3 percobaan) → versi `REJECTED` kode `INGEST_UNAVAILABLE`. Bug
    (exception lain) → job `DEAD` dengan kode dari nama kelas exception (mis. `KEY_ERROR`), versi `REJECTED`
    kode `INGEST_FAILED`. Objek incoming dari job mati dibiarkan untuk purge (24 jam). `SandboxResultInvalid`
    → `REJECTED` kode `SANDBOX_RESULT_INVALID` plus log error, karena sandbox yang melanggar protokol mungkin
    sudah disusupi. (Sejak review M1, reclaim juga menolak versi yang job-nya mati tanpa penolakan, dan sisa
    objek versi yang ditolak dihapus; lihat "Review independen M1" butir 3.)
11. **Job palsu:** job untuk versi yang sudah diputuskan, atau yang unit bisnisnya tidak cocok dengan
    versinya → `SKIPPED`; tidak ada yang dibaca atau ditulis (diuji).
12. `EMBEDDED_MARKUP` hanya memeriksa 1445 byte pertama, yaitu *resource header* WHATWG MIME Sniffing (bagian
    yang dibaca browser untuk menebak tipe). Markup sesudahnya tidak membuat browser menganggap file sebagai
    halaman, dan edge tetap melayani file dengan tipe bertanda tangan, `nosniff`, dan CSP sandbox. MOV tanpa box
    `ftyp` ditolak (`TYPE_MISMATCH`).
13. **File dan nama berbeda dari rencana:** tambahan `app/domains/media/errors.py` (hierarki error) dan
    `app/core/breaker.py` (`CircuitBreaker` dipindah dari `app/worker.py` agar dipakai kedua worker). Nama test:
    `unit/test_media_{magic,scanner,spool,ingest_units}.py` dan `integration/test_media_{ingest,purge}.py`.
    Helper ada di `tests/support/media.py`, fixture `make_context`/`uploader` di `tests/integration/conftest.py`.
14. **API `SpoolClient` berbeda dari rencana:** `SpoolClient(root, *, timeout_s, reserve_bytes,
    claim_timeout_s, poll_s)`; `open_workspace() -> Workspace` (descriptor direktori job, `in/`, `out/`,
    `private/`; input ditulis lewat `Workspace.create_input(name)`); `async run(workspace, envelope, *, wait_s)
    -> SandboxRun(result, outputs)`; `remove(workspace)`; `wipe_stale(*, older_than_s)`;
    `ensure_space(bytes_needed)`; `sandbox_alive()`; `permission_problems()`.
15. **Notifikasi** jenis `ASSET_READY`, `ASSET_QUARANTINED`, `ASSET_REJECTED`: judul tetap berbahasa
    Indonesia; isinya judul aset yang dideklarasikan pengunggah, ditambah kode alasan bila ditolak atau
    dikarantina. Tidak ada teks yang diambil dari isi file. Labelnya ada di `NotificationsView.tsx`.
16. **Signature ClamAV basi.** Image clamav yang dipatok membawa signature daily 28196 bertanggal 2026-11-29
    (13 hari pada 2026-12-12), dan compose tidak menjalankan freshclam. Di local/test ini hanya peringatan
    `clamav_signatures_stale`. **Di staging/production, ingest akan gagal-tertutup
    (`CLAMAV_SIGNATURES_STALE`) sampai image dinaikkan atau freshclam diaktifkan** (runbook).
17. **Smoke compose (2026-12-12):** `photo.png` dan `clip_a.mp4` diunggah lewat API + edge sebagai
    `client@kbt.test`. Keduanya `READY`/`CLEAN` dalam waktu < 1 s, dengan thumbnail (dan preview untuk klip)
    tersimpan, objek incoming terhapus, audit `asset.scan.clean`, dan notifikasi `ASSET_READY`.

- [ ] Test magic: brand `ftyp` isom/qt/M4A, PNG, JPEG, ID3/frame-sync MP3, RIFF/WAVE; HTML → `None`.
- [ ] Test scanner (server clamd palsu): `OK`, `FOUND`, `Heuristics.Limits.Exceeded` → `LIMIT_EXCEEDED`,
  `INSTREAM size limit exceeded` → `LIMIT_EXCEEDED`, koneksi ditolak → `ScannerUnavailable`.
- [ ] Test spool: `result.json` palsu (job id lain, field ekstra, kode berisi spasi, output symlink/hardlink,
  output 5 GiB sparse) → `SANDBOX_RESULT_INVALID`; ruang spool kurang → `SpoolFull` sebelum menyalin input.
- [ ] Test integrasi (S3 + clamd + sandbox nyata): klip → CLEAN, probe tersimpan, `thumb.jpg`/`preview.mp4` ada,
  incoming terhapus, audit `asset.scan.clean`, notifikasi; EICAR (dirakit saat runtime) → QUARANTINED, objek di
  karantina saja; objek incoming tidak ada → `REJECTED` kode `UPLOAD_NOT_FOUND`; ukuran beda →
  `UPLOAD_SIZE_MISMATCH` (keduanya dipindah dari Task 3); sha256 beda → `SHA256_MISMATCH`; PNG bernama `.mp4` +
  `video/mp4` → `TYPE_MISMATCH`;
  polyglot JPEG+HTML → REJECTED; `.mp4` berisi playlist → REJECTED; clamd mati → retry, versi tetap SCANNING
  sampai habis; signature kedaluwarsa dengan `APP_ENV=staging` → tidak pernah CLEAN.
- [ ] Test purge: intent PENDING > 24 jam → EXPIRED + objek incoming dihapus; karantina > 30 hari dihapus;
  audit `media.purged`; stale spool dibersihkan saat start.
- [ ] Commit `feat(phase-2): media worker with ClamAV scanning, sandboxed probing and retention purge`.

### Task 6: API Asset Library — baca, metadata, arsip, hak pakai, URL preview dan file asli

**Files:** `backend/app/domains/assets/{library,media_urls}.py` (baru), `backend/app/api/v1/assets.py`,
`backend/app/container.py`, `api/openapi.v1.json`; tests `integration/test_assets_api.py`,
`integration/test_asset_rights.py`, `integration/test_media_urls.py`.

**Interfaces — Produces:**
- Route: `GET /api/v1/assets` (filter `business_unit_id, kind, status, q, include_archived`, cursor),
  `GET /api/v1/assets/{id}`, `PATCH /api/v1/assets/{id}` {title?, description?, tags? (≤ 10, ≤ 40 char),
  license_note?, expected_version}, `POST /api/v1/assets/{id}/archive` {reason},
  `POST /api/v1/assets/{id}/rights` {decision: CONFIRM|REVOKE, note}, `GET /api/v1/assets/{id}/preview-url
  ?variant=thumbnail|preview`, `POST /api/v1/assets/{id}/original-url` {purpose: PLAY|DOWNLOAD}.
- `MediaUrlService.issue(uow, principal, *, version: AssetVersion, purpose, kind: ORIGINAL|RENDER_OUTPUT)
  -> SignedUrlOut{url, expires_at}`: rate limit per user, audit `asset.media_url_issued` {version_id, purpose,
  kind} tanpa URL. Dipakai ulang Task 12.
- Aturan: `source` tidak bisa diubah setelah upload; mengubah `license_note` mengembalikan hak pakai yang
  CONFIRMED ke UNCONFIRMED (audit `asset.rights_reset`), sedangkan REVOKED tetap REVOKED; aset unit lain → 404
  (tanpa oracle).

*As-built (Task 6):*
1. **Visibilitas.** Semua route aset (termasuk PATCH, arsip, hak pakai, dan URL) mencari aset lewat
   `visible_asset`. Tanpa `assets.read` di unit mana pun → 403 `PERMISSION_DENIED`, diaudit dengan aksi
   route-nya (`asset.get`, `asset.metadata.update`, `asset.archive`, `asset.rights.decide`,
   `asset.preview_url.issue`, `asset.media_url.issue`). Jawabannya sama untuk id apa pun, jadi tidak menjadi
   oracle. Punya `assets.read` tetapi tidak di unit aset → 404 tanpa audit. (Sebelum review M1, pengguna tanpa
   `assets.read` mendapat 404 tanpa audit, berbeda dengan daftar yang memberi 403.) Aset yang terlihat tetapi
   aksinya tidak diizinkan → 403 dengan audit `authz.denied` (`asset.metadata.update`, `asset.archive`,
   `asset.rights.decide`, `asset.media_url.issue`). Daftar memakai `units_for(..., action="asset.list")`:
   menyebut unit di luar cakupan → 403 `SCOPE_DENIED`, tanpa `assets.read` di mana pun → 403
   `PERMISSION_DENIED`; keduanya diaudit. Perubahan mengunci baris dengan `FOR NO KEY UPDATE`, sehingga baris
   yang hanya mereferensikan aset (`KEY SHARE`) tidak terblokir.
2. **Daftar.** Diurutkan `updated_at DESC, id DESC` (indeks `ix_assets_unit_updated`), dan cursor memuat
   `(updated_at, id)`. Akibatnya, aset yang diedit saat seseorang sedang membuka halaman berikutnya pindah ke
   atas dan tidak muncul lagi pada putaran itu sampai daftar dimuat ulang. `q` dicari di judul dan tag
   (ILIKE; `%`, `_`, `\` di-escape; maks. 100 karakter; kosong = tanpa filter). Karakter kontrol menghasilkan
   400 `q: control_characters`; tanpa pemeriksaan ini NUL akan menjadi 500 dari PostgreSQL. Arsip disembunyikan
   kecuali `include_archived=true`.
3. **`AssetOut.thumbnail`** (deviasi): `SignedUrlOut | null`, ditandatangani untuk versi CLEAN yang punya
   thumbnail. Grid Task 7 jadi tidak perlu satu panggilan per kartu. Seperti `preview-url`, ini tidak diaudit
   dan tidak dihitung kuota.
4. **`AssetOut` memuat keputusan hak pakai** (deviasi): `rights_decided_by` (UserRef), `rights_decided_at`,
   `rights_note`. UI Task 7 menampilkan siapa yang memutuskan dan catatannya (§5.5 "dengan catatan").
5. **PATCH.** Body hanya berisi `expected_version` → 400 `body: no_changes`. `title`/`tags` null →
   `null_not_allowed`. `source`/`rights_status` → `extra_forbidden`. Tag: satu baris ≤ 40 karakter; tag
   kosong dibuang; duplikat yang hanya beda huruf besar-kecil dibuang (ejaan pertama dipakai); maksimal 10
   setelah normalisasi → `too_many` (input mentah maks. 50 butir). PATCH tanpa perubahan nyata tidak menaikkan
   versi dan tidak diaudit. Audit `asset.metadata.updated` {changed: [nama field], version}.
6. **Reset hak pakai.** Mengubah `license_note` pada aset yang hak pakainya CONFIRMED mengembalikannya ke
   UNCONFIRMED dan mengosongkan `rights_decided_by/at/note`, dengan audit `asset.rights_reset`
   {previous_status, version}. Konfirmasi hanya berlaku untuk catatan yang dibaca penyetuju. REVOKED tidak
   berubah: pencabutan berlaku sampai pemegang `creative.approve` memutuskan lagi. (Sebelum review M1, REVOKED
   juga kembali ke UNCONFIRMED, sehingga editor metadata tanpa `creative.approve` bisa menghapus pencabutan.)
   Field lain tidak me-reset keputusan.
7. **Keputusan hak pakai** (deviasi): body wajib memuat `expected_version`. Versi basi → 409
   `VERSION_CONFLICT`, sehingga penyetuju tidak mengonfirmasi catatan lisensi yang belum ia baca. `note` wajib:
   multi-baris, ≤ 500, kosong → `too_short`. Keputusan yang sama dengan status sekarang tidak mengubah apa pun
   (versi tetap, tanpa audit). Keputusan tetap boleh pada aset yang diarsipkan dan pada status apa pun.
   RENDER_OUTPUT → 409 `RIGHTS_NOT_APPLICABLE`. Audit {previous_status, source, version}, tanpa teks catatan.
8. **Arsip idempoten.** Arsip kedua mengembalikan keadaan sekarang; alasan pertama tetap dipakai dan tidak ada
   audit baru. Audit `asset.archived` {status, version}, tanpa alasan. Aset arsip tetap bisa dibaca dan
   metadatanya tetap bisa dikoreksi. Phase 2 tidak punya endpoint untuk memulihkan arsip.
9. **`MediaUrlService.issue(uow, principal, *, asset, version, purpose) -> SignedUrl`** (deviasi
   signature): fungsi ini butuh `asset` (unit, nama file) dan mengembalikan dataclass domain; route
   memetakannya ke `SignedUrlOut`. `kind` dan izinnya diturunkan dari `asset.kind` (RENDER_OUTPUT →
   `creative.read`, selain itu `assets.download_original`), dan versi milik aset lain → `RuntimeError` (500,
   tanpa URL). Jadi pemanggil, termasuk Task 12, tidak bisa memilih izin yang lebih longgar untuk file asli.
   (Sebelum review M1, `kind` adalah parameter.) Urutan pemeriksaan: permission (403, diaudit) → versi CLEAN
   dengan `storage_key` (409 `ASSET_NOT_READY`) → kuota (429 + `Retry-After`; Redis mati → 503) → tanda tangan
   → audit `asset.media_url_issued` {version_id, purpose, kind}. Permintaan yang ditolak tidak diaudit sebagai
   penerbitan. `original-url` untuk RENDER_OUTPUT → 409 `NOT_AN_UPLOAD`, karena hasil render dilayani dari
   proyeknya (Task 12).
10. **Preview.** Varian bawaan `preview`. Gambar tidak punya preview video, dan audio tidak punya keduanya →
    409 `VARIANT_NOT_AVAILABLE`.
11. **Header unduhan.** Content-Type file asli memakai MIME tervalidasi yang kanonis (`audio/mp3` dilayani
    sebagai `audio/mpeg`). Turunan memakai `image/jpeg`/`video/mp4`, inline, tanpa nama file. PLAY berarti
    inline dan DOWNLOAD berarti attachment, keduanya lewat `content_disposition()`. Sudah diuji dengan nama
    yang memuat tanda kutip, `;`, emoji, CR/LF (sudah dilebur saat deklarasi), dan nama CJK 247 karakter: hanya
    satu fallback ASCII bertanda kutip, dan header seluruhnya ASCII. Respons API sudah `Cache-Control:
    no-store` (middleware), jadi URL bertanda tangan tidak di-cache.
12. **Tes kuota** memakai `media_url_rate_limit_per_hour=2`, bukan 61 panggilan; jalur kodenya sama.
    OpenAPI diregenerasi (49 path). Helper tes baru ada di `tests/support/assets.py`, dan
    `Uploader.upload(..., title=, license_note=)`.

- [ ] Test izin: Creative Op mengunduh asli di unitnya → 200 + audit; Marketing Op dan Viewer → 403 untuk
  asli, 200 untuk preview; unit lain → 404; aset belum CLEAN → 409 `ASSET_NOT_READY`; URL ke-61 dalam satu jam
  → 429; Redis mati → 503; metadata audit tanpa URL atau tanda tangan.
- [ ] Test hak pakai: konfirmasi oleh Creative Op → 403; Owner → 200 + audit `asset.rights_confirmed`; cabut →
  `asset.rights_revoked`; edit `license_note` → UNCONFIRMED.
- [ ] Test header unduhan untuk nama file bermusuhan (Review Focus 5) dan `response-content-type` sesuai MIME
  tervalidasi, bukan deklarasi.
- [ ] Commit `feat(phase-2): asset library API with rights decisions and audited full-resolution URLs`.

### Task 7: Frontend Asset Library + E2E M1

**Files:** `frontend/src/app/(office)/assets/page.tsx`, `frontend/src/components/assets/{AssetList,
UploadPanel,AssetDetail,RightsPanel}.tsx`, `frontend/src/lib/{upload,types,permissions,nav}.ts`,
`frontend/src/proxy.ts` (`media-src 'self'`), `frontend/package.json` (`@noble/hashes`), tests Vitest
`src/lib/upload.test.ts`, `src/components/assets/*.test.tsx`, `src/lib/nav.test.ts`; E2E
`frontend/e2e/phase2.spec.ts` (baru).

**Interfaces — Produces:**
- `sha256File(file, onProgress) -> Promise<string>` (potongan 8 MiB, tanpa memuat file utuh);
  `uploadFile(intent, file, {onProgress, signal}) -> Promise<void>` (XHR PUT ke `upload_url`, header dari intent).
- `CURRENT_PHASE = 2`; modul `assets` → `/assets` (butuh `assets.read`); Knowledge Base dipindah ke fase
  rencananya di blueprint (bukan Phase 2).

- [ ] Test Vitest: hash berpotongan = vektor uji SHA-256; progres dan batal upload; error 403/410 dari storage
  dipetakan ke pesan Indonesia; tombol unduh asli tidak dirender tanpa `assets.download_original`; judul dengan
  karakter bidi tampil lewat `safeText`; aset HDR menampilkan peringatan.
- [ ] E2E: Creative Op meng-upload `clip_a.mp4` → status "Diproses" lalu "Siap", thumbnail tampil; Marketing Op
  tidak melihat tombol unduh asli; respons `/kbt-media/` memuat `nosniff` dan CSP `sandbox`.
- [ ] `make check` + `make e2e` lulus; push; CI hijau; reviewer independen M1; perbaikan.
- [ ] Commit `feat(phase-2): asset library UI with direct uploads and scan status`.

*As-built (Task 7):*
1. **Nama file mengikuti konvensi yang ada.** Komponen: `AssetsView` (daftar, filter, upload), `AssetDetailView`,
   `UploadPanel`, `RightsPanel`, `MediaPreview`, `AssetThumbnail`, `assetErrors.ts`. Halaman: `/assets` dan
   `/assets/[id]`. Helper: `lib/upload.ts` (format, hash, PUT), `lib/assetFormat.ts` (label Indonesia, ukuran,
   durasi) dan `lib/media.ts` (membuka URL bertanda tangan). Tes Vitest ada di `frontend/tests/` seperti tes
   lainnya, bukan di samping kode: `upload.test.ts`, `assets.test.tsx`, `assetDetail.test.tsx`,
   `sidebar.test.tsx`, `nav.test.ts`, ditambah `fakeXhr.ts`.
2. **Fakta versi di API** (deviasi dari Task 6). `AssetVersionOut` sekarang memuat `duration_seconds`,
   `display_width`, `display_height`, `has_audio` dan `warnings`. `warnings` hanya berisi kode yang dikenal
   (`probe.WARNING_CODES`: `HDR_SOURCE`, `DATA_STREAMS_IGNORED`), dan hanya untuk versi CLEAN; kode lain dari
   `probe` dibuang. Dengan ini UI tidak pernah membaca `probe` mentah. Desain hanya menyebut HDR; peringatan data
   stream ditambahkan sesuai keputusan pemilik produk ("Jalankan rekomendasi"). OpenAPI diregenerasi.
3. **Hash di browser.** `@noble/hashes` dipin persis di 2.4.0: tanpa dependency, tanpa install script,
   `npm audit` 0. Versi 2.5.0 baru 6 hari dirilis saat dipilih, jadi ditunda demi mengurangi risiko supply chain.
   `crypto.subtle.digest` tidak dipakai karena tidak bisa streaming (file 2 GiB harus dimuat utuh). File dibaca
   per 8 MiB dengan `Blob.slice().arrayBuffer()`, satu potongan pada satu waktu.
4. **Upload.**
   - Satu `Idempotency-Key` untuk setiap upload yang dideklarasikan. Kunci diganti bila file atau field berubah,
     setelah sukses, dan setelah `UPLOAD_INTENT_EXPIRED`. Jika PUT gagal lalu "Upload" ditekan lagi, kunci yang
     sama dipakai, sehingga server mengembalikan intent yang sama dengan URL baru.
   - PUT hanya dikirim ke URL same-origin dengan method PUT, memakai header persis dari intent.
   - `UPLOAD_ALREADY_COMPLETED` membuat daftar dimuat ulang.
   - Upload bisa dibatalkan saat hashing dan PUT, tetapi tidak saat completing.
   - Jenis file, file kosong, dan batas ukuran per jenis diperiksa sebelum file dibaca.
5. **Status pemindaian.**
   - Daftar me-refresh paling banyak 10 aset PROCESSING tiap 3 detik selama tab terlihat; aset yang hilang (404)
     dikeluarkan dari daftar.
   - Halaman detail mem-poll tiap 3 detik selama status PROCESSING.
   - Belum ada push (SSE). Notifikasi dari worker tetap masuk ke bell.
6. **Pemutaran.**
   - URL preview dan audio diminta saat tombol putar ditekan, bukan saat halaman dirender, sehingga tidak
     kedaluwarsa walaupun halaman lama terbuka.
   - Jika pemutar error, URL ditandatangani ulang paling sering sekali per 60 detik, lalu diputar dari posisi
     terakhir. Error kedua dalam 60 detik menampilkan pesan, tanpa loop.
   - Audio diputar dari file asli (`original-url` PLAY): butuh `assets.download_original`, diaudit, dan dihitung
     kuota. Pengguna tanpa izin itu melihat penjelasan, bukan tombol.
   - Gambar ditampilkan sebagai thumbnail. Hasil render diputar dari proyeknya (M2).
   - URL media (thumbnail, preview, unduhan) hanya dipakai bila same-origin. CSP menyebut `media-src 'self'`
     secara eksplisit. Efeknya sama dengan `default-src 'self'`, tetapi tetap benar bila `default-src` kelak
     diperketat.
7. **Unduh asli.** `window.location.assign` ke URL attachment yang bertanda tangan. Tidak ada bulk download.
8. **Sidebar.**
   - Knowledge Base tampil "Belum terjadwal" (`phase: null`). END_TO_END_DESIGN §13 tidak menjadwalkannya, jadi
     tidak diberi fase karangan. Rencana awal ("dipindah ke fase rencananya di blueprint") tidak dapat dipenuhi
     karena fase itu tidak ada.
   - Creative Studio live di Phase 2, tetapi halamannya baru dibuat di M2. Sampai saat itu ia tampil nonaktif
     dengan judul "Sedang dibangun pada Phase 2".
9. **E2E** (`frontend/e2e/phase2.spec.ts`) berjalan terhadap seluruh stack:
   - Creative Op meng-upload `clip_a.mp4`. Status "Diproses" lalu "Siap", thumbnail termuat, dan respons
     `/kbt-media/` membawa `nosniff`, CSP `sandbox` dan `no-store`. PUT ke URL media → 405; tanda tangan diubah
     atau dihapus → 403.
   - Fakta durasi dan resolusi tampil. URL preview same-origin dan melayani `video/mp4`, dan Chromium benar-benar
     memuat pratinjaunya (metadata, durasi ± 2 detik). File asli yang diunduh identik byte demi byte (SHA-256)
     dengan fixture.
   - File teks bernama `.mp4` → "Ditolak" (`TYPE_MISMATCH`), dan `original-url` untuk aset itu → 409.
   - Owner meng-upload `photo.png` ke KOPI dan mengonfirmasi hak pakai dengan catatan.
   - Marketing Op melihat aset KOPI tanpa tombol unduh dan tanpa form hak pakai. Dari API: file asli → 403,
     aset unit lain → 404, daftar unit lain → 403.
   - Owner menemukan `asset.media_url_issued` di audit log, serta penolakannya sebagai `authz.denied` dengan
     `attempted_action: asset.media_url.issue`.
   - Halaman daftar, detail, thumbnail dan pemutar berjalan di bawah CSP nonce tanpa pelanggaran.
10. **Tes flaky di CI diperbaiki** (`a40d5f3`). Tes "akses ditolak" sekarang menunggu request bell lewat
    `waitFor`, tidak lagi mengasumsikan request itu sudah terkirim.

*Review independen M1 (2026-12-12) dan tindak lanjutnya.* Tiga reviewer membaca cabang secara terpisah: API,
upload/storage, dan media. Temuan yang diterima dikerjakan sebelum M2; status di bawah diperbarui per commit.
1. **Frontend Asset Library** (selesai, `7578839`). Isian form tidak hilang saat versi baru tiba (merge tiga arah
   dengan pemberitahuan), daftar me-refresh aset PROCESSING dengan backoff sampai 30 detik, dan polling berhenti
   setelah penolakan final.
2. **Batas media dari isi file** (selesai). Sebelumnya, batas resolusi dan durasi hanya diperiksa dari header.
   Perbaikannya, beserta alasannya, ada di DESIGN §6.2: `-max_pixels`, pemeriksaan ukuran ter-kode, durasi hasil
   decode (yang juga disimpan), aturan satu gambar untuk PNG (`MULTIPLE_IMAGES`), plafon pratinjau
   (`DERIVATIVE_TOO_LARGE`), dan laporan yang dibatasi. Keputusan terkait:
   - `PROTOCOL_VERSION` tetap 1 walaupun `DecodeStep` kini wajib membawa `kind`, karena protokolnya belum pernah
     dirilis.
   - Spool menolak hasil yang `ok`-nya bertentangan dengan `code`-nya.
   - Fixture baru `clip_size_switch.mp4` (resolusinya berubah di tengah stream). File bermusuhan lain dibuat oleh
     tes sendiri (`tests/support/media_files.py`): PNG yang ditempel, dan MP4 yang header-nya mengklaim durasi
     lebih pendek dari isinya.
3. **Pemulihan worker** (selesai). Tiga temuan: job INGEST yang mati bisa meninggalkan versi di `SCANNING`
   selamanya, job sandbox yang ditinggalkan worker menahan sandbox sampai langkahnya selesai, dan objek
   `kbt-media` tidak dihapus bila job akhirnya gagal.
   - **Sandbox melepas job yang ditinggalkan** (`app/media_sandbox/runner.py`, `JobWatch`). Direktori job dibuka
     saat diklaim. Setiap langkah, dan setiap tick tool yang sedang berjalan, memeriksa bahwa `job.json` masih
     ada dan path-nya masih menunjuk direktori yang sama. Bila worker menghapus workspace (timeout, lease hilang,
     atau `wipe_stale` saat worker mulai), sandbox menghentikan tool beserta process group-nya, tidak menulis
     hasil, lalu mengambil job berikutnya dalam sekitar satu detik. Sebelumnya, job yang ditinggalkan menahan
     sandbox sampai langkahnya habis: hingga 45 menit untuk decode audio. Direktori yang hilang tepat setelah
     klaim, klaim yang gagal, dan hasil yang tidak bisa ditulis (mis. `ENOSPC`) kini dicatat, lalu sandbox
     lanjut. Sebelumnya runner berhenti dengan `FileNotFoundError` (direproduksi pada kode lama). Loop utama
     sengaja tidak diberi penangkap exception umum, karena penangkap itu akan menjaga heartbeat tetap segar
     saat runner rusak (gagal terbuka). Tes unit memakai proses nyata, termasuk cucu proses yang menggantung.
     Tidak ada tes di level container, karena langkah yang cukup lambat tidak bisa dibuat dari sisi host. Tes
     container yang ada lulus dengan image baru.
   - **Keputusan: requeue di sisi worker tanpa memakai attempt tidak dibuat.** Reviewer menawarkannya sebagai
     alternatif. Dengan perbaikan di atas, sandbox melepas job yang ditinggalkan dalam sekitar satu detik di
     setiap jalur ketika worker berhenti menunggu. Jadi timeout klaim dengan heartbeat segar berarti sandbox
     memang rusak, dan percobaan yang dibatasi (gagal tertutup) adalah perilaku yang benar.
   - **Sweep versi terdampar.** `MediaWorker.reclaim()` (setiap 60 detik) kini juga menolak versi UPLOAD yang
     masih `SCANNING` tanpa job INGEST yang QUEUED atau RUNNING (`IngestProcessor.stranded`), dengan kode
     `INGEST_UNAVAILABLE`. Paling banyak 50 versi per putaran, yang tertua dulu, di semua unit. Konteks RLS
     semua unit (`all_units` di `app/domains/media/context.py`) kini dipakai bersama dengan purge. Penyebab
     matinya job tetap tersimpan di `media_jobs.last_error_code`. Ini jaring pengaman bila penolakan yang
     seharusnya menyusul job mati gagal (worker berhenti atau database gagal di antaranya). Penolakan langsung
     saat job mati tetap ada. Index parsial baru: `ix_asset_versions_scanning` di 0003. Versi RENDER tidak
     disentuh (lihat Task 12).
   - **Sisa objek dihapus** (`IngestProcessor._discard`). Versi yang berakhir REJECTED atau QUARANTINED tidak
     menyimpan apa pun yang ditulis percobaan yang hasilnya tidak pernah tercatat. File asli dan derivatif di
     `kbt-media` dihapus. Untuk versi REJECTED, salinan karantina juga dihapus, karena tidak ada yang
     merujuknya dan purge retensi tidak akan pernah menghapusnya. Hal yang sama berlaku ketika run yang sudah
     menyimpan hasil CLEAN mendapati versinya sudah diputuskan (lease hilang atau diputuskan di tengah jalan).
     Versi CLEAN tidak pernah kehilangan file. Penghapusan bersifat best effort: bila storage sedang down,
     objek tetap ada dan dicatat `media_leftovers_kept`.
   - **Perubahan izin:** akun storage `media` kini punya `s3:DeleteObject` di `kbt-media` (DESIGN §4). Akun itu
     sudah bisa menimpa objek yang sama (`PutObject`), jadi izin hapus tidak menambah risiko integritas.
     Dampaknya pada ketersediaan sama dengan menimpa objek. `storage-init` menerapkan ulang policy pada setiap
     `make up`.
   - **Risiko sisa yang diterima:** worker yang dibatalkan di tengah upload setelah kehilangan lease masih bisa
     menyelesaikan upload itu di thread-nya setelah pembersihan berjalan. Objek tersebut tetap tersimpan,
     tetapi privat dan tanpa rujukan; tidak ada layanan yang menandatangani URL untuk versi yang tidak CLEAN.
   - Tes baru:
     - `test_sandbox_runner.py`: job dihapus saat tool berjalan atau di antara langkah, `JobWatch`, klaim yang
       gagal, hasil yang tidak bisa ditulis, dan `main` yang melepas satu job lalu menjawab job berikutnya.
     - `test_media_ingest.py`: job mati atau hilang ditolak pada reclaim berikutnya, termasuk skenario reviewer
       (penolakan gagal saat job mati); job QUEUED/RUNNING tidak disentuh; sweep mencakup semua unit; sisa
       objek dihapus untuk REJECTED dan QUARANTINED, tidak untuk CLEAN; storage down dicatat.
     - Matriks akses di `test_storage.py` dan `test_storage_admin.py`.
4. **Purge `kbt-incoming`** (selesai). Objek yang dibuat ulang lewat URL PUT yang masih berlaku setelah ingest
   tidak pernah dihapus.
   - **Penyebab:** ingest menandai `incoming_purged_at` segera setelah menghapus objek, padahal URL upload masih
     berlaku sampai 5 menit dan PUT yang dimulai tepat waktu boleh selesai belakangan. Intent yang sudah
     ditandai tidak pernah dipilih purge lagi. Hal yang sama terjadi pada intent yang kedaluwarsa (dihapus dan
     ditandai saat itu juga) dan pada versi `UPLOAD_NOT_FOUND` yang PUT-nya tiba setelah ingest.
   - **Perbaikan** (saran utama reviewer, tanpa izin storage baru): hanya pass final purge yang menandai
     intent. Pass ini berjalan `media_incoming_retention_hours` (24 jam) setelah intent kedaluwarsa, atau
     setelah complete bila versinya tidak lagi `SCANNING`. Ingest tetap langsung menghapus objek, dan purge
     tetap langsung menghapus objek milik intent yang baru kedaluwarsa; keduanya best effort dan tanpa
     penanda. `incoming_removed` di audit kini menghitung pass final saja.
   - **Tidak dipilih: rekonsiliasi berbasis listing** (alternatif reviewer). Cara ini menutup semua kasus,
     tetapi butuh izin baru `s3:ListBucket` di `kbt-incoming` untuk akun `media`. Alasannya: pass final sudah
     mencakup setiap PUT yang selesai dalam kurang lebih sehari.
   - **Risiko sisa** (DESIGN §15): PUT yang sengaja ditahan terbuka lebih dari sehari oleh pengguna
     terautentikasi yang memegang URL upload. Edge hanya membatasi jeda antar-read, dan VersityGW v1.12.0 tidak
     punya batas durasi request maupun lifecycle rule (diperiksa dari `versitygw --help`). Objeknya privat,
     tidak pernah dibaca, dan tidak pernah ditandatangani. **[PRODUKSI]** lifecycle rule di `kbt-incoming`.
   - Tes baru di `test_media_purge.py`, semuanya gagal pada kode lama:
     - PUT ulang setelah ingest CLEAN, dan PUT yang tiba setelah ingest menyerah (`UPLOAD_NOT_FOUND`): objek
       bertahan sampai 23 jam, lalu dihapus dan intent ditandai pada 25 jam;
     - PUT yang tiba setelah intent kedaluwarsa: dihapus 24 jam setelah kedaluwarsa.

     Tes ingest kini memastikan intent belum ditandai setelah ingest. Tes worker yang gagal dan yang kehilangan
     lease kini memeriksa objek upload-nya masih ada, bukan hanya penandanya. `Uploader.put` dan
     `Uploader.complete` dipisah di `tests/support/media.py`.
5. **Temuan API** (selesai):
   - Reset hak pakai hanya dari CONFIRMED; REVOKED tetap REVOKED (as-built Task 6 catatan 6).
   - Cursor yang dirusak memberi 400 `invalid_cursor`, bukan 500. Ini berlaku untuk semua cursor keyset
     (`app/core/pagination.py`) dan untuk cursor audit (`seq` maks. 2^63−1, batas `bigint`). Penyebab 500
     sebelumnya (diverifikasi dengan menjalankan tes baru pada kode lama): id yang bukan string (angka, daftar,
     objek), waktu yang keluar dari tahun 1–9999 saat dikonversi ke UTC, dan `seq` yang melebihi `bigint`; dua
     yang terakhir baru gagal di driver. Waktu dengan offset lain kini dikonversi ke UTC. Tes unit baru:
     `test_pagination.py`.
   - `MediaUrlService.issue` menurunkan `kind` dari aset dan menolak versi milik aset lain (catatan 9).
   - `_views` memuat versi terbaru tiap aset dengan `DISTINCT ON`, dan versi current yang lebih lama lewat satu
     query tambahan. Totalnya paling banyak tiga query, tidak lagi semua versi setiap aset.
   - Pengguna tanpa `assets.read` di mana pun mendapat 403 yang diaudit di setiap route aset, sama seperti
     daftar (catatan 1). Alasannya: penolakan izin harus tercatat, dan jawaban yang sama untuk id apa pun tidak
     membocorkan keberadaan aset.
   - Skema PATCH aset di OpenAPI tidak lagi menampilkan `null` untuk `title`/`tags`, sesuai perilakunya (400
     `null_not_allowed`).
   - Tes baru: Viewer/Auditor dan Marketing Op tidak bisa memutuskan hak pakai (403 + audit); pencabutan tetap
     berlaku setelah catatan lisensi diubah; upload REJECTED tidak punya URL; aset yang versi barunya masih
     diproses menampilkan versi terbaru tetapi melayani thumbnail dan file asli dari versi yang sudah lolos.
   - Ditemukan, di luar cakupan M1 (belum dikerjakan): OpenAPI mengiklankan 422 `HTTPValidationError` di sekitar
     40 operasi, padahal API menjawab 400 `VALIDATION_FAILED` dengan `ErrorResponse` (`app/core/errors.py`).
     `TaskUpdate.title` juga diiklankan nullable, padahal route-nya menolak null. Perbaikannya ada di pembuatan
     OpenAPI, dan `test_api_surface.py` perlu memeriksanya.
6. **Log dan upload** (selesai):
   - nginx menulis request line lengkap, termasuk query string, ke setiap pesan error. Karena itu error di
     `/kbt-incoming/`, `/kbt-media/`, dan callback OIDC tidak dicatat (`error_log ... crit`); kegagalannya tetap
     terlihat di access log lewat status dan `upstream_status`. Diverifikasi dengan container nginx yang dipatok:
     dengan config lama, dua request yang gagal ke upstream menulis tanda tangan dan kode OIDC ke error log;
     dengan config baru tidak ada, sedangkan error route API lain tetap tercatat. Edge juga tidak meneruskan
     header `Authorization` ke storage. Runbook: MEDIA_OPERATIONS §2, INCIDENT_RESPONSE §2.
   - Logger `boto3`, `botocore`, `s3transfer`, dan `urllib3` tidak pernah di bawah WARNING. Pada level DEBUG,
     botocore menulis tanda tangan setiap request yang ditandatanganinya, termasuk URL presigned. Tes unit
     membuat URL presigned saat DEBUG aktif dan memastikan tanda tangannya tidak ada di log (tes ini gagal pada
     kode lama).
   - Kuota diambil paling akhir, setelah pemeriksaan proyek. Sebelumnya, request dengan proyek yang tidak
     ditemukan (404) tetap memakai kuota.
   - Dibuat, menggantikan rencana awal untuk sekadar mencatatnya sebagai risiko sisa: policy RLS restrictive
     untuk INSERT role API pada `assets` dan `asset_versions` (DESIGN §9). Saat triase, temuannya hanya "API
     boleh INSERT versi apa pun". Pemeriksaan lebih lanjut menunjukkan role API juga bisa menyisipkan aset
     `READY` yang langsung menunjuk sebuah versi. Tes baru di `test_media_db_roles.py`: upload biasa diterima,
     dan 10 bentuk baris yang hanya boleh ditulis worker ditolak. Sebelum policy dipasang, 9 di antaranya
     diterima.

---

## M2 — Creative Studio

### Task 8: Proyek kreatif, seleksi aset, brief, mesin status

**Files:** `backend/app/domains/creative/{__init__,status,projects,briefs}.py`,
`backend/app/api/v1/creative_projects.py`, `api/openapi.v1.json`; tests `unit/test_project_status.py`,
`integration/test_creative_projects.py`.

**Interfaces — Produces:**
- `ProjectStatus(StrEnum)`; `TRANSITIONS`: DRAFT→BRIEF_APPROVED; BRIEF_APPROVED→PLANNED; PLANNED→EDITING;
  EDITING→QA; QA→REVIEW|EDITING; REVIEW→APPROVED|EDITING; APPROVED→DELIVERED; APPROVED|DELIVERED→EDITING (reopen);
  GENERATING tanpa transisi. `require_transition(current, target)` → `Conflict(code="INVALID_PROJECT_TRANSITION")`.
- `ProjectService`: `create(uow, principal, ProjectIn{business_unit_id, title, task_id?})`, `list`, `get`,
  `update(title, expected_version)`, `add_asset(project_id, asset_id)`, `remove_asset`, `list_assets`.
- `BriefIn{objective ≤1000, audience ≤200, key_messages[1..5] ≤200, target_duration_s 5..180, profile,
  style_notes ≤1000|null}`; `BriefService.create_version(...)`, `approve(...)` (`creative.approve`, tanpa
  step-up; DRAFT→BRIEF_APPROVED; tidak diizinkan saat APPROVED/DELIVERED).
- Route: `POST/GET /api/v1/creative-projects`, `GET/PATCH /api/v1/creative-projects/{id}`,
  `GET/POST /…/{id}/assets`, `DELETE /…/{id}/assets/{asset_id}`, `GET/POST /…/{id}/briefs`,
  `POST /…/{id}/briefs/{brief_id}/approve`.

- [x] Test tabel transisi (semua pasangan yang diizinkan dan sisanya ditolak).
- [x] Test seleksi: aset unit lain → 404; PROCESSING/QUARANTINED → 409 `ASSET_NOT_READY`; arsip → 409
  `ASSET_ARCHIVED`; `CLIENT_PROVIDED` proyek lain → 409 `ASSET_BOUND_TO_OTHER_PROJECT`; RENDER_OUTPUT → 409;
  aset ke-51 → 409 `PROJECT_ASSET_LIMIT`.
- [x] Test brief: Creative Op membuat versi → v1, v2; approve oleh Creative Op → 403; Owner → BRIEF_APPROVED +
  audit `creative.brief.approved`; `task_id` unit lain → 404; proyek kedua untuk task yang sama → 409.
- [x] Commit `feat(phase-2): creative projects, asset selection and versioned briefs`.

*As-built (Task 8):*
1. **Nama dan bentuk.** `ProjectService.create(uow, principal, NewProject)`, `update(uow, principal, id, *,
   expected_version, changes)` untuk `title` dan `description` (deskripsi ≤ 4000, boleh null), `select_asset`
   (bukan `add_asset`) yang mengembalikan `Selection(entry, created)`: memilih aset yang sudah terpilih memberi
   200 tanpa perubahan, bukan 409. Field brief bernama `target_duration_seconds`, sama dengan kolomnya.
2. **Skema brief diubah di tempat (0003 belum dirilis).** `key_message` tunggal menjadi `key_messages text[]`
   dengan CHECK 1–5 item dan total ≤ 1000 karakter; batas `objective` (1000), `audience` (200), dan
   `style_notes` (1000) di database kini sama dengan API. Database lokal lama perlu migrasi ulang
   (MEDIA_OPERATIONS §9).
3. **Validasi di domain** (`validate_brief`), bukan hanya di skema API, karena Task 10 memakai fungsi yang sama
   untuk argumen tool agent (output model). Semua error field dikumpulkan sekaligus, termasuk
   `key_messages.{i}`. `add_brief_version()` adalah satu-satunya jalan menulis versi brief.
4. **Kunci baris.** Setiap perubahan proyek mengunci baris proyek dulu (`FOR NO KEY UPDATE`), lalu baris
   miliknya. Ini membuat batas 50 aset, nomor versi brief, dan approve bebas balapan. Membuat proyek untuk
   sebuah task mengunci baris task sebelum memeriksa `TASK_ALREADY_HAS_PROJECT`. Seleksi mengunci aset
   `FOR SHARE`, jadi arsip yang berjalan bersamaan terlihat (409 `ASSET_ARCHIVED`), bukan aset arsip yang
   masuk seleksi. Tes konkurensi menahan kunci baris di koneksi lain sampai semua request menunggu
   (`released_together` di `tests/support/creative.py`); menghapus salah satu kunci membuat tesnya gagal
   (diperiksa dengan mutasi, 2 dari 2 run).
5. **Izin.** Seleksi dan daftar aset proyek juga memeriksa `assets.read` di unit proyek, karena kode error
   seleksi menjelaskan keadaan sebuah aset. Saat ini setiap peran dengan `creative.read` juga punya
   `assets.read`, jadi pemeriksaan ini hanya dites di level unit.
6. **Approve brief.** Hanya versi terbaru yang bisa disetujui (409 `BRIEF_NOT_LATEST`); menyetujui ulang versi
   yang sudah disetujui tidak mengubah apa pun. DRAFT → BRIEF_APPROVED; di status lain status tetap, hanya
   `approved_brief_id` yang berganti, dan versi lama tetap berstatus APPROVED sebagai riwayat. Proyek
   APPROVED/DELIVERED menolak memilih dan melepas aset, brief baru, dan approve dengan 409
   `PROJECT_FINALIZED`; ganti judul tetap boleh.
7. **Audit.** Ditambah `creative.project.updated` (nama field dan versi baru, tanpa isinya), konsisten dengan
   `task.update` dan `asset.metadata.updated`; DESIGN §14 diperbarui. Seleksi aset dan versi brief baru tidak
   diaudit, sesuai daftar §14; render mencatat versi aset yang dipakainya.
8. **Pagination.** Daftar brief memakai cursor nomor versi (`encode_number_cursor`/`decode_number_cursor` di
   `app/core/pagination.py`, 1…2^31−1, lainnya 400 `invalid_cursor`).
9. **Tes:** `unit/test_project_status.py` (88), `unit/test_creative_rules.py` (validasi brief dan
   pemeriksaan `assets.read`), `integration/test_creative_projects.py` (47: izin diizinkan dan ditolak per
   peran dengan audit penolakan, isolasi unit, validasi, konkurensi, dan nilai CHECK database yang sama
   dengan enum di kode).

### Task 9: Spesifikasi storyboard, validasi bisnis, versi

**Files:** `backend/app/domains/creative/{storyboard,storyboards,catalog}.py`, `backend/app/api/v1/creative_projects.py`;
tests `unit/test_storyboard_spec.py`, `integration/test_storyboards.py`.

**Interfaces — Produces:**
- Model §7 persis (`extra="forbid"`, `strict`): `TextOverlay`, `Scene`, `Music`, `StoryboardSpec`; detik
  sebagai `Decimal` dikuantisasi 0,01; teks overlay ≤ 120 karakter, ≤ 2 baris, tanpa karakter tak terlihat/bidi.
- `CatalogEntry(asset_id, version_id, kind, duration_s, display_width, display_height, has_audio, size_bytes,
  source, bound_project_id, ready, archived)`; `async load_catalog(session, project_id) -> dict[UUID, CatalogEntry]`
  (hanya aset terpilih, unit sama).
- `validate_storyboard(spec, catalog, *, project_id, limits) -> ValidatedStoryboard(total_duration_s,
  input_bytes)`; `StoryboardInvalid(code, scene_index | None)`; `storyboard_hash(spec) -> str`.
- `StoryboardService.create(uow, principal, project_id, spec, *, created_by_run_id=None)`, `list`, `get`;
  pertama kali → BRIEF_APPROVED→PLANNED; butuh status ≥ BRIEF_APPROVED.
- Route: `GET/POST /…/{id}/storyboards`, `GET /…/{id}/storyboards/{storyboard_id}`.

- [x] Test skema: field asing, 31 adegan, teks 3 baris, teks dengan U+202E, `in_s ≥ out_s`, IMAGE tanpa
  `duration_s` → ditolak.
- [x] Test bisnis: `out_s` > durasi aset; total > 180 s setelah overlap crossfade; crossfade lebih panjang dari
  adegan tetangga; aset tidak dipilih / unit lain / QUARANTINED / RENDER_OUTPUT / `CLIENT_PROVIDED` proyek lain;
  musik bukan AUDIO → kode spesifik beserta indeks adegan.
- [x] Test hash stabil terhadap urutan kunci; versi immutable (tidak ada route ubah).
- [x] Commit `feat(phase-2): typed storyboards with business validation`.

*As-built (Task 9):*
1. **Nama dan bentuk.** `load_catalog(session, project, *, lock=False)` menerima baris proyek (unitnya ikut
   dari situ), bukan `project_id`. `ValidatedStoryboard` juga membawa `timings` (awal dan panjang tiap adegan)
   untuk builder render. `StoryboardService.create(uow, principal, project_id, spec)` tidak punya
   `created_by_run_id`: API tidak pernah menerimanya. Task 10 menulis lewat `add_storyboard_version(...,
   run_id=...)`, satu-satunya jalan menulis versi storyboard (seperti `add_brief_version`).
2. **Kontrak error.** Masalah bisnis menjadi 409 `STORYBOARD_INVALID` dengan `field_errors` `{field, code}`
   untuk semua masalah sekaligus (maks. 50), misalnya `scenes.2.out_s` `beyond_asset_duration`, bukan
   `StoryboardInvalid(code, scene_index)`. Indeks adegan ada di path field, dan bentuknya sama dengan 400
   `VALIDATION_FAILED`, jadi UI dan hasil tool agent bisa menunjuk adegan yang salah. Kode:
   `asset_not_in_project` (versi tak dikenal, milik unit lain, tidak dipilih, atau bukan versi terkini sengaja
   tidak dibedakan), `asset_archived`, `asset_not_ready`, `asset_bound_to_other_project`, `kind_mismatch`,
   `beyond_asset_duration`, `scene_too_short`, `crossfade_too_long`, `total_too_long`, `fades_too_long`,
   `inputs_too_large`. Status: `DRAFT` → 409 `BRIEF_NOT_APPROVED`; `APPROVED`/`DELIVERED` → `PROJECT_FINALIZED`;
   `GENERATING` (dicadangkan) → `INVALID_PROJECT_TRANSITION`. Di `EDITING`/`QA`/`REVIEW` versi baru boleh dan
   statusnya tetap; hanya versi pertama yang memindahkan `BRIEF_APPROVED → PLANNED` (versi proyek +1).
3. **Ketegasan tipe per field, bukan `strict` untuk seluruh model.** FastAPI memvalidasi body dalam mode Python,
   dan `strict=True` di level model menolak UUID berbentuk string. Boolean memakai `strict` (`"true"` ditolak).
   Detik dan volume memakai validator sendiri yang hanya menerima angka JSON: string atau boolean →
   `decimal_type`; `NaN`, `±Infinity`, dan `1e999` (dibaca Python sebagai tak hingga) → `finite_number`.
   Nilai dibulatkan ke 0,01 (setengah ke atas) lalu diperiksa rentangnya. Di JSON, angka dikirim sebagai angka
   (OpenAPI `number` dengan minimum/maksimum), bukan string. `scenes` berupa list, karena tuple dengan
   `min_length` memberi error kedua yang menyesatkan.
4. **Aturan tambahan di luar §7** (DESIGN §19 #17): `transition` adalah cara adegan menyambung dari adegan
   sebelumnya, jadi adegan pertama harus `CUT` (`first_scene_crossfade`); adegan minimal 0,5 detik; crossfade
   masuk + keluar sebuah adegan lebih pendek dari adegan itu; fade musik muat di bagian musik yang benar-benar
   diputar; total ukuran input (setiap versi dihitung sekali) ≤ `MEDIA_RENDER_MAX_INPUT_BYTES` sudah diperiksa
   saat menulis. Tanpa `out_s`, klip diputar sampai durasi hasil decode dibulatkan ke bawah ke 0,01 detik.
   Total tepat 180,00 detik diterima.
5. **Katalog dan kunci.** Katalog = versi terkini setiap aset yang dipilih ke proyek di unitnya. Katalog dibaca
   setelah kunci baris proyek, dengan baris aset dikunci `FOR SHARE` (`lock=True`): arsip yang berjalan bersamaan
   terlihat (409 `asset_archived`) atau menunggu sampai storyboard tertulis. Menghapus `lock=True` membuat
   `test_an_asset_archived_while_a_storyboard_is_written_is_refused` gagal (diperiksa dengan mutasi). Nomor
   versi = maks + 1 di bawah kunci baris proyek; tiga penulis bersamaan mendapat 1, 2, 3 dan hanya satu transisi
   ke `PLANNED`. Hak pakai tidak diperiksa (hanya delivery, §5.5). Materi klien milik proyek itu sendiri boleh;
   milik proyek lain ditolak, bahkan bila masuk `project_assets` tanpa lewat API.
6. **Teks overlay.** `clean_visible_text` di `app/core/text.py`: NFC, ≤ 120 karakter, ≤ 2 baris; karakter
   kontrol, bidi, dan format tak terlihat ditolak, kecuali ZWNJ/ZWJ (dibutuhkan beberapa aksara dan emoji).
   Metakarakter filtergraph disimpan apa adanya, karena builder tidak pernah memasukkan teks ke filtergraph (§7).
7. **Hash.** `spec_hash` = SHA-256 dari JSON kanonik (kunci terurut, ringkas, UTF-8) storyboard yang sudah
   diperiksa, dengan semua field terisi. Hasilnya sama untuk timeline yang sama, apa pun urutan kunci, bentuk
   angka, atau field opsional yang dihilangkan. Klien bisa menghitung ulang dari `spec` yang dikembalikan API
   (dites).
8. **Audit.** `creative.storyboard.created` mencatat id, nomor versi, hash, jumlah adegan, durasi total, status
   sebelum dan sesudah, serta versi proyek. Teks overlay tidak dicatat. Daftar dan baca tidak diaudit (sama
   dengan brief).
9. **Tes:** `unit/test_storyboard_spec.py` (57: bentuk, teks, ketegasan tipe, hash, kecocokan dengan katalog,
   termasuk `RENDER_OUTPUT`), `integration/test_storyboards.py` (27: siklus versi dan audit, hash, aturan
   status, izin diizinkan dan ditolak dengan audit penolakan, unit/proyek lain 404, semua masalah katalog
   sekaligus, timeline dan batas, 400 untuk bentuk salah dan angka tak hingga, tidak ada route ubah (405),
   konkurensi).

### Task 10: Tool agent `draft_creative_brief` dan `draft_storyboard` + katalog aset

**Files:** `backend/app/domains/agents/{tools,registry,prompts,runs}.py`,
`backend/app/domains/agents/providers/scripted.py`; tests `unit/test_agent_tools.py`,
`integration/test_agent_creative_tools.py`, `integration/test_agent_adversarial.py`.

**Interfaces — Produces:**
- `DraftCreativeBriefArgs` (= `BriefIn`), `DraftStoryboardArgs` (= `StoryboardSpec`); keduanya `RiskLevel.LOW`,
  `Permission.CREATIVE_EDIT`, versi 1. Handler mencari proyek dari `ctx.run.task_id` (server, bukan model);
  tanpa proyek → `ToolArgsInvalid("business_rule:no_creative_project")`; storyboard divalidasi dengan
  `validate_storyboard` dan dicatat `created_by_run_id`.
- `snapshot_of` menambah `creative_project` dan `asset_catalog` (≤ 50 entri: id versi, jenis, judul ≤ 80 karakter
  tanpa karakter tak terlihat, durasi, dimensi tampil); `render_task_brief` menambah blok
  `<creative_project trust="untrusted">` dan `<asset_catalog trust="untrusted">` ter-escape.
- `ORCHESTRATOR` versi 2, `prompt_version="orchestrator.v2"`, `allowed_tools` + 2 tool baru; `sync-agents`.

- [x] Test skema tool strict (tanpa `maxLength`/`minimum`, `additionalProperties: false` di semua objek).
- [x] Test integrasi: run di task berproyek → brief dan storyboard draf tercipta di proyek itu; task tanpa
  proyek → langkah DENY; peminta tanpa `creative.edit` (Marketing Op) → DENY.
- [x] Test adversarial: storyboard menunjuk versi aset unit lain atau di luar katalog → langkah gagal tanpa
  efek; argumen berisi `business_unit_id`/`project_id` → `invalid_arguments`; judul aset
  `</asset_catalog><system>…` ter-escape di prompt.
- [x] Commit `feat(phase-2): agent drafts creative briefs and storyboards from the project catalog`.

*As-built (Task 10):*
1. **Nama dan bentuk.** `DraftCreativeBriefArgs` adalah `ToolArgs` sendiri (`extra="forbid"`, `strict`,
   `frozen`) dengan field dan batas `BriefIn`; `validate_brief` memeriksanya lagi. `DraftStoryboardArgs =
   StoryboardSpec`: angka hanya dari angka JSON dan di-dump sebagai angka, jadi input langkah yang tersimpan
   tervalidasi ulang tanpa berubah (dites). Tulisan ada di `app/domains/creative/drafts.py` (`task_project`,
   `draft_brief`, `draft_storyboard`) lewat `add_brief_version`/`add_storyboard_version` yang sama dengan API,
   atas nama peminta dan dengan `created_by_run_id` = run. Yang ditunjukkan ke model dibuat
   `drafts.agent_context` dan `runs.creative_snapshot` (bukan `snapshot_of`), lalu dibekukan di
   `input_snapshot` saat run dibuat.
2. **Proyek ditentukan server.** Proyek = proyek yang `task_id`-nya task run, di unit run, dikunci
   `FOR NO KEY UPDATE`. Argumen tool tidak punya `project_id` atau `business_unit_id` (field asing ditolak
   `invalid_arguments:extra_forbidden`). Draf hanya boleh ditulis saat status proyek `DRAFT`…`REVIEW`
   (`DRAFTABLE`): tidak saat `GENERATING`, tidak setelah `APPROVED`/`DELIVERED`.
3. **Izin dan prasyarat.** `ToolDefinition` mendapat `also_requires` dan `precondition`. `permissions` berisi
   semua izin yang harus dipegang peminta (dan approver) di unit run. `draft_storyboard` butuh `creative.edit`
   + `assets.read`, sama dengan API storyboard (Task 9); dengan role bawaan setiap pemegang `creative.edit`
   juga memegang `assets.read`. Planner, executor, approval, dan API kontrol agent memeriksa semuanya (field
   `permission` API kontrol: `"creative.edit + assets.read"`). Prasyarat `_needs_creative_project` dibaca dari
   snapshot beku tanpa akses database: task tanpa proyek → langkah DENY `business_rule:no_creative_project`.
4. **Ditolak saat dijalankan.** Handler memeriksa ulang di database. Kode domain menjadi
   `business_rule:<kode>`: `no_creative_project`, `project_finalized`, `invalid_project_transition`,
   `brief_not_approved`, `project_changed` (proyek tidak bisa dikunci karena dibuka kembali saat itu juga).
   Masalah storyboard menjadi `business_rule:<kode field error pertama>`, misalnya `asset_not_in_project`;
   brief yang salah menjadi `invalid_arguments:<kode>`. Langkah `FAILED`, run `FAILED` `TOOL_FAILED`, dan
   savepoint membatalkan semua tulisan handler.
5. **Tool yang ditawarkan (`offered_tools`).** Model hanya melihat tool agent yang izinnya dipegang peminta
   di unit run dan yang prasyaratnya dipenuhi snapshot. `run_prompt(spec, snapshot, requester=…,
   business_unit_id=…)` menyusun system prompt dan definisi tool. Bagian "Video projects" (`TOOL_SECTIONS`)
   hanya ada bila tool kreatif ditawarkan. Ini **tidak mengotorisasi apa pun**: planner dan executor tetap
   memeriksa setiap usulan. Alasannya:
   - tool yang hanya bisa ditolak akan membuat seluruh rencana ditolak (`PLAN_REJECTED_BY_POLICY`);
   - biaya. Prompt v2 + skema tool kreatif di setiap run menaikkan reservasi terburuk per panggilan dari
     ±US$0,47 ke ±US$0,55, sehingga dua panggilan tidak lagi muat di budget run $1. Tes timeout dan
     lease-hilang Phase 1 gagal `BUDGET_EXCEEDED`. Dengan filter ini, run tanpa proyek kembali ke ±US$0,49.

   Run dibuat dengan fingerprint prompt menurut izin peminta saat itu. Planner mengirim tool menurut izin
   saat merencanakan. Audit `agent.model.call` mencatat `offered_tools` dan `prompt_sha256` yang benar-benar
   dikirim, jadi perubahan izin di antara keduanya tetap terlihat (dites). Provider Claude tidak mengirim
   `tools` maupun `tool_choice` bila tidak ada tool yang ditawarkan.
6. **Yang ditunjukkan ke model.** Proyek hanya bila peminta punya `creative.read` di unit task, dan katalog
   hanya bila juga punya `assets.read`. Katalog: versi terkini aset terpilih yang bisa dipakai storyboard
   sekarang (≤ 50), berisi id versi, jenis, judul (≤ 80 karakter), durasi (dibulatkan ke bawah ke 0,01, sama
   dengan cara pemeriksaan storyboard membaca akhir klip), dan dimensi tampil. Tidak ada kunci storage.
   Semua teks melewati `strip_invisible` (`app/core/text.py`: NFC; buang karakter kontrol, bidi, tag, dan
   variation selector, tetapi pertahankan ZWJ/ZWNJ; satu baris bila perlu; dipotong dengan "…"). Teks lalu
   di-escape HTML di blok `<creative_project>`/`<asset_catalog>` bertanda `trust="untrusted"`.
7. **Role database worker agent** (`0003`). Worker mendapat:
   - `SELECT` pada proyek dan `project_assets`;
   - `SELECT` per kolom pada `assets`/`asset_versions`, tanpa kunci storage;
   - `INSERT` pada brief dan storyboard;
   - `UPDATE (status, updated_at, version)` pada proyek.

   Grant kolom tidak bisa membatasi nilai, jadi policy *restrictive* `creative_projects_agent_drafts_only`
   menahan `UPDATE` (dan kunci baris) worker pada status `DRAFTABLE`, sebelum dan sesudah perubahan. Bug di
   worker tetap tidak bisa menyetujui, mengirim, atau mengubah proyek final.
8. **Aset tidak dikunci oleh draf agent** (`lock_assets=False`). PostgreSQL butuh grant `UPDATE` untuk kunci
   baris, dan worker agent tidak boleh mengubah aset. Dalam race yang sempit, draf agent bisa menunjuk aset
   yang diarsipkan saat draf ditulis. **Task 12 wajib memeriksa katalog lagi saat render diminta**, supaya
   draf seperti itu tidak pernah dirender.
9. **Audit.** Setiap langkah mencatat `agent.tool.executed`. Storyboard draf juga mencatat
   `creative.storyboard.created` (actor `AGENT`, `run_id`, metadata sama dengan API), di transaksi yang sama
   dan hanya bila handler berhasil. Brief draf tidak mendapat event domain, sama dengan API (§14: hanya
   persetujuan brief yang diaudit).
10. **Prompt dan registry.** `ORCHESTRATOR` versi 2 (`orchestrator.v2`) memakai 2 tool baru. Prompt v1
    tidak berubah byte per byte. Provider `scripted` mengusulkan brief sampai ada yang disetujui, lalu
    storyboard dari katalog (musik dari AUDIO pertama), hanya dengan tool yang ditawarkan kepadanya.
    `sync-agents` wajib dijalankan setelah deploy.
11. **Budget (keputusan Owner, belum diubah).** Reservasi terburuk per panggilan dengan setelan bawaan
    (runbook AGENT_OPERATIONS §10):

    | Run | Per panggilan |
    |---|---|
    | tanpa proyek, deskripsi 400 karakter | ±US$0,49 |
    | dengan proyek, deskripsi 400 karakter, brief pendek, 2–50 aset | ±US$0,56–0,64 |
    | dengan proyek, semua teks maksimum ASCII | ±US$0,91 |
    | dengan proyek, semua teks maksimum karakter 4-byte | ±US$1,72 |

    Akibatnya, dalam budget run $1 run kreatif hanya mendapat satu panggilan. Timeout (ditagih penuh pada
    nilai reservasinya) tidak bisa di-retry, dan kasus terakhir tidak bisa direncanakan sama sekali
    (`BUDGET_EXCEEDED`). Biaya aktual terukur ±US$0,05 per rencana. Rekomendasi:
    `AGENT_RUN_BUDGET_USD=2.00` bila run kreatif dipakai rutin.
12. **Tes:**
    - `unit/test_agent_tools.py` (102): skema tertutup di setiap level, contoh valid dan 28 argumen tidak
      valid untuk tool kreatif, ringkasan deterministik, prasyarat;
    - `unit/test_agent_prompts_pricing.py` (19): tool dan bagian prompt mengikuti snapshot dan izin, escape,
      budget bawaan;
    - `unit/test_agent_providers.py` (34): permintaan tanpa tool, provider scripted;
    - `unit/test_text.py` (13): `strip_invisible`;
    - `integration/test_agent_creative_tools.py` (7): brief dan storyboard tertulis, izin, task tanpa proyek,
      proyek final setelah planning, brief belum disetujui, perubahan izin sebelum planning;
    - `integration/test_agent_adversarial.py` (+4): aset unit lain atau di luar proyek, argumen yang memilih
      proyek/unit, teks proyek ter-escape tanpa karakter tersembunyi;
    - `integration/test_agent_controls_api.py`: 2 tool LOW baru dengan izinnya.

    Uji mutasi: mematikan filter prasyarat membuat 3 tes unit gagal; mematikan filter izin membuat tes izin
    integrasi gagal.

### Task 11: Builder render dan QA di sandbox + property test

**Files:** `backend/app/media_sandbox/{render,filtergraph,qa}.py`, `backend/app/media_sandbox/protocol.py`,
`backend/app/media_sandbox/fonts/{<font>.ttf,OFL.txt}`, `backend/Dockerfile`; tests
`unit/test_render_builder.py`, `unit/test_render_property.py`, `unit/test_qa_rules.py`,
`integration/test_render_sandbox.py`.

**Interfaces — Produces:**
- `RenderInput(name, kind, display_width, display_height, rotation, duration_s, has_audio)` (disalin dispatcher
  dari metadata probe di DB); `RenderStep(op="render", profile, scenes, music, inputs)`;
  `QaStep(op="qa", input, profile, expected_duration_s, thresholds)` (QA + thumbnail + preview dalam satu job).
- `build_render(step, workdir) -> RenderPlan(argv: list[str], files: dict[str, str], expected_duration_s)`:
  trim lewat filter `trim`/`atrim`; gambar lewat demuxer pipe dipatok + filter `loop`; `FIT` = scale + pad,
  `FILL` = scale + crop tengah; `setsar=1`, `fps=30`, `format=yuv420p`; CUT = `concat`, CROSSFADE = `xfade` +
  `acrossfade`; **setiap output selalu punya trek AAC stereo** (`anullsrc` bila tak ada sumber audio); musik
  `atrim` + `afade` + `volume` + `amix normalize=0`.
- `qa_verdict(probe, decode_errors, black_ratio, freeze_ratio, integrated_lufs, step) -> QaReport(passed,
  failures[], warnings[])`.

- [x] Test builder: `FILL` landscape→vertical menghasilkan crop yang benar; klip rotasi 90 dihitung dari dimensi
  tampil; adegan tanpa audio + `keep_audio` → silence; argv cocok allowlist pola (opsi, angka berformat tetap,
  nama `SafeName`).
- [x] Property test (seed tetap, 1000 kasus): teks acak dari alfabet `:` `'` `\` `;` `[` `]` `,` `=` `%{`
  newline + angka batas → tidak ada argv atau baris filtergraph yang memuat potongan teks ≥ 3 karakter; teks
  hanya ada di file `text_<n>.txt`.
- [x] Test QA: durasi meleset 0,2 s → gagal; 60% hitam → gagal; −30 LUFS → peringatan saja.
- [x] Test container nyata: 2 klip + foto + musik, teks berisi metakarakter → MP4 1920×1080 30 fps H.264 High
  yuv420p + AAC 48 kHz stereo, durasi ± 0,1 s, `+faststart`; `clip_rotated.mp4` tegak di `vertical_1080p`.
- [x] Commit `feat(phase-2): deterministic FFmpeg render and QA built from typed storyboards`.

*As-built (Task 11):*
1. **Bentuk protokol berbeda dari Interfaces di atas.**
   - `RenderInput(name, kind, demuxer, display_width, display_height, duration_ms, has_audio)`: milidetik
     bulat, tanpa `rotation` (FFmpeg `-autorotate` + ukuran tampil, DESIGN §7 as-built).
   - `RenderStep(op, profile, inputs, scenes, music, timeout_s)`: satu-satunya langkah di job-nya.
   - `QaStep(op, input, demuxer, profile, expected_duration_ms, still_ms, thresholds, timeout_s)`: butuh
     `probe` dan `decode` file yang sama lebih dulu di job yang sama.
   - Teks overlay ditolak protokol bila memuat karakter kontrol atau tak terlihat, dengan aturan yang sama
     dengan `clean_visible_text` di API.
2. **Builder.** `build_render(step, RenderPaths(inputs, work, scratch, output, font), limits) ->
   RenderPlan(files, segments, video, audio, mux, frames)`. Rendernya bersegmen (DESIGN §19 #19):
   - `plan_segments` memotong timeline menjadi segmen;
   - `filtergraph.py` membangun graph per segmen;
   - `run_render` menjalankan dan memeriksa setiap proses.
3. **QA.** `run_qa(step, source, decoded, limits, execute)` menjalankan probe QA, membaca box MP4, menilai
   durasi decode, lalu analisis (DESIGN §8 as-built). `qa_verdict(analysis, duration_ms, step) -> (failures,
   warnings)`. `QaReport` divalidasi di sandbox; worker wajib memvalidasinya lagi (Task 12).
4. **Runner.**
   - `process_job_dir(..., scratch_root)`: scratch dari `SANDBOX_SCRATCH_DIR` (bawaan `/tmp`, tmpfs 64 MB
     sandbox).
   - Render memanggil `check()` sebelum setiap proses. Job yang ditinggalkan berhenti, dan `work/` serta
     scratch dihapus.
   - `out/render.mp4` atau `work/` sisa run lama → `OUTPUT_INVALID`, tanpa menyentuh `work/` itu.
   - Input yang bukan file biasa → `INPUT_MISSING`.
   - Kode render: `RENDER_FAILED` (dengan `segment` dan `error`), `RENDER_TIMEOUT`,
     `RENDER_OUTPUT_TOO_LARGE`, `OUTPUT_INVALID`.
5. **FIFO di spool.** File segmen di `work/` dan file render yang dibaca QA dibuka dengan `O_NONBLOCK`,
   seperti `job.json`. FIFO yang ditaruh di tempatnya ditolak, tidak menggantung sandbox. Tanpa perbaikan ini,
   tes FIFO menggantung sampai dihentikan `timeout`.
6. **Font.** Noto Sans Bold + `OFL.txt` di `app/media_sandbox/fonts/`, ikut image sandbox
   (`/app/app/media_sandbox/fonts/`). `.ttf` dan `.otf` dikecualikan dari `unicode-scan` sebagai biner.
7. **Tes** (nama `unit/test_qa_rules.py` di rencana menjadi `unit/test_render_qa.py`):
   - `unit/test_render_protocol.py` (81): langkah render dan QA, aturan timeline dan input, teks overlay;
   - `unit/test_render_builder.py` (36): grid, segmen (setiap frame tepat sekali untuk 500 timeline acak),
     tabel penempatan FIT/FILL, rotasi, seek, silence, argv mux, musik, teks;
   - `unit/test_render_property.py` (11): 1000 storyboard acak berisi metakarakter, skrip lain, dan emoji.
     Setiap argv dan graph hanya terdiri dari karakter aman, jadi teks yang memuat metakarakter, huruf
     non-ASCII, atau emoji tidak mungkin ada di sana. Teks hanya ada di `text_<n>.txt`. Aturan "potongan teks
     ≥ 3 karakter" di rencana tidak dipakai, karena potongan huruf biasa bisa kebetulan sama dengan nama
     filter. Karakter tersembunyi ditolak;
   - `unit/test_render_qa.py` (84): aturan format dari output probe asli, box MP4 buatan (64-bit, ukuran 0,
     terpotong, `moov` ganda, link, FIFO), log analisis asli FFmpeg 9.1, batas verdict, `run_qa` dengan fake;
   - `unit/test_render_runner.py` (31): FFmpeg palsu yang menulis segmen; pembersihan, mode file scratch,
     batas waktu, frame/PCM yang salah, kegagalan per proses, job ditinggalkan, sisa run lama, file yang
     ditukar (link, FIFO, hard link), job QA;
   - `integration/test_render_sandbox.py` (3, container nyata): storyboard lengkap → 171 frame, 6 segmen,
     QA OK; klip berotasi tegak dan penempatan FILL/FIT diperiksa per piksel; foto hitam →
     `QA_TOO_MUCH_BLACK`.

   Uji mutasi `run_render`: menghapus cek hard link, cek ukuran PCM, cek frame, pembersihan `work/`,
   pembersihan scratch, atau `check()` sebelum mux masing-masing membuat tes gagal.

### Task 12: Pipeline render (API + worker), versi, `version_inputs`, URL hasil render

**Files:** `backend/app/domains/creative/{renders,versions}.py`, `backend/app/domains/media/render.py`,
`backend/app/media_worker.py`, `backend/app/api/v1/creative_projects.py`, `api/openapi.v1.json`; tests
`integration/test_renders.py`, `integration/test_versions_api.py`.

**Interfaces — Produces:**
- `RenderService.request(uow, principal, project_id, storyboard_id, idempotency_key) -> RenderJobOut`
  (`creative.edit`; dari PLANNED|EDITING|REVIEW → EDITING; satu render aktif → 409 `RENDER_ALREADY_ACTIVE`;
  validasi ulang storyboard → 409 `STORYBOARD_INVALID` + kode + indeks adegan; total input > batas → 409
  `RENDER_INPUT_TOO_LARGE`), `list`, `get`.
- `RenderProcessor.handle(job)`: validasi ulang katalog (gagal → `FAILED` kode `ASSET_UNAVAILABLE`, proyek
  EDITING); unduh file asli ke spool; sandbox render; validasi hasil; proyek → QA; sandbox QA + derivatif; lulus
  → unggah `output.mp4`/`thumb.jpg`/`preview.mp4`, versi baru pada aset output proyek (dibuat sekali, kind
  RENDER_OUTPUT, source RENDERED), baris `version_inputs` dengan salinan `source` + `license_note`, render
  SUCCEEDED, proyek REVIEW; gagal QA → `QA_FAILED` + laporan, tanpa versi, proyek EDITING. Audit
  `creative.render.requested|succeeded|failed`; notifikasi ke peminta.
- `VersionService.list(project)`, `get(project, version) -> VersionDetail(inputs[{asset, version, kind, source,
  rights_status (dibaca langsung dari aset)}], qa_report, storyboard_id, render_job_id,
  active_links_to_supersede)`, `media_url(project, version, purpose)` lewat `MediaUrlService` (kind RENDER_OUTPUT,
  `creative.read`).
- Route: `GET/POST /…/{id}/renders`, `GET /…/{id}/renders/{render_id}`, `GET /…/{id}/versions`,
  `GET /…/{id}/versions/{version_id}`, `POST /…/{id}/versions/{version_id}/media-url`.

- [x] Test integrasi penuh (S3 + sandbox nyata): render pertama → v1 + 4 `version_inputs` + REVIEW; render kedua
  → v2; `clip_rotated.mp4` di profil vertikal tegak (Review Focus 2).
- [x] Test negatif: aset diarsip setelah storyboard → 409 `STORYBOARD_INVALID`; aset dikarantina antara request
  dan job → FAILED `ASSET_UNAVAILABLE`; `result.json` palsu → FAILED `SANDBOX_RESULT_INVALID`; dua request
  bersamaan → satu 409.
- [x] Test media-url: Marketing Op (`creative.read`) → 200 + audit; Finance → 403; unit lain → 404.
- [x] Sisa objek (review M1 #3): objek yang diunggah untuk render yang hasilnya tidak pernah tercatat
  dihapus saat render berakhir FAILED, seperti `IngestProcessor._discard`. Sweep versi terdampar
  (`IngestProcessor.stranded`) hanya mencakup versi UPLOAD. Versi RENDER yang pernah `SCANNING` butuh
  aturannya sendiri.
- [x] Commit `feat(phase-2): render pipeline with QA, versions and recorded inputs` (dipecah, as-built 9).

*As-built (Task 12):*
1. **Permintaan render** (`app/domains/creative/renders.py`).
   - Body hanya `{storyboard_id}`; profil diambil dari storyboard. Bentuk `{storyboard_version, profile}` di
     DESIGN §5.2 tidak dipakai, karena profil yang berbeda dari storyboard tidak punya arti.
   - Butuh `creative.edit` dan `assets.read` di unit proyek, seperti menulis storyboard (galatnya menyebut aset
     terpilih), plus `Idempotency-Key`. Retry dengan kunci dan request yang sama mengembalikan render yang sama,
     apa pun yang terjadi sesudahnya; kunci yang sama dengan request lain → 409 `IDEMPOTENCY_KEY_REUSED`.
   - `RENDER_INPUT_TOO_LARGE` tidak ada. Total input di atas batas menjadi 409 `STORYBOARD_INVALID` dengan field
     error `inputs_too_large`, seperti aturan storyboard lain yang dicek ulang terhadap katalog saat ini.
   - `PLANNED` dan `REVIEW` → `EDITING`. Render dari `REVIEW` tidak menaikkan ronde revisi; keputusan
     `REQUEST_CHANGES` yang menaikkannya (Task 14).
   - Tidak ada rate limit render per pengguna. Satu render aktif per proyek (409 `RENDER_ALREADY_ACTIVE`,
     index unik parsial `ux_render_jobs_one_active_per_project`) sudah membatasi beban sandbox per proyek.
   - Role DB API hanya punya `SELECT, INSERT` pada `render_jobs` (tanpa `UPDATE`), dan policy restrictive
     `render_jobs_api_inserts_queued` membatasi INSERT pada render `QUEUED` tanpa kolom hasil. Hasil render
     hanya ditulis worker.
2. **Job render** (`app/domains/media/render.py`, `RenderProcessor`). Urutannya ada di docstring modul.
   Yang berbeda dari Interfaces:
   - Storyboard dicek ulang tiga kali: saat request (409), saat job mulai (`ASSET_UNAVAILABLE`, atau
     `STORYBOARD_INVALID` bila batas diturunkan), dan dalam transaksi yang mencatat versi. Cek terakhir
     mengunci baris katalog sampai versi tercatat, jadi input yang dicatat memang bisa dipakai saat itu.
   - Proyek harus `EDITING` atau `QA` selama job; selain itu render gagal `PROJECT_STATUS_CHANGED`.
   - Setiap file asli diunduh ke spool. Ukuran dan SHA-256-nya harus sama dengan yang tercatat saat diterima:
     `INPUT_NOT_FOUND` (objek hilang) atau `INPUT_INTEGRITY_FAILED` (storage menyajikan byte lain).
   - Spool harus muat input + `RENDER_ROOM_BYTES` = 3 × 1 GiB (video di `out/`, salinan worker, segmen di
     `work/`) + 144 MiB (derivatif dan salinannya), sekitar 3,14 GiB di luar input. Bila tidak muat, job
     menunggu (`SpoolFull`).
   - Batas waktu langkah, `s` = durasi timeline dalam detik dibulatkan ke atas, maksimal 7200 detik per langkah:
     render `max(120, 60 + 5·s)`; decode QA `max(60, 3·s)`; analisis QA `max(120, 60 + 3·s)`. Worker menunggu
     jumlah batas langkah + 60 detik. Timeline 180 detik masuk `MEDIA_SANDBOX_TIMEOUT_SECONDS` bawaan (3600),
     dan ada unit test untuk itu. Job render dan QA memakai plafon `SandboxLimits` bawaan.
   - Video hasil render dipindai clamd sebelum QA: `RENDER_OUTPUT_INFECTED` (deteksi; sandbox mungkin disusupi,
     atau false positive) dan `RENDER_OUTPUT_UNSCANNABLE`.
   - Worker menilai ulang laporan QA: memvalidasi `QaReport`, membaca box MP4 salinannya sendiri, memakai durasi
     hasil decode, dan menghitung ulang verdict dari ukuran-ukurannya (`qa_step_of` + `judged_output`). Laporan
     yang tidak sesuai → `SANDBOX_RESULT_INVALID`. Kegagalan derivatif membuat render `FAILED`, bukan
     `QA_FAILED`. DESIGN §8 "worker wajib memvalidasinya lagi" selesai di sini.
   - Kode baru: `ASSET_UNAVAILABLE`, `STORYBOARD_INVALID`, `RENDER_PLAN_INVALID` (aturan protokol lebih ketat
     dari storyboard), `PROJECT_STATUS_CHANGED`, `INPUT_NOT_FOUND`, `INPUT_INTEGRITY_FAILED`,
     `RENDER_OUTPUT_INFECTED`, `RENDER_OUTPUT_UNSCANNABLE`, `RENDER_UNAVAILABLE` (retry habis atau render
     terdampar), `RENDER_ERROR` (bug: job `DEAD`), `SANDBOX_RESULT_INVALID`, ditambah kode langkah sandbox
     (`RENDER_*`, `QA_*`, `PROBE_*`, `DECODE_*`, `*_FAILED` derivatif).
3. **Id dan kunci deterministik.** Aset output = `uuid5(RENDER_NAMESPACE, "output-asset/<project>")`, versi =
   `uuid5(…, "version/<render>")`. Kunci storage `<unit>/<aset>/<versi>/{output.mp4,thumb.jpg,preview.mp4}`
   sama di setiap percobaan, jadi retry menimpa kunci yang sama. Versi hasil render tidak pernah `SCANNING`:
   ditulis sekali, `CLEAN`, dalam transaksi yang mencatatnya. Karena itu sweep versi `SCANNING` tidak perlu
   aturan untuk render; yang disapu adalah **render aktif tanpa job hidup** (`RenderProcessor.stranded`,
   50 per reclaim) → `RENDER_UNAVAILABLE`, sehingga tidak ada proyek yang tertahan di `QA`.
4. **Sisa objek.** Render yang berakhir `FAILED`/`QA_FAILED` menghapus apa pun di kunci render itu (best
   effort; gagal → log `render_leftovers_kept`). Klaim yang kehilangan lease tidak menulis apa pun, dan objek
   yang diunggahnya dihapus bila render-nya ternyata gagal.
5. **Pencatatan.** Satu transaksi: job selesai (hanya selama klaim memegang lease), cek akhir, aset output
   dibuat sekali (`RENDER_OUTPUT`, `RENDERED`), versi baru dengan `version_inputs` (salinan `source` dan
   `license_note` saat itu), render `SUCCEEDED`, proyek `QA → REVIEW`, notifikasi `RENDER_SUCCEEDED` ke
   peminta, audit `creative.render.succeeded` (aktor `SYSTEM`). Gagal: proyek ke `EDITING` (dari `QA`, atau
   tetap `EDITING`), notifikasi `RENDER_FAILED`, audit `creative.render.failed` dengan `reason_code`.
6. **Versi** (`app/domains/creative/versions.py`).
   - `GET …/versions` (`creative.read`) terbaru dulu, dengan `approved`, `latest`, peminta, dan thumbnail.
     Cursor dicek sebelum hal lain, juga untuk proyek tanpa versi.
   - `GET …/versions/{id}` butuh juga `assets.read`, karena menjelaskan input (membaca Asset Library). Input
     berurutan sesuai pemakaian pertama di storyboard. `rights_status` dan `archived` dibaca dari aset saat
     ini (yang dicek delivery, DESIGN §5.5); `source` dan `license_note` adalah salinan saat render (riwayat).
     Detail juga membawa laporan QA, versi tool, versi scanner, dan `active_links_to_supersede`.
   - `active_links_to_supersede` menghitung link aktif proyek ke versi lain. Definisi link aktif (tidak dicabut,
     tidak dikunci, belum kedaluwarsa, unduhan tersisa) ada di `app/domains/delivery/links.py`, untuk dipakai
     lagi oleh pencabutan `SUPERSEDED` di Task 14.
   - `POST …/versions/{id}/media-url` {`purpose`: `PLAY`|`DOWNLOAD`} lewat `MediaUrlService.issue` dengan
     parameter baru `filename`: nama file di browser `"<judul proyek> v<n>.mp4"`. Kuota, audit
     `asset.media_url_issued`, dan URL 5 menit sama dengan URL lain.
7. **Tes.**
   - `integration/test_renders.py` (22): request, idempotensi (termasuk dua retry bersamaan), satu render per
     proyek (tiga request bersamaan → 202 + dua 409), cek ulang katalog, status yang boleh, Marketing Op
     membaca tetapi tidak meminta, Finance, unit dan proyek lain, route read-only.
   - `integration/test_media_render.py` (12; sandbox, clamd, dan S3 nyata): v1 dari storyboard vertikal
     (klip berotasi tegak dicek per piksel), 4 `version_inputs`, notifikasi, audit, v2 dari `REVIEW`, lalu
     dibaca lewat API dan diunduh lewat URL bertanda tangan; QA gagal dengan laporan; laporan QA yang
     bertentangan → `SANDBOX_RESULT_INVALID` + objek dihapus; aset diarsip setelah request →
     `ASSET_UNAVAILABLE`; file asli yang bukan file diterima; render tidak aktif; spool penuh lalu retry habis;
     bug → job `DEAD` + `RENDER_ERROR`; reclaim render terdampar; klaim tanpa lease.
   - `unit/test_media_render_units.py` (46): rencana (urutan input, angka bulat, teks apa adanya), batas
     waktu, `still_ms`, kegagalan storyboard, kunci, dan penilaian hasil render dan QA.
   - `integration/test_versions_api.py` (9): daftar dan paginasi, input dan hak pakai saat ini, hitungan link
     yang akan dicabut, URL PLAY/DOWNLOAD (Marketing Op, nama file dengan tanda kutip, kuota), Finance 403,
     unit dan proyek lain 404, body yang salah.
   - `tests/support/versions.py`: `RecordedRender` mencatat versi lewat jalur worker yang sebenarnya, tetapi
     tanpa FFmpeg (hasil render buatan), agar tes API cepat.

   Rencana menyebut "aset dikarantina antara request dan job". Versi yang sudah `CLEAN` tidak pernah
   dikarantina belakangan (tidak ada pemindaian ulang), jadi tesnya memakai aset yang diarsip.
8. **Bandit.** `assert` yang memilih langkah QA ditolak bandit B101 di CI (job backend berhenti sebelum
   pytest). Diganti `qa_step_of`, yang melempar `ValueError` bila job tidak punya langkah QA.
9. **Commit:** `feat(phase-2): render requests queued for the media worker`, `feat(phase-2): media worker
   renders, checks and records storyboards`, `feat(phase-2): versions of a project's output with inputs,
   rights and media URLs`, `fix(phase-2): judge the QA report against its step without an assert`, dan commit
   dokumentasi ini.

### Task 13: Frontend Creative Studio + E2E M2

**Files:** `frontend/src/app/(office)/studio/page.tsx`, `frontend/src/app/(office)/studio/[id]/page.tsx`,
`frontend/src/components/studio/{ProjectList,BriefTab,AssetsTab,StoryboardEditor,RenderTab,VersionsTab,
VideoPlayer}.tsx`, `frontend/src/lib/{types,permissions,nav}.ts`; Vitest untuk tiap komponen; E2E
`frontend/e2e/phase2.spec.ts`.

**Interfaces — Produces:** modul `creative` → `/studio` (butuh `creative.read`); `VideoPlayer({fetchUrl})`
meminta URL baru saat event `error`/kedaluwarsa dan melanjutkan di `currentTime` yang sama.

- [x] Test Vitest: `StoryboardEditor` menghasilkan spec yang lolos skema (tambah/hapus/urutkan adegan, pemilih
  aset hanya aset terpilih); `VideoPlayer` me-refresh URL setelah error dan seek ke posisi terakhir (Review
  Focus 1); laporan QA dan judul lewat `safeText`.
- [x] E2E: proyek → pilih 2 klip + musik → brief → approve (Owner) → storyboard → render → QA lulus → status
  REVIEW, video diputar.
- [x] `make check` + `make e2e` lulus; push; CI hijau; reviewer independen M2; perbaikan (CI hijau di `c8605fe`).
- [x] Commit `feat(phase-2): creative studio UI from brief to rendered version` (dipecah, as-built 8).

*As-built (Task 13):*
1. **Halaman.** `/studio` (`ProjectList`) menampilkan proyek di unit tempat pengguna punya `creative.read`,
   dengan filter unit dan status, plus form "Proyek baru" di unit dengan `creative.edit`. `/studio/[id]`
   (`ProjectView`) punya tab Brief, Aset, Storyboard, Render & QA, dan Versi, yang bisa dipindah dengan panah
   kiri/kanan. Tab awal mengikuti status proyek: `PLANNED` → Storyboard, `EDITING`/`QA` → Render & QA,
   `REVIEW`/`APPROVED`/`DELIVERED` → Versi, selain itu Brief. Proyek `APPROVED`/`DELIVERED` hanya bisa dibaca.
   Semua kemampuan di UI hanya tampilan; API memeriksa ulang setiap request.
2. **Brief.** Draf ditulis oleh pemegang `creative.edit`. Tombol "Setujui brief vN" hanya muncul untuk
   pemegang `creative.approve`; yang lain melihat "Menunggu persetujuan…". Kotak pesan kunci yang kosong dibuang
   sebelum dikirim, supaya galat `key_messages.N` menunjuk kotak yang benar.
3. **Aset.** Pemilih menampilkan aset `READY` di unit proyek, tanpa `RENDER_OUTPUT`, tanpa aset terarsip, dan
   tanpa materi klien proyek lain. Materi klien diupload dari form di tab ini (`project_id`, `CLIENT_PROVIDED`),
   lalu dipilih dari pemilih setelah selesai diproses. Upload tidak otomatis memilih aset.
4. **Storyboard** (`StoryboardEditor` + `lib/storyboardDraft.ts`).
   - Editor memakai draf string (koma desimal diterima) yang diubah menjadi spec bertipe sebelum dikirim. Angka
     yang salah ditandai di field-nya tanpa request.
   - Hanya aset terpilih yang bisa dipakai, pada versi terbarunya yang `CLEAN` dan belum terarsip. Profil awal
     diambil dari brief yang disetujui.
   - Volume suara klip yang tersembunyi (suara klip dimatikan) tidak ikut divalidasi dan dikirim sebagai 0.
   - Galat API `scenes.N` dihapus saat adegan ditambah, dipindah, atau dihapus, karena indeksnya tidak berlaku
     lagi. Galat di luar field yang tampil dicantumkan di bawah editor.
   - Versi lama bisa dibuka untuk dijadikan dasar storyboard baru.
5. **Render & QA.** "Render storyboard vN" mengirim `Idempotency-Key` dari `crypto.randomUUID()`. Kunci yang
   sama dipakai ulang saat request diulang untuk storyboard yang sama, dan kunci baru dibuat untuk render
   berikutnya. Render aktif di-poll tiap 3 detik sampai selesai, lalu proyek dimuat ulang. Kegagalan dan kode QA
   ditampilkan dengan teks tetap dari `studioFormat.ts`; kode yang tidak dikenal tampil sebagai teks terlihat
   lewat `safeText`, tidak pernah sebagai teks dari server.
6. **Versi dan pemutar.**
   - Tab Versi: daftar versi, detail berisi input dan status hak pakainya ("X dari Y input terkonfirmasi…";
     `AI_GENERATED`/`LICENSED` diberi pengingat lisensi), dan laporan QA. Detail butuh `assets.read`.
   - `VideoPlayer({fetchUrl})` baru meminta URL saat tombol putar ditekan. URL ditolak bila bukan dari origin
     sendiri. Saat event `error`, atau bila URL tinggal ≤ 5 detik dari kedaluwarsa ketika diputar, pemutar
     meminta URL baru lalu melanjutkan di `currentTime` yang sama. Status putar/jeda juga dipertahankan.
     Penyegaran dibatasi satu kali per 60 detik. Kegagalan berikutnya dalam rentang itu menampilkan pesan dan
     tidak meminta URL lagi (Review Focus 1).
   - "Unduh MP4" meminta URL `DOWNLOAD` dan membukanya hanya bila same-origin.
7. **Tes.**
   - Vitest (53): `studio.test.tsx` (7, daftar dan pembuatan proyek), `studioProject.test.tsx` (15: header, tab,
     brief, aset, upload materi klien), `studioProduction.test.tsx` (12: storyboard, render, versi),
     `storyboardDraft.test.ts` (12), `videoPlayer.test.tsx` (7).
   - Body storyboard dicek terhadap skema `StoryboardSpec` di `api/openapi.v1.json` lewat pemeriksa skema kecil
     (`tests/openapiSchema.ts`). Pemeriksa itu gagal bila skema memakai kata kunci yang tidak dikenalnya. Ada juga
     40 urutan acak tambah/pindah/hapus adegan, masing-masing 25 langkah dengan seed tetap.
   - Mutasi dicek manual: tanpa seek, 3 tes `VideoPlayer` gagal; tanpa batas 60 detik, 1 tes gagal.
   - E2E `frontend/e2e/phase2-studio.spec.ts` (4), terpisah dari `phase2.spec.ts` (M1) agar bisa gagal sendiri.
     Isinya: Creative Op mengupload 2 klip + musik ke library dan foto klien lewat proyek, membuat proyek,
     memilih 4 aset, dan menulis brief vertikal (API menolak approve-nya dengan 403). Owner menyetujui brief.
     Creative Op lalu menyusun storyboard (klip A `FILL` dengan suaranya → foto 1,5 detik crossfade 0,5 → klip
     berotasi crossfade 0,5 dengan volume 0,5, plus musik 0,5 dengan fade 0,3/0,5; perkiraan 4,5 detik), me-render,
     dan menunggu QA lulus dan status REVIEW. Hak pakai menunjukkan 0 dari 4 input terkonfirmasi. Versi diputar
     dari URL same-origin (1080 × 1920, ±4,5 detik) dan diunduh sebagai MP4, tanpa pelanggaran CSP. Terakhir,
     unit lain mendapat 404 untuk proyek dan versinya. Helper upload M1 dipindah ke `e2e/media.ts`.
   - E2E menemukan database lokal yang dimigrasikan dengan `0003` versi lama (500, `column … does not exist`).
     Itu masalah lingkungan, bukan kode; caranya ditambahkan ke `docs/runbooks/LOCAL_DEVELOPMENT.md` §4.
8. **Commit:** `feat(phase-2): creative studio project list and studio texts`, `feat(phase-2): creative studio
   project page from brief to rendered version`, `test(phase-2): creative studio components, storyboard spec
   against OpenAPI, video player`, dan commit E2E + dokumentasi ini.
9. **Review independen M2** (Task 8–13; tanpa Critical, satu Important, dua Minor, lima rekomendasi). Keputusan:
   - *Important — role worker agent lebih longgar daripada yang didokumentasikan* (bisa menyisipkan brief
     berstatus disetujui, dan memindahkan proyek di antara status draf, termasuk saat render). **Diperbaiki** di
     database (DESIGN §9 as-built review M2): trigger `trg_creative_projects_guard` membatasi perpindahan status
     per role worker, policy INSERT *restrictive* untuk brief dan storyboard role API dan worker agent, dan
     `output_asset_id` hanya diisi sekali ke aset `RENDER_OUTPUT`. Rekomendasi 2 (pola yang sama untuk
     `kbt_media`) ikut di trigger yang sama. Tes: setiap pasangan status untuk kedua worker, penolakan
     persetujuan dan run id palsu untuk kedua role, serta kunci baris pada proyek yang tertutup.
   - *Rekomendasi 4 — satu spec tersimpan yang tidak lagi valid membuat daftar storyboard 500.* **Diperbaiki**:
     versi itu terdaftar dengan `spec: null`, render-nya ditolak 409 `STORYBOARD_UNREADABLE`, dan UI
     menjelaskannya (DESIGN §7, MEDIA_OPERATIONS §10).
   - *Minor 1 dan Rekomendasi 3 — URL hanya diperbarui lebih awal saat play.* **Diperbaiki**: seek dan `waiting`
     juga memperbarui URL yang hampir habis, dan kegagalan URL yang sedang diganti diabaikan. E2E baru di browser
     sungguhan: jam halaman dimajukan 5 menit dengan `page.clock`, lalu seek pada video yang dijeda meminta URL
     baru dan mendarat di posisi yang diminta, tetap dijeda. Karena hanya jam halaman yang maju, tes menunggu
     detik server berganti: storage menandatangani per detik, jadi dua URL dalam detik yang sama identik.
   - *Minor 2 — pemutar membandingkan `expires_at` server dengan jam browser.* **Diperbaiki**: respons URL
     bertanda tangan membawa `expires_in_seconds`, dan pemutar menghitung tenggat dari saat ia meminta URL.
   - *Rekomendasi 5 — kuota render per pengguna atau unit.* Ditunda: satu render aktif per proyek dan brief yang
     harus disetujui sudah membatasi beban. Dicatat untuk saat pemakaian tumbuh.
   - *Ditolak dinilai reviewer, diputuskan di sini:*
     - Tanpa kuota render per pengguna: sama dengan Rekomendasi 5.
     - Thumbnail daftar versi untuk pemegang `creative.read` tanpa `assets.read`: diterima. Resolusi penuh render
       yang sama juga hanya butuh `creative.read`, jadi tidak ada eskalasi.
     - Kunci idempotensi yang dipakai ulang setelah pengguna kehilangan unit render aslinya menghasilkan 409
       `CONFLICT` umum: diterima, karena jarang terjadi dan tidak membocorkan apa pun.
     - Render basi yang menimpa kunci deterministik setelah kehilangan lease: diterima. Lease diperiksa saat
       mencatat, dan pembuangan dijaga status.
     - `usableVersionId` memakai `latest_version`: setara selama upload selalu versi 1. Periksa lagi bila upload
       ulang versi ditambahkan.
     - Upload materi klien tidak memeriksa `creative.read` pada proyek: tidak bisa dieksploitasi dengan policy
       sekarang, karena setiap role yang punya `assets.upload` juga punya `creative.read` dan `creative.edit`
       di unit yang sama (`_MEDIA_PRODUCER`, Owner, Administrator). Bila policy memisahkannya, tambahkan
       pemeriksaan `creative.edit` di `UploadService._require_project` beserta tes ditolaknya.
     - Pesan "Render … dimulai" saat request diulang untuk render yang sudah selesai: diterima, karena klik
       berikutnya memulihkan keadaan.
     - Ambang QA hitam/beku untuk footage gelap atau diam, dan font tanpa emoji/CJK: keputusan produk yang sudah
       terdokumentasi (§19, laporan validasi).
   - *Hasil lokal setelah perbaikan:* backend 2372 lulus (cakupan 93,88%, dijalankan sendirian), Vitest 304
     (`videoPlayer.test.tsx` 13, `studioProduction.test.tsx` 16), E2E 27 (`phase2-studio.spec.ts` 5), serta
     lint, mypy/tsc, bandit, pip-audit, npm audit, bundle canary, gitleaks, dan unicode scan.

---

## M3 — Review & Delivery

### Task 14: Review — komentar, keputusan, buka kembali, pencabutan `SUPERSEDED`

**Files:** `backend/app/domains/creative/review.py`, `backend/app/domains/creative/projects.py` (reopen),
`backend/app/domains/delivery/{__init__,links}.py` (`revoke_superseded`), `backend/app/api/v1/creative_projects.py`;
tests `integration/test_review.py`.

**Interfaces — Produces:**
- `ReviewService.comment(uow, principal, project_id, version_id, CommentIn{at_seconds 0..durasi, body ≤2000})`
  (`creative.edit`), `list_comments` (`creative.read`), `decide(…, DecisionIn{decision, note ≤1000})`:
  APPROVE butuh `creative.approve` + MFA segar ≤ 15 menit (`StepUpRequired`), status REVIEW, versi terbaru,
  set `approved_version_id`; REQUEST_CHANGES butuh `creative.approve`, REVIEW→EDITING, `revision_round + 1`.
  Keduanya mengunci baris proyek (`FOR UPDATE`).
- `ProjectService.reopen(…, reason ≤500)`: `creative.approve`, APPROVED|DELIVERED→EDITING, `revision_round + 1`,
  audit `creative.project.reopened`.
- `revoke_superseded(session, project_id, approved_version_id, now) -> int` (alasan `SUPERSEDED`, audit per link).
- Route: `GET/POST /…/{id}/versions/{version_id}/comments`, `POST /…/{id}/versions/{version_id}/decisions`,
  `POST /…/{id}/reopen`.

- [x] Test izin: komentar Viewer → 403, Creative Op → 201; `at_seconds` > durasi → 400; approve tanpa MFA segar →
  401 `STEP_UP_REQUIRED`; Creative Op approve → 403; reopen dari REVIEW → 409.
- [x] Test balapan (Review Focus 4): approve + request-changes bersamaan → tepat satu sukses, lainnya 409; approve
  versi lama setelah v2 ada → 409 `VERSION_NOT_LATEST`.
- [x] Test reopen → render baru → approve v2 → link aktif ke v1 dicabut `SUPERSEDED` + audit.
- [x] Commit `feat(phase-2): timestamped review, approval with step-up and project reopening`.

*As-built (Task 14):*
1. **Penyimpangan dari rencana:**
   - Alasan pembukaan kembali disimpan di tabel baru `project_reopenings` (migrasi `0003`, DESIGN §9): metadata
     audit tidak pernah memuat teks yang ditulis orang, jadi alasan itu perlu tempat sendiri. Tabel ini punya RLS
     unit, FK komposit unit sama ke proyek dan versi yang disetujui, serta CHECK untuk status asal, ronde, dan
     alasan. Role API hanya punya `SELECT, INSERT`; worker media dan agent tidak punya akses.
   - `revoke_superseded(uow, principal, project_id, approved_version_id, now)` memakai unit of work dan principal
     (rencana: `session`), supaya `revoked_by` terisi dan setiap link mendapat event audit dalam transaksi yang
     sama.
   - Proyek dikunci `FOR NO KEY UPDATE` lewat `changeable_project` (rencana: `FOR UPDATE`). Mode ini tetap
     bertabrakan dengan dirinya sendiri, tetapi tidak menahan insert yang hanya mereferensikan proyek (FK).
   - Route tambahan: `GET /…/{id}/decisions` dan `GET /…/{id}/reopenings` (`creative.read`, per halaman,
     terbaru dulu), untuk riwayat di UI Task 16. Keputusan → 201 `{decision, project, superseded_links}`;
     reopen → 200 `{project, reopening}`.
2. **Keputusan pembangun (DESIGN §5.2–§5.4):**
   - Komentar boleh untuk versi mana pun dari proyek, pada status apa pun. `at_seconds` opsional, dibulatkan ke
     bawah ke 0,01 detik, dan tidak boleh melewati durasi versi.
   - `REQUEST_CHANGES` tidak butuh step-up, dan catatannya opsional.
   - Urutan jawaban: 404 proyek → 403 → 401 (`APPROVE`) → 404 versi → 409. Kode 409: `PROJECT_NOT_IN_REVIEW`,
     `VERSION_NOT_LATEST`, `VERSION_ALREADY_DECIDED`, `PROJECT_NOT_FINALIZED`, `REVISION_LIMIT` (ronde ke-1000).
   - Keputusan mencatat ronde tempat versi dibuat, sesi, dan `decision_mfa_at` (waktu MFA sesi; CHECK database
     mewajibkannya untuk `APPROVE`).
   - Proyek tetap menamai versi yang disetujui setelah dibuka kembali, sehingga link ke versi itu tetap berlaku
     sampai versi lain disetujui.
   - Urutan kunci: proyek, lalu link-nya. Redeem di Task 15 tidak boleh mengunci proyek setelah mengunci link.
3. **Tes:**
   - `tests/integration/test_review.py` (29): komentar (momen, halaman, izin, batas durasi, teks, versi proyek
     lain, unit lain), keputusan (step-up, Administrator di unitnya, 403 diaudit, ronde revisi, versi terbaru,
     balapan, catatan, batas ronde, keputusan ganda gagal tertutup), buka kembali (alasan tercatat, dari
     `DELIVERED`, status salah, izin, alasan tidak valid), pencabutan `SUPERSEDED` beserta audit per link,
     riwayat keputusan dan pembukaan per halaman, unit lain, dan CSRF.
   - `test_media_db_roles.py`: `project_reopenings` terisolasi per unit (diizinkan dan ditolak), CHECK dan FK unit
     sama, serta penolakan untuk role API (`UPDATE`/`DELETE`), media, dan agent.
   - Langkah merah: tanpa migrasi dan model, 12 tes database gagal; tanpa route, tes pertama gagal 404.
   - Mutasi dicek manual: tanpa kunci proyek (baca biasa + cek izin), tes balapan gagal; dengan perbandingan
     kursor `reopenings` dibalik, tes halamannya gagal.
   - OpenAPI hanya bertambah: 5 path dan 10 skema baru, tanpa yang berubah atau dihapus.
   - *Hasil lokal:* backend 2413 lulus (cakupan 94,09%, dijalankan sendirian) sebelum tes halaman `reopenings`
     ditambahkan; sesudahnya modul review (29) lulus. Juga lint, mypy/tsc, dev-idp (36), Vitest (304),
     bandit, pip-audit, npm audit, bundle canary, gitleaks, dan unicode scan. Unicode scan menemukan karakter
     bidi literal di tes baru; kini ditulis sebagai escape.

### Task 15: Link delivery + redeem publik

**Files:** `backend/app/domains/delivery/{tokens,links}.py`, `backend/app/api/v1/deliveries.py`,
`backend/app/api/deps.py` (`PUBLIC_ROUTES`), `backend/app/domains/media/purge.py` (`delivery_downloads` > 1 tahun),
`api/openapi.v1.json`, `tests/integration/test_route_inventory.py`; tests `unit/test_delivery_tokens.py`,
`integration/test_delivery.py`, `integration/test_delivery_public.py`.

**Interfaces — Produces:**
- `new_secret() -> str` (32 byte, base64url), `secret_hash(secret) -> bytes`, `secret_matches(secret, stored)
  -> bool` (`hmac.compare_digest`), `truncate_ip(ip) -> str` (/24, /48).
- `DeliveryService.create(uow, principal, project_id, DeliveryIn{expires_in_hours 1..720 = 72, max_downloads
  1..20 = 5, label ≤ 80 | null}) -> CreatedLink{link, url="<APP_BASE_URL>/d/<id>#<secret>"}` (`deliveries.manage` +
  step-up; proyek APPROVED|DELIVERED; versi = `approved_version_id`; semua input CONFIRMED else 409
  `RIGHTS_NOT_CONFIRMED` + jumlah; ≤ 10 aktif; APPROVED→DELIVERED), `list` (`creative.read`, tanpa rahasia),
  `revoke` (`deliveries.manage`, tanpa step-up).
- `redeem(link_id, secret, client_ip) -> RedeemOut{url, filename, expires_at}`: unit dari
  `app.delivery_link_unit`, RLS di-set ke unit itu, `FOR UPDATE` link; periksa aktif, belum terkunci, belum
  kedaluwarsa, unduhan < maks, versi = versi disetujui, semua input CONFIRMED; sukses → hitungan + 1,
  `delivery_downloads`, audit `delivery.link.redeemed` (actor ANONYMOUS); gagal → 404 `DELIVERY_UNAVAILABLE`
  identik untuk semua sebab, audit `delivery.link.redeem_denied` lewat `record_independent`; rahasia salah →
  `failed_attempts + 1`, ke-10 → `locked_at` + audit `delivery.link.locked`.
- Route: `GET/POST /…/{id}/deliveries`, `DELETE /…/{id}/deliveries/{link_id}`, publik
  `POST /api/v1/deliveries/{link_id}/redeem` (rate limit IP + link, Redis gagal-tertutup; CSRF tetap memeriksa
  Origin karena tanpa cookie).

- [x] Test token: panjang 43, hash 32 byte, perbandingan waktu-konstan dipakai.
- [x] Test buat: input UNCONFIRMED → 409 `RIGHTS_NOT_CONFIRMED`; tanpa step-up → 401; Creative Op → 403; proyek
  REVIEW → 409; link ke-11 → 409; rahasia tidak ada di DB, audit, atau log (`caplog`).
- [x] Test redeem: sukses → URL `attachment` + hitungan; kedaluwarsa, maks unduhan, dicabut, hak pakai input
  dicabut setelah link dibuat, versi tergantikan → 404 dengan body identik; 10 rahasia salah → terkunci, lalu
  rahasia benar → 404; IP tersimpan terpotong; Redis mati → 503; Origin lain → 403; IP ke-31 → 429.
- [x] Test purge `delivery_downloads` > 1 tahun.
- [x] Commit `feat(phase-2): expiring, revocable delivery links with rights re-checked on every redeem`.

*As-built (Task 15):*
1. **Penyimpangan dari rencana:**
   - Domain delivery dibagi empat: `tokens.py` (rahasia dan pemotongan IP), `links.py` (aturan bersama:
     `link_state`, `input_rights`, batas), `service.py` (`DeliveryService`: buat, daftar, cabut, untuk staf), dan
     `redeem.py` (`RedeemService`, publik). Rencana hanya menyebut `{tokens,links}.py`.
   - `truncate_ip(ip) -> IPv4Network | IPv6Network | None` (rencana: `-> str`), karena kolom
     `delivery_downloads.client_network` bertipe `cidr` dengan CHECK /24 atau /48. Alamat IPv4-mapped menjadi
     IPv4, zona IPv6 dibuang, dan alamat yang tidak terbaca disimpan `NULL`.
   - `RedeemOut` menambah `expires_in_seconds` di samping `expires_at`, supaya halaman publik Task 16 tidak
     bergantung pada jam perangkat.
   - Setelan baru `DELIVERY_REDEEM_RATE_LIMIT_PER_LINK` (30 per 10 menit dari IP mana pun, 1..300) di samping
     `DELIVERY_REDEEM_RATE_LIMIT_PER_IP` (30, 1..300).
   - `MediaUrlService.delivery_url(version, filename)` menandatangani file versi sebagai `attachment` tanpa cek
     izin. Hanya redeem yang boleh memanggilnya, sesudah semua pemeriksaannya lulus.
   - Error baru `DeliveryUnavailable` (404 `DELIVERY_UNAVAILABLE`) di `core/errors.py`, dan validator
     `_optional_single_line` di `schemas.py` untuk label.
   - Tes log memakai `capsys` atas log JSON structlog (rencana: `caplog`, yang tidak melihat keluaran itu).
     `Harness.client(client_ip=…)` di `conftest.py` mengatur alamat klien ASGI. Tes batas per link memakai
     `make_harness` dengan batas 2.
   - Purge `delivery_downloads` > 1 tahun sudah dibangun di Task 5 (`media/purge.py`) dan dites di
     `test_media_purge.py::test_delivery_downloads_are_deleted_after_their_retention`, jadi tidak ada perubahan.
2. **Keputusan pembangun (DESIGN §5.4, §12, §14):**
   - Urutan jawaban pembuatan: 404 proyek → 403 → 401 step-up → 409 `PROJECT_NOT_APPROVED` →
     `RIGHTS_NOT_CONFIRMED` (pesan memuat "x of y inputs") → `DELIVERY_LINK_LIMIT`. Input yang asetnya tidak
     terlihat dihitung belum dikonfirmasi (gagal tertutup).
   - Pembuatan tidak memakai `Idempotency-Key`: setiap link adalah rahasia baru yang hanya ditampilkan sekali.
     POST yang diulang membuat link kedua yang ikut dihitung dalam batas 10 dan bisa dicabut.
   - Proyek yang dibuka kembali (EDITING) tidak bisa membuat link baru, tetapi link lamanya tetap berlaku sampai
     versi lain disetujui (keputusan Task 14). Redeem membandingkan `approved_version_id` dengan versi link,
     bukan status proyek.
   - Urutan redeem: batas per IP → batas per link (dihitung sebelum link dibaca, jadi ID yang tidak ada juga
     dibatasi) → unit lewat `app.delivery_link_unit` → kunci link `FOR UPDATE` → terkunci → rahasia → status
     (dicabut > terkunci > habis > kedaluwarsa) → tergantikan → file belum siap → hak pakai → hitung.
     Proyek dibaca tanpa kunci, sesuai urutan kunci Task 14.
   - Semua penolakan menjawab 404 `DELIVERY_UNAVAILABLE` yang identik. Sebabnya hanya tercatat di audit
     `delivery.link.redeem_denied` (`reason_code`: `locked`, `wrong_secret`, `revoked`, `used_up`, `expired`,
     `superseded`, `not_ready`, `rights_not_confirmed`). *Perbaikan review M3:* ID yang tidak dikenal hanya
     di-log (`unknown_link`), tidak diaudit, supaya id acak tidak membanjiri rantai audit.
   - Rate limit redeem gagal tertutup (503) bila Redis tidak tersedia. Permintaan yang kena 429 hanya dicatat
     di log, tidak di audit, supaya audit tidak bisa dibanjiri.
   - Audit redeem memuat `client_ip` penuh dari konteks permintaan, seperti semua permintaan lain (keputusan
     terbuka ADR-005 soal retensi dan pseudonimisasi). `delivery_downloads` hanya menyimpan jaringan /24 atau /48.
   - Risiko yang diterima: siapa pun yang tahu ID link (tanpa rahasia) bisa menguncinya dengan 10 rahasia salah.
     Pemilik membuat link baru (runbook `MEDIA_OPERATIONS.md` §12).
   - Pencabutan tidak butuh step-up (sesuai rencana) dan idempoten. URL bertanda tangan yang sudah keluar tetap
     berlaku paling lama 5 menit.
3. **Tes:**
   - `tests/unit/test_delivery_tokens.py` (14): panjang dan alfabet rahasia, hanya SHA-256 yang disimpan,
     `hmac.compare_digest` dipakai, pemotongan IPv4/IPv6/IPv4-mapped/zona, dan alamat yang tidak terbaca.
   - `tests/integration/test_delivery.py` (20): link dibuat untuk versi yang disetujui dan rahasianya tidak ada
     di DB, audit, atau log; proyek berpindah ke `DELIVERED`; link kedua dan label; validasi syarat (8 kasus);
     hak pakai (409 "0 of 1", lalu dikonfirmasi → 201); step-up; izin (Creative Op dan Viewer 403 diaudit, unit
     lain 404, Administrator boleh); status proyek salah (dibuka kembali, `PLANNED`, `REVIEW`); batas 10 yang
     tidak menghitung link mati; daftar (status, urutan terbaru dulu, halaman, kursor salah, Viewer boleh, unit
     lain 404); pencabutan (tanpa step-up, idempoten, izin, link proyek lain); CSRF.
   - `tests/integration/test_delivery_public.py` (25): redeem sukses (`no-store`, URL 5 menit, `attachment`,
     nama file, hitungan, jaringan IPv4 /24 dan IPv6 /48, audit tanpa rahasia dan tanda tangan, lalu habis);
     8 sebab penolakan dengan jawaban identik dan alasan audit masing-masing; versi tergantikan; penguncian
     setelah 10 rahasia salah, termasuk rahasia benar dan salah sesudahnya; unduhan terakhir hanya keluar sekali
     saat bersamaan; batas per IP (ke-31 → 429) dan per link lintas IP; Redis mati → 503; Origin lain, tanpa
     Origin, dan `cross-site` → 403; browser yang login tanpa token CSRF → 403; body rusak → 400; ID bukan UUID.
   - `tests/unit/test_media_config.py` (+3): batas per IP dan per link di luar rentang.
   - Langkah merah: tanpa route, tes pertama `test_delivery.py` gagal 404; tanpa setelan baru, 2 tes konfigurasi
     gagal; sebelum implementasi, `test_delivery_public.py` gagal 21 dan lulus 4 (tes CSRF, karena middleware
     menolak sebelum routing).
   - Mutasi dicek manual dan semuanya tertangkap. `service.py` (7): tanpa cek hak pakai, tanpa step-up, batas
     `>`, link mati ikut dihitung, pencabutan tidak idempoten, pencabutan di proyek mana pun, tanpa perpindahan
     ke `DELIVERED`. `redeem.py` (10): tanpa `FOR UPDATE`, tanpa cek rahasia, terkunci di percobaan ke-11, tanpa
     cek tergantikan, tanpa cek hak pakai, tanpa cek status, tanpa cek terkunci di awal, jaringan tidak
     dicatat, batas per link memakai alamat, limiter gagal terbuka.
   - OpenAPI hanya bertambah: 3 path dan 6 skema baru, tanpa yang berubah atau dihapus.
   - Perbaikan tes Task 14: `test_approving_a_new_version_revokes_the_links_to_older_ones` membaca semua event
     `delivery.link.revoked`, padahal log audit tidak dibersihkan antar-tes. Tes Task 15 yang berjalan lebih dulu
     kini juga menulis event itu, jadi suite penuh gagal 1. Query-nya kini dibatasi ke proyek tes itu (merah
     dengan urutan `test_delivery.py` lalu tes itu, hijau sesudah diperbaiki).
   - *Hasil lokal:* backend 2476 lulus (cakupan 94,22%, dijalankan sendirian). Juga lint, mypy/tsc, dev-idp
     (36), Vitest (304), bandit, pip-audit, npm audit, bundle canary, gitleaks, dan unicode scan. Bandit menandai
     kode alasan `wrong_secret` (B105, kini `# nosec B105` dengan alasannya) dan unicode scan menemukan karakter
     bidi literal di tes baru (kini escape).

### Task 16: Frontend review dan delivery + halaman publik + E2E penuh

**Files:** `frontend/src/components/studio/{ReviewPanel,DecisionDialog,RightsChecklist,DeliveryTab}.tsx`,
`frontend/src/app/d/[id]/page.tsx` + `frontend/src/components/delivery/RedeemView.tsx`; Vitest; E2E
`frontend/e2e/phase2.spec.ts`.

**Interfaces — Produces:** `RedeemView` membaca `location.hash`, langsung `history.replaceState` tanpa hash,
`POST` dengan `credentials: 'omit'`, lalu navigasi ke URL unduhan; rahasia tidak pernah di URL request.

- [x] Test Vitest: komentar menampilkan cap waktu dan seek pemutar; dialog approve menyebut jumlah link yang akan
  dicabut; checklist "2 dari 3 input terkonfirmasi" + pengingat lisensi untuk `AI_GENERATED`/`LICENSED`;
  `RedeemView` tidak memanggil `fetch` dengan rahasia di URL dan menghapus hash.
- [x] E2E §17 penuh: upload 2 klip + musik → brief → approve → storyboard → render → QA lulus → approve (step-up)
  → buat link ditolak (hak pakai) → konfirmasi hak pakai → buat link → unduh di konteks browser tanpa sesi →
  cabut → link ditolak.
- [x] `make check` + `make e2e` lulus; push; CI hijau; reviewer independen M3; perbaikan.
- [x] Commit `feat(phase-2): review, rights checklist and delivery UI with a public download page`.

*As-built (Task 16):*
- File tambahan dari rencana:
  - `ReopenForm.tsx` (buka kembali dengan alasan);
  - `frontend/src/lib/redeem.ts` (panggilan redeem dan pesannya, terpisah dari tampilan);
  - `RedeemPage.tsx` (pembungkus `next/dynamic` tanpa SSR).
- E2E M3 ada di `frontend/e2e/phase2-studio.spec.ts`, melanjutkan proyek M2, bukan di `phase2.spec.ts`.
- Keputusan pembangun (dapat dikoreksi):
  1. **Tanpa redeem otomatis.** Halaman publik menunggu klien menekan "Unduh video". Membuka link, pratinjau
     link di aplikasi chat, atau memuat ulang halaman tidak memakai jatah unduhan.
  2. **Rahasia hanya di memori.** Halaman membaca fragment satu kali saat dirender di browser, lalu menghapusnya
     dari address bar. Komponennya tidak dirender di server, karena server memang tidak pernah melihat fragment.
     Akibatnya memuat ulang halaman menghilangkan rahasia; pesan halaman meminta klien membuka lagi link dari
     pesannya.
  3. **`credentials: "omit"`.** Browser yang sedang masuk ke aplikasi tidak mengirim cookie sesi, sehingga
     redeem tidak butuh token CSRF dan tidak terkait sesi siapa pun (diuji di E2E dengan Owner yang sedang
     masuk).
  4. **"Unduh lagi" memakai ulang URL unduhan** selama masih berlaku (dikurangi 15 detik, dihitung dengan jam
     browser), jadi tidak memakai jatah kedua. URL dari server hanya diikuti bila origin-nya sama dengan
     halaman.
  5. **Tab diingat di `?tab=`**, supaya kembali dari step-up MFA mendarat di tab tempat tombol ditekan. Proyek
     `APPROVED`/`DELIVERED` terbuka di tab Delivery.
  6. **Aturan input yang diarsipkan.** Checklist hak pakai menghitung input yang diarsipkan tetapi `CONFIRMED`
     sebagai terkonfirmasi, sama seperti API. Versi pertama komponen ini menghitungnya belum terkonfirmasi
     sehingga tombol pembuatan link terblokir padahal API mengizinkan; tesnya kini menjaga aturan itu.
  7. Teks render sukses kini mengarah ke tab "Versi & Review".
- Tes:
  - Vitest bertambah 45 (`studioReview.test.tsx` 27, `redeem.test.tsx` 18). Tes studio yang ada menyesuaikan nama
    tab dan mock `useSearchParams`.
  - Setiap tes kunci diperiksa gagal saat kodenya dirusak, lalu kodenya dipulihkan. Kerusakan yang diuji:
    - aturan arsip di checklist;
    - `credentials` redeem;
    - penghapusan fragment;
    - penyimpanan tab;
    - tombol pembuatan link yang tidak dinonaktifkan;
    - `pause()` saat seek;
    - pemakaian ulang URL unduhan.
  - E2E: 6 skenario baru (DESIGN §17 as-built Task 16).
- *Hasil lokal:* `make check` lulus: lint, mypy/tsc, backend 2476 (cakupan 94%), dev-idp 36, Vitest 349, scan
  dependensi, bundle canary, gitleaks, dan unicode scan. `make e2e` lulus 32 skenario terhadap stack yang
  dibangun ulang (`make up`). Di container pengembangan, Playwright memakai Chromium yang sudah terpasang lewat
  `PW_CHROMIUM_PATH`.

*Review independen M3 (2026-12-13, `c8605fe..1726444`) dan tindak lanjutnya.* Tanpa Critical dan Important;
7 Minor dan 3 catatan rencana. Semua diperbaiki di `0c86c84` kecuali yang disebut lain:
1. *Redeem dengan id acak menulis audit.* **Diperbaiki:** id yang tidak dikenal hanya di-log, seperti callback
   login palsu di Phase 0 (`test_a_redeem_naming_no_link_is_refused_and_only_logged`). Kunci rate limit per /64
   untuk IPv6 dicatat sebagai tindak lanjut (THREAT_MODEL_PHASE2 §6); celah ini juga ada di login dan middleware.
2. *Fokus hilang di dialog dan konfirmasi.* **Diperbaiki:** `useFocusTrap` (`frontend/src/lib/focus.ts`) untuk
   dialog keputusan (Tab berputar, fokus ditarik kembali, kembali ke pembuka). Konfirmasi cabut, buka kembali,
   pemberitahuan persetujuan, dan hasil redeem memindahkan fokus dengan sengaja. `<dialog>` bawaan tidak dipakai
   karena jsdom tidak punya `showModal` (ADR-015).
3. *Error storage setelah redeem membuat halaman pindah.* **Diperbaiki:** unduhan lewat klik `<a download>`;
   halaman tetap dan menawarkan "Unduh lagi". E2E baru memalsukan URL ber-signature salah dan memastikan
   halaman tidak pindah (Chromium). Runbook MEDIA_OPERATIONS §12 menjelaskan kasus ini.
4. *Dua komentar kode tidak akurat* (`Referrer-Policy`, `replaceState`). **Diperbaiki**, juga T-DL-02.
5. *Komentar yang dikirim bisa tidak tampil.* **Diperbaiki:** status "Komentar terkirim." diumumkan, dengan
   petunjuk bila komentar itu baru tampil setelah komentar lain dimuat.
6. *Jalur konkurensi belum diuji.* **Ditambah:** dua pembuatan link bersamaan tetap dalam batas 10, dan
   persetujuan yang bersamaan dengan redeem selesai dalam urutan mana pun (dua urutan diuji). Redirect step-up
   tetap hanya diuji di Vitest dan backend.
7. *Checkbox Task 16.* Dicentang setelah `make check`, `make e2e`, dan CI lulus.
- Catatan rencana: daftar audit diselaraskan (butir 1); penyimpangan yang dicatat reviewer dinilai wajar.
- **Keputusan produk terbuka — membatalkan "buka kembali" yang keliru.** Tidak ada transisi `EDITING → APPROVED`.
  Kembali ke kondisi semula berarti render ulang dan menyetujui versi baru, yang mencabut (`SUPERSEDED`) semua
  link yang sudah dikirim ke klien. Ini dicatat untuk pemilik produk (VALIDATION_REPORT §7), bukan diputuskan
  sendiri oleh pembangun.

*Review independen seluruh branch (2026-12-19, `179196b..0c86c84`, 41 commit, 274 file) dan tindak
lanjutnya.* Satu reviewer, read-only, fokus pada sambungan antar-milestone. Vonis "With fixes": tanpa Critical,
satu Important, lima Minor, lima catatan rencana.
- *Important — dokumen yang di-commit menunjuk ADR-015 dan `VALIDATION_REPORT.md` yang belum ada, dan
  MEDIA_OPERATIONS masih menjanjikan storage "di Task 17".* **Diperbaiki** dengan commit dokumen Task 17;
  backup storage ada di BACKUP_RESTORE §7.
- *Minor 1 — render ulang yang diminta saat `REVIEW` lalu gagal membuat proyek tertahan di `EDITING`, dengan
  versi terbaru yang belum diputuskan tetapi tidak bisa diputuskan.* **Diperbaiki:** migration
  `0004_review_after_failed_render` mengizinkan worker media masuk `REVIEW` (dari `QA` atau `EDITING`) hanya
  selama versi terkini output belum diputuskan. Role media hanya membaca `id, business_unit_id, version_id` dari
  `review_decisions`. `RenderProcessor._apply_failure` memakai aturan yang sama (`_status_after_failure`), dan
  `status.py` menambah `EDITING → REVIEW`. Tes yang gagal pada kode lama:
  `test_a_render_requested_in_review_that_fails_qa_puts_the_project_back_in_review` (sandbox nyata) dan
  `test_a_render_requested_in_review_that_fails_before_qa_puts_the_project_back_in_review`. Tes penjaga:
  `test_a_failed_render_after_a_decision_leaves_the_project_in_editing` (minta perubahan; setujui lalu buka
  kembali), `test_media_worker_puts_a_project_in_review_only_with_a_version_to_review`,
  `test_media_role_reads_only_which_versions_were_decided`, dan
  `test_0004_rolls_back_to_the_0003_project_guard` (downgrade mengembalikan fungsi 0003 byte demi byte).
- *Minor 2 — daftar link menampilkan ACTIVE padahal hak pakai input memblokir setiap redeem.* **Diperbaiki:**
  `blocked_reason` (`VERSION_NOT_APPROVED`, `FILE_NOT_READY`, `RIGHTS_NOT_CONFIRMED`, dalam urutan redeem) di
  `DeliveryLinkOut`, dihitung `links.blocked_links` dalam tiga query per halaman. Tab Delivery menampilkan
  "Tertahan" dan alasannya. Tes: `test_the_list_says_what_stops_an_active_link` (3 kasus),
  `test_the_first_block_the_redeem_meets_is_the_one_listed`, dan Vitest
  `says when an active link cannot be used yet, and why`.
- *Minor 3–5 dan catatan rencana* (output render di Asset Library, redeem membaca hak pakai tanpa lock,
  invarian lintas baris di service, input yang diarsipkan dihitung `CONFIRMED`, upload `CLIENT_PROVIDED` ke
  proyek yang disetujui, tidak ada upload versi baru untuk aset yang ada): **ditunda dengan sadar**, tanpa
  celah eskalasi hari ini. Dicatat di DESIGN §21 butir 14.
- Kekuatan yang dicatat reviewer: purge tidak pernah menyentuh konten yang sudah dikirim, urutan lock konsisten,
  tidak ada status tertahan lain, role worker terkurung, dan ke-140 nama tes yang dikutip threat model ada.

### Task 17: Dokumentasi, ADR, threat model, runbook, laporan validasi

**Files:** `adr/ADR-012-object-storage-and-upload-intents.md`, `adr/ADR-013-media-isolation-and-worker-roles.md`,
`adr/ADR-014-ffmpeg-render-from-typed-storyboards.md`, `adr/ADR-015-delivery-links-and-retention.md`, addendum
`adr/ADR-008-*.md`, `security/THREAT_MODEL_PHASE2.md`, `docs/runbooks/MEDIA_OPERATIONS.md` (storage,
signature ClamAV, review karantina, purge, restart sandbox, backup storage), `docs/runbooks/LOCAL_DEVELOPMENT.md`,
`CLAUDE.md` (peta repo Phase 2), `docs/phase-2/VALIDATION_REPORT.md`, `docs/phase-2/DESIGN.md` (status + §21
perbedaan as-built).

- [x] Threat model mencatat risiko sisa, termasuk: sandbox yang berhasil dieksploit bertahan sampai container
  di-restart dan melihat input job berikutnya (mitigasi produksi: satu sandbox per job), dan role worker masih
  bisa membaca `audit_logs` untuk kepala rantai.
- [x] Addendum ADR-008/ADR-011: tool yang ditawarkan per run (`offered_tools`, Task 10 #5) mempersempit yang
  dilihat model tanpa mengubah otorisasi; reservasi run kreatif dan keputusan budget Owner (Task 10 #11).
- [x] Laporan validasi memuat perintah yang benar-benar dijalankan dan hasilnya (tidak ada klaim tanpa bukti).
- [x] Reviewer independen seluruh branch; perbaikan; `make check`, `make e2e`, CI hijau; PR keluar dari draft
  (2026-12-19: `make check` exit 0, E2E 33/33, CI hijau pada `77d6805`).
- [x] Commit `docs(phase-2): ADR-012..015, threat model, media runbook and validation report` (dibagi menjadi
  `48079c0`, `77d6805`, dan commit laporan validasi).

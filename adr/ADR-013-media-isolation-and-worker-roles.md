# ADR-013 — Isolasi media (dispatcher, sandbox tanpa jaringan, clamd) dan role DB worker

- Status: Accepted (Phase 2)
- Date: 2026-12-13
- Terkait: `backend/app/media_worker.py`, `backend/app/domains/media/`, `backend/app/media_sandbox/`,
  `infra/clamav/`, `docker-compose.yml`, `backend/migrations/versions/0003_creative_studio.py`,
  `docs/phase-2/DESIGN.md` §4, §6, §9, §19 #2, #8, #10, #14–#16; THREAT_MODEL_PHASE1 §6

## Context
File yang diunggah dan storyboard yang ditulis orang atau agent adalah input tidak tepercaya (CLAUDE.md aturan 6
dan 11). FFmpeg dan ffprobe mengurai format yang rumit, dan celah parser adalah jalur eksploit yang nyata.
Proses yang mengurai file tidak boleh memegang secret, jaringan, atau akses database. Pada saat yang sama,
hasilnya harus dicatat ke database dan storage dengan hak minimum, dan worker agent dari Phase 1 masih memakai
role DB milik API (THREAT_MODEL_PHASE1 §6).

## Decision
1. **Tiga proses terpisah:**
   - `media-worker` (dispatcher): mengklaim `media_jobs`, mengunduh dan mengunggah objek, meminta scan,
     menyerahkan kerja ke sandbox, memvalidasi hasil, lalu menulis status dan audit. Role DB `kbt_media`,
     kredensial storage `media` (ADR-012), dan kunci audit.
   - `media-sandbox`: menjalankan `ffprobe`/`ffmpeg` dari spesifikasi bertipe. `network_mode: none`, tanpa
     secret, rootfs read-only, non-root (uid 10100), `cap_drop: [ALL]`, `no-new-privileges`, `pids_limit`,
     dan batas memori serta CPU.
   - `clamav` (clamd): signature dari image yang dipatok, tanpa egress dan tanpa secret. File dikirim lewat
     `INSTREAM`.
2. **Pertukaran file hanya lewat spool**, volume Docker bernama:
   - dispatcher menulis `job.json` dan input, sandbox menulis `result.json` dan output;
   - mode direktori membatasi siapa menulis apa (`in/` hanya dibaca sandbox, `private/` hanya dispatcher);
   - dispatcher membuka semuanya dengan `O_NOFOLLOW` dan menerima output hanya bila berupa file biasa dengan satu
     link, ukurannya sesuai laporan, dan di bawah batas. Output disalin ke `private/` sebelum diunggah.
3. **Sandbox tidak pernah mengeksekusi argv dari file.** Ia memvalidasi ulang `job.json` dan membangun argv
   sendiri: list tanpa shell, `prlimit` (CPU, address space, ukuran file, jumlah proses), dan timeout per
   proses. Filtergraph render dibangun dari timeline bertipe (ADR-014).
4. **Gagal-tertutup:**
   - sandbox menyentuh heartbeat; dispatcher hanya mengklaim upload bila heartbeat segar, clamd menjawab, dan
     (staging/produksi) izin spool benar;
   - error tak terduga di luar job menghentikan sandbox, sehingga heartbeat basi dan klaim berhenti;
   - clamd tak terjangkau → retry, aset tetap `SCANNING`; hasil "melebihi batas scan" → `QUARANTINED`;
   - signature melewati `CLAMAV_MAX_SIGNATURE_AGE_DAYS` → staging/produksi menolak ingest.
5. **Retry hanya untuk kegagalan transien** (sandbox, clamd, storage tak terjangkau), maksimal 3 percobaan.
   Kegagalan validasi tidak di-retry. Timeout klaim sandbox memakai satu percobaan. Sandbox menghentikan job yang
   ditinggalkan dispatcher dalam sekitar satu detik (`JobWatch`).
6. **Kapasitas:** satu sandbox mengerjakan satu job pada satu waktu (`MEDIA_SANDBOX_CONCURRENCY=1`). Total input
   satu render dibatasi 8 GiB, dan dispatcher memeriksa ruang spool sebelum menyalin input.
7. **Role DB per worker:**
   - `kbt_media`: hanya tabel media yang dibutuhkan, insert audit, dan `UPDATE` kolom tertentu proyek;
   - `kbt_agent_worker`: tabel agent, `SELECT` per kolom pada katalog aset, dan `INSERT` draf brief/storyboard.
     Ini menutup temuan THREAT_MODEL_PHASE1 §6;
   - API (`kbt_app`) tidak lagi dipakai worker mana pun.
8. **Penjagaan nilai di database, bukan hanya di kode worker:**
   - policy RLS *restrictive* pada INSERT (role API hanya baris awal upload; role agent hanya draf sebuah run ke
     proyek yang terbuka);
   - trigger `trg_creative_projects_guard` membatasi perpindahan status per role: agent hanya
     `BRIEF_APPROVED → PLANNED`; media hanya `EDITING → QA`, `QA → EDITING`, dan masuk `REVIEW` (dari `QA`,
     atau dari `EDITING` bila render gagal sebelum QA) hanya selama versi terkini output belum diputuskan
     (migration `0004`; role media hanya membaca `id, business_unit_id, version_id` dari `review_decisions`);
     dan `output_asset_id` hanya sekali, ke aset `RENDER_OUTPUT`.
9. **Sifat isolasi adalah kontrak untuk produksi**, bukan detail Compose: tanpa jaringan, tanpa secret, rootfs
   read-only, batas sumber daya, dan file hanya lewat dispatcher. Pemetaannya mengikuti keputusan hosting,
   misalnya pod terpisah dengan NetworkPolicy deny-all dan volume RWX, atau runtime gVisor. Uji isolasi
   menguji sifat-sifat itu.

## Consequences
- (+) Eksploit parser di sandbox tidak mendapat jaringan, secret, database, atau storage. Hasilnya tetap
  divalidasi dispatcher sebelum dipercaya.
- (+) Worker yang buggy atau dikuasai penyerang tidak bisa menyetujui brief, menyetujui atau mengirim proyek,
  menulis atas nama orang, atau membuat upload tampak bersih; database menolaknya.
- (+) Uji isolasi (jaringan gagal, `/run/secrets` tidak ada, rootfs read-only) bisa diulang di platform
  produksi.
- (−) **Sandbox yang berhasil dieksploit bertahan sampai container di-restart** dan bisa membaca input job
  berikutnya, termasuk file unit bisnis lain. Mitigasi produksi: satu sandbox per job (container atau pod
  sekali pakai). Dicatat di THREAT_MODEL_PHASE2.
- (−) Role worker masih bisa membaca `audit_logs` untuk mengambil kepala rantai audit (ADR-005), jadi worker
  yang dikuasai penyerang bisa membaca isi audit.
- (−) Signature ClamAV hanya dari image; tanpa rebuild berkala atau freshclam lewat egress proxy, staging dan
  produksi berhenti menerima upload saat signature basi (disengaja, gagal-tertutup; runbook MEDIA_OPERATIONS
  §6).
- (−) Satu sandbox berarti render panjang menahan antrean upload; dinaikkan lewat konfigurasi bila perlu.

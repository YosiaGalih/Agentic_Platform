# Phase 2 — Creative Studio & Asset Library: Design

- **Status:** Disetujui pemilik produk (2026-12-12, "ya setuju, lanjut implementasi"); diimplementasikan dan
  divalidasi 2026-12-19 (`docs/phase-2/VALIDATION_REPORT.md`); rencana kerja di `docs/phase-2/IMPLEMENTATION_PLAN.md`
- **Tanggal:** 2026-12-12
- **Dasar:** `docs/END_TO_END_DESIGN.md` §3.4B, §3.4J, §4.1–4.2, §7, §9.6–9.8, §12.2 (Media), §13 Phase 2, §14 #4/#6/#10;
  `CLAUDE.md`; `security/SECURITY_CHECKLIST.md`; `security/THREAT_MODEL_PHASE1.md` §6; ADR-008…011
- **Keputusan pemilik produk (2026-12-12):** opsi **C** — draft video dirakit dulu dari aset yang di-upload
  (FFmpeg di worker terisolasi); generasi video AI eksternal menyusul setelah keputusan blueprint §14 #6, lewat
  jalur masuk yang sama. Phase 1 sudah di-merge (PR #8); Phase 2 dibangun dari `main`.
- **Keputusan pemilik produk (2026-12-12, jawaban atas pemeriksaan desain):**
  - **Hak pakai:** delivery diblokir sampai hak pakai setiap input dikonfirmasi; aset `CLIENT_PROVIDED` terikat
    ke proyeknya (§5.5).
  - **Unduhan resolusi penuh:** semua pemegang `creative.read` boleh memutar dan mengunduh hasil render; file
    asli butuh `assets.download_original` (§5.6).

## 1. Tujuan dan alasan

Phase 2 membuat kantor digital **menghasilkan video**: tim meng-upload footage, foto, dan musik; menyusun brief
dan storyboard (sendiri atau dibantu agent); sistem merakit draft video di worker terisolasi, memeriksanya
secara otomatis, menyimpan setiap hasil sebagai versi; Owner mereview dan menyetujui; hasil yang disetujui
dikirim lewat link yang kedaluwarsa dan bisa dicabut.

**Exit criteria (blueprint §13):** *a complete video draft can be produced, reviewed, versioned, and delivered
securely.*

Alasan opsi C: exit criteria tercapai tanpa penyedia eksternal, semuanya bisa diuji di lokal dan CI, dan hak
komersial video AI (penting untuk bisnis stock) belum diputuskan. Generasi AI nanti cukup menjadi sumber aset
baru yang masuk lewat pipeline ingest yang sama (scan, validasi, probe), bukan jalur render kedua.

Phase 2 juga melunasi item Phase 0/1 yang ditunda dan menjadi prasyarat media: object storage privat,
validasi upload (ukuran, tipe, magic bytes), pemindaian malware, dan role database terpisah untuk worker
(`THREAT_MODEL_PHASE1.md` §6).

## 2. Goals / Non-goals / Anti-goals

**Goals**
- Object storage privat S3-compatible; upload langsung dari browser lewat *upload intent* (URL bertanda
  tangan, berumur pendek, terikat ukuran dan tipe); API tidak pernah menerima byte media.
- Pipeline ingest: verifikasi ukuran dan checksum, magic bytes, ClamAV, `ffprobe` dengan batas ketat,
  derivatif preview (thumbnail, video 480p); aset baru bisa dipakai hanya setelah `CLEAN`.
- Asset Library: daftar, preview, metadata, tag sederhana, hak pakai (sumber, lisensi, konfirmasi oleh
  pemegang `creative.approve`), arsip, unduhan file asli bagi yang berwenang.
- Creative Studio: proyek kreatif, brief berversi (dengan approval), storyboard berversi (timeline bertipe),
  antrean render, QA otomatis, versi hasil render, preview.
- Review: komentar dengan cap waktu (detik video), keputusan *approve* / *request changes*, ronde revisi.
- Delivery: link unduhan untuk versi yang disetujui — rahasia tidak pernah tersimpan, kedaluwarsa, batas
  unduhan, bisa dicabut, setiap unduhan diaudit.
- Media worker terisolasi: dispatcher tepercaya + sandbox FFmpeg **tanpa jaringan dan tanpa secret**.
- Dua tool agent baru yang sempit (`draft_creative_brief`, `draft_storyboard`), risiko LOW, hanya membuat draf.
- Role database terpisah untuk agent worker dan media worker dengan grant minimum.
- Test otomatis untuk semua kontrol, termasuk file bermusuhan dan kasus *denied*.

**Non-goals (Phase 2)**
- Generasi video/gambar AI oleh penyedia eksternal (menunggu §14 #6); slot status `GENERATING` dicadangkan.
- Upload multipart / resumable (batas 2 GiB per file cukup untuk single PUT); transcoding adaptif/HLS; CDN.
- Portal klien dengan akun (§14 #11); pengiriman link ke klien oleh sistem (link disalin manusia).
- Penghapusan permanen aset bersih oleh user (penghapusan = tindakan tak dapat dibalik, butuh kebijakan
  approval tersendiri); hanya arsip. Purge otomatis hanya untuk upload yang tak pernah diselesaikan dan
  karantina.
- Knowledge base / RAG, loop observasi model (ADR-008 tetap berlaku, lihat §11), multi-agent.
- Editor timeline visual (drag-and-drop); storyboard diedit sebagai daftar adegan berurutan.
- Penyedia storage produksi (§14 #4 tetap terbuka; desain memakai antarmuka S3 agar tidak terkunci).

**Anti-goals (gagal walau "berfungsi")**
- File yang belum `CLEAN` bisa dipreview, dipakai di render, atau diunduh.
- Proses yang mem-parsing media (FFmpeg/ffprobe) bisa membaca secret, menjangkau database, storage, atau
  internet.
- Teks dari user atau model masuk ke baris perintah atau filtergraph FFmpeg sebagai sintaks.
- Link delivery atau URL bertanda tangan tercatat di log, atau bisa ditebak/dienumerasi.
- Aset business unit lain bisa dipakai di storyboard, di-preview, atau dikirim.
- Draft video diklaim "aman dipakai komersial" hanya karena dirakit sistem.
- Versi yang memakai aset dengan hak pakai belum dikonfirmasi (atau dicabut) bisa dikirim, atau footage
  klien satu proyek terpakai di proyek lain.

## 3. Pendekatan yang dipertimbangkan

| Area | Opsi | Trade-off | Dipilih |
|---|---|---|---|
| Sumber gambar | (A) rakit dari upload; (B) generasi AI eksternal; (C) A dulu, B lewat jalur yang sama | B butuh §14 #6, kunci, egress, biaya per detik, dan kepastian hak komersial | **C** — keputusan pemilik produk |
| Jalur upload | (a) URL bertanda tangan langsung ke storage; (b) streaming lewat API; (c) volume lokal di API | (b) API menahan koneksi panjang dan batas body 1 MiB harus dibuka; (c) tidak ada jalur ke storage produksi | **(a)**: blueprint "upload intent"; byte media tidak melewati proses yang memegang sesi |
| Storage lokal | MinIO; VersityGW; SeaweedFS; Garage | MinIO tidak lagi tersedia dari registry di lingkungan ini [Pasti]; Garage butuh setup layout; VersityGW lulus uji spike (ukuran/tipe/kunci/kedaluwarsa ditegakkan, akses anonim 403) [Pasti] | **VersityGW** (Apache-2.0) di lokal/CI; produksi: layanan S3-compatible apa pun (§14 #4) |
| Isolasi media | (a) FFmpeg di dalam worker yang memegang kredensial; (b) dispatcher tepercaya + sandbox tanpa jaringan dan tanpa secret, bertukar file lewat volume spool | (a) eksploit parser media langsung mendapat kredensial DB/storage/audit; (b) satu container dan protokol spool tambahan | **(b)** (blueprint §9.8, CLAUDE.md aturan 11) |
| Mesin render | (a) FFmpeg dengan argv yang dibangun deterministik dari timeline bertipe; (b) Remotion/Chrome headless; (c) layanan render cloud | (b) butuh browser di worker dan lisensi komersial; (c) egress + §14 #6 | **(a)** |
| Antrean media | (a) tabel `media_jobs` baru dengan pola ADR-009 (SKIP LOCKED, lease, retry, dead-letter); (b) generalisasi `agent_jobs` | (b) `agent_jobs` terikat run agent (FK, indeks satu-job-aktif-per-run) | **(a)** |
| Malware scan | ClamAV `clamd` dengan signature di image; tanpa scan | signature harus diperbarui (lihat §6.4) | **ClamAV**, gagal-tertutup |
| Loop observasi (tinjauan ADR-008) | (a) tetap plan-then-execute; katalog aset proyek diberikan sebagai data berlabel; (b) tool baca + loop | tool baru hanya membuat draf; katalog cukup sebagai input | **(a)**; ADR-008 ditinjau ulang di Phase 3 |

## 4. Arsitektur

```
Browser ─▶ edge ─┬─ /api/ ──────────▶ api ─────────────┐ upload intent, finalize, studio, review, delivery
                 ├─ /kbt-incoming/ (PUT bertanda tangan) ─▶ storage (VersityGW, jaringan internal)
                 └─ /kbt-media/    (GET bertanda tangan) ─▶ storage
                                                        │
 PostgreSQL ◀── media-worker (dispatcher: role kbt_media, kredensial storage, kunci audit)
                    │  ├─ INSTREAM ─▶ clamav (clamd, tanpa egress, tanpa secret)
                    │  └─ volume spool (job.json + input) ─▶ media-sandbox (FFmpeg/ffprobe,
                    │                                         network_mode: none, tanpa secret,
                    ◀──────── result.json + output ──────────  read-only rootfs, non-root, limit)
 PostgreSQL ◀── worker (agent, role kbt_agent_worker)
```

| Komponen | Peran | Jaringan | Secret |
|---|---|---|---|
| `api` | otorisasi, upload intent (presign PUT), presign GET preview, CRUD studio, review, delivery | data, storage | DB `kbt_app`, presign storage (bucket incoming tulis, media baca) |
| `storage` | VersityGW (IAM internal), tiga bucket privat: `kbt-incoming`, `kbt-media`, `kbt-quarantine` | storage (internal) | kunci root storage (hanya storage + init) |
| `media-worker` | klaim `media_jobs`, unduh/unggah objek, scan, serahkan kerja ke sandbox, validasi hasil, tulis status + audit, purge retensi | data, storage, scan | DB `kbt_media`, storage (baca/hapus incoming, tulis/baca/hapus media, tulis/hapus quarantine), kunci audit |
| `clamav` | `clamd`, signature dari image | scan (internal) | — |
| `media-sandbox` | menjalankan `ffprobe`/`ffmpeg` dari spesifikasi bertipe di spool | **none** | — |
| `worker` | agent (Phase 1) dengan role DB sendiri | data | DB `kbt_agent_worker`, kunci audit, kunci model (override) |

- **Kredensial storage per layanan** (bucket policy, sudah diuji di VersityGW [Pasti]): akun `api` hanya
  `PutObject` di `kbt-incoming` dan `GetObject` di `kbt-media` (tidak bisa list/delete/baca incoming); akun
  `media` hanya `Get/DeleteObject` di `kbt-incoming`, `Put/Get/DeleteObject` di `kbt-media`, `Put/DeleteObject`
  di `kbt-quarantine` (hapus setelah retensi 30 hari §15; `DeleteObject` ditambahkan di Task 5). Kunci root
  storage hanya dipakai container init untuk membuat bucket dan policy.
  *As-built (review M1):* `DeleteObject` di `kbt-media` ditambahkan untuk menghapus sisa percobaan ingest yang
  hasilnya tidak pernah tercatat, bila versinya berakhir REJECTED atau QUARANTINED (§5.1). Akun `media` sudah
  bisa menimpa objek yang sama, jadi izin hapus tidak menambah risiko integritas. `storage-init` menerapkan
  ulang semua policy pada setiap start.
- **Edge**: `/kbt-incoming/` hanya `PUT`, `client_max_body_size 2g`, `proxy_request_buffering off`;
  `/kbt-media/` hanya `GET`/`HEAD`; metode lain 405. Header `Host` diteruskan apa adanya (tanda tangan SigV4
  mengikat host). Log edge sudah memakai `$uri` tanpa query, jadi tanda tangan tidak tercatat. Batas 1 MiB
  untuk `/api/` tidak berubah.
  *As-built (review M1):* error log nginx menulis request line lengkap, termasuk query string. Karena itu error
  di `/kbt-incoming/`, `/kbt-media/`, dan callback OIDC (`code`, `state`) tidak dicatat (`error_log ... crit`).
  Kegagalannya tetap terlihat di access log lewat status dan `upstream_status`. Edge juga tidak meneruskan header
  `Authorization` ke storage, jadi storage hanya menerima request yang diautentikasi tanda tangan di URL.
- **Spool**: volume Docker bernama (bukan bind mount host). Dispatcher menulis `jobs/<id>/job.json` + input;
  sandbox menulis `result.json` + output; dispatcher menghapus direktori di `finally`. Sandbox membangun argv
  sendiri dari `job.json` (validasi ulang) — tidak pernah mengeksekusi argv dari file.
  *As-built (Task 5):*
  - Pemilik dan mode: `/spool` dan `jobs/` milik `root:10100` dengan mode 3770 (sticky + setgid; sandbox uid
    10100, worker uid 10001 dengan grup tambahan 10100). Per job: direktori 3770, `in/` 2750 dengan input 0640
    (sandbox hanya membaca), `out/` 3770, `private/` 0700 (hanya dispatcher).
  - Dispatcher mengakses semuanya lewat descriptor dengan `O_NOFOLLOW`. Output diterima hanya bila berupa file
    biasa dengan `st_nlink == 1`, ukurannya sama dengan yang dilaporkan, dan 0 < ukuran ≤ batas (thumbnail
    8 MiB, preview 256 MiB). Output lalu disalin ke `private/` sebelum diunggah.
  - Sandbox menyentuh `/spool/sandbox-heartbeat`. Dispatcher hanya mengklaim upload bila heartbeat < 30 s,
    clamd menjawab, dan (staging/production) izin spool sesuai. Volume lama yang modenya lebih lemah: lihat
    `docs/runbooks/MEDIA_OPERATIONS.md`.
  - Satu dispatcher per spool: saat start, dispatcher menghapus semua direktori job miliknya.
  - *As-built (review M1):* sandbox mengawasi direktori job yang diklaimnya (`JobWatch`). Bila dispatcher
    menghapusnya (timeout, lease hilang, restart), sandbox menghentikan tool dan process group-nya dalam sekitar
    satu detik, tidak menulis hasil, lalu mengambil job berikutnya. Direktori yang hilang, klaim yang gagal,
    dan hasil yang tidak bisa ditulis dicatat dan tidak menghentikan sandbox. Error saat memproses job menjadi
    hasil `SANDBOX_ERROR`. Loop utama sengaja tanpa penangkap exception umum: error tak terduga di luar job
    menghentikan sandbox, sehingga heartbeat-nya basi dan worker berhenti mengklaim upload (gagal tertutup).
- **Platform**: seperti Phase 0/1, target Phase 2 adalah Docker Compose (lokal dan CI, ADR-007). Pemetaan
  "tanpa jaringan + volume bersama" di atas hanya berlaku pada satu host Docker. ADR-013 mencatat **sifat**
  yang wajib dipertahankan di produksi: sandbox tanpa jaringan, tanpa secret, rootfs read-only, batas sumber
  daya, dan pertukaran file hanya lewat dispatcher. Contohnya pod terpisah dengan NetworkPolicy deny-all +
  volume RWX, atau runtime gVisor. Pemetaan produksi ikut keputusan hosting (§14 #1). Uji isolasi menguji
  sifat-sifat itu, bukan detail Compose, agar bisa diulang di platform produksi.
- **Kapasitas** [Menebak: puluhan upload dan beberapa render per hari]: satu sandbox mengerjakan job satu per
  satu (`MEDIA_SANDBOX_CONCURRENCY=1`, dapat dinaikkan). Sebelum menyalin input, dispatcher memeriksa ruang
  kosong spool. Satu render dibatasi total input 8 GiB (konfigurasi); lebih dari itu ditolak dengan kode
  yang jelas, bukan memenuhi disk.
- **Proses sandbox**: argv list tanpa shell; `prlimit` (CPU, address space, ukuran file, jumlah proses) +
  timeout per proses; container `network_mode: none`, `cap_drop: [ALL]`, `no-new-privileges`, `read_only`,
  `pids_limit`, batas memori/CPU.

## 5. Alur

### 5.1 Upload → ingest
1. `POST /api/v1/assets/upload-intents` {unit, kind, filename, size, mime, sha256, title, rights,
   project_id?} → validasi deklarasi (kind ↔ mime ↔ ekstensi, batas ukuran §6; `project_id` wajib bila sumber
   `CLIENT_PROVIDED`, §5.5) → simpan intent → URL PUT bertanda tangan (5 menit; `Content-Length` dan
   `Content-Type` ditandatangani) ke `kbt-incoming/<intent-uuid>`. Idempotency key wajib.
2. Browser `PUT` langsung (dengan progres).
3. `POST /api/v1/assets/upload-intents/{id}/complete` → `HEAD` objek (ukuran harus sama) → buat `asset` +
   `asset_version` status `SCANNING` + job `INGEST` dalam satu transaksi.
4. Media worker: unduh → hitung SHA-256 (harus sama dengan deklarasi) → magic bytes → ClamAV → sandbox
   `ffprobe` (format dipatok, batas §6) → sandbox derivatif (thumbnail JPEG; preview MP4 480p untuk video)
   → salin ke `kbt-media/<unit>/<asset>/<version>/…` → hapus dari incoming → `CLEAN`.
   Gagal deteksi malware/heuristik → objek ke `kbt-quarantine`, status `QUARANTINED`. Gagal validasi →
   `REJECTED` (objek dihapus, alasan disimpan sebagai kode). Notifikasi ke pengunggah.
   *As-built (review M1):*
   - Versi yang job INGEST-nya mati langsung ditolak: `INGEST_UNAVAILABLE` setelah percobaan transien habis
     atau lease hilang, `INGEST_FAILED` untuk bug.
   - Bila penolakan itu gagal (worker berhenti, database gagal), reclaim berkala (setiap 60 detik) menolak versi
     UPLOAD yang masih `SCANNING` tanpa job INGEST yang QUEUED atau RUNNING, dengan `INGEST_UNAVAILABLE`.
     Penyebabnya tetap ada di `media_jobs.last_error_code`. Dengan begitu tidak ada upload yang tertahan di
     `SCANNING` selamanya.
   - Versi yang berakhir REJECTED atau QUARANTINED tidak menyimpan file asli dan derivatif di `kbt-media` dari
     percobaan yang hasilnya tidak tercatat. Versi REJECTED juga tidak menyimpan salinan karantina, karena
     tidak ada yang merujuknya. Penghapusannya best effort; storage yang down dicatat `media_leftovers_kept`.
     Versi CLEAN tidak pernah kehilangan file.

### 5.2 Brief → storyboard → render → QA
Status proyek (blueprint §3.4B): `DRAFT → BRIEF_APPROVED → PLANNED → (GENERATING, dicadangkan) → EDITING → QA →
REVIEW → APPROVED → DELIVERED`, dengan `REVIEW → EDITING` saat *request changes* (ronde revisi +1).
`DELIVERED` bukan status akhir: revisi setelah klien melihat hasil memakai **buka kembali**
(`APPROVED|DELIVERED → EDITING`, butuh `creative.approve` + alasan, ronde revisi +1, audit `project.reopened`),
sehingga riwayat versi tetap dalam satu proyek.
1. Proyek dibuat di unit; aset unit yang `CLEAN` dipilih ke proyek (asset selection).
2. Brief berversi (manusia atau tool agent `draft_creative_brief`); versi disetujui oleh pemegang
   `creative.approve` → `BRIEF_APPROVED`.
3. Storyboard berversi (manusia atau `draft_storyboard`) → `PLANNED`. Versi storyboard immutable; hash
   kanonik disimpan.
4. `POST …/renders` {storyboard_version, profile} → validasi ulang (aset masih `CLEAN`, unit sama, durasi) →
   job `RENDER` → `EDITING`.
5. Sandbox merender ke workspace → QA (§8) di sandbox → dispatcher memvalidasi `result.json` secara ketat
   (data dari zona tak tepercaya) → unggah output + preview → `asset_version` baru pada aset output proyek →
   `QA` lulus → `REVIEW`; gagal → `EDITING` dengan laporan QA.

*As-built (Task 12; rinciannya di IMPLEMENTATION_PLAN Task 12):*
- Langkah 4: body `POST …/renders` hanya `{storyboard_id}`, dan profilnya milik storyboard. Request butuh
  `creative.edit` + `assets.read` dan `Idempotency-Key`. Satu render aktif per proyek (409
  `RENDER_ALREADY_ACTIVE`). Total input di atas batas menjadi 409 `STORYBOARD_INVALID` (`inputs_too_large`).
  Render dari `REVIEW` tidak menaikkan ronde revisi.
- Langkah 5: worker mengecek storyboard lagi saat job mulai dan saat mencatat versi (baris katalog dikunci),
  mencocokkan ukuran dan SHA-256 setiap input dengan yang tercatat, memindai video hasil render dengan clamd
  sebelum QA, dan menilai ulang laporan QA dari box MP4 salinannya sendiri serta durasi hasil decode.
- Render yang gagal di titik mana pun berakhir `FAILED` atau `QA_FAILED` (dengan laporan): tanpa versi, proyek
  ke `EDITING`, notifikasi ke peminta, audit. Render yang job-nya mati gagal `RENDER_UNAVAILABLE` atau
  `RENDER_ERROR`, jadi tidak ada proyek yang tertahan di `QA`.
- *As-built (review seluruh branch, migration `0004`):* render yang diminta saat proyek `REVIEW` lalu gagal
  mengembalikan proyek ke **`REVIEW`**, bukan `EDITING`, selama versi terbaru belum diputuskan. Sebelumnya
  proyek tertinggal di `EDITING` dengan versi terbaru yang belum diputuskan tetapi tidak bisa diputuskan
  (keputusan butuh `REVIEW`). Berlaku untuk gagal saat QA (`QA → REVIEW`) maupun sebelum QA (`EDITING →
  REVIEW`, transisi baru). Bila versi terbaru sudah diputuskan (minta perubahan, atau disetujui lalu dibuka
  kembali) atau belum ada versi, perilakunya tetap: dari `QA` ke `EDITING`, dari `EDITING` tetap `EDITING`.
  Audit `creative.render.failed` mencatat `status_from`/`status_to`.

*As-built (Task 14), buka kembali:*
- `POST …/reopen` {`reason`: satu baris, wajib, ≤ 500} butuh `creative.approve` di unit proyek (tanpa step-up,
  sesuai rancangan). Proyek selain `APPROVED`/`DELIVERED` → 409 `PROJECT_NOT_FINALIZED`.
- Proyek ke `EDITING`, ronde revisi +1, kontennya bisa diubah lagi. Proyek **tetap menamai versi yang disetujui
  sebelumnya**, jadi link delivery ke versi itu tetap berlaku sampai versi lain disetujui (§5.4).
- Alasan disimpan di tabel `project_reopenings` (satu baris per pembukaan; §9), karena metadata audit tidak
  pernah memuat teks yang ditulis orang. `GET …/reopenings` (`creative.read`) mendaftar riwayatnya, terbaru
  dulu.
- Ronde revisi dibatasi 1000 (batas kolom di database). Meminta perubahan atau membuka kembali sesudahnya →
  409 `REVISION_LIMIT`.

### 5.3 Review dan versi
- Pemutar review memakai **file hasil render yang sebenarnya** (1080p), bukan preview 480p, lewat URL GET
  bertanda tangan (5 menit) yang diterbitkan API setelah otorisasi (§5.6). Preview 480p dan thumbnail hanya
  untuk daftar dan pratinjau cepat.
- Halaman versi menampilkan daftar input beserta status hak pakainya (§5.5).
- Komentar dengan cap waktu (detik) per versi; keputusan `APPROVE` (butuh `creative.approve` + step-up MFA
  ≤15 menit, mekanisme Phase 1) atau `REQUEST_CHANGES`.
- Setiap render sukses = versi baru (v1, v2, …) yang mencatat storyboard, profil, laporan QA, versi
  FFmpeg/ClamAV, dan job yang membuatnya.
- *As-built (Task 12):*
  - Daftar versi butuh `creative.read`. Detail versi juga butuh `assets.read`, karena menjelaskan input.
  - Detail berisi:
    - input, berurutan sesuai pemakaian pertama di storyboard, dengan `rights_status` dan status arsip saat
      ini, serta salinan `source`/`license_note` saat render;
    - laporan QA, versi tool dan scanner;
    - `active_links_to_supersede`: jumlah link aktif ke versi lain yang akan dicabut bila versi ini disetujui
      (§5.4).
  - File diputar atau diunduh lewat `media-url` {`PLAY`|`DOWNLOAD`}. Nama filenya `<judul proyek> v<n>.mp4`.
- *As-built (Task 14), komentar:*
  - `POST …/versions/{id}/comments` {`body` ≤ 2000, `at_seconds` opsional} butuh `creative.edit`; daftarnya
    (`GET`, terlama dulu, per halaman) butuh `creative.read`.
  - `at_seconds` disimpan dalam perseratus detik, dibulatkan ke bawah (tidak pernah melewati momen yang dipilih),
    dan tidak boleh melewati durasi versi (400 `beyond_duration`). Tanpa `at_seconds`, komentar berlaku untuk
    seluruh versi.
  - Komentar boleh untuk versi mana pun dari proyek itu, pada status apa pun: komentar adalah diskusi, tidak
    mengubah proyek, jadi versi yang sudah disetujui tetap bisa dibahas. Komentar tidak pernah diubah atau
    dihapus.
- *As-built (Task 14), keputusan:*
  - `POST …/versions/{id}/decisions` {`decision`, `note` opsional ≤ 1000} butuh `creative.approve` di unit
    proyek. `APPROVE` juga butuh step-up MFA ≤ 15 menit (401 `STEP_UP_REQUIRED`); `REQUEST_CHANGES` tidak.
  - Urutan jawaban: 404 proyek → 403 izin → 401 step-up (hanya `APPROVE`) → 404 versi → 409. Kode 409:
    `PROJECT_NOT_IN_REVIEW`, `VERSION_NOT_LATEST`, `VERSION_ALREADY_DECIDED` (keadaan yang tidak dibuat mesin
    status; gagal-tertutup), `REVISION_LIMIT`.
  - Keputusan mengunci baris proyek lebih dulu. Dua keputusan bersamaan menghasilkan satu keputusan; yang lain
    mendapati proyek sudah tidak di `REVIEW`. Constraint `UNIQUE(version_id)` menjadi penjaga terakhir.
  - `APPROVE` → `APPROVED` dan `approved_version_id` = versi itu, lalu link aktif ke versi lain dicabut
    (§5.4). `REQUEST_CHANGES` → `EDITING`, ronde revisi +1.
  - Keputusan mencatat ronde revisi tempat versi itu dibuat, sesi, dan waktu MFA terakhir sesi itu.
    `GET …/decisions` (`creative.read`) mendaftar keputusan proyek, terbaru dulu.

### 5.4 Delivery
1. `POST …/deliveries` (butuh `deliveries.manage` + step-up MFA; proyek `APPROVED` atau `DELIVERED`; hanya
   versi yang saat ini disetujui; **setiap input versi itu berhak pakai `CONFIRMED`**, §5.5) → rahasia 256-bit
   dibuat, **hanya hash SHA-256** yang disimpan; default kedaluwarsa 72 jam (maks 30 hari), batas 5 unduhan;
   rahasia ditampilkan sekali. Satu proyek boleh punya beberapa link aktif (mis. per penerima, atau pengganti link yang kedaluwarsa/terkunci), maksimal 10.
   Menyetujui versi baru **mencabut otomatis** link aktif ke versi lama (alasan `SUPERSEDED`, diaudit); dialog
   persetujuan menyebut berapa link yang akan tercabut.
2. Link berbentuk `https://<host>/d/<link_id>#<secret>`: rahasia ada di *fragment* sehingga tidak pernah
   terkirim di URL request dan tidak tercatat di log.
3. Halaman publik `/d/[id]` membaca fragment dan mengirim rahasia di body `POST /api/v1/deliveries/{id}/redeem`
   (rute publik: rate limit per IP dan per link; link terkunci setelah 10 percobaan gagal). API memeriksa
   ulang saat itu juga:
   - link aktif;
   - versi masih yang disetujui;
   - semua input masih `CONFIRMED`.

   Bila lolos, API menaikkan hitungan unduhan dalam transaksi, mencatat audit, lalu mengembalikan URL GET
   bertanda tangan 5 menit dengan `response-content-disposition: attachment`, dan browser mengunduh. Bila
   gagal, jawabannya sama untuk semua sebab (tidak membocorkan apakah link ada).
4. Pencabutan (`DELETE …/deliveries/{id}`) berlaku seketika. Proyek → `DELIVERED` saat link pertama dibuat.

*As-built (Task 14), pencabutan `SUPERSEDED`:*
- Persetujuan mencabut link proyek yang **aktif** (belum dicabut, tidak terkunci, belum kedaluwarsa, unduhan
  masih tersisa) ke versi selain yang disetujui. Link yang sudah mati dibiarkan apa adanya.
- Pencabutan terjadi dalam transaksi persetujuan, sesudah kunci baris proyek (urutan kunci: proyek, lalu
  link-nya; redeem di Task 15 tidak boleh membalik urutan ini). Link dikunci `FOR UPDATE`, jadi redeem yang
  sedang berjalan selesai dulu, lalu link dibaca ulang.
- `revoked_by` = penyetuju. Setiap link mendapat satu event `delivery.link.revoked` dengan metadata alasan,
  id proyek, versi link, dan versi yang disetujui. Jawaban persetujuan menyebut `superseded_links`.

*As-built (Task 15), membuat, mendaftar, dan mencabut link:*
- `POST …/deliveries` menerima `expires_in_hours` (1–720, default 72), `max_downloads` (1–20, default 5), dan
  `label` (satu baris ≤ 80; kosong berarti tanpa label). Jawabannya 201 {`link`, `url`, `project`}.
- Urutan jawaban: 400 → 404 → 403 (diaudit) → 401 step-up → 409. Kode 409-nya:
  - `PROJECT_NOT_APPROVED`;
  - `RIGHTS_NOT_CONFIRMED`, dengan pesan "X of Y inputs …";
  - `DELIVERY_LINK_LIMIT`.
- Link aktif dihitung dengan aturan yang sama dengan pencabutan `SUPERSEDED`. Pembuatan mengunci baris proyek
  lebih dulu, jadi dua pembuatan bersamaan tidak melewati batas 10.
- Tanpa `Idempotency-Key`. Jawaban ulang harus memuat rahasia yang sama, padahal yang disimpan hanya hash-nya.
  Link yang hilang karena retry tetap terlihat di daftar dan bisa dicabut.
- `GET …/deliveries` (`creative.read`, terbaru dulu, cursor) menampilkan:
  - `state`, yang pertama berlaku dari `REVOKED`, `LOCKED`, `USED_UP`, `EXPIRED`, lalu `ACTIVE`;
  - hitungan unduhan dan percobaan gagal;
  - siapa yang membuat dan mencabut;
  - *as-built (review seluruh branch):* `blocked_reason` untuk link `ACTIVE` yang tetap akan ditolak redeem
    karena pemeriksaan di luar link itu, dalam urutan redeem: `VERSION_NOT_APPROVED`, `FILE_NOT_READY`,
    `RIGHTS_NOT_CONFIRMED` (`links.blocked_links`, tiga query untuk satu halaman). Sebelumnya daftar menampilkan
    "Aktif" padahal setiap unduhan klien ditolak, misalnya karena hak pakai input dicabut setelah link dibuat.
    Tab Delivery menampilkan label "Tertahan" beserta alasannya.

  Daftar ini tidak pernah memuat rahasia, hash, atau URL.
- `DELETE …/deliveries/{link_id}` butuh `deliveries.manage`, **tanpa step-up**, karena hanya mencabut akses.
  Jawabannya 200 dengan link itu. Mencabut ulang tidak mengubah apa pun dan tidak diaudit lagi. Link milik
  proyek lain → 404.

*As-built (Task 15), redeem `POST /api/v1/deliveries/{link_id}/redeem` {`secret` ≤ 128}:*
- Sebelum link dibaca, request memakai dua rate limit Redis, masing-masing per 10 menit:
  - per IP: `DELIVERY_REDEEM_RATE_LIMIT_PER_IP`, 30;
  - per link: `DELIVERY_REDEEM_RATE_LIMIT_PER_LINK` (setting baru), 30, dari IP mana pun.

  Tanpa Redis → 503. Melewati batas → 429 + `Retry-After`; ini hanya di-log, tidak diaudit.
- Urutan pemeriksaan (link dikunci `FOR UPDATE`; baris proyek hanya dibaca, tidak dikunci, sehingga urutan
  kunci tetap):
  1. link terkunci;
  2. rahasia, dibandingkan dengan waktu konstan. Rahasia salah menambah `failed_attempts`, dan yang ke-10
     mengunci link. Keduanya di-commit sebelum penolakan;
  3. dicabut, unduhan habis, atau kedaluwarsa;
  4. versi link = `approved_version_id` proyek saat ini;
  5. file versi `CLEAN`;
  6. semua input `CONFIRMED`.
- Proyek yang dibuka kembali tetap menamai versi yang disetujui, jadi link-nya tetap bisa dipakai sampai versi
  lain disetujui (as-built Task 14, §5.2).
- Jawaban sukses: {`url`, `filename` = "<judul proyek> v<n>.mp4", `expires_at`, `expires_in_seconds`}, dengan
  URL `attachment` 5 menit. `delivery_downloads` mencatat jaringan klien dari alamat yang dilihat API (edge
  meneruskan IP asli lewat `X-Forwarded-For`).
- Semua penolakan menjawab 404 `DELIVERY_UNAVAILABLE` dengan body yang sama.
- CSRF tetap berlaku: Origin harus origin aplikasi. Bila cookie sesi ikut terkirim, token CSRF juga wajib, jadi
  halaman publik harus memanggil dengan `credentials: "omit"` (Task 16).
- Risiko yang diterima: siapa pun yang tahu id link (ada di path URL, tidak rahasia) bisa menguncinya dengan 10
  rahasia salah. Penanganannya adalah membuat link baru (runbook MEDIA_OPERATIONS §12).

### 5.5 Hak pakai (keputusan pemilik produk)
- Setiap aset punya `rights_status`:
  - `UNCONFIRMED` (default);
  - `CONFIRMED` (oleh pemegang `creative.approve`, dengan catatan; diaudit);
  - `REVOKED` (mis. lisensi berakhir; diaudit).

  Aset hasil render tidak bisa dipakai sebagai input storyboard di Phase 2.
- **Yang diblokir hanya delivery** (pembuatan link dan setiap redeem), bukan penyusunan storyboard atau
  render. Mencabut hak pakai satu input langsung membuat link yang memakai versi itu ditolak saat redeem
  (diperiksa ulang, tidak bergantung pada pembaruan berantai).
- Setiap versi hasil render mencatat **daftar input** (versi aset, jenis, sumber, salinan catatan lisensi
  saat render) di tabel `version_inputs`. Status hak pakai dibaca langsung dari aset, sedangkan salinan
  catatan hanya untuk riwayat.
- Aset `CLIENT_PROVIDED` **terikat ke proyek** tempat ia di-upload (`bound_project_id`). Memilihnya ke proyek
  lain ditolak saat seleksi, dan ditolak lagi saat validasi storyboard serta saat render.
- UI menampilkan checklist hak pakai per versi ("2 dari 3 input terkonfirmasi"). Untuk sumber
  `AI_GENERATED` dan `LICENSED`, checklist mengingatkan agar syarat lisensi penyedia untuk penggunaan
  komersial diperiksa. Sistem tidak pernah menyimpulkan bahwa aset aman dipakai.

### 5.6 Akses resolusi penuh untuk tim internal (keputusan pemilik produk)
- **Hasil render** (versi output): pemegang `creative.read` boleh memutarnya (inline) dan mengunduhnya
  (attachment).
- **File asli upload**: butuh permission baru `assets.download_original`.
- Semua akses lewat URL GET bertanda tangan 5 menit yang diterbitkan API setelah otorisasi dan status
  `CLEAN`. Penerbitan URL resolusi penuh dicatat di audit (`asset.media_url_issued`: siapa, versi apa,
  tujuan play/download).
- Rate limit per user (default 60 URL per jam) memakai Redis, gagal-tertutup bila Redis tak tersedia.
- Tidak ada unduhan massal atau ZIP. Preview 480p dan thumbnail hanya butuh `assets.read` dan tidak diaudit
  per penerbitan.

## 6. Validasi media dan batas (konfigurasi, divalidasi saat start)

| Jenis | Kontainer/format (magic bytes + ffprobe) | Kodek | Batas |
|---|---|---|---|
| Video | MP4/MOV (ISO BMFF `ftyp`) | video: h264, hevc, prores; audio: aac, pcm | ≤ 2 GiB, ≤ 10 menit, ≤ 3840×2160, ≤ 60 fps, ≤ 1 stream video + ≤ 2 audio |
| Gambar | PNG, JPEG | — | ≤ 50 MiB, ≤ 8192 px per sisi, ≤ 40 MP |
| Audio | MP3, WAV, M4A | mp3, pcm, aac | ≤ 200 MiB, ≤ 15 menit |

### 6.1 Aturan validasi
- Ekstensi, MIME yang dideklarasikan, magic bytes, dan hasil `ffprobe` harus konsisten; satu yang beda → `REJECTED`.
- Stream `attachment` dan tipe stream tak dikenal ditolak (`STREAM_NOT_ALLOWED`). Stream `data` (timecode dan
  metadata kamera/ponsel seperti `tmcd`, `mebx`, `gpmd`), subtitle, dan cover art diabaikan: tidak pernah
  di-decode dan tidak ikut ke derivatif. Stream `data` memberi peringatan `DATA_STREAMS_IGNORED`. (Diubah
  2026-12-12 atas persetujuan pemilik produk; semula stream `data` juga ditolak, yang akan menolak hampir
  semua rekaman ponsel dan kamera.)
- Nama file asli disimpan hanya sebagai metadata teks (dinormalisasi, karakter tak terlihat/bidi ditolak);
  semua kunci storage dibuat server dari UUID.

### 6.2 FFmpeg/ffprobe input
`-nostdin -hide_banner -protocol_whitelist file -f <demuxer dipatok>`, plus batas alokasi (`-max_alloc`). Tidak
pernah memakai input URL, playlist, `concat` demuxer, atau `image2` dengan pola.

Setiap upload (video, audio, dan gambar) juga didekode penuh saat ingest (`-f null`; timeout
`max(60, 3 × durasi hasil probe)` detik, dibatasi `timeout_s` langkah, dihitung di sandbox; gambar 60 detik).
File yang rusak ditolak saat itu, tidak baru ketahuan saat render. Render membaca **file asli**, bukan salinan kerja 1080p. Alasannya,
crop vertikal (`FILL` ke 1080×1920) dari sumber 4K jauh lebih tajam daripada dari salinan 1080p, dan ingest
tidak perlu mentranskode. Sumber HDR (PQ/HLG) diterima dengan tanda peringatan; konversi warnanya *best
effort*.

*Batas ditegakkan pada isi file, bukan hanya pada header* (tindak lanjut review M1, 2026-12-12). ffprobe hanya
membaca header dan gambar pertama, jadi decode penuh ikut memeriksa batas §6:
- **Anggaran piksel.** Setiap decode dan derivatif FFmpeg memakai `-max_pixels`: untuk video
  `sisi panjang × (sisi pendek + 64)` = 8.540.160, untuk gambar dan cover art audio `40.000.000 + 64 × 8192` =
  40.524.288. Tambahan 64 itu ada karena libavcodec memeriksa lebar yang dibulatkan ke perataan stride (≤ 64).
  Tanpanya, video potret 2160×3840 yang sah ikut ditolak. Gambar kedua di dalam file, atau resolusi H.264 yang
  berubah di tengah stream, yang melampaui anggaran → `DECODE_FAILED`. ffprobe sengaja tidak diberi
  `-max_pixels`, supaya foto yang terlalu besar tetap ditolak dengan `IMAGE_TOO_LARGE`, bukan
  `DIMENSIONS_UNKNOWN`.
- **Ukuran ter-kode.** Ukuran ter-kode (coded size) diperiksa bersama ukuran tampil. Dengan begitu SAR < 1 tidak
  bisa menyembunyikan frame selebar 8640 piksel di balik ukuran tampil 3840.
- **Durasi.** Untuk video dan audio, durasi hasil decode harus diketahui dan ≤ batas + 0,5 detik (frame terakhir
  dan padding audio). Kalau tidak, file ditolak dengan `DURATION_UNKNOWN` atau `TOO_LONG`. Yang disimpan
  (`duration_seconds` dan `probe.duration_s`) adalah durasi hasil decode, bukan klaim header, karena itulah yang
  akan dibaca render. Video tanpa satu frame pun → `DECODE_FAILED`.
- **Jumlah gambar.** File gambar minimal memuat satu gambar. PNG harus tepat satu gambar (`MULTIPLE_IMAGES`): dua
  PNG yang ditempel bukan PNG, dan gambar keduanya tidak pernah dilihat siapa pun. JPEG boleh memuat lebih dari
  satu (pratinjau MPF dari kamera, gain map foto Ultra HDR). Semua gambarnya didekode dalam anggaran piksel, dan
  hanya yang pertama dipakai.
- **Laporan dibatasi.** Laporan sandbox punya batas: bilangan bulat ≤ 2³¹−1, durasi ≤ 10⁷ detik, fps ≤ 10⁶, tanpa
  NaN/inf, nama codec/format `^[a-z0-9_,.-]{1,64}$`, dan ≤ 16 stream. Worker memvalidasi ulang laporan itu dan
  menjalankan ulang aturan batasnya.
- **Pratinjau.** Pratinjau dibuat dengan `-maxrate 4M -bufsize 8M -fs 48MiB`. Plafon output adalah 8 MiB untuk
  thumbnail dan 64 MiB untuk pratinjau (sebelumnya 256 MiB). Output yang melampauinya → `DERIVATIVE_TOO_LARGE`
  dari sandbox. Worker tetap menolak output yang lebih besar sebagai `SANDBOX_RESULT_INVALID`.
- **Risiko sisa.**
  1. Stream yang berganti resolusi di tengah jalan tetapi tetap dalam anggaran piksel diterima. Sumber dayanya
     tetap terbatas, dan derivatif diskalakan ke ukuran tetap.
  2. PNG RGBA 16-bit di atas ~33 MP ditolak oleh `-max_alloc` (256 MiB), walaupun di bawah 40 MP.
  3. Render (M2) harus membaca hanya gambar pertama dari input gambar, dan juga memakai `-max_pixels`.

### 6.3 Output render
- MP4 H.264 High `yuv420p` 30 fps, AAC 48 kHz stereo, `+faststart`.
- Profil: `landscape_1080p` (1920×1080), `vertical_1080p` (1080×1920), `square_1080` (1080×1080).
- Durasi ≤ 180 detik.
- *As-built (Task 11):*
  - Video: H.264 High level 4.1, CRF 20 dengan VBV 20 Mbit/s (buffer 40 Mbit), GOP 60 tanpa B-frame,
    tag warna bt709 rentang TV.
  - Audio: AAC 192 kbit/s.
  - Metadata dan chapter input tidak dibawa (`-map_metadata -1`).
  - Setiap output dan file antara berhenti di 1 GiB (`-fs`).

### 6.4 Signature ClamAV
- Usia signature dicatat di setiap versi aset.
- `CLAMAV_MAX_SIGNATURE_AGE_DAYS`: di lokal/CI hanya peringatan. Di staging/produksi, melewati batas membuat
  scan gagal-tertutup.
- Produksi memperbarui signature lewat egress proxy atau rebuild image berkala (runbook).
- *As-built (Task 5):* compose tidak menjalankan freshclam; signature hanya berasal dari image yang dipatok.
  Pada 2026-12-12, signature di image itu (daily 28196, 2026-11-29) sudah berumur 13 hari, melewati batas
  bawaan 7 hari. Lokal hanya menulis peringatan `clamav_signatures_stale`, sedangkan staging/produksi akan
  menolak setiap ingest (`CLAMAV_SIGNATURES_STALE`) sampai image dinaikkan atau freshclam diaktifkan.

### 6.5 Batas scan ClamAV
`StreamMaxLength`/`MaxScanSize` ≥ batas upload dan `AlertExceedsMax yes`. Hasil "melebihi batas" →
`QUARANTINED`. clamd tidak terjangkau → job di-retry, aset tetap `SCANNING` (tidak pernah dianggap bersih).

## 7. Spesifikasi storyboard dan keamanan FFmpeg

Timeline (Pydantic, `extra="forbid"`):
```
storyboard: { profile, scenes[1..30], music?: {asset_version_id, volume 0..1, fade_in_s 0..5, fade_out_s 0..5} }
scene: { asset_version_id, kind VIDEO|IMAGE, in_s?, out_s?, duration_s 0.5..60 (IMAGE), fit FIT|FILL,
         keep_audio bool, audio_volume 0..1, transition CUT|CROSSFADE, transition_s 0.25..2,
         text?: { content ≤120 char ≤2 baris, position TOP|CENTER|BOTTOM, size S|M|L } }
```
- Validasi bisnis di service: aset satu unit dengan proyek, `CLEAN`, dipilih ke proyek, jenis cocok,
  `in_s < out_s ≤ durasi aset`, total durasi ≤ 180 detik setelah crossfade. As-built Task 9: aturan tambahan
  di §19 #17; semua masalah dilaporkan sekaligus sebagai 409 `STORYBOARD_INVALID` dengan `field_errors`.
- *As-built (review M2):* versi storyboard immutable, jadi rilis yang memperketat aturan bisa membuat versi
  lama tidak lagi terbaca. Versi seperti itu tetap terdaftar dengan `spec: null` (log `storyboard_unreadable`
  hanya berisi id dan jumlah kesalahan), tidak bisa dibuka di editor, dan render-nya ditolak 409
  `STORYBOARD_UNREADABLE` sebelum job dibuat. Pengguna menyimpan versi baru.
- **Argv builder** hanya menerima enum, angka yang sudah dibatasi, dan path workspace yang ia buat sendiri.
  Teks overlay ditulis ke file workspace dan dipakai lewat `drawtext=textfile=…:expansion=none` dengan font
  yang dibundel di image (lisensi OFL disertakan) — teks tidak pernah menjadi bagian filtergraph. Filtergraph
  ditulis ke file skrip, bukan argumen panjang.
- Spike 2026-12-12 [Pasti]: FFmpeg 9.1 statis di container `--network none --read-only --cap-drop ALL`
  user 65534 merender 5,5 detik 1080p (xfade + drawtext `textfile`/`expansion=none` + fade audio) dalam ±1,8
  detik; teks `Halo: it's [test] %{pts} ; \ end` tampil apa adanya. Filter `blackdetect`, `freezedetect`,
  `ebur128`, opsi `-max_alloc` dan `-protocol_whitelist` tersedia.
- Property test: untuk teks/angka acak (termasuk `:`, `'`, `\`, `;`, `[`, `]`, `%{`, newline, bidi), argv dan
  filtergraph yang dihasilkan tidak pernah memuat teks user.
- *As-built (Task 11, `app/media_sandbox/{render,filtergraph}.py`; cara render: §19 #19):*
  - **Satuan waktu.** Protokol sandbox memakai milidetik bulat (`start_ms`, `length_ms`, `transition_ms`,
    `duration_ms`). Pembulatan 0,01 detik (§19 #17) menjadi bilangan bulat tanpa sisa. Timeline berjalan di
    grid 30 frame per detik dan 1600 sampel per frame. Batas adegan dibulatkan ke grid, panjangnya tidak,
    sehingga jumlah frame semua adegan selalu sama dengan frame timeline.
  - **Rotasi.** Tidak ada field rotasi. FFmpeg memutar gambar menurut display matrix atau orientasi EXIF
    (`-autorotate`), dan builder memakai ukuran tampil yang disimpan dispatcher. `clip_rotated.mp4` tampil
    tegak di profil vertikal (dites dengan piksel di container nyata).
  - **Penempatan.** `FIT` = scale + pad hitam di tengah. `FILL` = crop dulu ke bentuk frame (di tengah, ukuran
    genap), baru scale. Dengan urutan ini, gambar antara tidak pernah lebih besar dari sumbernya.
  - **Teks overlay.** Teks ditulis ke `text_<n>.txt` dan digambar oleh `drawtext=textfile=…:expansion=none`
    dengan Noto Sans Bold (OFL, `app/media_sandbox/fonts/`), rata tengah (`text_align=C`).
    - Ukuran S/M/L: 44/60/80 px per 1080 px sisi pendek frame.
    - Ukuran dikecilkan bila baris terpanjang tidak muat di 90% lebar frame (minimal 12 px).
    - Teks yang memuat karakter kontrol atau tak terlihat (bidi, ZWSP, U+2028, soft hyphen, tag, BOM)
      ditolak protokol sebelum apa pun dibangun. ZWJ/ZWNJ tetap boleh.
    - **Batas yang diketahui.** Font ini hanya memuat glyph untuk sebagian aksara. Dicek dengan render di
      container nyata (2026-12-12): Latin (termasuk `é`, `ß`) dan Sirilik tampil benar, sedangkan huruf CJK,
      Arab, dan emoji tampil sebagai kotak kosong. Render tetap `OK` karena QA tidak membaca teks. Teks
      Indonesia dan Inggris tidak terpengaruh. Masih terbuka sebagai keputusan produk: menolak teks seperti itu
      di API, atau menambah font.
  - **File privat.** Filtergraph dan teks ditulis ke direktori privat sandbox (`SANDBOX_SCRATCH_DIR`, bawaan
    `/tmp`, tmpfs 64 MB; direktori 0700, file 0600). Direktori itu tidak di spool, jadi dispatcher tidak
    bisa menggantinya. File antara ada di `work/` di spool dan dihapus apa pun hasilnya.
  - **Property test.** 1000 kasus dengan seed tetap. Setiap argv cocok dengan `[A-Za-z0-9_.:/+\-\[\]]+`. Setiap
    filtergraph cocok dengan himpunan karakter tanpa kutip, backslash, `%`, `{`, dan karakter non-ASCII.
    Opsi `drawtext` tepat yang diizinkan, dan `expansion=none` selalu ada.

## 8. QA otomatis (deterministik, di sandbox)
`ffprobe` pada output: kontainer, kodek, resolusi = profil, fps = 30, durasi = rencana ± 0,1 detik, ada stream
audio bila direncanakan; uji decode penuh (`-v error -f null -`, nol error); `blackdetect` dan `freezedetect`
(proporsi maksimal dapat dikonfigurasi, default gagal bila > 50%); `ebur128` integrated loudness dicatat
(peringatan di luar −23…−9 LUFS, bukan gagal). Hasil disimpan sebagai laporan QA berversi.

*As-built (Task 11, `app/media_sandbox/qa.py`):* QA adalah job sandbox tersendiri atas output render:
`probe` → `decode` → `qa` pada file yang sama (protokol menolak `qa` tanpa probe dan decode sebelumnya). Tiga
tahap; tahap berikutnya hanya berjalan bila tahap sebelumnya lulus, dan langkah gagal dengan kode pertama.
1. **Format.** Diukur dari probe QA sendiri dan dari header box MP4 tingkat atas yang dibaca Python.
   - Kode `QA_CONTAINER_INVALID`: bukan MP4 (`ftyp` brand `isom`), box tidak menutupi file tepat, bukan satu
     `moov` dan ada `mdat`, atau ada stream lain (data, subtitle, cover art).
   - `QA_NOT_FASTSTART`: `moov` sesudah `mdat`.
   - `QA_VIDEO_INVALID`: bukan satu stream H.264 High `yuv420p` dengan piksel persegi.
   - `QA_RESOLUTION_MISMATCH`: ukuran tidak sama dengan profil.
   - `QA_FRAME_RATE_MISMATCH`: `avg_frame_rate` atau `r_frame_rate` bukan `30/1`.
   - `QA_AUDIO_INVALID`: bukan satu stream AAC 48 kHz stereo.
2. **Durasi.** Durasi yang didekode (bukan header) harus dalam ±100 ms dari rencana (`QA_DURATION_MISMATCH`).
   Decode yang gagal membuat QA `SKIPPED`.
3. **Analisis.** Satu pass FFmpeg (`blackdetect` d=0,5 pic_th=0,98 pix_th=0,10, `freezedetect` n=0,001 d=0,5,
   `ebur128`) dengan log level `info`, dibaca dari log. Log ≥ 512 KiB, ringkasan loudness yang tidak ada atau
   ganda, dan waktu di luar rentang ditolak (`QA_ANALYSIS_FAILED`).
   - Hitam > 50% durasi → `QA_TOO_MUCH_BLACK`.
   - Freeze dinilai hanya pada waktu yang seharusnya bergerak: `max(0, beku − still_ms) / (rencana − still_ms)`
     > 50% → `QA_TOO_MUCH_FROZEN`. `still_ms` = lama foto tampil sendirian; timeline yang seluruhnya foto
     tidak pernah gagal karena freeze. Freeze yang tidak punya akhir di log berlangsung sampai akhir file.
   - Loudness di luar −23…−9 LUFS → peringatan `QA_LOUDNESS_OUT_OF_RANGE` saja. Senyap terbaca −70 LUFS.
   - Batas dapat diatur per langkah (`thresholds`).

Batas yang diketahui:
- `freezedetect` tidak bisa membedakan shot diam (kamera terkunci, pola uji) dari decoder yang macet. Fixture
  `testsrc2` terbaca 2,6 detik beku dari 5,7 detik. Verdict tetap ditinjau manusia di REVIEW.
- `blackdetect` menutup interval hitam yang masih terbuka di akhir file pada awal gambar terakhir (FIXME di
  source FFmpeg), jadi interval itu kurang satu frame.
- Laporan QA dari sandbox divalidasi model `QaReport` di sandbox. *As-built (Task 12):* worker
  memvalidasinya lagi dan menghitung ulang verdict dari ukuran-ukurannya, dari box MP4 salinannya sendiri, dan
  dari durasi hasil decode. Laporan yang tidak sesuai → `SANDBOX_RESULT_INVALID`. Derivatif yang gagal dibuat
  membuat render `FAILED`, bukan `QA_FAILED`.

## 9. Data (migrasi `0003_creative_studio`)

Semua tabel milik unit memakai `business_unit_id` + RLS + FK komposit "unit sama" seperti `0002`.
- `upload_intents` — deklarasi, kunci incoming, kedaluwarsa, status (`PENDING/COMPLETED/EXPIRED`),
  idempotency key, pembuat.
- `assets` — kind (`VIDEO/IMAGE/AUDIO/RENDER_OUTPUT`), judul, deskripsi, tag (array terbatas), status,
  `current_version_id`, hak pakai (`source`: `OWN/CLIENT_PROVIDED/LICENSED/AI_GENERATED/RENDERED`, catatan
  lisensi, `rights_status` `UNCONFIRMED/CONFIRMED/REVOKED`, `rights_decided_by/at`, catatan keputusan),
  `bound_project_id` (wajib untuk `CLIENT_PROVIDED`, dijaga CHECK constraint), `archived_at`.
- `version_inputs` — versi output → versi aset input, dengan salinan sumber dan catatan lisensi saat render.
- `asset_versions` — nomor versi, kunci storage, SHA-256, ukuran, MIME, metadata probe (JSONB tervalidasi),
  status scan (`PENDING/SCANNING/CLEAN/QUARANTINED/REJECTED`), versi engine + signature, kode alasan,
  provenance (`UPLOAD` / `RENDER` + `render_job_id`), kunci derivatif.
- `creative_projects` — judul, status (§5.2), `task_id` opsional, ronde revisi, `output_asset_id`.
- `project_assets` — aset terpilih per proyek.
- `creative_briefs` — versi immutable: tujuan, audiens, 1–5 pesan kunci (`text[]`), durasi target, profil,
  catatan gaya (teks berbatas), status persetujuan.
- `storyboards` — versi immutable: spesifikasi JSONB tervalidasi, hash kanonik, pembuat (user/run agent).
- `media_jobs` — kind `INGEST/RENDER/PURGE`, status, attempt, lease (pola ADR-009), referensi target,
  kode error.
- `render_jobs` — storyboard version, profil, status, output version, laporan QA (JSONB), versi tool.
  *As-built (Task 12):*
  - kolom tambahan: peminta, idempotency key + sidik request, `failure_code`, waktu mulai/selesai;
  - index unik parsial: satu render aktif per proyek;
  - role API hanya punya `SELECT, INSERT`, dan policy restrictive membatasi INSERT pada render `QUEUED` tanpa
    kolom hasil.
- `review_comments` (versi, detik, teks, penulis) dan `review_decisions` (versi, keputusan, penulis,
  step-up).
- *As-built (Task 14):* `project_reopenings` — proyek, status asal (`APPROVED`/`DELIVERED`), versi yang disetujui
  saat itu (FK komposit unit sama), ronde revisi yang dimulai, alasan (1–500 karakter), pembuka, waktu. RLS unit
  seperti tabel lain; role API hanya `SELECT, INSERT`; worker media dan agent tidak punya akses.
- `delivery_links` — versi, `secret_hash`, kedaluwarsa, maks unduhan, hitungan, `failed_attempts`,
  `locked_at`, `revoked_at`, pembuat.
- `delivery_downloads` — link, waktu, IP terpotong (/24 IPv4, /48 IPv6). Tidak ada data pribadi lain.

Role DB baru:
- `kbt_media`: hanya tabel media yang dibutuhkan + insert audit.
- `kbt_agent_worker`: tabel agent + tabel draf studio yang dibutuhkan tool.

`kbt_app` tetap untuk API. Downgrade migrasi: drop tabel dan role (objek storage tidak disentuh; runbook).

*As-built (review M1):* grant tidak bisa membatasi nilai yang ditulis INSERT. Karena itu dua policy RLS
*restrictive* (di-AND dengan policy unit) membatasi INSERT role API pada baris awal sebuah upload:
- `assets`: bukan `RENDER_OUTPUT`, status `PROCESSING`, tanpa `current_version_id`, hak pakai `UNCONFIRMED` tanpa
  pemutus;
- `asset_versions`: provenance `UPLOAD`, status `SCANNING`, dan setiap kolom yang ditemukan media worker masih
  kosong (kunci storage, probe, durasi, alasan, scanner, `processed_at`).

Role API juga tidak punya UPDATE pada kolom-kolom itu. Jadi bug di API tidak bisa membuat versi yang tampak bersih,
aset yang menampilkan versi, atau hak pakai yang sudah diputuskan; hanya media worker yang menulis keadaan itu. Role
worker tidak terkena policy ini. Penjagaan ini ada di database, jadi tetap berlaku walaupun API dikuasai
penyerang. Namun API seperti itu tetap bisa menandatangani URL untuk file mana pun di `kbt-media`, karena API
memegang kunci tanda tangan storage.

*As-built (Task 10):* `kbt_agent_worker` mendapat:
- `SELECT` pada `creative_projects` dan `project_assets`;
- `SELECT` per kolom pada `assets`/`asset_versions` (tanpa kunci storage, SHA-256, atau probe);
- `INSERT` pada `creative_briefs` dan `storyboards`;
- `UPDATE (status, updated_at, version)` pada `creative_projects`.

Policy *restrictive* `creative_projects_agent_drafts_only` menahan `UPDATE` dan kunci baris role itu pada
proyek berstatus `DRAFT`…`REVIEW` selain `GENERATING`, sebelum dan sesudah perubahan; proyek lain tidak
terjangkau kunci barisnya. Karena tidak punya `UPDATE` pada aset, worker tidak bisa mengunci baris aset
(`FOR SHARE`). Akibatnya ada di §19 #18.

*As-built (review M2):* policy itu saja masih membiarkan worker agent memindahkan status ke mana pun di
antara status-status itu, dan grant INSERT tidak membatasi nilai yang ditulis. Kini penjagaannya ada di database:
- Trigger `trg_creative_projects_guard` (`app.guard_project_update()`, `BEFORE UPDATE`) membatasi perpindahan
  status per role. Worker agent hanya boleh `BRIEF_APPROVED → PLANNED` (storyboard pertama). Worker media
  (`UPDATE (status, output_asset_id, updated_at, version)`) hanya boleh `EDITING → QA`, `QA → REVIEW`, dan
  `QA → EDITING`. Perpindahan lain ditolak dengan `insufficient_privilege`; role API tidak dibatasi trigger
  ini (aturannya ada di service, §5.2).
- *Migration `0004`:* worker media kini boleh masuk `REVIEW` dari `QA` **atau** `EDITING`, tetapi hanya bila
  versi terkini aset output proyek ada dan belum diputuskan. Jadi worker tidak pernah bisa menyodorkan lagi
  versi yang sudah diputuskan ke reviewer. Untuk membacanya, role media mendapat `SELECT (id,
  business_unit_id, version_id)` pada `review_decisions` (RLS tetap berlaku). Role ini tidak bisa membaca isi
  keputusan, alasannya, atau siapa yang memutuskan.
- Trigger yang sama membuat proyek menamai `output_asset_id` sekali saja, dan hanya ke aset `RENDER_OUTPUT`.
- Policy INSERT *restrictive*: role API hanya menyisipkan brief dan storyboard orang (tanpa
  `created_by_run_id`; brief berstatus `DRAFT`, belum disetujui). Worker agent hanya menyisipkan draf sebuah run
  (dengan `created_by_run_id`; brief belum disetujui), dan hanya ke proyek yang terbuka: brief ke proyek
  `DRAFT`…`REVIEW`, storyboard ke proyek `BRIEF_APPROVED`…`REVIEW`, keduanya selain `GENERATING`.

Jadi bug atau pernyataan palsu di worker agent tidak bisa menyetujui brief, memindahkan proyek selain
merencanakannya, menulis atas nama orang, atau menulis ke proyek berstatus `GENERATING`, `APPROVED`, atau
`DELIVERED`. Bug di worker media tidak bisa menyetujui atau mengirim proyek, atau mengarahkan proyek ke aset
output lain.

## 10. Permission dan role (perubahan kebijakan — disetujui bersama dokumen ini)

| Permission (scope unit) | Untuk | Owner | Admin¹ | Creative Op | Stock Op | Marketing Op | Viewer/Auditor |
|---|---|---|---|---|---|---|---|
| `assets.read` | lihat/preview aset | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `assets.upload` | upload, edit metadata | ✓ | ✓ | ✓ | ✓ | — | — |
| `assets.archive` | arsip aset | ✓ | ✓ | ✓ | ✓ | — | — |
| `assets.download_original` | unduh file asli upload (diaudit, rate limit) | ✓ | ✓ | ✓ | ✓ | — | — |
| `creative.read` | lihat proyek, brief, storyboard, render; putar dan unduh hasil render (diaudit) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `creative.edit` | buat/edit proyek, brief, storyboard; minta render; komentar | ✓ | ✓ | ✓ | ✓ | — | — |
| `creative.approve` | setujui brief dan versi final (+ step-up); buka kembali proyek; konfirmasi/cabut hak pakai aset | ✓ | ✓ | — | — | — | — |
| `deliveries.manage` | buat/cabut link delivery (+ step-up) | ✓ | ✓ | — | — | — | — |

¹ Administrator otomatis mendapat semua permission kecuali `roles.assign_privileged` (pola Phase 0).

Sumber kebenaran: `policy.py` → `sync-rbac`; matrix test diperbarui.

## 11. Agent

**Tool baru** di `tools.py`, di-grant ke `orchestrator`:

| Tool | Risiko | Permission | Efek |
|---|---|---|---|
| `draft_creative_brief` | LOW | `creative.edit` | membuat versi brief berstatus draf |
| `draft_storyboard` | LOW | `creative.edit` + `assets.read`² | membuat versi storyboard draf; divalidasi dengan aturan §7 |

- Keduanya hanya berlaku bila task run terhubung ke proyek kreatif. Proyek ditentukan server dari task,
  **bukan oleh model**. Keduanya tidak memerlukan approval (aturan B): hasilnya draf yang tetap harus
  disetujui manusia sebelum render atau delivery.
- **Katalog aset proyek** (≤ 50 aset `CLEAN` terpilih) dikirim ke model sebagai blok data berlabel tak
  tepercaya, bersama brief. Isinya: id, jenis, judul (dibatasi, karakter tak terlihat dibuang), durasi,
  dimensi, dan tidak ada yang lain. Model tidak pernah melihat isi media.
- Tool render, review, dan delivery **tidak** tersedia untuk agent di Phase 2.
- ADR-008 tetap berlaku (tanpa loop observasi). Addendum menjelaskan alasannya.

² Sama dengan API storyboard (Task 9): jawabannya menjelaskan aset terpilih. Dengan role bawaan (§10),
setiap pemegang `creative.edit` juga memegang `assets.read`.

*As-built (Task 10; rinciannya di IMPLEMENTATION_PLAN Task 10):*
- **Yang ditawarkan ke model.** Model hanya ditawari tool agent yang izinnya dipegang peminta di unit run dan
  yang prasyaratnya dipenuhi snapshot run (tool kreatif butuh proyek). Panduan proyek video di system prompt
  hanya ada bersama tool kreatif. Ini tidak mengubah otorisasi: planner dan executor tetap memeriksa setiap
  usulan. Audit `agent.model.call` mencatat tool yang ditawarkan dan fingerprint prompt yang dikirim.
- **Yang ditunjukkan ke model.** Proyek hanya bila peminta punya `creative.read` di unit task. Katalog hanya
  bila juga punya `assets.read`. Isinya versi terkini aset terpilih yang bisa dipakai storyboard saat itu:
  siap dan `CLEAN`, tidak diarsipkan, dan bukan materi klien milik proyek lain.
- **Kapan draf boleh ditulis.** Hanya saat status proyek `DRAFT`…`REVIEW`, dijaga di kode dan di database
  (§9). Brief draf tetap `DRAFT` sampai disetujui manusia. Storyboard pertama memindahkan proyek
  `BRIEF_APPROVED → PLANNED`, sama dengan API.
- **Budget.** Prompt dan katalog membuat reservasi terburuk run kreatif ±US$0,56–0,91 per panggilan
  (±US$1,72 bila semua teks maksimum dengan karakter 4-byte). Dengan budget run bawaan $1, run kreatif
  hanya mendapat satu panggilan model. Menaikkan `AGENT_RUN_BUDGET_USD` adalah keputusan Owner
  (runbook AGENT_OPERATIONS §5, §10).

## 12. API (`/api/v1`, semua butuh sesi + CSRF untuk perintah, kecuali yang ditandai publik)
- `assets`: daftar/detail, `upload-intents` (+ `complete`), metadata, `archive`, `preview-url`,
  `rights` (konfirmasi/cabut), `original-url` (unduh file asli).
- `creative-projects`: CRUD, pilih aset, `briefs` (+ `approve`), `storyboards`, `renders` (daftar/detail/
  minta), `versions` (+ `media-url` play/download, daftar input dan status hak pakai), `comments`,
  `decisions`, `reopen`, `deliveries` (buat/daftar/cabut).
  *As-built (Task 12):*
  - `GET/POST …/{id}/renders`, `GET …/{id}/renders/{render_id}`;
  - `GET …/{id}/versions`, `GET …/{id}/versions/{version_id}`;
  - `POST …/{id}/versions/{version_id}/media-url`.
- **Publik:** `POST /deliveries/{id}/redeem` (masuk `PUBLIC_ROUTES`, rate limit Redis, gagal-tertutup bila
  Redis tak tersedia).
- *As-built (Task 15):* `POST/GET /creative-projects/{id}/deliveries`,
  `DELETE /creative-projects/{id}/deliveries/{link_id}`, dan publik `POST /deliveries/{link_id}/redeem`
  (rinciannya di §5.4).
- `api/openapi.v1.json` diperbarui; route inventory test diperbarui.

## 13. Frontend
- **Halaman baru:**
  - `/assets`: library, upload dengan progres, status scan, preview, status dan konfirmasi hak pakai, unduh
    file asli (hanya bila berwenang).
  - `/studio`: daftar proyek.
  - `/studio/[id]`: tab Brief, Aset, Storyboard (daftar adegan dengan pemilih aset), Render & QA,
    Versi & Review (pemutar file hasil render, checklist hak pakai input, komentar bercap waktu, keputusan),
    Delivery.
  - `/d/[id]`: halaman unduh publik tanpa sesi.
- **Navigasi:** "Creative Studio" dan "Asset Library" dihidupkan.
- **Teks tak tepercaya** (judul, brief, komentar, teks overlay, alasan) lewat `safeText.ts`.
- **Pemutar video:** `<video>` dari URL bertanda tangan. CSP diperbarui untuk `media-src`/`img-src` ke origin
  sendiri saja.
- *As-built (Task 13; rinciannya di IMPLEMENTATION_PLAN Task 13):*
  - Setelah M2, tab kelima bernama "Versi": pemutar, unduh MP4, input dengan status hak pakainya, dan laporan
    QA. Komentar bercap waktu dan keputusan review menyusul di Task 14, tab Delivery di Task 15.
  - Pemutar meminta URL baru saat `error` atau saat URL hampir kedaluwarsa, lalu melanjutkan di posisi yang sama.
    Penyegaran dibatasi sekali per 60 detik.
  - *As-built (review M2):* respons URL bertanda tangan kini membawa `expires_in_seconds`. Pemutar menghitung
    masa berlaku dari saat ia meminta URL, dengan jam browser sendiri, sehingga jam perangkat yang berbeda dari
    server tidak membuatnya memperbarui URL terus-menerus atau terlambat. URL yang hampir habis juga diperbarui
    sebelum seek dan saat pemutar menunggu data, bukan hanya saat play. Kegagalan URL yang sedang diganti
    diabaikan.
- *As-built (Task 16), review:*
  - Tab kelima kini bernama "Versi & Review". Proyek `REVIEW` terbuka di tab ini; proyek `APPROVED` dan
    `DELIVERED` terbuka di tab Delivery. Tab yang dipilih disimpan di `?tab=`, sehingga kembali dari step-up MFA
    (`return_to` = path + query) mendarat di tab yang sama.
  - Komentar tampil terlama dulu. Momen komentar adalah tombol ("Lihat momen 0:02,50") yang memuat versi bila
    perlu, lalu menghentikan pemutar di momen itu. Formulir komentar ("Tandai momen pemutar") mengambil posisi
    pemutar saat itu; tanpa momen, komentar berlaku untuk seluruh versi.
  - Tombol keputusan hanya tampil untuk `creative.approve`, pada versi terbaru proyek `REVIEW` yang belum
    diputuskan. Dialog persetujuan menyebut jumlah link aktif ke versi lain yang akan dicabut
    (`active_links_to_supersede`) dan bahwa step-up MFA mungkin diminta. Riwayat keputusan dan riwayat buka
    kembali tampil di bawah daftar versi.
  - Checklist hak pakai ("2 dari 3 input terkonfirmasi hak pakainya") memakai aturan API: input yang sudah
    diarsipkan tetapi `CONFIRMED` tetap dihitung terkonfirmasi. Input yang belum terkonfirmasi menautkan ke
    halaman asetnya, tempat pemegang `creative.approve` memutuskan.
  - "Buka kembali untuk revisi…" (proyek `APPROVED`/`DELIVERED`, `creative.approve`) meminta alasan dan
    menjelaskan bahwa link ke versi yang disetujui tetap berlaku sampai versi lain disetujui.
- *As-built (Task 16), delivery:*
  - Tab Delivery menampilkan versi yang disetujui dan checklist hak pakainya. Tombol "Buat link delivery"
    dinonaktifkan selama ada input yang belum `CONFIRMED`; API tetap memutuskan (409 `RIGHTS_NOT_CONFIRMED`).
  - Formulir: label opsional, masa berlaku 24 jam, 3 hari (default), 7, 14, atau 30 hari, dan maksimal unduhan
    1–20 (default 5).
  - URL link tampil **sekali**, di kotak baca-saja dengan tombol "Salin". Setelah "Selesai", URL tidak ada lagi
    di halaman, dan daftar link memang tidak pernah memuatnya.
  - Daftar link menampilkan status, hitungan unduhan, percobaan gagal, pembuat, dan siapa yang mencabut beserta
    alasannya. "Cabut…" (`deliveries.manage`, hanya link aktif) meminta konfirmasi di baris itu.
- *As-built (Task 16), halaman publik `/d/[id]`:*
  - Halaman hanya dirender di browser. Ia membaca rahasia dari fragment satu kali, menyimpannya di memori,
    lalu langsung menghapus fragment dari address bar (`history.replaceState`).
  - **Tidak ada redeem otomatis.** Klien menekan "Unduh video", sehingga membuka atau mempratinjau link tidak
    memakai jatah unduhan.
  - Redeem memakai `POST` dengan `credentials: "omit"` dan `cache: "no-store"`; rahasia hanya ada di body.
    URL unduhan hanya diikuti bila origin-nya sama dengan halaman.
  - "Unduh lagi" memakai ulang URL unduhan selama masih berlaku (masa berlaku dari server dikurangi 15 detik,
    dihitung dengan jam browser), jadi tidak memakai jatah lagi. Sesudah itu, "Unduh lagi" me-redeem lagi.
  - Pesan kegagalan: 404 → link tidak dapat dipakai (sama untuk semua sebab); 429 → coba lagi setelah
    `Retry-After`; 403 → pemeriksaan keamanan (CSRF) menolak; 5xx dan jawaban yang bentuknya salah → layanan
    tidak tersedia; kegagalan jaringan → periksa koneksi.
  - Metadata halaman: `noindex`, `referrer: no-referrer`.

## 14. Audit
- **Event baru:**
  - asset: `upload_intent.created`, `upload.completed`, `scan.clean`, `scan.quarantined`, `ingest.rejected`,
    `archived`, `metadata.updated`, `rights_confirmed`, `rights_revoked`, `rights_reset` (as-built Task 6:
    `license_note` berubah setelah hak pakai dikonfirmasi; hak pakai yang dicabut tidak di-reset),
    `media_url_issued` (resolusi penuh: hasil render dan file asli);
  - creative: `project.created`, `project.updated` (as-built Task 8: judul atau deskripsi berubah; yang dicatat
    hanya nama field dan versi baru), `project.reopened`, `brief.approved`, `storyboard.created` (as-built Task 9: id,
    versi, hash, jumlah adegan, durasi, status; tanpa teks overlay),
    `render.requested`, `render.succeeded`, `render.failed` (as-built Task 12: `succeeded`/`failed` ditulis
    worker dengan aktor `SYSTEM`; metadata berisi id render, storyboard, dan versi, ukuran, durasi, jumlah
    input, kode kegagalan QA, dan status proyek sebelum/sesudah; tanpa teks overlay atau kunci storage),
    `review.comment`, `review.decided`;
  - *as-built (Task 14):*
    - `creative.review.comment`: id komentar, versi (id dan nomor), detik.
    - `creative.review.decided`: keputusan dan id-nya, versi (id dan nomor), ronde revisi versi itu, status
      sebelum/sesudah, `step_up`, jumlah link yang dicabut.
    - `creative.project.reopened`: id pembukaan, status sebelum/sesudah, ronde revisi baru, versi yang disetujui.
    - Teks komentar, catatan keputusan, dan alasan pembukaan tidak pernah masuk metadata audit; teks itu ada di
      tabelnya masing-masing.
    - Penolakan izin dicatat dengan aksi `creative.review.comment`, `creative.review.decide`, dan
      `creative.project.reopen`. Step-up yang kurang tidak diaudit (sama seperti Phase 1), hanya di-log.
  - delivery: `link.created`, `link.revoked` (alasan manual/`SUPERSEDED`), `link.redeemed`,
    `link.redeem_denied` (via `record_independent`), `link.locked`;
    - *as-built (Task 14):* `delivery.link.revoked` karena `SUPERSEDED` ditulis per link, dengan alasan, id
      proyek, versi link, dan versi yang disetujui;
    - *as-built (Task 15):*
      - `delivery.link.created`: id proyek, versi (id dan nomor), `expires_at`, `max_downloads`, status
        proyek sebelum/sesudah. Label, rahasia, dan URL tidak pernah masuk.
      - `delivery.link.revoked` (`MANUAL`): alasan, id proyek, versi link.
      - `delivery.link.redeemed` (aktor `ANONYMOUS`): id proyek, versi, `download_count`, `max_downloads`.
      - `delivery.link.redeem_denied` (`ANONYMOUS`, `DENIED`, lewat `record_independent`). `reason_code` salah
        satu dari `locked`, `wrong_secret`, `revoked`, `used_up`, `expired`, `superseded`, `not_ready`,
        `rights_not_confirmed`, dengan unit link itu.
      - *As-built (perbaikan review M3):* redeem untuk id yang tidak dikenal **hanya di-log**
        (`delivery_redeem_refused`, `reason=unknown_link`), tidak diaudit, sama seperti callback login palsu di
        Phase 0. Siapa pun bisa mengirim id acak, dan satu entri audit per percobaan akan membanjiri rantai audit
        yang ditulis berurutan. Penolakan untuk link yang ada tetap diaudit; jumlahnya dibatasi rate limit dan
        penguncian link.
      - `delivery.link.locked` (`ANONYMOUS`): id proyek, `failed_attempts`.
      - Penolakan izin dicatat dengan aksi `delivery.link.create` dan `delivery.link.revoke`.
      - Privasi: seperti semua event audit, event redeem menyimpan IP klien lengkap (`client_ip`), sedangkan
        `delivery_downloads` hanya menyimpan /24 atau /48. Keputusan masa simpan dan pseudonimisasi
        `client_ip` masih terbuka (ADR-005) dan berlaku untuk semua event, bukan hanya delivery.
  - `media.purged`.
- **Aturan:** semua event ditulis dalam transaksi yang sama dengan perubahannya. Rahasia link dan URL
  bertanda tangan tidak pernah masuk metadata audit.

## 15. Retensi (§14 #10 — default, dapat dikonfigurasi, dicatat di ADR)
- Upload intent yang tak diselesaikan dan objek di incoming: dihapus setelah 24 jam.
  - *As-built:*
    - Ingest menghapus objek incoming begitu selesai, dan purge menghapus objek milik intent yang baru
      kedaluwarsa saat itu juga. Keduanya best effort dan tidak menandai intent.
    - URL PUT tetap berlaku sampai TTL-nya habis (maks. 300 detik), dan PUT yang dimulai tepat waktu boleh
      selesai belakangan. Karena itu objek bisa muncul lagi setelah ingest atau setelah intent kedaluwarsa.
    - Pass final purge menghapusnya lagi dan baru menandai intent (`incoming_purged_at`). Pass ini berjalan
      `media_incoming_retention_hours` (24 jam) setelah intent kedaluwarsa, atau setelah complete bila versinya
      tidak lagi `SCANNING`. URL hanya diterbitkan selama intent `PENDING`, jadi pass final mencakup setiap PUT
      yang selesai dalam kurang lebih sehari.
  - *Risiko sisa:*
    - PUT yang sengaja ditahan terbuka lebih dari sehari masih bisa meninggalkan objek. Pelakunya harus
      pengguna terautentikasi yang memegang URL upload. Edge hanya membatasi jeda antar-read
      (`client_body_timeout`), dan VersityGW tidak punya batas durasi request maupun lifecycle rule.
    - Objek itu privat, tidak pernah dibaca, dan tidak pernah ditandatangani untuk diunduh. Dampaknya hanya
      ruang storage (dibatasi ukuran yang dideklarasikan) dan pelanggaran janji retensi.
    - **[PRODUKSI]** Pasang lifecycle rule di bucket `kbt-incoming` (mis. hapus objek berumur lebih dari 2 hari)
      bila object storage produksi mendukungnya. Alternatifnya, rekonsiliasi berbasis listing. Ini butuh izin
      baru `s3:ListBucket` untuk akun `media`, jadi belum dibuat.
- Objek karantina: dihapus setelah 30 hari. Catatan audit tetap disimpan.
- Objek `kbt-media` milik versi yang berakhir REJECTED atau QUARANTINED: dihapus saat keputusan itu dibuat
  (best effort, §5.1).
- Workspace sandbox dihapus di akhir setiap job. Saat start, sisa workspace lama dibersihkan.
- Aset bersih dan hasil render disimpan sampai diarsip. Aset yang diarsip **tidak** dihapus otomatis di
  Phase 2.
- Log unduhan delivery disimpan 1 tahun (purge berkala).

## 16. ADR yang ditulis bersama implementasi
- ADR-012: object storage, upload intent, dan bucket. Keputusan §14 #4 untuk lokal; produksi tetap
  S3-compatible.
- ADR-013: isolasi media (dispatcher, sandbox, clamd) dan role DB worker.
- ADR-014: render FFmpeg dari timeline bertipe. Keputusan §14 #6 untuk Phase 2; generasi AI kelak masuk
  lewat ingest.
- ADR-015: delivery link dan retensi (§14 #10).
- Addendum ADR-008: tinjauan awal Phase 2, dan tool yang ditawarkan per run (§11 as-built).
- Addendum ADR-011: reservasi run kreatif dan budget run (§11 as-built, §19 #18).

## 17. Pengujian
- **Unit:**
  - validator deklarasi dan magic bytes;
  - batas probe;
  - skema storyboard dan aturan bisnis;
  - argv/filtergraph builder (+ property test §7);
  - token delivery (hash, perbandingan waktu-konstan);
  - transisi status proyek;
  - validator `result.json`.
- **Integrasi** (PostgreSQL, Redis, VersityGW, clamd, dan image sandbox yang sungguhan):
  - alur ingest lengkap;
  - EICAR → karantina (string EICAR dirakit saat runtime, tidak disimpan utuh di repo);
  - render dan QA nyata dari klip uji yang dibuat FFmpeg saat setup;
  - delivery: redeem, kedaluwarsa, batas, cabut, kunci, rate limit, pencabutan otomatis `SUPERSEDED`;
  - hak pakai: delivery ditolak bila satu input `UNCONFIRMED`; redeem ditolak setelah hak pakai input
    dicabut; aset `CLIENT_PROVIDED` ditolak di proyek lain (seleksi, storyboard, render); konfirmasi hak
    pakai ditolak tanpa `creative.approve`;
  - unduhan resolusi penuh: hasil render diizinkan untuk `creative.read`; file asli ditolak untuk
    Marketing Op/Viewer, diizinkan untuk Creative Op; aset belum `CLEAN` ditolak; rate limit; audit
    `media_url_issued` tercatat;
  - RLS dan isolasi unit (allowed dan denied) untuk setiap tabel baru;
  - grant role DB (`kbt_media`, `kbt_agent_worker` ditolak di luar grant-nya).
- **Adversarial:**
  - polyglot (JPEG+HTML), MIME/ekstensi palsu, ukuran aktual ≠ deklarasi;
  - playlist HLS/`concat` yang disamarkan sebagai MP4;
  - dimensi/piksel raksasa;
  - URL bertanda tangan diubah atau kedaluwarsa;
  - storyboard yang menunjuk aset unit lain, aset `QUARANTINED`, atau aset yang tidak dipilih;
  - teks overlay dengan metakarakter filtergraph/bidi;
  - output tool agent yang bermusuhan (di `test_agent_adversarial.py`);
  - `result.json` sandbox yang dipalsukan.
- **Isolasi sandbox:** dari dalam sandbox, koneksi jaringan gagal, `/run/secrets` tidak ada, dan rootfs
  read-only.
- **E2E (Playwright):** upload 2 klip + musik → brief → approve → storyboard → render → QA lulus → review
  approve (step-up) → link delivery ditolak karena hak pakai belum dikonfirmasi → konfirmasi hak pakai →
  link delivery → unduh di konteks tanpa sesi → cabut → link ditolak.
  *As-built (Task 13):* bagian M2 (sampai QA lulus, REVIEW, dan video diputar) ada di
  `frontend/e2e/phase2-studio.spec.ts`. Bagian review dan delivery menyusul di M3.
  *As-built (Task 16):* skenario M3 menyusul di spesifikasi yang sama.
  - Operator berkomentar di satu momen dan untuk seluruh video. API menolak keputusan dan pembuatan link
    darinya (403).
  - Owner membuka momen itu (pemutar berhenti di sana), lalu menyetujui v1 dengan catatan.
  - Tab Delivery memblokir pembuatan link (API: 409) sampai Owner mengonfirmasi hak pakai keempat input di
    halaman asetnya. Owner lalu membuat link (3 unduhan); URL-nya hanya tampil sekali dan tidak ada di daftar
    maupun di jawaban API daftar.
  - Konteks browser tanpa sesi membuka link. Fragment hilang dari address bar sebelum klik, rahasia hanya ada
    di body redeem, dan file yang terunduh adalah MP4 dengan nama dari API, tanpa pelanggaran CSP.
  - Browser yang sedang masuk sebagai Owner juga bisa memakai link itu (cookie tidak ikut, jadi tanpa token
    CSRF). Owner mencabut link di tab Delivery, dan konteks baru mendapat "Link ini tidak dapat dipakai" (404).
  - Unit lain mendapat 404 untuk proyek, versi, link, dan keputusannya.

## 18. Milestone (satu PR draft, commit bertahap; setiap milestone lulus `make check` + E2E)
1. **M1 Storage & Asset Library:** storage, bucket, edge, upload intent, media-worker + clamd + sandbox,
   ingest, derivatif, library UI, hak pakai aset (status, konfirmasi, ikatan `CLIENT_PROVIDED`), unduhan
   file asli, role DB, purge.
2. **M2 Creative Studio:** proyek, brief, storyboard (UI + tool agent), render, QA, versi + `version_inputs`,
   pemutaran/unduhan hasil render.
3. **M3 Review & Delivery:** komentar, keputusan, buka kembali, delivery link + halaman publik dengan
   pemeriksaan hak pakai, dokumentasi, threat model Phase 2, laporan validasi.

## 19. Keputusan yang diambil pembangun (dapat dikoreksi)
1. **VersityGW** di lokal/CI (MinIO tidak tersedia di sini) [Pasti]. Penyedia produksi tetap terbuka.
2. **Dua container media** (dispatcher + sandbox tanpa jaringan), bukan satu worker.
3. **Fitur render minimum:**
   - klip yang dipotong (trim);
   - foto dengan durasi tertentu (`FIT`/`FILL`);
   - transisi potong atau crossfade;
   - teks overlay per adegan;
   - satu musik latar dengan volume dan fade;
   - audio klip opsional.

   Tanpa subtitle dari file, logo/watermark, efek Ken Burns, atau multi-track.
4. **Batas upload** 2 GiB / 10 menit / 4K / 60 fps; durasi output ≤ 3 menit.
5. **Final approval dan delivery** hanya oleh Owner/Administrator, dengan step-up MFA. **Konfirmasi hak
   pakai** juga hanya oleh mereka, tetapi tanpa step-up. Alasannya, konfirmasi tidak mengeluarkan data apa
   pun; pembuatan link delivery yang memakainya tetap butuh step-up.
6. **Link delivery:** default 72 jam, 5 unduhan, maksimal 30 hari; rahasia di fragment URL.
7. **Agent hanya menyusun draf** brief/storyboard; render, review, dan delivery hanya oleh manusia.
8. **Ingest dan render:** retry hanya untuk kegagalan transien (sandbox/clamd/storage tak terjangkau),
   maksimal 3 kali. Kegagalan validasi tidak di-retry.
9. **Preview** tanpa watermark. Hanya versi yang disetujui yang bisa dikirim.
10. **Agent worker** mendapat role DB sendiri sekarang, menutup temuan THREAT_MODEL_PHASE1 §6.
11. **Revisi setelah delivery** memakai "buka kembali" proyek yang sama (§5.2), bukan proyek baru.
12. **Menyetujui versi baru** mencabut otomatis link ke versi lama; satu proyek boleh punya hingga 10 link
    aktif untuk versi yang disetujui (§5.4).
13. **Target Phase 2** adalah Docker Compose. Sifat isolasi menjadi kontrak untuk produksi, sedangkan
    pemetaannya mengikuti keputusan hosting (§4).
14. **Satu sandbox, satu job pada satu waktu**; total input per render dibatasi 8 GiB (§4).
15. **Tanpa salinan kerja 1080p**: render membaca file asli, dan ingest mendekode penuh setiap video (§6.2).
16. **Timeout klaim sandbox tetap memakai satu percobaan** (review M1). Sandbox kini melepas job yang
    ditinggalkan dalam sekitar satu detik (§4), jadi timeout dengan heartbeat segar berarti sandbox memang
    rusak. Requeue tanpa memakai percobaan tidak dibuat. Akibatnya, sandbox yang rusak menolak upload setelah
    tiga percobaan, bukan menahannya tanpa batas.
17. **Aturan storyboard tambahan** (Task 9), di luar §7:
    - `transition` adalah cara adegan menyambung dari adegan sebelumnya, jadi adegan pertama harus `CUT`;
    - setiap adegan minimal 0,5 detik, dan crossfade masuk + keluar sebuah adegan lebih pendek dari adegan itu;
    - fade musik muat di bagian musik yang benar-benar diputar;
    - total ukuran input (setiap versi dihitung sekali) ≤ batas render 8 GiB sudah diperiksa saat storyboard
      ditulis, bukan baru saat render;
    - angka detik dan volume dibulatkan ke 0,01 (setengah ke atas);
    - storyboard baru boleh ditulis dari `BRIEF_APPROVED` sampai `REVIEW`; hanya versi pertama yang mengubah
      status (→ `PLANNED`).

    Hak pakai tidak diperiksa saat menyusun storyboard (§5.5).
18. **Tool agent kreatif** (Task 10):
    - `draft_storyboard` juga butuh `assets.read`, sama dengan API (§11 ²).
    - Model hanya ditawari tool yang izinnya dipegang peminta dan yang prasyaratnya terpenuhi. Panduan prompt
      mengikuti tool itu. Ini mempersempit yang dilihat model dan tidak mengotorisasi apa pun. Tanpa ini,
      setiap run membawa skema tool kreatif, dan run biasa kehilangan ruang retry dalam budget run $1.
    - Draf agent tidak mengunci aset (worker tidak boleh mengubah aset, dan kunci baris butuh `UPDATE`).
      Aset yang diarsipkan bersamaan bisa masuk draf, jadi **permintaan render (Task 12) memeriksa katalog
      lagi**.
    - Budget run bawaan tidak diubah. Run kreatif mendapat satu panggilan model tanpa retry. Menaikkannya
      keputusan Owner (rekomendasi `AGENT_RUN_BUDGET_USD=2.00` bila dipakai rutin).
19. **Render bersegmen** (Task 11). Rencana awalnya satu proses FFmpeg dengan `concat` dan `acrossfade`;
    yang dibangun berbeda:
    - **Satu proses per segmen.** Segmen adalah satu adegan sendirian atau crossfade dua adegan, jadi satu
      proses membaca paling banyak dua input adegan. Alasannya terukur di sandbox: proses yang membaca sepuluh
      input tidak bisa lagi memulai thread-nya dalam batas 64 proses, dan memorinya tumbuh dengan setiap input.
    - **Penyambungan oleh sandbox.** Setiap segmen menulis H.264 mentah dan PCM s16le ke `work/`. Parameter
      encode semua segmen identik dan tanpa B-frame. Sandbox menyambung file-file itu sendiri, tanpa demuxer
      `concat` dan tanpa daftar file. Satu proses terakhir menyalin video ke MP4, meng-encode AAC (dengan
      musik di bawahnya), dan menaruh index di depan.
    - **Setiap segmen dicek terhadap rencana:** jumlah frame (laporan `-progress`) dan ukuran PCM tepat.
    - **Mux membaca H.264 mentah dengan `-framerate 30 -r 30`.** Tanpa `-r`, FFmpeg memperkirakan timestamp
      dalam mikrodetik. Trek MP4 lalu kehilangan satu tick setelah ±3 detik: `avg_frame_rate` menjadi
      2626560/87551 dan QA gagal `QA_FRAME_RATE_MISMATCH`.
    - **Crossfade audio memakai `afade` + `amix`**, bukan `acrossfade`. `acrossfade` membaca seluruh sumber
      pertama lebih dulu, dan FFmpeg menahan gambarnya di memori: ±2 GB untuk 9 detik 4K (terukur).
    - **Seek dijangkar 30 frame** sebelum frame pertama yang dibutuhkan, lalu dipotong di grid. Frame sumber
      jatuh di tempat yang sama seperti bila adegan dibaca dari awal.
    - **Waktu terukur** (sandbox 2 CPU, 4 GB):

      | Timeline | Waktu render |
      |---|---|
      | fixture 5,7 detik: 4 adegan, 2 crossfade, teks, musik | 4,3–4,5 detik |
      | 4 detik dari dua sumber 4K30 H.264, crossfade 2 detik | 5,6 detik |
      | sama, sumber 4K60 HEVC 10-bit, ke vertikal | 10,5 detik (±2,6× durasi) |

      Kasus terakhir yang paling lambat: render 180 detik dari sumber seperti itu butuh ±8 menit. Task 12
      memilih `timeout_s` dari durasi timeline. *As-built:* `min(7200, max(120, 60 + 5·s))`, dengan `s` durasi
      timeline dalam detik dibulatkan ke atas. Hasilnya 960 detik untuk 180 detik, dua kali kasus terlambat di
      atas.
20. **QA sebagai job tersendiri** (Task 11, §8 as-built). Rencana awalnya `qa` + thumbnail + preview dalam
    satu langkah. Yang dibangun: `probe` → `decode` → `qa` atas file render, dan `derivatives` bisa
    ditambahkan sebagai langkah keempat. `still_ms` dihitung dispatcher (Task 12): lama setiap foto tampil
    sendirian, yaitu bagian adegan foto di luar crossfade-nya.

## 20. Pertanyaan pemilik produk yang sudah dijawab
Pemeriksaan desain oleh pembaca independen menghasilkan dua pertanyaan kebijakan. Pada 2026-12-12 pemilik
produk menjawab "ikut rekomendasi" untuk keduanya. Jawabannya sudah dimasukkan ke dokumen:
1. **Hak pakai aset:** delivery diblokir sampai setiap input dikonfirmasi; aset `CLIENT_PROVIDED` terikat
   ke proyeknya; storyboard tidak diblokir (§5.5, §9, §10).
2. **Unduhan resolusi penuh:** hasil render untuk semua pemegang `creative.read`; file asli lewat
   `assets.download_original`; diaudit, dengan rate limit, tanpa unduhan massal (§5.6, §10).

## 21. Perbedaan as-built (ringkasan)
Rincian ada di catatan *as-built* di setiap bagian dan di IMPLEMENTATION_PLAN. Yang mengubah rancangan yang
disetujui, bukan hanya mengisi detailnya:

1. **Render bersegmen** (§19 #19, ADR-014): satu proses FFmpeg per segmen, disambung sendiri oleh sandbox, bukan
   satu proses untuk seluruh timeline. Alasannya terukur (batas proses dan memori sandbox).
2. **QA adalah job sandbox tersendiri** (§19 #20, §8): `probe` → `decode` → `qa` atas file hasil render, dan
   worker menghitung ulang verdict dari ukuran-ukurannya sendiri.
3. **Izin storage bertambah** (§4): akun `media` boleh `DeleteObject` di `kbt-quarantine` (retensi) dan di
   `kbt-media` (sisa percobaan yang hasilnya tidak tercatat). Edge tidak menulis error log untuk route media dan
   callback OIDC, karena error log nginx memuat query string.
4. **Pemulihan ingest** (§5.1): job INGEST yang mati langsung menolak versinya, dan reclaim berkala menolak versi
   yang tertahan di `SCANNING`. Tidak ada upload yang tertahan selamanya.
5. **Penjaga di database, bukan hanya di service** (§9): policy RLS *restrictive* untuk INSERT (review M1) dan
   trigger `trg_creative_projects_guard` yang membatasi perpindahan status per role worker (review M2).
6. **Agent tetap satu panggilan model per run** (addendum ADR-008), dengan daftar tool yang ditawarkan per run.
   Reservasi run kreatif lebih besar (±US$0,56–0,91 per panggilan) karena prompt-nya membawa brief dan katalog
   aset. Budget run bawaan tetap US$1,00, sehingga run kreatif hanya mendapat satu panggilan model tanpa ruang
   retry (addendum ADR-011).
7. **Review** (§5.2–5.3): alasan buka kembali disimpan di tabel `project_reopenings`, karena audit tidak memuat
   teks bebas. Ada route GET tambahan untuk riwayat keputusan dan pembukaan.
8. **Delivery** (§5.4, ADR-015):
   - rate limit per link (setting baru) di samping rate limit per IP;
   - redeem untuk id yang tidak dikenal hanya di-log, tidak diaudit (perbaikan review M3);
   - pembuatan link tanpa `Idempotency-Key`, karena rahasia hanya ditampilkan sekali;
   - domain delivery dipecah menjadi `tokens`, `service`, `links`, dan `redeem`.
9. **Halaman publik** (§13 as-built Task 16): tanpa redeem otomatis, rahasia hanya di memori, unduhan lewat klik
   `<a download>` sehingga error storage tidak memindahkan halaman, dan fokus dikelola untuk pembaca layar.
10. **Signature ClamAV hanya dari image** (§6.4). Lokal memberi peringatan bila basi; staging/produksi menolak
    ingest sampai image dinaikkan atau freshclam lewat egress proxy diaktifkan.
11. **Batas mutu yang diketahui** (ADR-014): font overlay tidak memuat huruf CJK, Arab, dan emoji, dan
    `freezedetect` bisa menggagalkan klip yang memang diam.
12. **Keputusan produk yang masih terbuka dari implementasi:**
    - membatalkan "buka kembali" yang keliru (tidak ada `EDITING → APPROVED`; kembali berarti render ulang dan
      menyetujui versi baru, yang mencabut link yang sudah dikirim);
    - kuota render per pengguna atau unit (ditunda dari review M2);
    - menolak teks overlay dengan aksara yang tidak didukung font, atau menambah font;
    - menaikkan `AGENT_RUN_BUDGET_USD` ke 2,00 bila run kreatif dipakai rutin (addendum ADR-011).
13. **Perbaikan dari review seluruh branch** (2026-12-19):
    - render yang diminta saat `REVIEW` lalu gagal mengembalikan proyek ke `REVIEW` selama versi terbarunya
      belum diputuskan. Ada transisi baru `EDITING → REVIEW` (hanya worker media, dijaga trigger) lewat migration
      `0004_review_after_failed_render` (§5.2, §9);
    - daftar link delivery memberi `blocked_reason` untuk link `ACTIVE` yang tetap ditolak redeem (§5.4).
14. **Ditunda dengan sadar dari review seluruh branch** (tanpa celah eskalasi hari ini; dicatat untuk Phase 3+):
    - hasil render (`RENDER_OUTPUT`) tampil di Asset Library bagi pemegang `assets.read`, dan judul, metadata,
      serta arsipnya bisa diubah dari sana oleh pemegang izin aset. Reviewer tidak menemukan eskalasi hak dari
      sini;
    - redeem membaca hak pakai input tanpa mengunci baris aset. Menurut reviewer hasilnya setara dengan
      transaksi berurutan: pencabutan hak pakai yang commit lebih dulu menolak redeem, sedangkan yang commit
      belakangan tidak menarik URL unduhan yang sudah diberikan;
    - beberapa invarian lintas baris hanya dijaga di service, tidak di database. Contohnya: versi yang disetujui
      adalah versi output proyek itu sendiri, dan input sebuah versi berasal dari seleksi proyek saat render;
    - aset yang diarsipkan tetap dihitung `CONFIRMED` untuk delivery bila hak pakainya sudah dikonfirmasi;
    - upload `CLIENT_PROVIDED` boleh ke proyek yang sudah disetujui;
    - belum ada upload versi baru untuk aset yang sudah ada; file pengganti menjadi aset baru.

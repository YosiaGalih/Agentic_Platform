# ADR-012 — Object storage, upload intent, dan bucket privat

- Status: Accepted (Phase 2)
- Date: 2026-12-13
- Terkait: `backend/app/domains/assets/`, `backend/app/domains/media/`, `backend/app/infrastructure/storage.py`,
  `backend/app/infrastructure/storage_admin.py`, `infra/storage/`, `infra/edge/`, `docs/phase-2/DESIGN.md` §4,
  §5.1, §5.6, §15; END_TO_END_DESIGN §14 #4

## Context
Phase 2 menyimpan file yang diunggah (sampai 2 GiB), derivatifnya, dan hasil render. File itu tidak tepercaya
sampai dipindai, dan tetap privat setelahnya (CLAUDE.md aturan 11). Batas body `/api/` di edge adalah 1 MiB,
jadi file besar tidak boleh lewat API. Penyedia object storage produksi belum diputuskan (END_TO_END §14 #4),
sementara lokal dan CI harus berjalan tanpa layanan luar. MinIO tidak tersedia di lingkungan pengembangan ini;
VersityGW tersedia dan mendukung SigV4, bucket policy, dan IAM internal.

## Decision
1. **Kontraknya API S3.** Lokal dan CI memakai VersityGW (backend posix, IAM internal). Penyedia produksi
   wajib mendukung URL bertanda tangan SigV4 dengan `Content-Length` dan `Content-Type` ikut ditandatangani,
   policy per akun dan per bucket, dan sebaiknya lifecycle rule.
2. **Tiga bucket privat:**
   - `kbt-incoming`: upload mentah yang belum diperiksa;
   - `kbt-media`: file asli yang bersih, derivatif, dan hasil render;
   - `kbt-quarantine`: file yang terdeteksi malware atau mencurigakan.
3. **Kredensial per layanan** (diuji terhadap VersityGW):
   - `api`: hanya `PutObject` di `kbt-incoming` dan `GetObject` di `kbt-media`, keduanya untuk menandatangani
     URL. API tidak bisa me-list, menghapus, atau membaca incoming.
   - `media` (worker): `Get/DeleteObject` di incoming, `Put/Get/DeleteObject` di media, `Put/DeleteObject` di
     karantina.
   - Kunci root hanya dipakai `storage-init`, yang menerapkan ulang akun, bucket, dan policy setiap start.
4. **Upload lewat intent:**
   1. `POST /api/v1/assets/upload-intents` memvalidasi deklarasi (jenis, MIME, ekstensi, ukuran, SHA-256, hak
      pakai, proyek untuk aset klien) dan wajib membawa `Idempotency-Key`.
   2. Jawabannya URL `PUT` 5 menit ke `kbt-incoming/<intent>`, dengan ukuran dan tipe ikut ditandatangani.
      Browser mengunggah langsung lewat edge.
   3. `complete` memeriksa ukuran objek (`HEAD`), lalu membuat aset, versi `SCANNING`, dan job `INGEST` dalam
      satu transaksi. Ingest dijelaskan di ADR-013.
5. **File hanya dibaca lewat URL `GET` 5 menit** dari `kbt-media`, diterbitkan API setelah otorisasi dan
   hanya untuk file `CLEAN` (§5.6):
   - file asli butuh `assets.download_original`; hasil render butuh `creative.read`;
   - penerbitan URL resolusi penuh diaudit (`asset.media_url_issued`: siapa, versi, putar atau unduh; URL-nya
     tidak) dan dibatasi 60 URL per pengguna per jam lewat Redis, gagal-tertutup;
   - preview 480p dan thumbnail cukup `assets.read` dan tidak diaudit per penerbitan;
   - unduhan memakai `response-content-disposition: attachment`; tidak ada unduhan massal atau ZIP.

   Delivery ke klien memakai URL yang sama, diterbitkan oleh redeem (ADR-015).
6. **Edge:** `/kbt-incoming/` hanya `PUT` (2 GiB, tanpa buffering), `/kbt-media/` hanya `GET`/`HEAD`, metode lain
   405. Header `Host` diteruskan apa adanya karena tanda tangan mengikat host. Header `Authorization` tidak
   diteruskan ke storage. Log tidak memuat query string: access log memakai `$uri`, dan error log di lokasi
   storage serta callback OIDC dinaikkan ke `crit`.
7. **Penjagaan di database:** role API hanya boleh menyisipkan baris awal sebuah upload (policy RLS
   *restrictive*) dan tidak punya `UPDATE` pada kolom hasil ingest. Hanya worker media yang menulis status
   bersih, probe, dan kunci storage.
8. **Retensi** (§15; keputusan END_TO_END §14 #10 untuk Phase 2):
   - objek incoming dan intent yang tidak selesai: 24 jam, dengan pass final purge untuk PUT yang selesai
     belakangan;
   - karantina: 30 hari;
   - `kbt-media`: disimpan sampai diarsip; arsip tidak dihapus otomatis di Phase 2;
   - log unduhan delivery: 1 tahun (ADR-015).

## Consequences
- (+) API tidak pernah mengalirkan file media. File tetap privat, dan URL bertanda tangan berumur pendek dan
  tidak tercatat di log.
- (+) Hak akses tiap layanan minimum dan diuji. Alur yang sama berlaku di penyedia S3-compatible mana pun.
- (+) Bug di API tidak bisa membuat versi yang tampak bersih atau hak pakai yang tampak diputuskan.
- (−) API memegang kunci tanda tangan, jadi API yang dikuasai penyerang bisa menandatangani URL untuk objek mana
  pun di `kbt-media`. Mitigasinya otorisasi dan audit di API. Opsi produksi: kunci per prefix atau layanan
  penanda tangan terpisah.
- (−) VersityGW tidak punya lifecycle rule. PUT yang sengaja ditahan lebih dari sehari masih bisa meninggalkan
  objek di incoming (§15). **[PRODUKSI]** Pasang lifecycle rule di `kbt-incoming`.
- (−) Belum ada CDN; file lewat edge. Keputusan CDN ikut keputusan hosting.
- (−) Backend posix VersityGW bukan storage produksi. Backup volume storage dijelaskan di runbook
  `BACKUP_RESTORE.md` dan harus diambil bersama backup database.

# ADR-020 - Salinan preview klien: langkah sandbox `preview` (720p bertanda air) dan kunci unduhan resolusi penuh

- Status: Accepted (Phase 4)
- Date: 2026-12-21
- Terkait: `docs/phase-4/DESIGN.md` bagian 5.9, 5.11, 7, 18 (#17, #18, #20) dan 20; IMPLEMENTATION_PLAN Task 8-10;
  `backend/app/media_sandbox/preview.py` dan `protocol.py` (`PreviewStep`), `backend/app/domains/media/preview.py`
  (job `RENDER_PREVIEW`), `backend/app/domains/media/client_previews.py`, `backend/app/media_worker.py`,
  `backend/app/domains/clients/previews.py` dan `gates.py`; ADR-013 (sandbox), ADR-014 (FFmpeg dari enum dan
  `textfile`), ADR-015, ADR-019.

## Context

Klien perlu melihat hasil kerja sebelum melunasi, tetapi file final resolusi penuh tanpa tanda adalah barang yang
dijual: begitu file itu keluar, alasan klien untuk membayar hilang. Pemilik produk memilih salinan 720p bertanda
"PREVIEW" yang dikirim manual oleh staf, dan resolusi penuh dikunci sampai lunas kecuali bagi Owner (DESIGN bagian
19). Membuat salinan berarti menjalankan FFmpeg lagi pada file yang berasal dari render, dan Phase 2 sudah
menetapkan bahwa FFmpeg hanya berjalan di sandbox tanpa jaringan dengan argv dari enum (ADR-013, ADR-014). Kode
video yang dicetak di watermark tidak boleh menjadi jalan masuk teks ke command line.

## Decision

1. **Langkah protokol sandbox baru `preview`.**
   - `PreviewStep` (`op: "preview"`): `input`, `demuxer` `mov`, `profile` (`landscape_1080p`, `vertical_1080p`,
     `square_1080`), `label`, dan `timeout_s` 60-7200. `PreviewLabel` hanya `^[A-Z0-9-]{1,40}$` (huruf besar, angka,
     tanda hubung), divalidasi di protokol.
   - Satu job sandbox berisi probe versi lalu `preview`; langkah `preview` mem-probe output-nya sendiri di dalam
     sandbox. Output bernama tetap `client-preview.mp4` (`PREVIEW_OUTPUT`), bukan `preview.mp4` yang sudah dipakai
     derivatif 480p Phase 2 dengan batas spool 64 MiB.
   - Ukuran (`PREVIEW_SIZES`): sisi pendek 720 px, `landscape_1080p` 1280x720, `vertical_1080p` 720x1280,
     `square_1080` 720x720. Versi yang bukan ukuran profilnya atau berotasi ditolak `PREVIEW_SOURCE_MISMATCH`,
     tidak diregangkan.
   - Dua watermark `drawtext`: "PREVIEW" besar di tengah (alpha 0,35) dan label kecil "PREVIEW" + kode video di
     bawah (alpha 0,6, margin 4 % tinggi). Ukuran font dihitung dari sisi pendek (pembagi 6 dan 30) dan diperkecil
     bila tidak muat lebarnya. Kedua teks ditulis sandbox ke file di direktori kerjanya sendiri dan dibaca dengan
     `expansion=none`; kode video tidak pernah ada di argv atau filtergraph.
   - Encode: H.264 `1500k` (maks `2000k`), AAC `128k`, indeks di depan (`+faststart`), tanpa metadata atau chapter,
     dan file dihentikan di `OUTPUT_LIMIT_BYTES` = 128 MiB (`-fs`).
   - Probe output: ukuran harus `PREVIEW_SIZES[profile]` dan durasinya sama dengan versi dalam
     `DURATION_TOLERANCE_MS` = 100 ms.

2. **Job `RENDER_PREVIEW` di media worker (`domains/media/preview.py`).**
   - Dibuat (`queue_preview`) oleh tiga pemanggil, dalam transaksi pemanggil: `RenderProcessor` saat mencatat versi
     baru proyek studio yang tertaut ke video klien; `ClientVideoService` saat proyek studio yang sudah punya versi
     ditautkan (hanya versi saat ini yang `CLEAN`); dan `PreviewService.retry` oleh pemegang `creative.edit`
     (`POST /client-projects/{id}/videos/{video_id}/previews/retry`, 202, `409 PREVIEW_EXISTS` bila masih ada
     preview hidup). Indeks
     unik parsial menjaga paling banyak satu preview hidup (`QUEUED`/`READY`) per versi; job menunjuk id preview,
     bukan versi.
   - Urutan, masing-masing fail closed: preview masih `QUEUED`; versi `CLEAN`, hasil render, punya file, durasi, dan
     profil (`PREVIEW_SOURCE_INVALID`); spool cukup (bila tidak, job menunggu); ukuran dan SHA-256 file versi sama
     dengan yang tercatat (`PREVIEW_SOURCE_INTEGRITY_FAILED`, `PREVIEW_SOURCE_MISSING`); sandbox; pemeriksaan ulang
     oleh worker (`judged_preview`: laporan sesuai job, ukuran, tegak, H.264 dan AAC, durasi dalam 100 ms dari probe
     sandbox dan dari durasi versi yang tercatat (`PREVIEW_DURATION_MISMATCH`), MP4 dengan indeks di depan dan tanpa
     tanda halaman web); clamd (`PREVIEW_OUTPUT_INFECTED`, `PREVIEW_OUTPUT_UNSCANNABLE`); simpan ke `kbt-media`
     `client-previews/<unit>/<preview id>.mp4`; `READY` + audit `client.preview.ready`.
   - Gagal -> `FAILED` dengan kode dan audit `client.preview.failed`; apa pun yang sempat tersimpan dihapus (best
     effort). `FAILED` final; permintaan ulang membuat baris baru. Job yang mati menjadi `PREVIEW_UNAVAILABLE` atau
     `PREVIEW_ERROR` (`DEAD_JOB_CODES`), dan reclaim worker menggagalkan preview `QUEUED` yang tidak akan dibuat job
     mana pun (`media_preview_stranded`).
   - Role DB `kbt_media` hanya membaca id, kode, dan proyek video klien, tidak pernah klien, kontak, penawaran, atau
     jumlah uang.

3. **Unduhan preview.** `POST /client-projects/{id}/videos/{video_id}/previews/{preview_id}/download-url` untuk
   pemegang `clients.previews.download` (Sales/CS, Creative Operator, Owner), hanya `READY`
   (`409 PREVIEW_NOT_READY`): signed URL singkat sebagai attachment bernama `<kode video>-PREVIEW-v<n>.mp4`, memakai
   satu unit kuota URL resolusi penuh per orang per jam (fail closed tanpa Redis), diaudit
   `client.preview.downloaded`. Daftar preview (`GET /client-projects/{id}/videos/{video_id}/previews`) cukup
   `clients.summary.read`. Preview **tidak** digerbang pembayaran maupun siklus hidup proyek (juga proyek
   `COMPLETED` dan `CANCELLED`): tujuannya memang dikirim sebelum lunas.

4. **Kunci resolusi penuh sampai lunas.** `DOWNLOAD` versi studio memanggil `require_final_file`
   (`FinalFilePurpose.DOWNLOAD`, ADR-019): sebelum `all_paid` hanya Owner atau pemegang override
   `DELIVER_BEFORE_PAYMENT` yang belum terpakai, dan setiap unduhan itu diaudit `client.full_resolution.downloaded`.
   Proyek batal menolak semua orang; proyek studio Client Services yang tidak tertaut hanya untuk Owner. Asset
   Library tidak menyajikan file asli output render sama sekali (`409 NOT_AN_UPLOAD`, Phase 2), sehingga `DOWNLOAD`
   versi studio adalah satu-satunya jalur resolusi penuh yang perlu digerbang. Link pengiriman digerbang dan
   diperiksa ulang saat redeem (ADR-019).

5. **`PLAY` tetap terbuka (risiko sisa yang diterima).** `PLAY` (diputar inline di aplikasi untuk review internal)
   tidak digerbang: pemegang `creative.read` di unit memutar resolusi penuh sebelum lunas
   (`test_a_full_resolution_download_waits_for_payment_except_for_the_owner` memastikan PLAY tetap 200). Review
   internal butuh gambar penuh; orang dalam yang berniat menyalin bisa merekam layar atau menyimpan URL yang
   bertanda tangan. Kontrolnya adalah RBAC unit, kuota dan audit URL Phase 2 (`asset.media_url_issued`), bukan gerbang.

6. **Derivatif 480p Phase 2 tetap ada (catatan ledger M2).** Setiap versi render juga punya `preview_key`: MP4 480p
   30 detik pertama tanpa watermark, disajikan `preview_url` dengan `assets.read`, tanpa kuota dan tanpa audit per
   URL. Itu salinan kecil yang bersih sebelum pembayaran. Ditunda sebagai minor (perilaku Phase 2); dicatat di
   threat model Phase 4 di samping risiko `PLAY`.

## Alternatives considered

- **Preview dibuat di proses API atau media worker.** Ditolak: melanggar ADR-013 (FFmpeg hanya di sandbox tanpa
  jaringan).
- **Teks watermark di filtergraph (`drawtext=text=...`).** Ditolak: kode video akan masuk ke string filter; ADR-014
  hanya mengizinkan teks lewat file.
- **Memakai derivatif 480p yang sudah ada sebagai preview klien.** Ditolak: tanpa watermark, hanya 30 detik pertama,
  dan resolusinya terlalu rendah untuk dinilai klien.
- **Menggerbang preview dengan pembayaran.** Ditolak: preview justru untuk dikirim sebelum lunas.
- **Menggerbang `PLAY`.** Ditolak untuk Phase 4: review internal dan approval studio butuh gambar penuh; risiko
  dicatat dan dipantau lewat audit.
- **Meregangkan versi yang ukurannya tidak sesuai profil.** Ditolak: hasil yang menipu; render selalu sesuai profil,
  jadi kasus ini hanya bisa muncul dari data yang salah.

## Consequences

- (+) Klien bisa menilai video lengkap tanpa menerima file final; kode video di watermark menunjuk salinan yang
  bocor ke video yang tepat.
- (+) Tidak ada teks pengguna di argv atau filtergraph; output diperiksa dua kali (sandbox dan worker) dan dipindai.
- (+) Preview gagal tidak pernah menyentuh file versi; versi yang bytenya berubah tidak dipreview.
- (-) Watermark hanya menghalangi, tidak mencegah: klien yang tidak jujur masih bisa memakai salinan 720p.
- (-) `PLAY` resolusi penuh dan derivatif 480p tanpa watermark tetap tersedia bagi orang dalam sebelum lunas.
- (-) Preview butuh sandbox siap (`SANDBOX_READY`); saat sandbox atau spool lemah, preview menunggu (bukti tetap
  dipindai, `SCAN_ONLY`).
- (-) Unduhan preview memakai kuota per jam yang sama dengan file asli; Sales yang sibuk bisa terkena 429.
- (-) Tidak ada job pembersihan untuk `client-previews/`; preview disimpan selama versinya ada (versi studio juga
  tidak dihapus).

## Catatan as-built (beda dari DESIGN.md)

- Nama output `client-preview.mp4` dengan batas 128 MiB; ukuran font dari sisi pendek, bukan tinggi/6 dan tinggi/30.
- Versi di luar ukuran profilnya ditolak `PREVIEW_SOURCE_MISMATCH`, tidak diregangkan.
- Output preview dipindai clamd, dan durasinya dicek juga terhadap durasi versi yang tercatat.
- Preview diantrekan pada setiap render proyek tertaut dan saat menautkan (versi `CLEAN` saat ini saja).
- Retry menunjuk baris preview (job per preview) dan menjawab 202; `409 PREVIEW_EXISTS` bila masih ada yang hidup.
- Preview tidak digerbang pembayaran maupun siklus hidup proyek; unduhannya memakai kuota resolusi penuh per jam.
- "Pembersihannya mengikuti versinya": tidak ada purge khusus preview yang dibangun.
- Unduhan `ORIGINAL` aset output di Asset Library tidak perlu gerbang baru karena sudah ditolak sejak Phase 2.

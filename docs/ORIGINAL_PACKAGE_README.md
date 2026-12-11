# KOPI BUKA TUTUP — AI Creative Office

Dokumentasi rancangan end-to-end untuk membangun satu **Integrated AI Creative Office** yang mengelola tiga lini bisnis dalam satu aplikasi:

1. **Stock Video Business** — produksi, kurasi, metadata, submission, dan analitik aset untuk marketplace seperti Adobe Stock dan Shutterstock.
2. **Client Video Services** — pengelolaan brief, estimasi, produksi, revisi, approval, delivery, dan invoice jasa video.
3. **KOPI BUKA TUTUP** — brand, produk, stok, pemasaran, pesanan, pelanggan, HPP, penjualan, dan profit.

Seluruh lini bisnis menggunakan satu kantor digital, satu identitas pengguna, satu AI Orchestrator, satu asset library, dan satu dashboard Owner. Data operasional dan keuangan tetap diberi batas berdasarkan `business_unit_id` agar laporan masing-masing lini tidak tercampur.

## Isi paket

- `CLAUDE.md` — instruksi proyek dan guardrails untuk Claude Code.
- `docs/END_TO_END_DESIGN.md` — product brief, UX, modul, arsitektur, agent design, workflow, security, deployment, testing, dan roadmap.
- `db/001_initial_schema.sql` — starter schema PostgreSQL; perlu ditinjau dan dibuat migration oleh developer sebelum production.
- `api/openapi-outline.yaml` — outline kontrak REST API.
- `security/SECURITY_CHECKLIST.md` — checklist keamanan sebelum rilis.
- `adr/ADR-001-modular-monolith.md` — keputusan arsitektur awal.

## Cara mulai dengan Claude Code

1. Buat repository baru, lalu salin seluruh isi paket ini ke root repository.
2. Jalankan Claude Code dari root repository.
3. Minta Claude membaca `CLAUDE.md`, `docs/END_TO_END_DESIGN.md`, `security/SECURITY_CHECKLIST.md`, dan `db/001_initial_schema.sql` terlebih dahulu.
4. Mulai dari **Phase 0 — Foundation & Security**, bukan langsung membuat semua agent dan integrasi.
5. Minta Claude membuat rencana implementasi, daftar file yang akan diubah, risiko, dan tes sebelum mulai menulis kode.

Prompt awal yang disarankan:

```text
Baca CLAUDE.md dan seluruh dokumentasi proyek. Jangan langsung mengimplementasikan semua modul.
Buat implementation plan untuk Phase 0 — Foundation & Security, identifikasi asumsi yang belum diputuskan,
kemudian implementasikan hanya fondasi yang disepakati. Ikuti seluruh security guardrails dan acceptance criteria.
Jangan pernah menaruh secret di frontend, source code, log, atau file yang masuk Git.
``` 

## Catatan penting

Dokumen ini adalah **blueprint teknis**, bukan klaim bahwa seluruh API eksternal sudah tersedia atau sudah diotorisasi. Ketersediaan API, izin OAuth, kemampuan upload/publikasi, dan kebijakan masing-masing marketplace harus diverifikasi kembali sebelum integrasi dibuat. Bila integrasi resmi tidak tersedia, gunakan workflow assisted/manual; jangan melakukan scraping atau mengakali kontrol platform.

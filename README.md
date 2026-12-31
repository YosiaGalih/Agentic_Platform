# KOPI BUKA TUTUP — AI Creative Office

Satu kantor digital untuk tiga lini bisnis: **Stock Video Business**, **Client Video Services**, dan
**KOPI BUKA TUTUP**. Semua lini memakai satu identitas pengguna dan satu dashboard Owner, sementara datanya dibatasi
per `business_unit_id`. Blueprint lengkapnya ada di `docs/END_TO_END_DESIGN.md`, dan README paket aslinya di
`docs/ORIGINAL_PACKAGE_README.md`.

## Status: Phase 0-6, 8, dan 9 selesai dibangun, Phase 7 menunggu hasil uji mutu, belum siap produksi

| Phase | Isi | Laporan |
|---|---|---|
| 0 Fondasi keamanan | login OIDC dengan MFA, RBAC/ABAC, isolasi unit bisnis (RLS), audit berantai, secret | `docs/phase-0/VALIDATION_REPORT.md` |
| 1 Kantor inti | tugas, agent dengan persetujuan berbasis risiko, budget AI, kill switch, kantor 2D | `docs/phase-1/VALIDATION_REPORT.md` |
| 2 Creative Studio | unggahan yang dipindai, storyboard, render FFmpeg terisolasi, review, link delivery | `docs/phase-2/VALIDATION_REPORT.md` |
| 3 Stock Video | ide, hak jual, metadata, pengajuan marketplace secara manual, impor royalti | `docs/phase-3/VALIDATION_REPORT.md` |
| 4 Client Services | penawaran, proyek, tagihan, pembayaran, refund, preview watermark | `docs/phase-4/VALIDATION_REPORT.md` |
| 5 KOPI BUKA TUTUP | resep dan HPP, stok, kasir, kas, tutup hari, laporan | `docs/phase-5/VALIDATION_REPORT.md` |
| 6 Optimasi dan otonomi terkendali | evaluasi agent, Ringkasan & Rekomendasi Owner, tiga otomatisasi, uji beban | `docs/phase-6/VALIDATION_REPORT.md` |
| 7 Video Otomatis (berjalan) | naskah menjadi video (simulator atau Claude), diperbaiki dengan satu kalimat, dijadikan final, diunduh, dan dipublikasikan dengan tangan. Mutu dengan model asli masih diuji | `docs/phase-7/VALIDATION_REPORT_M1.md`, `docs/phase-7/VALIDATION_REPORT_M2_M3.md` |
| 8 Marketing Kopi | kalender, kiriman foto dan video, kampanye, gaya bahasa, draf AI | `docs/phase-8/VALIDATION_REPORT.md` |
| 9 Keuangan dan Knowledge Base | biaya, hasil per unit, arus kas, piutang, dokumen yang dibaca AI, satu kotak pencarian, halaman Integrasi | `docs/phase-9/VALIDATION_REPORT.md` |

**Belum bisa dipakai sehari-hari.** Aplikasi baru berjalan di komputer lokal dengan identitas demo. Yang masih harus
dipilih dan disiapkan: hosting, penyedia login dengan MFA, database terkelola dengan backup, dan alarm
(`docs/END_TO_END_DESIGN.md` bagian 14).

**Tidak ada yang keluar dari aplikasi dengan sendirinya.** Belum ada koneksi ke marketplace, bank, QRIS, WhatsApp, email,
atau media sosial; orang mengunggah, mengirim, dan mencatat dengan tangan. `send_client_message` hanya
simulasi. Publikasi ke TikTok, Facebook, atau Instagram dicatat dan disetujui di sini, tetapi orang yang mengunggahnya.

**Perilaku AI asli baru diuji sedikit** (dua percobaan di Phase 1). Evaluasi Phase 6 siap dijalankan, tetapi berbayar dan
menunggu izin pemilik. Mutu video dari model asli sedang diuji (satu dari empat naskah jadi dan dinilai layak); tanpa kunci AI videonya simulasi dan bertanda
"SIMULASI".

## Mulai cepat

Prasyarat: Docker + Compose v2, GNU Make, uv, Node.js ≥ 22.12 (rincian: `docs/runbooks/LOCAL_DEVELOPMENT.md`). Di Windows atau macOS dengan
Docker Desktop, ikuti bagian 1.1 runbook itu dulu.

```bash
make up
```

Buka **http://localhost:3000** → **Masuk dengan SSO** → pilih user demo di dev IdP (misalnya
`owner@kbt.test`, centang *Simulasikan MFA berhasil*). Secret lokal dibuat acak per mesin di `./.secrets/`
(tidak pernah di-commit). `make help` menampilkan semua perintah.

```bash
make check   # lint, typecheck, unit + integration tests, scans, bundle canary check, secret scan, unicode scan
make e2e     # Playwright terhadap stack yang sedang berjalan
```

Secara default worker agent memakai provider `scripted`, jadi tidak ada panggilan model dan tidak ada biaya.
Untuk merencanakan dengan Claude (biaya nyata), baca dulu `docs/runbooks/AGENT_OPERATIONS.md`, lalu:

```bash
make anthropic-key   # kunci diminta tanpa echo, disimpan di .secrets/ (tidak pernah di-commit)
make up-anthropic    # hanya worker yang menerima kunci dan jalur keluar internet
```

## Struktur repository

```
backend/            FastAPI (Python 3.13): app/{core,infrastructure,domains,api}, migrations/ (Alembic), tests/, loadtest/
frontend/           Next.js 16 + React 19 (TypeScript, Tailwind): src/, tests/ (Vitest), e2e/ (Playwright)
tools/dev-idp/      OpenID provider khusus lokal/E2E (menolak start di luar APP_ENV=local|test)
infra/              konfigurasi edge nginx, init role PostgreSQL, ACL Redis
scripts/            secret lokal, kunci Anthropic lokal, backup, restore drill, pemindai Unicode tersembunyi
api/                openapi.v1.json (kontrak yang dijaga tes) + outline asli
db/                 skema awal dari paket (referensi; skema nyata = migrasi Alembic)
docs/               blueprint, architecture review, desain & rencana & laporan tiap phase, runbook
security/           checklist, threat model tiap phase, bukti per item checklist (Phase 0, Phase 1)
adr/                keputusan arsitektur (ADR-001 s.d. ADR-027)
.github/            CI (lint, tipe, tes, audit dependensi, gitleaks, E2E Compose) dan Dependabot
```

## Dokumentasi

| Dokumen | Isi |
|---|---|
| `CLAUDE.md` | aturan proyek dan guardrail keamanan (wajib dibaca sebelum mengubah kode) |
| `docs/architecture/ARCHITECTURE_REVIEW.md` | tinjauan arsitektur dan koreksi terhadap paket awal |
| `docs/phase-0/` … `docs/phase-7/` | per phase: `DESIGN.md`, `IMPLEMENTATION_PLAN.md`, `VALIDATION_REPORT.md`; sejak Phase 4 juga `BUILD_RULINGS.md` |
| `adr/` | fondasi 001-007 · agent dan budget 008-011 · media 012-015 · stock 016-017 · klien 018-020 · Kopi 021-022 · evaluasi, otomatisasi, uji beban 023-025 · video otomatis 026-027 |
| `security/THREAT_MODEL_PHASE0.md` … `THREAT_MODEL_PHASE7.md` | ancaman, kontrol, bukti tes, dan sisa risiko tiap phase |
| `docs/runbooks/` | pengembangan lokal, secret, backup/restore, respons insiden, dan operasi agent, media, stock, klien, Kopi, otomatisasi, dan video |

## Aturan yang tidak bisa ditawar

Secret (API key Claude, token OAuth, secret pembayaran, kunci penandatanganan) hanya ada di server. **Jangan pernah
menaruh secret di frontend, source code, log, atau file yang masuk Git.** Output model adalah data yang tidak
dipercaya; agent hanya boleh memanggil tool bisnis yang di-allowlist. Aksi eksternal butuh persetujuan manusia.
Angka keuangan dihitung oleh backend yang deterministik. Daftar lengkapnya ada di `CLAUDE.md`.

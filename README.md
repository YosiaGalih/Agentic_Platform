# KOPI BUKA TUTUP — AI Creative Office

Satu kantor digital untuk tiga lini bisnis: **Stock Video Business**, **Client Video Services**, dan
**KOPI BUKA TUTUP**. Semua lini memakai satu identitas pengguna dan satu dashboard Owner, sementara datanya dibatasi
per `business_unit_id`. Blueprint lengkapnya ada di `docs/END_TO_END_DESIGN.md`, dan README paket aslinya di
`docs/ORIGINAL_PACKAGE_README.md`.

## Status: Phase 1 — Integrated Office Core

**Phase 0 (fondasi keamanan)**, sudah di-merge: login OIDC (PKCE, BFF) dengan MFA wajib untuk
Owner/Administrator; sesi server-side; RBAC + ABAC deny-by-default; isolasi business unit (service + PostgreSQL
RLS); audit log berantai HMAC; secret hanya sebagai file; CSRF, rate limit, security headers; stack Docker
yang dikeraskan. Hasil: `docs/phase-0/VALIDATION_REPORT.md`.

**Phase 1 (kantor yang bekerja)**, di branch ini:

- agent `orchestrator` di registry kode, dengan batas panggilan model, usulan tool, dan waktu;
- adapter Claude yang hanya ada di worker, plus provider `scripted` yang deterministik untuk lokal dan E2E;
- alur *plan-then-execute*: model hanya **mengusulkan**, backend memvalidasi, manusia menyetujui tindakan
  berisiko, executor deterministik menjalankan (ADR-008);
- approval terikat hash payload dan aturan berbasis risiko, dengan step-up MFA untuk HIGH (ADR-010);
- antrean job PostgreSQL + worker terpisah: lease, retry, dead-letter, circuit breaker, sweeper (ADR-009);
- budget AI ($5/hari, $1/run) dengan reservasi sebelum setiap panggilan model, plus kill switch (ADR-011);
- edit task dengan optimistic locking, notifikasi in-app, activity feed, dan kantor 2D dengan status agent nyata.

Tool berisiko (`send_client_message`, `publish_social_post`) **hanya mensimulasikan** efek eksternalnya di
Phase 1. Hasil uji: `docs/phase-1/VALIDATION_REPORT.md`.

**Belum dibangun:** integrasi eksternal nyata, modul bisnis, upload, knowledge base, dan multi-agent.

## Mulai cepat

Prasyarat: Docker + Compose v2, GNU Make, uv, Node.js ≥ 22.12 (rincian: `docs/runbooks/LOCAL_DEVELOPMENT.md`).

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
backend/            FastAPI (Python 3.13): app/{core,infrastructure,domains,api}, migrations/ (Alembic), tests/
frontend/           Next.js 16 + React 19 (TypeScript, Tailwind): src/, tests/ (Vitest), e2e/ (Playwright)
tools/dev-idp/      OpenID provider khusus lokal/E2E (menolak start di luar APP_ENV=local|test)
infra/              konfigurasi edge nginx, init role PostgreSQL, ACL Redis
scripts/            secret lokal, kunci Anthropic lokal, backup, restore drill, pemindai Unicode tersembunyi
api/                openapi.v1.json (kontrak yang dijaga tes) + outline asli
db/                 skema awal dari paket (referensi; skema nyata = migrasi Alembic)
docs/               blueprint, architecture review, desain & rencana & laporan Phase 0 dan 1, runbook
security/           checklist, threat model dan bukti per item checklist (Phase 0, Phase 1)
adr/                keputusan arsitektur (ADR-001 s.d. ADR-011)
.github/            CI (lint, tipe, tes, audit dependensi, gitleaks, E2E Compose) dan Dependabot
```

## Dokumentasi

| Dokumen | Isi |
|---|---|
| `CLAUDE.md` | aturan proyek dan guardrail keamanan (wajib dibaca sebelum mengubah kode) |
| `docs/architecture/ARCHITECTURE_REVIEW.md` | tinjauan arsitektur dan koreksi terhadap paket awal |
| `docs/phase-0/DESIGN.md` · `IMPLEMENTATION_PLAN.md` · `VALIDATION_REPORT.md` | desain, rencana, dan hasil validasi Phase 0 |
| `docs/phase-1/DESIGN.md` · `IMPLEMENTATION_PLAN.md` · `VALIDATION_REPORT.md` | desain, rencana, dan hasil validasi Phase 1 |
| `adr/` | ADR-001 modular monolith · 002 autentikasi · 003 otorisasi/RLS · 004 secret · 005 audit · 006 dev IdP · 007 topologi lokal · 008 eksekusi agent · 009 antrean job · 010 approval berbasis risiko · 011 adapter model, budget, realtime |
| `security/THREAT_MODEL_PHASE0.md` · `PHASE0_EVIDENCE.md` | ancaman, kontrol, sisa risiko; status bukti per item checklist |
| `security/THREAT_MODEL_PHASE1.md` · `PHASE1_EVIDENCE.md` | ancaman agent/approval/worker, kontrol, sisa risiko; bukti checklist Phase 1 |
| `docs/runbooks/` | pengembangan lokal, manajemen & rotasi secret, backup/restore, respons insiden, operasi AI agent |

## Aturan yang tidak bisa ditawar

Secret (API key Claude, token OAuth, secret pembayaran, kunci penandatanganan) hanya ada di server. **Jangan pernah
menaruh secret di frontend, source code, log, atau file yang masuk Git.** Output model adalah data yang tidak
dipercaya; agent hanya boleh memanggil tool bisnis yang di-allowlist. Aksi eksternal butuh persetujuan manusia.
Angka keuangan dihitung oleh backend yang deterministik. Daftar lengkapnya ada di `CLAUDE.md`.

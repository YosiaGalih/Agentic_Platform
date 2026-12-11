# KOPI BUKA TUTUP — AI Creative Office

Satu kantor digital untuk tiga lini bisnis: **Stock Video Business**, **Client Video Services**, dan
**KOPI BUKA TUTUP**. Semua lini memakai satu identitas pengguna dan satu dashboard Owner, sementara datanya dibatasi
per `business_unit_id`. Blueprint lengkapnya ada di `docs/END_TO_END_DESIGN.md`, dan README paket aslinya di
`docs/ORIGINAL_PACKAGE_README.md`.

## Status: Phase 0 — Foundation & Security

Yang sudah dibangun dan diuji (lokal):

- login OIDC (Authorization Code + PKCE, pola BFF) dengan MFA wajib untuk Owner/Administrator;
- sesi server-side dengan cookie `__Host-session`, timeout, rotasi, revoke, dan step-up;
- RBAC + ABAC yang deny-by-default;
- isolasi business unit dua lapis (service + PostgreSQL Row Level Security);
- audit log append-only dengan rantai HMAC;
- secret hanya sebagai file;
- proteksi CSRF, rate limit, dan security headers;
- stack Docker yang dikeraskan di balik edge proxy;
- tes otomatis termasuk kasus *denied*.

**Belum dibangun:** AI agent, Claude adapter, tool registry, approval center, modul bisnis, upload, dan integrasi.
Pekerjaan itu dimulai di Phase 1, setelah fondasi ini lulus pengujian dan hasil validasinya disetujui pemilik proyek.
Hasil uji yang sebenarnya, termasuk apa yang belum tervalidasi, ada di `docs/phase-0/VALIDATION_REPORT.md`.

## Mulai cepat

Prasyarat: Docker + Compose v2, GNU Make, uv, Node.js ≥ 22.12 (rincian: `docs/runbooks/LOCAL_DEVELOPMENT.md`).

```bash
make up
```

Buka **http://localhost:3000** → **Masuk dengan SSO** → pilih user demo di dev IdP (misalnya
`owner@kbt.test`, centang *Simulasikan MFA berhasil*). Secret lokal dibuat acak per mesin di `./.secrets/`
(tidak pernah di-commit). `make help` menampilkan semua perintah.

```bash
make check   # lint, typecheck, unit + integration tests, scans, bundle canary check, secret scan
make e2e     # Playwright terhadap stack yang sedang berjalan
```

## Struktur repository

```
backend/            FastAPI (Python 3.13): app/{core,infrastructure,domains,api}, migrations/ (Alembic), tests/
frontend/           Next.js 16 + React 19 (TypeScript, Tailwind): src/, tests/ (Vitest), e2e/ (Playwright)
tools/dev-idp/      OpenID provider khusus lokal/E2E (menolak start di luar APP_ENV=local|test)
infra/              konfigurasi edge nginx, init role PostgreSQL, ACL Redis
scripts/            secret lokal, backup, restore drill
api/                openapi.v1.json (kontrak yang dijaga tes) + outline asli
db/                 skema awal dari paket (referensi; skema nyata = migrasi Alembic)
docs/               blueprint, architecture review, desain & rencana & laporan Phase 0, runbook
security/           checklist, threat model Phase 0, bukti per item checklist
adr/                keputusan arsitektur (ADR-001 s.d. ADR-007)
.github/            CI (lint, tipe, tes, audit dependensi, gitleaks, E2E Compose) dan Dependabot
```

## Dokumentasi

| Dokumen | Isi |
|---|---|
| `CLAUDE.md` | aturan proyek dan guardrail keamanan (wajib dibaca sebelum mengubah kode) |
| `docs/architecture/ARCHITECTURE_REVIEW.md` | tinjauan arsitektur dan koreksi terhadap paket awal |
| `docs/phase-0/DESIGN.md` · `IMPLEMENTATION_PLAN.md` · `VALIDATION_REPORT.md` | desain, rencana, dan hasil validasi Phase 0 |
| `adr/` | ADR-001 modular monolith · 002 autentikasi · 003 otorisasi/RLS · 004 secret · 005 audit · 006 dev IdP · 007 topologi lokal |
| `security/THREAT_MODEL_PHASE0.md` · `PHASE0_EVIDENCE.md` | ancaman, kontrol, sisa risiko; status bukti per item checklist |
| `docs/runbooks/` | pengembangan lokal, manajemen & rotasi secret, backup/restore, respons insiden |

## Aturan yang tidak bisa ditawar

Secret (API key Claude, token OAuth, secret pembayaran, kunci penandatanganan) hanya ada di server. **Jangan pernah
menaruh secret di frontend, source code, log, atau file yang masuk Git.** Output model adalah data yang tidak
dipercaya; agent hanya boleh memanggil tool bisnis yang di-allowlist. Aksi eksternal butuh persetujuan manusia.
Angka keuangan dihitung oleh backend yang deterministik. Daftar lengkapnya ada di `CLAUDE.md`.

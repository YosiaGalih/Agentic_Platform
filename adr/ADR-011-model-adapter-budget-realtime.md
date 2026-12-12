# ADR-011 — Adapter model, budget biaya, fallback, dan realtime berbasis polling

- Status: Accepted (Phase 1)
- Date: 2026-12-11
- Terkait: `backend/app/domains/agents/providers/`, `budget.py`, `pricing.py`, `docker-compose.anthropic.yml`

## Context
Biaya model harus dibatasi ($5/hari workspace, $1/run — keputusan pemilik produk), kunci Anthropic hanya di
server, dan perilaku Claude Opus 5.5 berbeda dari model lama: thinking tidak bisa dimatikan (effort default
`medium`), `tool_choice` paksa ditolak, dan penolakan keamanan muncul sebagai `stop_reason: refusal`.

## Decision
1. Interface `ModelProvider` dengan dua implementasi: `AnthropicProvider` (SDK resmi `anthropic`, hanya di
   worker, kunci dari secret file `anthropic_api_key`) dan `ScriptedProvider` (deterministik untuk
   lokal/E2E; ditolak validasi konfigurasi di staging/production).
2. Parameter: alias `planner` → `claude-opus-5-5`, `effort: medium` eksplisit, `thinking: adaptive`,
   `max_tokens` 8000, timeout 120 detik, SDK `max_retries=0` (retry dikelola antrean agar setiap percobaan
   tercatat dan dibatasi), tool `strict: true`, `tool_choice: auto`, cache control pada system prompt.
3. Fallback penolakan sisi server aktif default (`fallbacks: "default"`, beta
   `server-side-fallback-2026-07-01`); biaya dihitung per iterasi di `usage.iterations` dengan harga model
   iterasi itu; iterasi tanpa nama model (API menghilangkannya pada iterasi utama) dihargai sebagai model yang
   diminta; model yang tidak ada di tabel harga dihargai plafon.
4. Reservasi biaya terburuk di ledger sebelum setiap panggilan, di bawah advisory lock; settle dengan usage
   aktual; reservasi basi diselesaikan pada nilai reservasi. Hari budget = WIB (UTC+7).
   Panggilan yang gagal: respons HTTP berstatus error → reservasi dilepas (biaya 0); tidak ada respons
   setelah request terkirim (timeout baca/tulis, koneksi putus) → ditagih pada nilai reservasi karena
   mungkin sudah ditagih provider; request yang **terbukti tidak pernah terkirim** (DNS, TCP, handshake TLS,
   proxy, atau menunggu pool gagal: `connect_failed`/`connect_timeout`) → reservasi dilepas. Ditambahkan
   2026-12-12 setelah smoke test: kegagalan TLS sebelumnya ditagih ±US$0,48 per percobaan, sehingga
   jaringan atau CA yang salah tampil sebagai `BUDGET_EXCEEDED` padahal tidak ada biaya nyata.
5. Realtime UI memakai polling (5 detik feed, 2–3 detik detail run aktif, 30 detik notifikasi) dengan stempel
   "terakhir diperbarui". SSE (`/office/stream`) dievaluasi ulang ketika volume event dan kebutuhan latensi
   diketahui; polling memakai endpoint yang sama dengan otorisasi biasa sehingga tidak ada jalur baru.

## Consequences
- (+) Biaya maksimum harian dapat dibuktikan dari ledger; model tidak dipanggil bila reservasi gagal.
- (+) Test tidak membutuhkan jaringan atau kunci; perilaku adapter diuji dengan transport HTTP tiruan.
- (−) Estimasi token konservatif membuat budget efektif sedikit lebih kecil dari angka nominal.
- (−) Polling menambah request; dibatasi rate limit per IP yang sudah ada.

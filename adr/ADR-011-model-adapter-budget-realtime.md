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

## Addendum — reservasi run kreatif dan budget run (2026-12-13)
- Status: Accepted (Phase 2). Terkait: `docs/phase-2/DESIGN.md` §11 as-built, §19 #18; runbook
  AGENT_OPERATIONS §5, §10.

- Prompt run kreatif membawa brief dan katalog aset (≤ 50 aset), jadi reservasi terburuknya ±US$0,56–0,91 per
  panggilan, dan ±US$1,72 bila semua teks maksimum dengan karakter 4-byte. Reservasi run biasa ±US$0,49.
- **Budget run bawaan tidak diubah** (`AGENT_RUN_BUDGET_USD=1.00`). Akibatnya run kreatif hanya mendapat satu
  panggilan model: satu timeout (ditagih pada nilai reservasi) membuat retry-nya ditolak `BUDGET_EXCEEDED`.
  Run dengan semua teks maksimum berkarakter 4-byte ditolak sebelum model dipanggil.
- Menaikkan budget run adalah keputusan Owner. Rekomendasinya `AGENT_RUN_BUDGET_USD=2.00` bila run kreatif
  dipakai rutin. Budget harian workspace (`AGENT_DAILY_BUDGET_USD=5.00`) tetap menjadi batas atas.
- Reservasi tetap dihitung di bawah advisory lock sebelum setiap panggilan, sama seperti keputusan 4.

## Addendum — budget evaluasi dan batas per otomatisasi (2026-12-25)
- Status: Accepted (Phase 6). Terkait: ADR-023, ADR-024; `docs/phase-6/DESIGN.md` §5.1, §5.4; runbook
  AGENT_OPERATIONS §5, AUTOMATION_OPERATIONS.

- **Satu baris ledger milik satu run atau satu evaluasi, tidak pernah keduanya** (CHECK di `model_usage_ledger`). Total
  harian workspace (`AGENT_DAILY_BUDGET_USD`) tidak menghitung evaluasi; evaluasi punya `AGENT_EVAL_DAILY_BUDGET_USD`
  sendiri, bawaan 0. Biaya AI terburuk per hari = jumlah kedua batas itu, dan tetap bisa dibuktikan dari ledger.
- **Otomatisasi AI punya batas US$1 per hari** di `registry.py`, diperiksa di tempat yang sama dengan budget harian: saat
  mencadangkan biaya, di bawah advisory lock yang sama. Budget workspace tetap berlaku di atasnya.
- **Reservasi `orchestrator.v6`** (dihitung dari kode, 2026-12-25): run biasa ±US$0,49; run ide mingguan ±US$0,50, jadi satu
  percobaan ulang setelah timeout masih muat dalam budget run US$1. Isian terbesar yang sah tanpa proyek video paling mahal
  ±US$0,99.
- **Owner diberi tahu sekali sehari** saat biaya AI hari itu melewati 80 % budget workspace (desain induk §6.7, belum pernah
  dibangun sebelumnya).

## Addendum — budget video otomatis (2026-12-29)
- Status: Accepted (Phase 7). Terkait: ADR-026, ADR-027; `docs/phase-7/DESIGN.md` §6; runbook VIDEO_OPERATIONS §5.

- **Satu baris ledger milik satu run, satu evaluasi, atau satu versi video, tepat satu** (CHECK di `model_usage_ledger`).
  Video punya dua batas sendiri: `VIDEO_VERSION_BUDGET_USD` (bawaan 5) dan `VIDEO_DAILY_BUDGET_USD` (bawaan 8, hari WIB,
  semua video). Batas agent dan evaluasi tidak menghitung video, dan sebaliknya. Biaya AI terburuk per hari = jumlah ketiga
  batas harian itu.
- **Reservasi sebelum setiap panggilan, di bawah advisory lock yang sama** seperti keputusan 4, dengan harga model yang
  dipakai dan **tanpa model cadangan**: penolakan model menggagalkan langkah itu dengan pesan jelas, tidak berpindah model.
  Model yang tidak dikenal dihitung dengan harga tertinggi di tabel.
- **Menunggu, bukan gagal, bila hanya terhalang cadangan panggilan lain.** Tiga adegan bisa ditulis bersamaan, dan cadangan satu
  adegan ±US$0,75. Panggilan yang muat sendirian tetapi tidak muat di samping yang sedang berjalan menunggu sampai yang lain
  dibukukan. Versi berhenti hanya bila panggilan itu sendirian pun tidak muat.
- **Galat di tengah aliran jawaban dihitung sebagai tertagih**; yang tidak pernah terkirim melepas cadangannya. Worker yang mati
  di tengah panggilan meninggalkan cadangan penuh sebagai biayanya.
- Pemeriksaan gambar tidak dijalankan bila biayanya tidak muat; videonya tetap digambar dan mengatakan bahwa ia belum diperiksa.

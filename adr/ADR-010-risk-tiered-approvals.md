# ADR-010 — Approval berbasis risiko yang terikat pada payload

- Status: Accepted (Phase 1); aturan B dipilih pemilik produk pada 2026-12-11
- Date: 2026-12-11
- Terkait: `backend/app/domains/agents/approvals.py`, blueprint §9.4, §9.7, §12.2,
  `docs/architecture/ARCHITECTURE_REVIEW.md` §3.9, §3.12

## Context
Tindakan dengan efek eksternal wajib disetujui manusia (CLAUDE.md aturan 4). Skema awal mengizinkan
self-approval tanpa batas dan tidak menyimpan versi payload yang dilihat approver (§3.9); kunci idempotensi
tidak terikat aktor (§3.12).

## Decision
1. Risiko per tool ditetapkan di kode: LOW (tanpa approval), MEDIUM, HIGH, CRITICAL.
2. MEDIUM: pemutus butuh `approvals.decide` di unit itu dan permission tool di unit itu; self-approval boleh.
3. HIGH/CRITICAL: pemutus butuh `approvals.decide_high` (GLOBAL), permission tool di unit itu, dan MFA segar
   (≤ 15 menit, `STEP_UP_REQUIRED` bila tidak), baik untuk menyetujui maupun menolak. Self-approval hanya untuk pemegang role Owner global
   (tidak ada pihak di atas Owner yang dapat menyetujui; aturan dua orang diterapkan saat tim bertambah).
4. Approval menyimpan payload kanonik tepat + SHA-256. Request approve wajib membawa hash yang dilihat
   approver; tidak cocok → 409. Executor menghitung ulang hash dari argumen tersimpan sebelum eksekusi dan
   menandai approval CONSUMED (sekali pakai). TTL 24 jam → EXPIRED.
5. Keputusan memakai row lock (urutan: run → approval) sehingga dua keputusan bersamaan menghasilkan satu
   sukses dan satu 409.
6. Kunci idempotensi run unik per `(requested_by, idempotency_key)` dengan sidik jari body.

## Consequences
- (+) Approver tidak bisa "menyetujui sesuatu yang lain" dari yang ditampilkan; replay approval tertolak.
- (+) Tidak ada bottleneck Owner untuk tindakan menengah.
- (−) Owner dapat menyetujui tindakan HIGH miliknya sendiri; risiko diterima selama tim kecil dan dicatat di
  audit (`self_approval: true`).

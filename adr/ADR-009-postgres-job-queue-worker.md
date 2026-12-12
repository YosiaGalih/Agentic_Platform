# ADR-009 — Antrean job di PostgreSQL dan proses worker terpisah

- Status: Accepted (Phase 1); menjawab blueprint §14 keputusan terbuka #5 (implementasi antrean)
- Date: 2026-12-11
- Terkait: `backend/app/domains/agents/jobs.py`, `backend/app/worker.py`, `docker-compose.yml`

## Context
Run agent harus berjalan di luar request HTTP (panggilan model bisa 1–2 menit), dengan retry terbatas,
dead-letter, dan tanpa kehilangan pekerjaan saat proses mati. Phase 0 sudah punya PostgreSQL dan Redis; Redis
dibatasi ACL ke key `oidc:tx:*` dan `rl:*`.

## Decision
1. Tabel `app.agent_jobs` (`kind` PLAN/EXECUTE, `status` QUEUED/RUNNING/DONE/DEAD, `run_after`, `attempts`,
   `max_attempts`, `locked_by`, `locked_until`, `last_error_code`). Job dibuat **di transaksi yang sama**
   dengan run atau approval terakhir, sehingga tidak ada dual write.
2. Worker mengklaim job dengan `SELECT … FOR UPDATE SKIP LOCKED`, memberi lease 300 detik. Job RUNNING
   dengan lease habis (worker mati) dapat diklaim ulang; percobaan bertambah.
3. Error transien → `run_after = now + min(60, 2^attempt) × jitter(0.5–1.5)` detik; setelah
   `max_attempts` (3) → `DEAD` dan run `FAILED` (`WORKER_RETRIES_EXHAUSTED`). Error permanen → run gagal
   langsung, job `DONE`.
4. Circuit breaker in-process untuk provider model (5 kegagalan transien beruntun → terbuka 60 detik; job
   ditunda, bukan digagalkan).
5. Worker adalah proses kedua dari image backend (`python -m app.worker`), jaringan `data` saja, heartbeat ke
   `app.worker_heartbeats` dan file `/tmp/worker-heartbeat` (healthcheck). Sweeper berjalan di loop yang sama.
6. `agent_jobs` tidak memakai RLS (pengecualian terdokumentasi): tabel routing tanpa konten bisnis; worker
   memproses setiap run dengan konteks RLS `{business_unit_id run}`.

## Alternatives
- Celery/RQ di Redis: dual write antara commit DB dan enqueue, ACL Redis harus dibuka untuk antrean, satu
  dependensi operasional lagi. Dipertimbangkan ulang bila throughput melebihi ratusan job/menit.
- Layanan antrean terkelola (SQS/Cloud Tasks): cocok untuk produksi cloud; adapter `JobQueue` dibuat sempit
  agar bisa diganti.

## Consequences
- (+) Transaksional, mudah diuji, tidak ada infrastruktur baru.
- (−) Polling 1 detik menambah beban kecil ke PostgreSQL; cukup untuk skala satu workspace.
- (−) Worker dan API berbagi role DB runtime (RLS tetap berlaku). Role terpisah untuk worker = hardening
  berikutnya.

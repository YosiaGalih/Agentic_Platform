# ADR-007 — Topologi runtime lokal: satu origin lewat edge proxy, jaringan tersegmentasi, container dikeraskan

- Status: Accepted (Phase 0, lokal); menjadi acuan untuk staging/produksi
- Date: 2026-12-11
- Terkait: `docker-compose.yml`, `infra/`, ADR-002, ADR-004, `docs/runbooks/LOCAL_DEVELOPMENT.md`

## Context
Desain awal meneruskan `/api/*` lewat rewrite Next.js. Itu membuat server Next harus bisa menjangkau API,
alamat klien yang sampai ke API adalah alamat server Next (rate limit dan audit IP salah), dan tidak ada satu
titik untuk membatasi ukuran body, menolak Host asing, atau mencatat akses tanpa query string.

## Decision
1. **Edge reverse proxy (nginx 1.30, non-root, root FS read-only)** adalah satu-satunya pintu untuk browser:
   `127.0.0.1:3000` → `/api/*` ke `api:8000`, sisanya ke `web:3000`. Edge menimpa `X-Forwarded-For` dengan
   alamat peer, membuang `Forwarded`/`X-Forwarded-Host`/`X-Real-IP`/`X-Request-ID` dari klien, membatasi body
   1 MiB (di-buffer, diteruskan dengan `Content-Length`), menolak Host selain `localhost` dengan 421
   (proteksi DNS rebinding), dan menulis access log JSON tanpa query string dengan `request_id` dari API.
2. **API mempercayai header proxy hanya dari edge**: edge punya alamat tetap `.2` di jaringan `/28`
   `edge_api`; `FORWARDED_ALLOW_IPS` berisi alamat itu saja. Container lain yang mengirim `X-Forwarded-For`
   langsung ke API tidak dipercaya (diverifikasi).
3. **Segmentasi jaringan** (semua `internal: true` kecuali dua jaringan publikasi port): `edge_web` (edge,
   web), `edge_api` (edge, api), `data` (api, migrate, postgres, redis), `idp` (api, dev-idp). Server Next.js
   tidak bisa menjangkau API maupun internet; Postgres/Redis tidak punya egress. Hanya edge dan dev-idp
   mempublikasikan port, dan hanya di `127.0.0.1`.
4. **Hardening setiap container:** user non-root (uid 10001 untuk image kita; 70/999/101 untuk
   postgres/redis/nginx), `read_only: true` + tmpfs, `cap_drop: [ALL]`, `no-new-privileges`, `pids_limit`,
   rotasi log json-file. Image: `python:3.13.18-slim` (uv dipasang dari PyPI dengan hash ter-pin,
   `uv sync --frozen --no-dev`), file aplikasi milik root (tidak bisa diubah user runtime).
5. **PostgreSQL:** `kbt_migrator` (pemilik schema `app`, dipakai migrasi dan `sync-rbac`) dan `kbt_app`
   (runtime: tanpa superuser/`BYPASSRLS`, tidak memiliki tabel, `CONNECTION LIMIT 50`); `scram-sha-256` untuk
   semua koneksi termasuk socket lokal.
6. **Redis:** user `default` nonaktif; `kbt_api` hanya boleh `PING`, `CLIENT SETINFO`, `SET`, `GETDEL`,
   `INCRBY`, `EXPIRE`, `MULTI`, `EXEC`, `DISCARD` pada key `oidc:tx:*` dan `rl:*`; tanpa persistensi;
   `maxmemory-policy noeviction` (penuh → tulis gagal → login fail closed, bukan counter yang diam-diam hilang).
7. **Service `migrate` sekali-jalan** sebelum API: `alembic upgrade head`, `sync-rbac`, `seed-dev`,
   `audit-verify`.

## Consequences
- Perilaku lokal mendekati produksi (satu origin, proxy tepercaya, least privilege), sehingga bug konfigurasi
  muncul lebih awal. Contoh nyata: E2E pertama menemukan redis-py mengirim `INCRBY` (bukan `INCR`); ACL
  menolak, limiter API gagal-terbuka dan limiter login gagal-tertutup. Kini dijaga
  `tests/integration/test_redis_acl.py` yang menjalankan alur login nyata dengan aturan ACL yang sama.
- Subnet `10.213.47.0/28` bisa bentrok dengan jaringan di mesin developer → dapat diganti lewat
  `KBT_EDGE_NET_PREFIX` di `.env`.
- Rewrite `/api/*` di `next.config.ts` hanya tersisa sebagai fallback `next dev`; di stack Compose tidak
  pernah dipakai (web tidak bisa menjangkau API).
- Tidak ada TLS di lokal. Staging/produksi wajib: TLS di edge, HSTS (dikirim API saat `APP_ENV` hardened),
  `ALLOWED_HOSTS` dan `server_name` sesuai domain, IP edge/load balancer yang dipercaya.

## Revisit when
- Memilih platform produksi (Open Decision #2): terjemahkan topologi ini ke load balancer + jaringan privat
  + managed Postgres/Redis (TLS), dengan prinsip yang sama (satu origin, proxy tepercaya, egress dibatasi).
- Worker media/agent (Phase 1+) ditambahkan: jaringan terpisah tanpa akses ke DB selain lewat API/queue,
  tanpa Docker socket, egress allowlist.

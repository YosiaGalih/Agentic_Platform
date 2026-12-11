# Phase 1 — Integrated Office Core: Design

- **Status:** Diimplementasikan (bukti uji: `VALIDATION_REPORT.md`)
- **Tanggal:** 2026-12-11
- **Dasar:** `docs/END_TO_END_DESIGN.md` §3.3, §3.4A, §6, §8.2, §9.4, §9.7, §12.2, §13 Phase 1; `CLAUDE.md`;
  `security/SECURITY_CHECKLIST.md`; fondasi Phase 0 (`docs/phase-0/DESIGN.md`, ADR-002…007)
- **Keputusan pemilik produk (2026-12-11):** aturan approval berbasis risiko (opsi B), model Claude Opus 5.5,
  budget AI $5/hari untuk seluruh workspace dan $1 per run, PR Phase 0 di-merge lalu Phase 1 dibangun dari `main`.

## 1. Tujuan dan alasan

Phase 1 menghadirkan **kantor digital yang benar-benar bekerja**: Owner membuat task, meminta agent
orchestrator menyusun rencana, melihat rencana itu, menyetujui atau menolak tindakan berisiko, memantau run,
dan memeriksa jejak audit. Semua status yang tampil berasal dari data yang tersimpan, bukan animasi.

**Exit criteria (blueprint §13):** *Owner can create a task, see plan, approve/reject action, track runs, and
audit the result.*

Alasan urutan ini: agent adalah aktor baru yang bertindak atas nama user. Sebelum ada integrasi eksternal
nyata (Phase 2+), seluruh jalur kontrol (allowlist tool, otorisasi saat eksekusi, approval yang terikat pada
payload, budget, kill switch, audit) harus terbukti dengan tool tiruan yang efek sampingnya disimulasikan.

## 2. Goals / Non-goals / Anti-goals

**Goals**
- Registry agent di kode (satu agent: `orchestrator`) dengan batas eksplisit: jumlah panggilan model, jumlah
  tool call, waktu eksekusi, model alias, versi prompt.
- Adapter Claude di backend (worker) memakai Anthropic Messages API; kunci API hanya ada di worker.
- Mode **PLAN_ONLY** (hanya rencana) dan **PLAN_AND_EXECUTE** (rencana → approval → eksekusi terbatas).
- Empat tool tiruan yang sempit dan bertipe, dengan tingkat risiko LOW/MEDIUM/HIGH.
- Approval center: approval terikat ke hash payload yang tepat, kedaluwarsa, tidak bisa diputus dua kali,
  tidak bisa dipakai dua kali.
- Antrean kerja di PostgreSQL + proses worker terpisah: retry terbatas dengan backoff+jitter, lease,
  dead-letter, circuit breaker, sweeper.
- Budget AI: buku besar pemakaian model, reservasi biaya terburuk sebelum memanggil model, batas harian
  workspace dan per run, kill switch global dan per agent.
- Task engine: edit task dengan optimistic locking dan tabel transisi status yang eksplisit.
- Notifikasi in-app, activity feed, dashboard kantor 2D dengan status agent nyata.
- Test otomatis untuk semua kontrol, termasuk kasus *denied* dan output model yang bermusuhan.

**Non-goals (Phase 1)**
- Integrasi eksternal nyata (publish ke media sosial, kirim pesan ke klien, marketplace). Tool berisiko
  hanya **mensimulasikan** efek sampingnya dan mencatat `simulated: true`.
- Loop model yang membaca hasil tool (observasi) — ditunda ke Phase 2 (ADR-008).
- Multi-agent/delegasi, specialist agent, knowledge base/RAG, upload aset, SSE/WebSocket, 3D office.

**Anti-goals (gagal walau "berfungsi")**
- Model dapat memicu tindakan yang tidak diizinkan untuk user peminta, atau di luar business unit run.
- Approval yang bisa dipakai untuk payload berbeda dari yang dilihat approver.
- Kunci Anthropic berada di proses API, bundle frontend, log, prompt, pesan error, atau Git.
- Biaya model tanpa batas: run yang bisa memanggil model berulang tanpa reservasi budget.
- Dashboard dengan status agent acak/fabrikasi.

## 3. Pendekatan yang dipertimbangkan

| Area | Opsi | Trade-off | Dipilih |
|---|---|---|---|
| Model eksekusi | (a) **plan-then-execute**: satu panggilan model menghasilkan rencana; backend memvalidasi, meminta approval, lalu mengeksekusi langkah secara deterministik; (b) loop model penuh: hasil tool dikirim kembali ke model hingga selesai | (b) membuka kanal prompt injection lewat hasil tool, menyulitkan resume setelah approval berjam-jam, dan biaya per run sulit dibatasi; nilai tambahnya kecil selama tool masih tiruan | **(a)**; (b) di Phase 2 saat ada tool baca yang hasilnya dibutuhkan model (ADR-008) |
| Antrean | (a) tabel job PostgreSQL + `FOR UPDATE SKIP LOCKED`; (b) Celery/RQ di Redis; (c) layanan antrean terkelola | (b) dual write (DB commit vs enqueue) dan ACL Redis melebar; (c) butuh infrastruktur cloud | **(a)**: enqueue di transaksi yang sama dengan run (ADR-009) |
| Aturan approval | (A) semua tindakan berisiko oleh Owner; (B) berbasis risiko; (C) dua orang untuk HIGH | (A) Owner jadi bottleneck; (C) tim kecil belum mampu | **(B)** — keputusan pemilik produk (ADR-010) |
| Realtime | (a) polling dengan stempel waktu "terakhir diperbarui"; (b) SSE `/office/stream`; (c) WebSocket | (b)/(c) butuh koneksi panjang melalui edge, reconnection, dan otorisasi per event | **(a)** sekarang; SSE dievaluasi ulang setelah volume event diketahui (ADR-011) |
| Sumber registry agent | (a) kode + cermin DB (seperti RBAC); (b) tabel yang bisa diedit runtime | (b) eskalasi tool lewat data tanpa review | **(a)**; runtime hanya boleh mengubah `is_enabled` |

## 4. Arsitektur

```
Browser ─▶ edge ─▶ api (FastAPI)  ──┐  create run + job (1 transaksi)    ┌─────────────────┐
                                     ├────────────────────────────────────▶│ PostgreSQL      │
                    worker (proses   │  claim job (SKIP LOCKED), lease     │ runs, steps,    │
                    sama image) ─────┘◀───────────────────────────────────│ approvals, jobs,│
                         │                                                 │ ledger, events, │
                         └── HTTPS ──▶ api.anthropic.com (hanya worker)    │ notifications   │
                                                                           └─────────────────┘
```

- **api**: autentikasi, otorisasi, membuat run dan job, keputusan approval, query. Tidak memegang kunci
  Anthropic dan tidak pernah memanggil model.
- **worker** (`python -m app.worker`): mengambil job, memanggil model (job PLAN), mengeksekusi langkah
  (job EXECUTE), sweeper (expire approval, deadline run, lease basi). Hanya terhubung ke jaringan data;
  egress ke Anthropic hanya bila provider `anthropic` diaktifkan lewat override compose.
- **Provider model**: `anthropic` (produksi) atau `scripted` (lokal/E2E, deterministik, ditolak di
  staging/production oleh validasi konfigurasi).

## 5. Alur run

```
POST /agent-runs (Idempotency-Key) ─▶ RECEIVED ─job PLAN─▶ PLANNING ─▶ validasi kebijakan (POLICY_CHECK)
   ├─ ada usulan DENY ─▶ FAILED (PLAN_REJECTED_BY_POLICY), tidak ada yang dieksekusi
   ├─ PLAN_ONLY ─▶ COMPLETED (rencana tersimpan)
   └─ PLAN_AND_EXECUTE
        ├─ ada langkah MEDIUM/HIGH ─▶ WAITING_APPROVAL ─semua APPROVED─▶ job EXECUTE
        │        └─ satu REJECTED ─▶ REJECTED (approval lain CANCELLED) │ TTL habis ─▶ EXPIRED
        └─ semua LOW ─▶ job EXECUTE
job EXECUTE ─▶ RUNNING ─langkah berurutan─▶ (VERIFYING) ─▶ COMPLETED │ gagal ─▶ FAILED
Kapan pun: cancel ─▶ CANCELLED; kill switch/agent nonaktif ─▶ FAILED seketika (juga yang menunggu approval)
```

- `POLICY_CHECK` dan `VERIFYING` dijalankan di dalam transaksi PLANNING/RUNNING (tidak pernah ter-commit
  sebagai status terpisah); `WAITING_EXTERNAL` belum dipakai (belum ada integrasi). Semua status blueprint
  tetap ada di CHECK constraint agar kompatibel dengan phase berikutnya.
- **Planning (satu panggilan model):** brief task dikirim sebagai data tak tepercaya, di-escape dalam
  `<task_brief trust="untrusted">`. Model mengembalikan ringkasan teks dan blok `tool_use` = usulan langkah.
  Hasil tool **tidak pernah** dikirim balik ke model di Phase 1.
- **Validasi setiap usulan:** tool ada di allowlist agent → argumen lolos skema Pydantic strict
  (`extra=forbid`, panjang, enum) → jumlah ≤ `max_tool_calls` → **user peminta** memegang permission tool di
  business unit run → aturan bisnis. Satu DENY menggagalkan seluruh rencana (fail closed).
- **Eksekusi:** semua-atau-tidak: tidak ada langkah yang jalan sebelum semua approval diputuskan. Sebelum
  setiap langkah executor mengunci baris run lalu memeriksa ulang: status run, kill switch, agent aktif,
  deadline, user peminta masih ACTIVE dan masih memegang permission (dibaca ulang dari DB), approval
  APPROVED dan belum kedaluwarsa, hash payload dihitung ulang dari argumen tersimpan = hash approval.
  Approval lalu ditandai CONSUMED. Satu langkah = satu transaksi (status langkah + efek + audit atomik).
- **Batas:** `max_turns` = jumlah maksimum panggilan model per run (3, dihitung dari baris ledger yang
  di-commit *sebelum* memanggil model, sehingga crash pun terhitung); `max_tool_calls` = 8 usulan;
  `max_runtime_seconds` = 300 per fase aktif (planning, eksekusi). Waktu menunggu approval tidak dihitung;
  approval kedaluwarsa setelah 24 jam.

## 6. Tool (mock) Phase 1

Tool tidak pernah menerima `business_unit_id`; scope selalu dari run. Skema JSON untuk model ditulis
tangan (`strict: true`, `additionalProperties: false`), batas panjang/rentang ditegakkan oleh Pydantic.

| Tool | Risiko | Approval | Permission user peminta | Efek |
|---|---|---|---|---|
| `create_subtask_draft` v1 | LOW | tidak | `tasks.create` | Membuat task DRAFT anak di unit yang sama |
| `draft_content_brief` v1 | LOW | tidak | `tasks.create` | Menyimpan brief terstruktur sebagai output langkah |
| `send_client_message` v1 | MEDIUM | ya | `client_messages.send` | **Simulasi**: `{simulated: true, external_reference: "SIM-…"}` |
| `publish_social_post` v1 | HIGH | ya | `social_posts.publish` | **Simulasi** publish (channel, caption, hashtag, jadwal) |

Tool terlarang (tidak ada di registry, tidak bisa ditambahkan lewat data): `run_sql`, `run_shell`,
`read_any_file`, `fetch_any_url`, `publish_anything_without_policy_check`, `change_user_role`,
`transfer_money`.

## 7. Approval (aturan B)

| Risiko | Siapa boleh memutus | Step-up MFA | Self-approval |
|---|---|---|---|
| LOW | tidak perlu approval | — | — |
| MEDIUM | `approvals.decide` di unit itu **dan** permission tool di unit itu | tidak | boleh |
| HIGH/CRITICAL | `approvals.decide_high` (GLOBAL) **dan** permission tool di unit itu | ya (≤ 15 menit) | hanya pemegang role Owner global |

- Approval menyimpan payload kanonik yang tepat (JSON terurut) dan `payload_hash` = SHA-256-nya, ringkasan
  deterministik, sesi dan waktu MFA pemutus, alasan. Request approve **wajib** membawa `payload_hash` yang
  dilihat approver; berbeda → 409 (menutup ARCHITECTURE_REVIEW §3.9). Payload tidak bisa diubah setelah
  approval dibuat; perubahan rencana berarti run baru.
- Keputusan ganda → 409 (row lock run → approval, urutan kunci tetap). Approval yang sudah dipakai menjadi
  CONSUMED dan tidak bisa dipakai lagi. TTL 24 jam; sweeper menandai EXPIRED dan run menjadi EXPIRED.
- Reject berlaku untuk seluruh run (REJECTED); approval lain yang masih PENDING menjadi CANCELLED.

## 8. Budget, biaya, dan ketahanan provider

- **Ledger** `model_usage_ledger`: satu baris per panggilan model. Sebelum memanggil model, worker
  mengambil advisory lock budget lalu **mereservasi biaya terburuk** = token input (estimasi
  konservatif byte/2) × harga input tertinggi + `max_tokens` × harga output tertinggi di antara model utama
  dan model fallback. Ditolak bila total hari ini (settled + reserved) melewati `AGENT_DAILY_BUDGET_USD`
  (5.00) atau total run melewati `AGENT_RUN_BUDGET_USD` (1.00) → run FAILED `BUDGET_EXCEEDED`, model tidak
  dipanggil. Hari budget dihitung di zona WIB (UTC+7, tanpa DST; `AGENT_BUDGET_UTC_OFFSET_MINUTES=420`).
- Setelah respons: settle dengan usage aktual (input, output, cache read/write) × harga model yang benar-benar
  melayani. Bila tidak pasti (fallback, model tak dikenal) dipakai harga tertinggi. Reservasi basi diselesaikan
  oleh sweeper pada nilai reservasi (fail closed).
- API menolak pembuatan run (409 `BUDGET_EXHAUSTED`) bila budget hari ini sudah habis, dan membatasi
  20 run/jam per user (Redis).
- **Model:** alias `planner` → `claude-opus-5-5`, `effort: medium`, adaptive thinking, `max_tokens` 8000,
  timeout 120 detik, tool `strict: true`, `tool_choice: auto` (Opus 5.5 menolak tool_choice paksa), cache
  control pada blok system. **Fallback penolakan sisi server** (`fallbacks: "default"`, beta
  `server-side-fallback-2026-07-01`) aktif secara default dan dapat dimatikan dengan
  `AGENT_REFUSAL_FALLBACK=false`.
- `stop_reason`: `refusal` → FAILED `MODEL_REFUSED`; `max_tokens` → FAILED `MODEL_OUTPUT_TRUNCATED`;
  rencana kosong sah.
- Error provider: transien (timeout, koneksi, 429, 5xx/529) → retry job dengan backoff eksponensial + jitter,
  maksimal 3 percobaan, lalu dead-letter → FAILED `WORKER_RETRIES_EXHAUSTED`; permanen (400/401/403/404) →
  FAILED langsung. Circuit breaker di worker: 5 kegagalan transien beruntun → jeda 60 detik.
- Log provider hanya berisi kelas error, status HTTP, dan `request_id` — tidak pernah kunci, prompt, atau isi
  respons.

## 9. Data (migrasi `0002_agents`)

Tabel baru: `agent_definitions` (cermin registry; runtime hanya UPDATE `is_enabled`), `agent_controls`
(singleton kill switch), `agent_runs`, `agent_events` (timeline append-only), `tool_executions` (langkah
rencana), `approvals`, `notifications`, `model_usage_ledger`, `agent_jobs`, `worker_heartbeats`.
Perubahan: `tasks.version` (optimistic locking).

- RLS (`business_unit_id = ANY(app.current_business_unit_ids())`) pada semua tabel milik unit. Notifikasi
  juga dibatasi ke penerima (`recipient_user_id = app.current_user_id()`) untuk SELECT/UPDATE.
- Pengecualian RLS yang terdokumentasi: `agent_jobs` (tabel routing worker tanpa konten bisnis),
  `agent_definitions`, `agent_controls`, `worker_heartbeats` (konfigurasi/operasional global).
  Test memastikan setiap tabel ber-`business_unit_id` punya RLS kecuali daftar pengecualian eksplisit.
- Total biaya workspace dibaca lewat fungsi `SECURITY DEFINER` `app.model_usage_total(from, to)` yang hanya
  mengembalikan satu angka (worker/API tidak perlu melihat baris unit lain).
- Grant per kolom untuk role runtime; tidak ada DELETE; event dan ledger tidak bisa diubah isinya.
- Idempotensi run: `UNIQUE (requested_by, idempotency_key)` + sidik jari request (key sama, body beda → 409),
  menutup ARCHITECTURE_REVIEW §3.12 (key tidak lagi global/anonim).
- Satu run aktif per task (partial unique index). Downgrade menghapus semua objek Phase 1 (lokal/test).

## 10. Permission baru (policy-as-code)

| Permission | Scope | Owner | Admin | Operator | Finance | Viewer/Auditor |
|---|---|---|---|---|---|---|
| `tasks.update` | BU | ✓ | ✓ | ✓ | | |
| `agents.read`, `agent_runs.read`, `approvals.read` | BU | ✓ | ✓ | ✓ | ✓ | ✓ |
| `agent_runs.create`, `approvals.decide` | BU | ✓ | ✓ | ✓ | | |
| `social_posts.publish` | BU | ✓ | ✓ | Marketing | | |
| `client_messages.send` | BU | ✓ | ✓ | Sales/CS | | |
| `approvals.decide_high` | GLOBAL | ✓ | ✓ | | | |
| `agents.manage` | GLOBAL | ✓ | ✓ | | | |
| `agent_usage.read` | GLOBAL | ✓ | ✓ | | ✓ | ✓ |

`agents.manage`: mematikan agent/menghentikan semua run tanpa step-up (respons insiden harus cepat);
menyalakan kembali wajib step-up MFA.

## 11. API (`/api/v1`, semua butuh sesi; perintah butuh CSRF)

| Method & path | Keterangan |
|---|---|
| `GET /agents`, `GET /agents/{key}` | Direktori: tujuan, tool + risiko, larangan, alias model (bukan kunci), versi prompt, batas, status |
| `POST /agents/{key}/disable`, `/enable` | `agents.manage`; enable butuh step-up |
| `GET /agent-controls`, `POST /agent-controls/pause`, `/resume` | Kill switch global; resume butuh step-up |
| `GET /agent-usage` | `agent_usage.read`: pemakaian & biaya harian vs budget |
| `POST /agent-runs` | Header `Idempotency-Key` wajib; `202` |
| `GET /agent-runs`, `GET /agent-runs/{id}`, `POST /agent-runs/{id}/cancel` | Detail berisi langkah, approval, event, biaya |
| `GET /approvals`, `GET /approvals/{id}`, `POST /approvals/{id}/approve`, `/reject` | Approve membawa `payload_hash` |
| `GET /notifications`, `GET /notifications/summary`, `POST /notifications/{id}/read`, `/read-all` | In-app |
| `GET /office/activity` | Feed dari event tersimpan, kursor `seq` |
| `PATCH /tasks/{id}` | `expected_version` wajib; 409 bila versi berbeda; transisi status eksplisit |

Akses ke resource di unit lain selalu `404` (tanpa oracle keberadaan), sama seperti Phase 0.

## 12. Frontend

- **Kantor 2D**: zona departemen statis (berlabel phase), meja Orchestrator dengan status nyata
  (Idle/Planning/Working/Waiting Approval/Blocked/Failed/Paused) yang diturunkan dari run tersimpan,
  roster, activity feed, jumlah approval tertunda, status worker, stempel "terakhir diperbarui".
  `prefers-reduced-motion` dan tombol "Tampilan daftar" untuk mode tanpa animasi.
- Halaman baru: `/agents`, `/agents/runs/[id]`, `/approvals`, `/notifications`, `/tasks/[id]`.
- Polling: activity ±5 detik, detail run 2–3 detik saat aktif, notifikasi ±30 detik.
- Payload approval ditampilkan **sebagai teks** (tidak dirender sebagai HTML/markdown) dan hash payload
  ditampilkan; approve mengirim hash yang sama.

## 13. Audit

`agent_run.create`, `agent_run.cancel`, `agent_run.completed`, `agent_run.failed`, `agent.plan.recorded`,
`agent.tool.denied`, `agent.model.call` (token, biaya, stop_reason, request id provider),
`approval.requested`, `approval.approve`, `approval.reject`, `approval.expired`, `agent.tool.executed`,
`agent.kill_switch.set`, `agent.enabled.set`, `task.update`. Aksi worker dicatat sebagai actor `AGENT`
atas nama user peminta dengan `run_id`.

## 14. Keputusan yang diambil pembangun (dapat dikoreksi)

1. Satu agent (`orchestrator`); zona departemen hanya tampilan.
2. Zona waktu budget WIB tetap (UTC+7) alih-alih database zona waktu.
3. Worker memakai role database runtime yang sama dengan API (RLS tetap berlaku; kunci Anthropic hanya di
   worker). Role DB terpisah untuk worker dicatat sebagai hardening berikutnya.
4. Kill switch dan agent nonaktif menggagalkan run (bukan menahannya), agar run lama tidak tiba-tiba
   berjalan saat sistem dinyalakan lagi. Kegagalan terjadi seketika di transaksi yang membalik saklar, untuk
   semua run aktif termasuk yang menunggu approval; checkpoint worker (sebelum dan sesudah panggilan model,
   sebelum setiap langkah) dan sweeper menjadi lapis kedua.
5. Live smoke test ke Anthropic API tidak dijalankan tanpa persetujuan user (biaya nyata); adapter diuji
   dengan transport HTTP tiruan.
6. Menutup task (izin `tasks.update` di unitnya) membatalkan run aktifnya, siapa pun pemintanya. Ini satu-
   satunya pengecualian aturan cancel (peminta atau `agents.manage`): run tidak boleh bertindak atas task yang
   sudah ditutup, dan status tertutup bersifat final. Audit mencatat penutup sebagai pelaku
   `agent_run.cancel` dengan kode `TASK_CLOSED`.

## 15. Catatan *as-built* (perbedaan dari rencana, ditemukan saat implementasi)

| Area | Yang dibangun | Alasan |
|---|---|---|
| Adapter Claude | `providers/claude.py` (rencana: `anthropic.py`). Base URL dipatok `https://api.anthropic.com`; kunci diberikan eksplisit, sehingga SDK tidak membaca kredensial dari environment; `max_retries=0` | `ANTHROPIC_BASE_URL` yang diwarisi container bisa membelokkan kunci ke host lain (T-AG-08). Retry ditangani di level job agar setiap percobaan tercatat di ledger |
| Antrean | `locked_by` berisi token lease unik per klaim (`<worker_id>/<acak>`); setiap tulis ke job dan run mensyaratkan lease itu. `AGENT_JOB_MAX_ATTEMPTS` (default 3, rentang 1–10) | worker yang lease-nya diambil alih tidak boleh lagi menulis apa pun, walau ID worker-nya sama setelah restart |
| Kode kegagalan | tambahan `WORKER_ERROR` | worker gagal di luar error provider (bug) harus menghentikan run, bukan diam |
| Uang di API | string desimal 8 digit (`"0.00012300"`), bukan angka JSON | angka JSON dibaca sebagai float di browser; frontend memformat dari string tanpa float |
| Approval | satu run dapat punya beberapa approval, diurutkan menurut `step_index` di semua respons | urutan tampilan sama dengan urutan eksekusi |
| Readiness | `/readyz` menambah cek `agent_registry` (cermin DB = registry di kode) | worker/API tidak boleh melayani dengan registry yang belum di-sync |
| Modul | tambahan `guards.py` (cek ulang sebelum langkah), `lifecycle.py` (finalisasi run), `activity.py` (feed + roster), `app/core/pagination.py` (kursor bersama) | memisahkan aturan yang dipakai planner, executor, sweeper, dan API |
| Frontend | tambahan halaman `/approvals/[id]`; Knowledge Base dipindah ke Phase 2 di navigasi (sesuai non-goal); teks tak tepercaya lewat `lib/safeText.ts` (karakter tersembunyi tampil sebagai `⟦U+XXXX⟧`) | approver harus melihat isi yang sebenarnya, termasuk karakter yang biasanya tak terlihat |
| Rantai pasok | `scripts/check-hidden-unicode.py` (`make unicode-scan`, `make check`, CI) | karakter bidi literal sempat masuk ke 6 file tes Phase 1 sebelum ditemukan; tes kini memakai escape |
| Kill switch | `lifecycle.stop_active_runs` dipanggil saat pause/disable (API) dan oleh sweeper; planner memeriksa ulang `preflight` setelah model menjawab | review independen: run yang menunggu approval tidak punya checkpoint, sehingga lolos dari jeda dan berjalan setelah resume |
| Urutan lock | task dikunci `FOR NO KEY UPDATE` (bukan `FOR UPDATE`) saat update task dan saat membuat run | executor memegang lock run sambil menyisipkan subtask yang FK-nya mengambil `KEY SHARE` pada task induk; `FOR UPDATE` membentuk deadlock dengan penutupan task |
| Approval HIGH | step-up MFA juga untuk menolak, sesuai ADR-010 §3 ("pemutus") | review independen: kode hanya memeriksa step-up saat menyetujui |
| Idempotensi run | kunci dicari ulang setelah lock task | retry bersamaan dengan kunci yang sama mendapat 409 alih-alih replay |
| Ledger | `settle`/`close_failed_call`/`settle_abandoned` melaporkan baris yang benar-benar berubah; run hanya ditambah biaya yang benar-benar di-settle; audit "abandoned" hanya bila ada yang di-settle | biaya run terhitung ganda bila sweeper lebih dulu men-settle panggilan yang lambat |
| Estimasi token | 1 token per byte UTF-8 (+1.000) | batas atas tokenizer byte-level; estimasi lama (1 per 2 byte) bisa di bawah tagihan untuk brief berisi karakter 4-byte |
| Worker | `jobs.bury` mengembalikan apakah lease masih dipegang; run hanya digagalkan bila ya | worker yang lease-nya hilang sempat bisa menggagalkan run milik worker lain |
| Tes | nama file tes berbeda dari rencana (mis. `test_agent_prompts_pricing.py`, `test_agent_providers.py`, `test_agent_db_security.py`); pemetaan ada di `VALIDATION_REPORT.md` | pengelompokan per perilaku, bukan per modul |

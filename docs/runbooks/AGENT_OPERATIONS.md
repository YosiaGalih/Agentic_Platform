# Runbook — Operasi AI agent (Phase 1)

- **Lingkup:** worker agent (`python -m app.worker`), provider model (`scripted` / `anthropic`), antrean
  `agent_jobs`, budget AI, kill switch, approval yang macet. Lokal (Docker Compose); bagian produksi ditandai
  **[PRODUKSI]** dan belum tervalidasi karena belum ada lingkungan produksi.
- **Terkait:** `docs/phase-1/DESIGN.md`, ADR-008…011, `security/THREAT_MODEL_PHASE1.md`, `INCIDENT_RESPONSE.md`,
  `SECRET_MANAGEMENT.md`.

## 1. Komponen dan siapa memegang apa

| Komponen | Peran | Secret yang dipegang |
|---|---|---|
| `api` | membuat run + job (satu transaksi), keputusan approval, query | tidak pernah kunci Anthropic (ditolak saat start) |
| `worker` | ambil job (`SKIP LOCKED` + lease), panggil model (job PLAN), eksekusi langkah (job EXECUTE), sweeper | `agent_worker_database_url` (role `kbt_agent_worker`, dipasang sebagai `database_url`), `audit_hmac_keys`; `anthropic_api_key` **hanya** dengan override |
| PostgreSQL | sistem pencatat: run, langkah, approval, event, ledger, job, heartbeat | — |

Worker tidak memakai Redis dan tidak punya route ke internet kecuali override Anthropic aktif.

## 2. Menjalankan

```bash
make up                 # stack lengkap, worker dengan provider scripted (tanpa biaya, deterministik)
make worker-logs        # log JSON worker
```

Provider Claude (biaya nyata, hanya lokal):

```bash
make anthropic-key      # sekali: kunci diminta tanpa echo, disimpan di .secrets/anthropic_api_key (0644, dir 0700)
make up-anthropic       # docker-compose.yml + docker-compose.anthropic.yml
```

- `make anthropic-key` menolak nilai yang tidak diawali `sk-ant-`, terlalu pendek, atau berspasi; tidak pernah
  mencetak kunci. `scripts/anthropic-key.sh --remove` menghapusnya.
- Kunci dibaca saat worker start. Setelah mengganti kunci: `make up-anthropic` lagi (worker dibuat ulang).
- Kembali ke scripted: `make up` (override tidak dipakai, worker dibuat ulang tanpa kunci dan tanpa egress).
- Definisi agent ada di kode (`registry.py`); `migrate` menjalankan `sync-agents` setiap `make up`
  (Phase 2: Orchestrator v2 dengan `draft_creative_brief` dan `draft_storyboard`). `is_enabled` tidak
  disentuh. **[PRODUKSI]** jalankan `python -m app.cli sync-agents` setelah migrasi di setiap deploy.

## 3. Sinyal kesehatan

| Sinyal | Cara membaca | Normal |
|---|---|---|
| Readiness API | `docker compose exec -T api python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/readyz').read().decode())"` | `database`, `redis`, `rbac_mirror`, `agent_registry` semuanya `true` |
| Healthcheck worker | `docker compose ps worker` | `healthy` (file heartbeat < 60 detik) |
| Heartbeat di DB | dashboard kantor → status worker; atau query §8 | `last_seen_at` beberapa detik terakhir |
| Antrean | query §8 | tidak ada `QUEUED` yang tua, tidak ada `DEAD` baru |
| Biaya | halaman `/agents` → *Pemakaian & budget AI hari ini*, atau `GET /api/v1/agent-usage` (izin `agent_usage.read`) | jauh di bawah $5/hari |
| Audit | `make audit-verify`; halaman Audit, filter aksi `agent.model.call`, `agent.tool.executed`, `agent.budget.exceeded` | rantai ok |

Event log worker yang penting: `worker_started`/`worker_stopped`, `job_transient_failure`, `job_failed`,
`circuit_breaker_open`, `worker_loop_error`, `sweep_errors`, `tool_handler_failed`, dan dari adapter Claude
`model_call_failed` (hanya kode error, status HTTP, `transient`, request id provider). **Prompt, respons model,
dan kunci tidak pernah di-log.**

## 4. Kill switch (berhenti darurat)

| Tindakan | Siapa | Step-up MFA | Efek |
|---|---|---|---|
| Jeda semua run (`/agents` → *Jeda semua run*, atau `POST /api/v1/agent-controls/pause`) | `agents.manage` (Owner/Admin) | tidak | semua run aktif langsung gagal (`AGENTS_PAUSED`), termasuk yang menunggu approval (approval PENDING → CANCELLED); jumlahnya tercatat di audit (`runs_stopped`); run baru ditolak (409); approve ditolak. Checkpoint worker dan sweeper menjadi lapis kedua |
| Izinkan kembali (`POST /api/v1/agent-controls/resume`) | `agents.manage` | **ya** (≤ 15 menit) | run baru diterima lagi; run yang sudah gagal **tidak** dilanjutkan |
| Nonaktifkan agent (`POST /api/v1/agents/orchestrator/disable`) | `agents.manage` | tidak | semua run aktif agent itu langsung gagal (`AGENT_DISABLED`), termasuk yang menunggu approval |
| Aktifkan agent (`/enable`) | `agents.manage` | **ya** | — |

Semua perubahan teraudit (`agent.kill_switch.set`, `agent.enabled.set`) dengan alasan. Pakai kill switch lebih
dulu bila ada keraguan (prompt injection yang dicurigai, biaya melonjak, provider berperilaku aneh), baru
investigasi (fail closed). Jeda semua run juga menahan semua otomatisasi, termasuk yang tidak memakai AI
(`AUTOMATION_OPERATIONS.md` §4). Video otomatis **menunggu** di langkahnya dan lanjut setelah diizinkan kembali; video baru
ditolak (`VIDEO_OPERATIONS.md` §3).

## 5. Budget dan biaya

- Batas: `AGENT_DAILY_BUDGET_USD` (default 5.00, seluruh workspace) dan `AGENT_RUN_BUDGET_USD` (default 1.00).
  Hari budget = hari kalender WIB (`AGENT_BUDGET_UTC_OFFSET_MINUTES=420`).
- Sebelum setiap panggilan model, worker mereservasi biaya **terburuk** di `model_usage_ledger`; sesudahnya
  diselesaikan dengan usage aktual. Panggilan yang crash diselesaikan sweeper pada nilai reservasi.
- Budget habis: run baru ditolak `BUDGET_EXHAUSTED` (409), run yang akan memanggil model gagal
  `BUDGET_EXCEEDED` (audit `agent.budget.exceeded`). Tidak ada override di UI: mengubah batas = mengubah
  konfigurasi dan membuat ulang **api, worker, dan scheduler** (keputusan Owner, catat di tiket). Untuk compose, isi
  kedua nilai di `.env`, lalu `make up`. Nilainya harus sama di ketiganya: penjadwal yang masih memakai batas lama
  memberi peringatan 80 % yang keliru atau menahan ide mingguan padahal budget masih ada.
- Harga per model ada di `backend/app/domains/agents/pricing.py`. Model yang tidak ada di tabel dihargai
  plafon (fail closed). Perubahan harga provider = perubahan kode yang direview.
- Rate limit: 20 run per user per jam (`AGENT_RUNS_PER_USER_PER_HOUR`).
- **Evaluasi** (`/api/v1/agent-evals`) punya batas sendiri: `AGENT_EVAL_DAILY_BUDGET_USD` untuk semua evaluasi
  satu hari WIB (default 0 = model asli dimatikan; simulator tidak butuh budget), ditambah batas per evaluasi yang
  diisi Owner saat memulai. Nilainya harus sama di api dan worker (`.env` untuk compose). Biayanya tidak mengurangi
  budget run biasa. Worker mengerjakan evaluasi hanya saat tidak ada job yang siap; kill switch menundanya.
  Cara menjalankannya: `AUTOMATION_OPERATIONS.md` §1.
- **Otomatisasi AI** paling banyak US$1 per hari per otomatisasi, di dalam budget workspace. Owner diberi tahu sekali
  sehari saat biaya hari itu melewati 80 % budget workspace (dikirim penjadwal).
- **Video Otomatis (Phase 7)** punya batas sendiri per versi dan per hari (`VIDEO_VERSION_BUDGET_USD`,
  `VIDEO_DAILY_BUDGET_USD`), di luar budget workspace: `VIDEO_OPERATIONS.md` §5.
- **Run pada task berproyek video (Phase 2)** membawa proyek, brief, katalog aset, dan skema tool kreatif, jadi
  reservasinya lebih besar (§10). Dengan budget run bawaan $1, run kreatif hanya mendapat **satu** panggilan
  model. Satu timeout (ditagih pada nilai reservasi) membuat retry-nya ditolak `BUDGET_EXCEEDED`. Teks
  maksimum dengan karakter 4-byte tidak bisa direncanakan sama sekali. Bila run kreatif dipakai rutin,
  rekomendasinya `AGENT_RUN_BUDGET_USD=2.00` (keputusan Owner seperti di atas). Budget harian tetap
  membatasi total.

## 6. Kode kegagalan run

| `failure_code` | Arti | Tindakan |
|---|---|---|
| `PLAN_REJECTED_BY_POLICY` | ≥ 1 usulan model ditolak (tool tidak diizinkan, argumen tidak valid, izin user kurang, melebihi batas) | lihat event `plan.recorded` dan audit `agent.tool.denied`; curigai prompt injection bila tool aneh diusulkan |
| `BUDGET_EXCEEDED` | reservasi melewati budget hari ini atau run | §5 |
| `AGENTS_PAUSED`, `AGENT_DISABLED` | kill switch / agent nonaktif | §4 |
| `TURN_LIMIT_REACHED`, `DEADLINE_EXCEEDED` | batas panggilan model atau waktu per fase | normalnya karena retry provider beruntun; periksa log `model_call_failed` |
| `MODEL_REFUSED`, `MODEL_OUTPUT_TRUNCATED` | `stop_reason` refusal / max_tokens | tetap ditagih; ubah brief bila perlu |
| `MODEL_ERROR` | error permanen provider (400/401/403/404) | 401/403: kunci salah atau dicabut → §7 |
| `WORKER_RETRIES_EXHAUSTED` | error transien setelah `AGENT_JOB_MAX_ATTEMPTS` (3) percobaan | cek status provider dan jaringan worker |
| `WORKER_ERROR` | worker gagal memproses job di luar error provider (bug) | log `job_failed`/`worker_loop_error`, buat issue |
| `REQUESTER_NOT_AUTHORIZED` | user peminta di-suspend atau kehilangan izin sebelum langkah dijalankan | sesuai desain |
| `APPROVAL_INVALID` | approval tidak cocok/kedaluwarsa saat eksekusi | run baru bila masih diperlukan |
| `TOOL_FAILED` | tool menolak argumen di aturan bisnis; tulisan langkah itu di-rollback | lihat `error_code` langkah |
| `TASK_CLOSED` | task ditutup saat run aktif | sesuai desain |
| `AUTOMATION_STOPPED` | otomatisasi dimatikan atau ditangguhkan setelah run-nya dibuat | sesuai desain; rencana dibuang, panggilan yang sudah terjadi tetap ditagih |
| `EVALUATION_REQUIRED` | mesin worker (penyedia, model, effort) belum lulus evaluasi otomatisasi; model tidak dipanggil | jalankan evaluasi untuk mesin itu, lalu mulai uji coba lagi |

## 7. Kunci Anthropic bocor atau dicurigai bocor

1. **Jeda semua run** (§4).
2. Cabut kunci di Anthropic Console, buat kunci baru, simpan dengan `make anthropic-key`, lalu `make up-anthropic`.
3. Periksa pemakaian di Console untuk periode paparan; bandingkan dengan ledger
   (`GET /api/v1/agent-usage` per hari) — pemakaian di Console yang tidak ada di ledger berarti dipakai pihak lain.
4. Ikuti `INCIDENT_RESPONSE.md` (secret yang pernah masuk Git dianggap publik).

**[PRODUKSI]** kunci disimpan di secret manager, di-mount hanya ke worker, dengan egress proxy yang hanya
mengizinkan `api.anthropic.com:443` (T-AG-08).

## 8. Antrean dan run macet

Query (superuser, **tidak tercatat di audit** — catat di tiket):

```bash
docker compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql --host=127.0.0.1 --username=postgres --dbname=kbt -v ON_ERROR_STOP=1' <<'SQL'
SELECT status, kind, count(*) FROM app.agent_jobs GROUP BY 1, 2 ORDER BY 1, 2;
SELECT id, run_id, kind, attempts, last_error_code, updated_at FROM app.agent_jobs WHERE status = 'DEAD' ORDER BY updated_at DESC LIMIT 20;
SELECT worker_id, provider, version, last_seen_at FROM app.worker_heartbeats ORDER BY last_seen_at DESC LIMIT 5;
SELECT status, count(*) FROM app.agent_runs GROUP BY 1 ORDER BY 1;
SELECT all_runs_paused, reason, updated_at FROM app.agent_controls;
SQL
```

- Job `RUNNING` dengan worker mati: lease (`WORKER_JOB_LEASE_SECONDS`, default 300) habis → sweeper
  mengembalikannya ke antrean atau menguburnya (`DEAD`) bila percobaan habis; run lalu FAILED. Jangan mengubah
  baris job/run dengan SQL: pakai cancel run (`POST /api/v1/agent-runs/{id}/cancel`, peminta atau
  `agents.manage`).
- Run `WAITING_APPROVAL` tidak memakai waktu eksekusi; approval kedaluwarsa setelah 24 jam
  (`AGENT_APPROVAL_TTL_SECONDS`) dan run menjadi `EXPIRED`.
- Satu task hanya boleh punya satu run aktif; run baru ditolak `RUN_ALREADY_ACTIVE` sampai yang lama selesai
  atau dibatalkan.

## 9. Dugaan prompt injection atau perilaku model aneh

1. Jeda semua run (§4). Jangan menyetujui approval yang tertunda dari run terkait.
2. Buka `/agents/runs/{id}`: rencana (`plan.recorded`, trust UNTRUSTED), argumen tiap langkah, dan payload
   approval ditampilkan sebagai teks; karakter tersembunyi tampil sebagai `⟦U+XXXX⟧`.
3. Tolak approval terkait dengan alasan; run menjadi REJECTED dan tidak ada langkah yang dijalankan.
4. Periksa audit `agent.tool.denied` untuk usulan yang ditolak (input disimpan teredaksi sebagai bukti).
5. Catat brief yang memicu (dari task) di tiket; tambahkan sebagai kasus tes adversarial
   (`backend/tests/integration/test_agent_adversarial.py`).

## 10. Smoke test ke API Anthropic asli (opsional, biaya nyata)

Hanya dengan persetujuan Owner. Angka di bawah dihitung dengan `pricing.py` untuk brief ±400 karakter:

- reservasi terburuk per panggilan **±US$0,49** (estimasi 1 token per byte ditambah 1.000, dihargai sebagai
  cache write plafon + 8.000 token output plafon, ×2 percobaan karena fallback penolakan aktif; setengahnya
  bila `AGENT_REFUSAL_FALLBACK=false`). Deskripsi terpanjang (10.000 karakter 4-byte) memberi ±US$0,99,
  masih di bawah budget run. Reservasi diganti biaya aktual saat settle;
- run ide mingguan otomatis (Phase 6): ±US$0,50. Run stock, klien, dan Kopi dengan isian terbesar yang sah: ±US$0,79,
  ±US$0,81, dan ±US$0,98 (dihitung ulang untuk `orchestrator.v6`, 2026-12-25);
- run marketing (Phase 8, `orchestrator.v7`, 2026-12-31): ±US$0,73 dengan bahan terbesar. **Owner di unit Kopi melihat bahan
  marketing dan katalog Kopi sekaligus:** dengan keduanya penuh, uraian sampai 3.000 huruf memberi ±US$0,99; yang lebih panjang
  ditolak `BUDGET_EXCEEDED` sebelum ada biaya. Pendekkan uraiannya, atau Owner menaikkan `AGENT_RUN_BUDGET_USD`;
- potongan dokumen Knowledge Base (Phase 9, `orchestrator.v8`): dari paling banyak tiga dokumen, bersama-sama menambah ±US$0,07 pada cadangan. Bila tidak muat dalam budget run,
  potongan paling lemah dilepas dulu; run-nya tetap jalan (`KNOWLEDGE_OPERATIONS.md` §5);
- run pada task berproyek video (Orchestrator v2, Phase 2): ±US$0,56 dengan brief pendek dan 2 aset,
  ±US$0,64 dengan 50 aset, ±US$0,91 bila semua teks proyek dan task maksimum (ASCII), ±US$1,72 bila
  maksimum dengan karakter 4-byte. Dihitung oleh `tests/unit/test_agent_prompts_pricing.py`; akibatnya di §5;
- biaya aktual terukur (smoke test 2026-12-12, dua rencana Orchestrator): ±310 token input, ±1.900 token output
  (termasuk *thinking*), 2.104 token cache write untuk system prompt + tool → **±US$0,05 per rencana**. Cache
  write hanya terjadi bila rencana sebelumnya lebih dari 5 menit lalu; dalam 5 menit prefix dibaca dari cache.

Akibatnya budget run $1 menampung paling banyak dua reservasi run biasa yang belum di-settle sekaligus
(run kreatif: satu): dua panggilan yang timeout (ditagih penuh pada nilai reservasi) membuat panggilan ketiga
ditolak `BUDGET_EXCEEDED`.
Kegagalan membuka koneksi (DNS, TCP, TLS, proxy) tidak ditagih: kode `connect_failed`/`connect_timeout`,
`request_sent: false` di log dan audit, dan setelah 3 percobaan run gagal `WORKER_RETRIES_EXHAUSTED`. Bila itu
yang muncul, periksa DNS, CA, dan proxy worker, bukan kuncinya. Contoh nyata: di lingkungan yang mencegat TLS
(proxy perusahaan, sandbox cloud) container worker tidak mempercayai CA pencegat sehingga handshake gagal.

1. `make anthropic-key`, lalu `make up-anthropic`; pastikan `docker compose ps worker` healthy dan log
   `worker_started` menyebut provider `anthropic`.
2. Buat task KOPI uji, jalankan **Rencana saja**; tunggu status *Selesai* atau kode kegagalan.
3. Periksa `/agents` → biaya hari ini, dan audit `agent.model.call` (`usage`, `cost_usd`, `stop_reason`,
   `provider_request_id`). Bila TLS ke api.anthropic.com dicegat (proxy perusahaan, sandbox), worker gagal
   dengan `connect_failed`: pasang CA pencegat ke worker lewat override Compose lokal (volume file CA dan
   `SSL_CERT_FILE`), jangan matikan verifikasi TLS.
4. Kembali ke scripted: `make up`; hapus kunci lokal bila tidak dipakai lagi (`scripts/anthropic-key.sh --remove`).

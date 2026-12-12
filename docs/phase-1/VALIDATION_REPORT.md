# Laporan Validasi — Phase 1 (Integrated Office Core)

- **Tanggal:** 2026-12-11.
- **Kode yang divalidasi:** commit `bbcb352` (di atas `main` `a65d0bb`), ditambah commit perbaikan hasil review
  independen (§6 butir 7) dan commit perbaikan smoke test (§6 butir 8 dan 9). Angka tes di laporan ini berasal dari
  kode terakhir, kecuali disebut lain.
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan
  disebut di §7. Label keyakinan: **[Pasti]** berarti ada output perintah, **[Kemungkinan Besar]** berarti
  inferensi kuat, **[Menebak]** berarti asumsi.

## 0. Dua hal yang perlu diketahui lebih dulu

1. **Model eksekusi menyimpang dari blueprint.** Blueprint menggambarkan *bounded tool loop* (hasil tool dikirim
   kembali ke model sampai selesai). Phase 1 memakai **plan-then-execute**: satu panggilan model menghasilkan
   rencana, backend memvalidasi, manusia menyetujui, executor deterministik menjalankan, dan hasil tool **tidak
   pernah** dibaca model (ADR-008). Akibatnya agent belum bisa bereaksi terhadap hasil langkahnya sendiri. Loop
   observasi dijadwalkan ke Phase 2, saat ada tool baca yang hasilnya dibutuhkan model.
2. **API Anthropic asli sudah dipanggil, tetapi baru 2 kali.** Smoke test dengan kunci Owner (2026-12-12, §4):
   satu run *Rencana saja* dan satu run *Rencana & eksekusi* dengan approval MEDIUM dan HIGH, keduanya selesai
   lewat worker Docker. Parameter request (thinking adaptive, effort, tool strict, fallback penolakan) diterima API
   **[Pasti]**. Dua kali bukan bukti kualitas rencana atau stabilitas: perilaku model pada brief lain, penolakan,
   dan fallback belum pernah terjadi secara nyata. Smoke test menemukan 3 bug (§6 butir 8 dan 9). Kunci yang
   dipakai sempat ditempel di percakapan, jadi harus dirotasi (§7).

## 1. Ringkasan

| Area | Hasil |
|---|---|
| Exit criteria Phase 1 (Owner membuat task, melihat rencana, menyetujui/menolak, memantau run, mengaudit hasil) | terpenuhi di E2E (§3.3, §3.5) **[Pasti]** |
| Backend: ruff, format, mypy strict, bandit, pip-audit | lulus **[Pasti]** |
| Backend: tes unit + integrasi terhadap PostgreSQL 18 dan Redis 8 | **660 lulus**, branch coverage **92,36 %** (gate ≥ 85 %) **[Pasti]** |
| Dev IdP: lint, tipe, 36 tes | lulus **[Pasti]** |
| Frontend: eslint, tsc, 161 tes Vitest, build dengan canary secret, npm audit | lulus **[Pasti]** |
| E2E: 16 skenario Playwright (10 Phase 0 + 6 Phase 1) terhadap stack Compose dengan image yang dibangun ulang setelah perbaikan review | **16 lulus** **[Pasti]** |
| `make check` sebagai satu perintah (termasuk gitleaks dan pemindai Unicode) | `make check exit: 0` pada `bbcb352`, lagi setelah perbaikan review (648 tes backend), dan lagi setelah perbaikan smoke test (660 + 36 + 161 tes, coverage 92,36 %, gitleaks 29 commit) **[Pasti]** |
| Rantai audit setelah E2E (`make audit-verify`) | ok, 292 entri (kumulatif empat putaran E2E dan empat smoke run pada database stack yang sama) **[Pasti]** |
| Worker tanpa override tidak punya jalur internet | terbukti (DNS gagal, IP publik *unreachable*) **[Pasti]** |
| Review independen seluruh branch (read-only, `a65d0bb..bbcb352`) | 9 temuan: 1 penting, 8 minor. 8 diperbaiki dengan tes yang lebih dulu gagal; 1 (#4) perilaku yang disengaja, kini didokumentasikan dan dikunci tes (§6 butir 7) **[Pasti]** |
| Panggilan nyata ke API Anthropic | 2 run nyata selesai (rencana saja; rencana + eksekusi dengan 2 approval), total biaya nyata ±US$0,10; ditambah smoke test kunci palsu. 3 bug ditemukan dan diperbaiki (§6 butir 8–9) **[Pasti]** |
| CI GitHub untuk PR Phase 1 | 5 job hijau pada `76b889a`, `ac9d6fa` (perbaikan review), dan `6e56b3c` (biaya koneksi); commit perbaikan smoke test nyata: lihat status check PR. `main` belum diproteksi |

## 2. Lingkungan uji lokal

- Container Linux; Docker Compose project `kbt-office`; image `kbt-api:dev`, `kbt-web:dev`, `kbt-dev-idp:dev`
  dibangun ulang dari commit yang divalidasi (`make build`, dengan CA proxy lokal sebagai build secret).
- PostgreSQL 18.7 dan Redis 8.12.2 (stack), plus container tes terpisah `kbt-test-pg` (127.0.0.1:55432) dan
  `kbt-test-redis` (127.0.0.1:56379) untuk pytest.
- Python 3.13 + uv (lockfile beku), Node.js dengan `npm ci`, Chromium bawaan lingkungan
  (`PW_CHROMIUM_PATH=/opt/pw-browsers/chromium`, karena versi Playwright proyek berbeda dari browser yang
  terpasang; CI memasang browsernya sendiri).
- Worker berjalan dengan provider `scripted` (tanpa kunci, tanpa egress).

## 3. Gate otomatis (lokal)

### 3.1 Backend

| Perintah | Hasil |
|---|---|
| `ruff check app migrations tests` | `All checks passed!` |
| `ruff format --check app migrations tests` | awalnya 1 file perlu diformat (`migrations/versions/0002_agents.py`, hanya pemecahan baris); setelah `ruff format`: `129 files already formatted` |
| `mypy` (strict) | `Success: no issues found in 82 source files` |
| `bandit -q -r app -c pyproject.toml` | exit 0 (hanya peringatan lama `nosec B104` tanpa temuan di `app/core/config.py`) |
| `pip-audit --strict` | `No known vulnerabilities found` |
| `pytest --cov --cov-fail-under=85` | `660 passed in 156.54s`; `Required test coverage of 85% reached. Total coverage: 92.36%` (sebelum perbaikan review: 634 lulus, 92,19 %; setelahnya 648, 92,35 %) |

Tes baru Phase 1 (fungsi tes; kasus parametrik tidak dihitung terpisah):

| File | Isi utama | Fungsi |
|---|---|---|
| `integration/test_agent_flow.py` | PLAN_ONLY, LOW tanpa approval, MEDIUM/HIGH menunggu approval, self-approval, reject, kedaluwarsa, cancel, task ditutup, feed dan roster per unit, rantai audit | 11 |
| `integration/test_agent_adversarial.py` | usulan terlarang, input teredaksi sebagai bukti, batas tool call, respons tak terpakai tetap ditagih, bidi/kontrol dari model, brief dibekukan dan dipagari, retry/timeout/crash/permanen, budget run/harian/bersamaan, izin peminta dicabut, langkah diubah setelah approval, kill switch, deadline, rollback tool; dari review: rencana yang kembali setelah kill switch dibuang, sweeper menghentikan run yang lolos dari API, settlement tidak dihitung ganda; dari smoke test: koneksi gagal tidak ditagih dan tidak menghabiskan budget, jumlah token di audit tidak teredaksi | 26 |
| `integration/test_approvals.py` | scope, payload yang tepat, izin tool pemutus, menunggu semua approval, reject membatalkan yang lain, approve saat jeda, balapan approve vs cancel, reject HIGH butuh step-up | 8 |
| `integration/test_agent_jobs.py` | klaim bersamaan, lease per klaim, lease hilang, job beracun dikubur, satu job terbuka per run, backoff, worker tanpa lease tidak bisa menggagalkan run | 7 |
| `integration/test_agent_runs_api.py` | idempotensi, format key, field tak dikenal, role baca saja, unit lain 404, daftar/paging, konflik status, budget habis, rate limit, cancel, uang sebagai string desimal, retry bersamaan dengan key yang sama | 12 |
| `integration/test_agent_controls_api.py` | registry dan kontrol, hanya pengelola yang bisa mengubah, resume butuh step-up, validasi alasan, laporan pemakaian, jeda/nonaktif menggagalkan run yang menunggu approval | 6 |
| `integration/test_agent_db_security.py` | RLS di setiap tabel unit, role runtime, isolasi riwayat, notifikasi per penerima, tautan internal, fungsi total biaya, satu run aktif per task, FK unit yang sama | 12 |
| `integration/test_notifications_api.py` | penerima yang berhak, tandai milik sendiri, paging, sesi + CSRF | 4 |
| `integration/test_task_update.py` | versi naik + audit, versi basi 409, transisi, body tidak valid, versi integer ketat, hanya editor unit, menutup task membatalkan run (termasuk run orang lain), tanpa deadlock dengan executor | 9 |
| `unit/test_agent_tools.py` | allowlist, risiko → approval, alias model, skema strict = validator, normalisasi, argumen tidak valid | 11 |
| `unit/test_agent_providers.py` | parameter request (thinking adaptive, effort, tool strict, fallback), stop reason, error HTTP tanpa retry SDK, request yang tidak pernah terkirim dibedakan, iterasi tanpa model dihargai sebagai model yang diminta, kunci tidak bocor, base URL dipatok, provider scripted | 12 |
| `unit/test_agent_prompts_pricing.py` | system prompt, brief di-escape, sidik jari prompt, harga Decimal, reservasi terburuk, biaya fallback, hari WIB, estimasi input batas atas untuk tokenizer byte-level | 10 |
| `unit/test_agent_config.py` | default budget/model, batas agent, API tidak memuat kunci, konfigurasi worker fail closed | 7 |
| `unit/test_agent_worker_units.py` | backoff + jitter, circuit breaker, status roster, ringkasan penyelesaian, pemilihan provider | 5 |

File Phase 0 yang diperbarui: `test_policy.py` (matriks permission Phase 1), `test_auth_flow.py`,
`test_business_unit_isolation.py`, `test_health_and_cli.py` (cek `agent_registry`, `sync-agents`).

### 3.2 Dev IdP dan frontend

| Perintah | Hasil |
|---|---|
| dev IdP: `pytest`, `ruff check`, `ruff format --check`, `mypy` | `36 passed`; lulus; lulus; `no issues found in 1 source file` |
| frontend: `npx vitest run` | `Test Files 13 passed (13)`, `Tests 161 passed (161)` |
| frontend: `npx tsc --noEmit` | exit 0 |
| frontend: `npm run lint` (`eslint --max-warnings=0 .`, termasuk tes dan E2E) | exit 0 |
| `make bundle-check` (build dengan 4 canary secret, termasuk `ANTHROPIC_API_KEY`) | `scanned 1678 build files for 4 canary value(s) and 51 source files for NEXT_PUBLIC_* references` → `OK` |
| `npm audit --omit=dev` | `found 0 vulnerabilities` |

Tes Vitest baru/diubah: `office.test.tsx` (8 status roster, tanpa data fabrikasi, kill switch, worker, tampilan
daftar, feed tak tepercaya), `approvals.test.tsx` (payload sebagai teks, approve mengirim hash + CSRF, reject
wajib alasan, tidak bisa memutus, step-up, `PAYLOAD_MISMATCH`, ID bukan UUID tidak memanggil API),
`runs.test.tsx` (Idempotency-Key sama saat retry, budget habis, rencana sebagai teks, cancel, kode kegagalan),
`taskDetail.test.tsx` (hanya field yang berubah + `expected_version`, konflik versi, transisi status, task
tertutup, pengguna baca saja, ID bukan UUID), `agents.test.tsx` (kontrak agent, budget, jeda dengan alasan,
alasan dengan karakter tersembunyi, tanpa kontrol untuk pembaca, halaman ditolak tanpa `agents.read`),
`notifications.test.tsx`, `safeText.test.ts`, `nav.test.ts`, `api.test.ts` (header Idempotency-Key hanya untuk
metode tidak aman, `api.patch`, pesan error Phase 1).

### 3.3 End-to-end (`PW_CHROMIUM_PATH=/opt/pw-browsers/chromium npx playwright test`)

`16 passed (35.7s)` terhadap stack yang dibangun ulang dari kode terakhir (setelah perbaikan review:
`16 passed (40.9s)`; putaran pertama: `16 passed (36.8s)`).

| Skenario Phase 1 | Yang dibuktikan |
|---|---|
| Owner merencanakan task KOPI, menyetujui aksi MEDIUM dan HIGH, run selesai dan teraudit | task dibuat lewat UI; run *Rencana & eksekusi* dengan `Idempotency-Key`; status *Menunggu approval* dengan 5 langkah dan 0 yang sudah jalan; 2 approval dengan hash 64-hex; setiap approve mengirim hash yang tampil; run *Selesai* dengan 5 langkah SUCCEEDED dan event `run.completed`; halaman Audit memuat `approval.approve` untuk kedua approval dan `agent.tool.executed` untuk kelima langkah |
| Owner melihat run selesai di notifikasi, daftar run, dan kantor | meja Orchestrator dan status worker tampil; notifikasi menaut ke run; daftar run di halaman task |
| Operator Stock tidak bisa membuka run atau approval KOPI | API → 404, 404, 404; halaman run menampilkan "Data tidak ditemukan." tanpa judul task |
| Owner menolak pesan klien dengan alasan | tanpa alasan tidak ada request; run *Ditolak*; alasan tampil; 3 langkah CANCELLED, tidak ada yang jalan |
| Kill switch menghentikan run baru sampai Owner mengizinkan kembali | jeda dengan alasan; kantor menampilkan "Kill switch aktif" + alasan; start run ditolak dengan pesan kill switch; resume (step-up); run *Rencana saja* lalu selesai dengan 2 langkah PROPOSED |
| Halaman Phase 1 berjalan di bawah CSP nonce | `/agents`, `/approvals`, `/notifications`, detail task, run, approval: tanpa pelanggaran CSP di konsol |

Skenario Phase 0 tetap lulus. Satu assertion diubah karena perilaku yang disengaja: panel agent tidak lagi
"Belum aktif"; kini memeriksa meja Orchestrator.

### 3.4 Secret dan karakter tersembunyi

| Pemeriksaan | Hasil |
|---|---|
| `python3 scripts/check-hidden-unicode.py` (semua file yang dilacak Git) | `no hidden Unicode characters in source files` |
| gitleaks (riwayat Git penuh, termasuk commit Phase 1) | `make check` setelah perbaikan review: `27 commits scanned` … `no leaks found`; perubahan commit perbaikan dipindai sebelum commit dengan `gitleaks git --staged`: `no leaks found` |
| log worker sejak dibuat ulang sampai setelah E2E (worker hanya mencatat start/stop, warning, dan error) | 1 baris (`worker_started`, provider `scripted`); 0 warning/error; pola `sk-ant`, `authorization:` tidak ada |

### 3.5 Pemetaan exit criteria

| Kriteria | Bukti |
|---|---|
| Owner membuat task | E2E skenario 1 (form `/tasks`), `test_edits_bump_the_version_and_are_audited` |
| melihat rencana | E2E: `plan-summary`, 5 langkah dengan argumen; `test_plan_only_run_records_the_plan_and_executes_nothing` |
| menyetujui/menolak aksi | E2E skenario 1 (approve MEDIUM + HIGH) dan 4 (reject); `test_medium_risk_step_waits_for_approval_then_executes`, `test_high_risk_step_needs_a_global_approver_with_fresh_mfa`, `test_rejecting_an_approval_rejects_the_run_and_runs_nothing` |
| memantau run | E2E: status diperbarui dengan polling sampai *Selesai*; notifikasi, daftar run, kantor; `test_activity_feed_and_roster_follow_unit_scope` |
| mengaudit hasil | E2E: halaman Audit (filter aksi); `make audit-verify` ok; `test_audit_chain_verifies_after_agent_activity` |

## 4. Pemeriksaan operasional (manual, tercatat)

| Pemeriksaan | Perintah | Hasil |
|---|---|---|
| Stack sehat dengan image baru | `docker compose up -d --no-build --wait` | api, worker, web, edge, postgres, redis, dev-idp `healthy`; `migrate` exited 0 |
| Readiness | `GET /readyz` di dalam container api | `{"status":"ready","checks":{"database":true,"redis":true,"rbac_mirror":true,"agent_registry":true}}` |
| Egress worker | `socket.create_connection` dari worker ke `api.anthropic.com:443` dan `1.1.1.1:443` | `gaierror … Temporary failure in name resolution`; `OSError [Errno 101] Network is unreachable` |
| Antrean setelah E2E | query `AGENT_OPERATIONS.md` §8 | job hanya `DONE` (PLAN 7, EXECUTE 3), tidak ada `DEAD`; run `COMPLETED` 5, `REJECTED` 2; tidak ada run yang tertahan (kumulatif dua putaran E2E) |
| Kill switch setelah E2E | `SELECT all_runs_paused FROM app.agent_controls` | `f` (skenario kill switch mengembalikan keadaan) |
| Heartbeat worker | `SELECT … FROM app.worker_heartbeats` | `last_seen_at` beberapa detik terakhir, provider `scripted` |
| Integritas audit | `make audit-verify` | `{"entries_checked": 292, "first_bad_seq": null, "ok": true}` |
| Angka reservasi budget (setelah perbaikan #9: 1 token per byte) | `pricing.estimate_input_tokens` + `worst_case_cost` untuk agent Orchestrator, judul 27 karakter + deskripsi 400 karakter ASCII, `max_tokens` 8.000 | 6.737 token input → reservasi US$0,48421250 (fallback aktif) / US$0,24210625 (fallback mati). Deskripsi 10.000 karakter ASCII: 16.337 token → US$0,60421250. Deskripsi 10.000 karakter 4-byte: 46.337 token → US$0,97921250, masih di bawah budget run US$1. Panggilan tipikal 4k/2,5k token ≈ US$0,066; selisihnya dilepas saat settle |
| Smoke test API Anthropic, kunci palsu (biaya nol) | `make up-anthropic` dengan kunci `sk-ant-…` palsu, satu run *Rencana saja* lewat UI, worker Docker | sebelum perbaikan: 2 percobaan `connection_error`, biaya US$0,964475 dicatat, run `BUDGET_EXCEEDED`; penyebab: gateway egress sandbox mencegat TLS dan container tidak mempercayai CA-nya (`CERTIFICATE_VERIFY_FAILED`; DNS dan TCP berhasil). Setelah perbaikan: 3 percobaan `connect_failed` dengan `request_sent: false`, biaya US$0,00, run `WORKER_RETRIES_EXHAUSTED`; 0 jejak `sk-ant` di log worker |
| Kegagalan TLS nyata diklasifikasikan benar | `ClaudeProvider` di host dengan bundle CA `certifi` ke api.anthropic.com | `code connect_failed sent False cause ConnectError` |
| Smoke test API Anthropic, kunci asli, *Rencana saja* | worker Docker (`docker-compose.anthropic.yml` + override lokal yang memasang CA gateway sandbox ke worker lewat `SSL_CERT_FILE`, tidak di-commit), satu run lewat UI | `Selesai`, 6 langkah diusulkan (4 subtugas, 1 brief konten, 1 pesan klien MEDIUM), `stop_reason` `tool_use`, tanpa fallback; 315 token input, 1.927 output, 2.104 cache write; tercatat US$0,0629, padahal tarif Opus 5.5 memberi US$0,05032 (bug §6 butir 9); token di audit tampil `[REDACTED]` (bug §6 butir 9) |
| Smoke test API Anthropic, kunci asli, *Rencana & eksekusi* (setelah perbaikan §6 butir 9) | satu run lewat UI, Owner menyetujui setiap approval | 4 langkah: `create_subtask_draft`, `draft_content_brief` (LOW, jalan otomatis), `send_client_message` (MEDIUM), `publish_social_post` (HIGH); 2 approval disetujui (200, 200); semua langkah `SUCCEEDED` (efek eksternal tersimulasi); run `Selesai`; 309 token input, 1.889 output, 2.104 cache write; biaya US$0,04953600 = tarif Opus 5.5; audit `agent.model.call` memuat `usage` yang terbaca; reservasi US$0,48195 dilepas ke biaya aktual; 0 jejak kunci di log worker |

## 5. Bukti bahwa pemeriksaan bisa gagal (non-vakum)

| Pemeriksaan | Kegagalan yang terjadi |
|---|---|
| `scripts/check-hidden-unicode.py` | menemukan karakter bidi **literal** di 6 file tes Phase 1 (5 backend, 1 frontend) sebelum diganti escape |
| E2E Phase 1 | percobaan pertama gagal pada nama meja ("AI Orchestrator" vs nama registry "Orchestrator"): locator benar-benar membaca DOM; tes diperbaiki, aplikasi tidak diubah |
| E2E Phase 0 | assertion lama "Belum aktif" gagal setelah agent aktif (perilaku yang disengaja) |
| Vitest `agents.test.tsx` | ekspektasi format uang yang salah (`US$0,123456`) gagal terhadap formatter (`US$0.123456`) |
| `ruff format --check` | menolak migrasi `0002_agents.py` yang belum diformat |
| Tes biaya koneksi (§6 butir 8) terhadap kode lama | `connect_failed` tercatat `SETTLED` pada nilai reservasi (bukan `RELEASED`); run berakhir `BUDGET_EXCEEDED` (bukan `WORKER_RETRIES_EXHAUSTED`); adapter memberi `connection_error`/`timeout` untuk `ConnectError`, `ProxyError`, `ConnectTimeout`, `PoolTimeout` (6 tes gagal) |
| Tes temuan smoke test nyata (§6 butir 9) terhadap kode lama | iterasi tanpa model tercatat `(None, …)` sehingga dihargai plafon; audit `agent.model.call` tidak punya `usage` dan token berisi `[REDACTED]` (3 tes gagal) |
| Tes baru dari review (§6 butir 7), dijalankan terhadap kode **sebelum** perbaikan | #1: run tetap `WAITING_APPROVAL`, bukan `FAILED` (jeda lewat API maupun saat planner berjalan); #2: `PATCH` task → 409 karena PostgreSQL mendeteksi deadlock; #3: reject HIGH tanpa step-up → 200; #5: dua retry bersamaan → `[202, 409]`; #6: biaya run 0,46575 bukan 0,44575, dan sweeper melaporkan 1 reservasi padahal 0; #8: run `FAILED` padahal seharusnya tetap `PLANNING`; #9: estimasi 6.001 < 10.000 byte input; frontend: nomor langkah tampil "2" untuk langkah 1 dan judul task dengan karakter bidi tidak ditandai (3 tes gagal). #4 (perilaku disengaja) langsung lulus, sesuai harapan |

## 6. Temuan selama implementasi dan validasi (sudah diperbaiki)

1. **Base URL Anthropic tidak dipatok.** SDK akan mengikuti `ANTHROPIC_BASE_URL` yang diwarisi container, sehingga
   kunci bisa dikirim ke host lain. Kini dipatok ke `https://api.anthropic.com`
   (`test_base_url_is_pinned_against_inherited_environment`).
2. **Lease job tidak unik per klaim.** Worker yang restart dengan ID yang sama bisa menulis ke job yang sudah
   diklaim ulang. Kini `locked_by` berisi token acak per klaim
   (`test_each_claim_gets_its_own_lease`, `test_a_worker_that_lost_its_lease_does_nothing`).
3. **Uang dikirim sebagai angka JSON.** Browser membacanya sebagai float. Kini string desimal 8 digit
   (`test_run_budget_and_cost_fields_are_exact_decimal_strings`); frontend memformat tanpa float.
4. **Urutan approval tidak stabil.** Kini diurutkan menurut `step_index`.
5. **Karakter bidi literal di 6 file tes** (risiko *Trojan Source*). Diganti escape; pemindai ditambahkan ke
   `make check` dan CI.
6. **Readiness tidak memeriksa registry agent.** Ditambah `agent_registry`.
7. **Review independen** (satu reviewer, read-only, seluruh diff Phase 1). Setiap temuan saya periksa di kode
   sebelum diubah, dan setiap perbaikan diawali tes yang gagal terhadap kode lama (§5):

   | # | Temuan | Status | Perbaikan | Tes |
   |---|---|---|---|---|
   | 1 | **Penting.** Kill switch dan agent nonaktif tidak menggagalkan run yang menunggu approval; setelah resume, approval berikutnya membuat aksi yang disetujui sebelum jeda tetap dieksekusi. Rencana yang selesai saat jeda tetap membuat approval | terbukti | pause/disable langsung menggagalkan semua run aktif yang terdampak (`lifecycle.stop_active_runs`, jumlahnya di audit `runs_stopped`); planner memeriksa ulang `preflight` setelah model menjawab; sweeper menjadi lapis cadangan | `test_stopping_agents_fails_runs_that_wait_for_approval`, `test_a_plan_that_returns_after_a_switch_flips_is_discarded`, `test_the_sweeper_stops_waiting_runs_the_api_did_not` |
   | 2 | Menutup task bisa deadlock dengan executor (lock task `FOR UPDATE` → run, sedangkan executor memegang run lalu FK subtask meminta `KEY SHARE` pada task) | terbukti (409 karena deadlock terdeteksi) | task dikunci `FOR NO KEY UPDATE` (update task dan pembuatan run); urutan lock didokumentasikan di `lifecycle.py` | `test_closing_a_task_while_a_step_holds_its_run_does_not_deadlock` |
   | 3 | Menolak approval HIGH tidak meminta step-up MFA, padahal ADR-010 mensyaratkannya untuk pemutus | terbukti | step-up untuk approve dan reject HIGH | `test_rejecting_a_high_risk_action_needs_a_fresh_step_up` |
   | 4 | Menutup task membatalkan run orang lain, melewati aturan cancel | **disengaja**, belum didokumentasikan | tidak diubah: status tertutup final dan run tidak boleh bertindak atas task tertutup; dicatat di DESIGN §14 butir 6 | `test_closing_a_task_cancels_a_run_someone_else_started` (penutup tercatat sebagai pelaku) |
   | 5 | Dua retry bersamaan dengan Idempotency-Key yang sama: satu mendapat 409 `RUN_ALREADY_ACTIVE` alih-alih replay | terbukti | kunci dicari ulang setelah lock task | `test_concurrent_retries_with_one_key_return_the_same_run` |
   | 6 | Settlement tidak melaporkan baris yang berubah: biaya run terhitung ganda bila sweeper lebih dulu men-settle; audit "abandoned" palsu | terbukti (0,46575 vs 0,44575) | fungsi ledger mengembalikan hasilnya; run dan audit hanya diubah bila ada yang di-settle | `test_a_response_settled_by_the_sweeper_first_is_counted_once`, `test_the_sweeper_records_only_reservations_it_settled` |
   | 7 | Nomor langkah di UI lebih satu (backend mulai dari 1, frontend menambah 1) | terbukti | tampilkan apa adanya; fixture tes kini 1-based | `runs.test.tsx`, `office.test.tsx` |
   | 8 | Worker yang kehilangan lease masih bisa menggagalkan run milik worker lain (`WORKER_ERROR`) | terbukti | `jobs.bury` melaporkan apakah lease masih dipegang; run hanya digagalkan bila ya | `test_a_worker_that_lost_its_lease_cannot_fail_the_run` |
   | 9 | Estimasi 1 token per 2 byte bukan batas atas untuk brief berisi karakter 4-byte; reservasi "terburuk" bisa di bawah tagihan | masuk akal (tokenizer byte-level: 1 token ≥ 1 byte) | 1 token per byte (+1.000); reservasi tipikal naik dari ±US$0,45 ke ±US$0,48; kasus terburuk ±US$0,98, masih di bawah budget run | `test_the_input_estimate_is_an_upper_bound_for_a_byte_level_tokenizer` |
   | – | Catatan reviewer: `task_title` di kartu approval tidak melewati `visibleText` | terbukti, juga di 4 tempat lain (daftar run, daftar approval, feed, judul run) | semua lewat `visibleText` | `approvals.test.tsx` |

   Area yang reviewer telusuri tanpa temuan: pengikatan approval ke hash payload, aturan siapa boleh memutus,
   pemeriksaan ulang planner/executor, antrean dan lease, reservasi budget, RLS dan grant migrasi 0002, scope
   semua route baru, penanganan kunci Anthropic, prompt injection, rendering frontend, dan SQL berparameter.
8. **Smoke test: kegagalan koneksi ditagih penuh** (ditemukan 2026-12-12 dengan kunci palsu, §4). Setiap error
   transport tanpa status HTTP dianggap "mungkin sudah ditagih" dan dicatat sebesar reservasi (±US$0,48).
   Akibatnya jaringan, DNS, proxy, atau CA yang salah tampil sebagai `BUDGET_EXCEEDED` setelah 2 percobaan, dan
   sekitar 10 kegagalan seperti itu menghabiskan budget harian US$5 tanpa biaya nyata. Kini adapter membedakan
   request yang terbukti tidak pernah terkirim (`ConnectError`, `ProxyError`, `ConnectTimeout`, `PoolTimeout`
   → `connect_failed`/`connect_timeout`, `request_sent=false`): reservasinya dilepas, dan run gagal
   `WORKER_RETRIES_EXHAUSTED`. Timeout atau koneksi putus setelah request terkirim tetap ditagih pada nilai
   reservasi (ADR-011 butir 4 diperjelas). Tes: `test_network_failures_are_transient_and_say_whether_the_request_left`,
   `test_http_errors_count_as_sent`, `test_a_call_that_never_left_is_released_not_billed`,
   `test_failing_to_connect_exhausts_the_retries_not_the_budget`.
9. **Smoke test nyata: biaya plafon dan token teredaksi** (ditemukan 2026-12-12 dengan kunci asli, §4).
   (a) API tidak menyertakan nama model pada iterasi utama di `usage.iterations` (tipe SDK-nya memang
   `Optional`), sehingga panggilan dihargai plafon ($5/$25 per juta token, bukan $4/$20 untuk Opus 5.5): biaya
   tercatat 25 % terlalu tinggi dan budget habis lebih cepat. Fixture tes lama selalu menyertakan model, jadi
   bug ini tidak terlihat. Kini iterasi tanpa model dihargai sebagai model yang diminta. (b) Audit
   `agent.model.call` menyimpan jumlah token di key `*_tokens`, yang diredaksi filter secret, sehingga audit tidak
   bisa dipakai untuk forensik biaya seperti tertulis di runbook. Kini disimpan di `usage` (`input`, `output`,
   `cache_read`, `cache_write`); ledger tetap menyimpan kolom tokennya. Tes:
   `test_an_iteration_without_a_model_is_priced_as_the_requested_model`,
   `test_the_model_call_audit_keeps_token_counts_readable`.

## 7. Belum divalidasi atau belum dikerjakan

- **Rotasi kunci Anthropic yang dipakai smoke test**: kunci itu ditempel di percakapan dan ada di riwayatnya.
  File secret lokal sudah dihapus dan tidak ada salinan di repo, tetapi kuncinya sendiri harus dicabut di Console.
- Perilaku model nyata di luar 2 run smoke test: penolakan, fallback, `max_tokens`, brief bermusuhan, dan biaya
  rata-rata pada volume nyata **[belum]**.
- Hasil CI GitHub untuk commit perbaikan smoke test (dibaca dari PR setelah push).
- Scan CVE image container.
- Alerting (antrean menumpuk, biaya melonjak, worker mati).
- Egress proxy produksi dengan allowlist host (T-AG-08); role DB terpisah untuk worker.
- Uji beban/kinerja polling dan antrean.
- Integrasi eksternal nyata (tool berisiko masih simulasi).

## 8. Status GitHub

- PR Phase 1: CI hijau pada `76b889a`, `ac9d6fa` dan `6e56b3c` (backend, frontend, dev-idp, secret-scan, e2e).
- `main` = branch default; **belum diproteksi** (`GET /branches/main/protection` → 404 "Branch not protected").
- PR Dependabot #1, #2, #3, #6 menargetkan branch lama; perlu ditutup atau dibuat ulang terhadap `main`.

## 9. Cara mengulang validasi

```bash
make up                 # stack + worker scripted
make check              # lint, tipe, tes, scan, bundle canary, gitleaks, pemindai Unicode
make e2e                # di lingkungan ini: PW_CHROMIUM_PATH=/opt/pw-browsers/chromium make e2e
make audit-verify
```

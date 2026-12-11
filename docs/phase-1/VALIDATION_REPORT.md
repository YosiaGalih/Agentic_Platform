# Laporan Validasi — Phase 1 (Integrated Office Core)

- **Tanggal:** 2026-12-11.
- **Kode yang divalidasi:** commit `bbcb352` (di atas `main` `a65d0bb`). Perbaikan dari review independen, jika ada,
  datang sebagai commit terpisah dan dicatat di §6 butir 7.
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan
  disebut di §7. Label keyakinan: **[Pasti]** berarti ada output perintah, **[Kemungkinan Besar]** berarti
  inferensi kuat, **[Menebak]** berarti asumsi.

## 0. Dua hal yang perlu diketahui lebih dulu

1. **Model eksekusi menyimpang dari blueprint.** Blueprint menggambarkan *bounded tool loop* (hasil tool dikirim
   kembali ke model sampai selesai). Phase 1 memakai **plan-then-execute**: satu panggilan model menghasilkan
   rencana, backend memvalidasi, manusia menyetujui, executor deterministik menjalankan, dan hasil tool **tidak
   pernah** dibaca model (ADR-008). Akibatnya agent belum bisa bereaksi terhadap hasil langkahnya sendiri. Loop
   observasi dijadwalkan ke Phase 2, saat ada tool baca yang hasilnya dibutuhkan model.
2. **API Anthropic asli belum pernah dipanggil.** Seluruh bukti agent memakai provider `scripted` (lokal, E2E)
   atau transport HTTP tiruan (unit test adapter). Kebenaran parameter request ke API asli adalah
   **[Kemungkinan Besar]**, bukan **[Pasti]**, sampai smoke test (`AGENT_OPERATIONS.md` §10) dijalankan dengan
   persetujuan Owner.

## 1. Ringkasan

| Area | Hasil |
|---|---|
| Exit criteria Phase 1 (Owner membuat task, melihat rencana, menyetujui/menolak, memantau run, mengaudit hasil) | terpenuhi di E2E (§3.3, §3.5) **[Pasti]** |
| Backend: ruff, format, mypy strict, bandit, pip-audit | lulus **[Pasti]** |
| Backend: tes unit + integrasi terhadap PostgreSQL 18 dan Redis 8 | **634 lulus**, branch coverage **92,19 %** (gate ≥ 85 %) **[Pasti]** |
| Dev IdP: lint, tipe, 36 tes | lulus **[Pasti]** |
| Frontend: eslint, tsc, 160 tes Vitest, build dengan canary secret, npm audit | lulus **[Pasti]** |
| E2E: 16 skenario Playwright (10 Phase 0 + 6 Phase 1) terhadap stack Compose dengan image baru | **16 lulus** **[Pasti]** |
| `make check` sebagai satu perintah (termasuk gitleaks dan pemindai Unicode) | `make check exit: 0` pada `bbcb352` **[Pasti]** |
| Rantai audit setelah E2E (`make audit-verify`) | ok, 123 entri **[Pasti]** |
| Worker tanpa override tidak punya jalur internet | terbukti (DNS gagal, IP publik *unreachable*) **[Pasti]** |
| Review independen seluruh branch | **sedang berjalan** saat laporan ini di-commit; hasilnya dicatat di §6 butir 7 |
| Panggilan nyata ke API Anthropic | **belum dijalankan** (menunggu persetujuan biaya) |
| CI GitHub untuk PR Phase 1 | lihat status check PR; `main` belum diproteksi |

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
| `pytest --cov --cov-fail-under=85` | `634 passed in 153.28s`; `Required test coverage of 85% reached. Total coverage: 92.19%` |

Tes baru Phase 1 (fungsi tes; kasus parametrik tidak dihitung terpisah):

| File | Isi utama | Fungsi |
|---|---|---|
| `integration/test_agent_flow.py` | PLAN_ONLY, LOW tanpa approval, MEDIUM/HIGH menunggu approval, self-approval, reject, kedaluwarsa, cancel, task ditutup, feed dan roster per unit, rantai audit | 11 |
| `integration/test_agent_adversarial.py` | usulan terlarang, input teredaksi sebagai bukti, batas tool call, respons tak terpakai tetap ditagih, bidi/kontrol dari model, brief dibekukan dan dipagari, retry/timeout/crash/permanen, budget run/harian/bersamaan, izin peminta dicabut, langkah diubah setelah approval, kill switch, deadline, rollback tool | 19 |
| `integration/test_approvals.py` | scope, payload yang tepat, izin tool pemutus, menunggu semua approval, reject membatalkan yang lain, approve saat jeda, balapan approve vs cancel | 7 |
| `integration/test_agent_jobs.py` | klaim bersamaan, lease per klaim, lease hilang, job beracun dikubur, satu job terbuka per run, backoff | 6 |
| `integration/test_agent_runs_api.py` | idempotensi, format key, field tak dikenal, role baca saja, unit lain 404, daftar/paging, konflik status, budget habis, rate limit, cancel, uang sebagai string desimal | 11 |
| `integration/test_agent_controls_api.py` | registry dan kontrol, hanya pengelola yang bisa mengubah, resume butuh step-up, validasi alasan, laporan pemakaian | 5 |
| `integration/test_agent_db_security.py` | RLS di setiap tabel unit, role runtime, isolasi riwayat, notifikasi per penerima, tautan internal, fungsi total biaya, satu run aktif per task, FK unit yang sama | 12 |
| `integration/test_notifications_api.py` | penerima yang berhak, tandai milik sendiri, paging, sesi + CSRF | 4 |
| `integration/test_task_update.py` | versi naik + audit, versi basi 409, transisi, body tidak valid, versi integer ketat, hanya editor unit, menutup task membatalkan run | 7 |
| `unit/test_agent_tools.py` | allowlist, risiko → approval, alias model, skema strict = validator, normalisasi, argumen tidak valid | 11 |
| `unit/test_agent_providers.py` | parameter request (thinking adaptive, effort, tool strict, fallback), stop reason, error HTTP tanpa retry SDK, kunci tidak bocor, base URL dipatok, provider scripted | 10 |
| `unit/test_agent_prompts_pricing.py` | system prompt, brief di-escape, sidik jari prompt, harga Decimal, reservasi terburuk, biaya fallback, hari WIB | 9 |
| `unit/test_agent_config.py` | default budget/model, batas agent, API tidak memuat kunci, konfigurasi worker fail closed | 7 |
| `unit/test_agent_worker_units.py` | backoff + jitter, circuit breaker, status roster, ringkasan penyelesaian, pemilihan provider | 5 |

File Phase 0 yang diperbarui: `test_policy.py` (matriks permission Phase 1), `test_auth_flow.py`,
`test_business_unit_isolation.py`, `test_health_and_cli.py` (cek `agent_registry`, `sync-agents`).

### 3.2 Dev IdP dan frontend

| Perintah | Hasil |
|---|---|
| dev IdP: `pytest`, `ruff check`, `ruff format --check`, `mypy` | `36 passed`; lulus; lulus; `no issues found in 1 source file` |
| frontend: `npx vitest run` | `Test Files 13 passed (13)`, `Tests 160 passed (160)` |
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

`16 passed (36.8s)` terhadap stack yang dibangun dari commit ini.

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
| gitleaks (riwayat Git penuh, termasuk commit Phase 1) | `26 commits scanned` … `no leaks found` (bagian dari `make check` pada `bbcb352`) |
| log worker 15 menit setelah E2E: baris level error / pola `sk-ant`, `authorization:` | 0 / tidak ada |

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
| Antrean setelah E2E | query `AGENT_OPERATIONS.md` §8 | job hanya `DONE` (PLAN 4, EXECUTE 2), tidak ada `DEAD`; run `COMPLETED` 3, `REJECTED` 1 |
| Kill switch setelah E2E | `SELECT all_runs_paused FROM app.agent_controls` | `f` (skenario kill switch mengembalikan keadaan) |
| Heartbeat worker | `SELECT … FROM app.worker_heartbeats` | `last_seen_at` beberapa detik terakhir, provider `scripted` |
| Integritas audit | `make audit-verify` | `{"entries_checked": 123, "first_bad_seq": null, "ok": true}` |
| Angka reservasi budget | `pricing.estimate_input_tokens` + `worst_case_cost` untuk brief ±400 karakter | ±3.837 token input → reservasi US$0,44796250 (fallback aktif) / US$0,22398125 (fallback mati); panggilan tipikal 4k/2,5k token ≈ US$0,066 |

## 5. Bukti bahwa pemeriksaan bisa gagal (non-vakum)

| Pemeriksaan | Kegagalan yang terjadi |
|---|---|
| `scripts/check-hidden-unicode.py` | menemukan karakter bidi **literal** di 6 file tes Phase 1 (5 backend, 1 frontend) sebelum diganti escape |
| E2E Phase 1 | percobaan pertama gagal pada nama meja ("AI Orchestrator" vs nama registry "Orchestrator"): locator benar-benar membaca DOM; tes diperbaiki, aplikasi tidak diubah |
| E2E Phase 0 | assertion lama "Belum aktif" gagal setelah agent aktif (perilaku yang disengaja) |
| Vitest `agents.test.tsx` | ekspektasi format uang yang salah (`US$0,123456`) gagal terhadap formatter (`US$0.123456`) |
| `ruff format --check` | menolak migrasi `0002_agents.py` yang belum diformat |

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
7. Review independen: sedang berjalan saat laporan ini di-commit. Temuan yang terbukti dan perbaikannya akan
   dicatat di sini pada commit berikutnya.

## 7. Belum divalidasi atau belum dikerjakan

- Panggilan nyata ke API Anthropic (smoke test, biaya < US$0,10 per rencana menurut perkiraan §4) **[belum]**.
- Jalur `make up-anthropic` end-to-end (butuh kunci) **[belum]**; validasi konfigurasi tanpa kunci teruji unit.
- Hasil CI GitHub untuk PR Phase 1 (dibaca dari PR).
- Scan CVE image container.
- Alerting (antrean menumpuk, biaya melonjak, worker mati).
- Egress proxy produksi dengan allowlist host (T-AG-08); role DB terpisah untuk worker.
- Uji beban/kinerja polling dan antrean.
- Integrasi eksternal nyata (tool berisiko masih simulasi).

## 8. Status GitHub

- `main` = branch default; **belum diproteksi** (`GET /branches/main/protection` → 404 "Branch not protected").
- PR Dependabot #1, #2, #3, #6 menargetkan branch lama; perlu ditutup atau dibuat ulang terhadap `main`.

## 9. Cara mengulang validasi

```bash
make up                 # stack + worker scripted
make check              # lint, tipe, tes, scan, bundle canary, gitleaks, pemindai Unicode
make e2e                # di lingkungan ini: PW_CHROMIUM_PATH=/opt/pw-browsers/chromium make e2e
make audit-verify
```

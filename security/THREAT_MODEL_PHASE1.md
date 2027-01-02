# Threat Model — Phase 1 (Integrated Office Core: AI agent, approval, budget)

- **Tanggal:** 2026-12-11 · **Metode:** STRIDE per batas kepercayaan, ditambah risiko LLM/agentic
  (prompt injection, *excessive agency*, pemborosan biaya)
- **Lingkup:** kode Phase 1 di repo ini: registry agent dan tool, adapter Claude, worker dan antrean job,
  approval, budget ledger, kill switch, notifikasi, activity feed, edit task, halaman frontend baru.
  Kontrol Phase 0 (`THREAT_MODEL_PHASE0.md`) tetap berlaku dan tidak diulang di sini.
- **Di luar lingkup:** integrasi eksternal nyata (tool berisiko hanya mensimulasikan efeknya), unggahan,
  knowledge base/RAG, keuangan, multi-agent.
- **Terkait:** `docs/phase-1/DESIGN.md`, ADR-008…ADR-011, `security/PHASE1_EVIDENCE.md`,
  `docs/runbooks/AGENT_OPERATIONS.md`, `docs/phase-1/VALIDATION_REPORT.md`.

## 1. Aset baru

| Aset | Mengapa penting |
|---|---|
| Kunci Anthropic API (`anthropic_api_key`) | pemegangnya memakai kuota dan budget organisasi; hanya worker yang boleh memilikinya |
| Budget AI ($5/hari workspace, $1/run) | pemborosan langsung menjadi biaya nyata |
| Approval dan `payload_hash` | approval adalah izin manusia untuk efek eksternal; harus terikat ke isi yang tepat |
| Status run, langkah, event, ledger | sistem pencatat (bukan percakapan model); dasar audit dan dashboard |
| Kill switch (`agent_controls`) dan status agent | kontrol darurat; harus berlaku sebelum model dipanggil dan di antara langkah |
| Notifikasi | memuat judul task dan tautan; tidak boleh bocor lintas user/unit |

## 2. Aktor ancaman baru

- **A9** penulis konten tak tepercaya yang masuk ke prompt (brief/deskripsi task, nanti dokumen dan web) —
  prompt injection tidak langsung;
- **A10** model itu sendiri: output salah, bermusuhan, terpotong, atau menolak (diperlakukan sebagai data
  tak tepercaya, bukan perintah);
- **A11** worker yang macet, mati di tengah job, atau berjalan ganda;
- **A12** pengguna sah yang mencoba memakai agent untuk melampaui izinnya sendiri (*confused deputy*).

Aktor A1–A8 dari Phase 0 tetap relevan.

## 3. Batas kepercayaan dan titik masuk baru

| ID | Batas | Titik masuk |
|---|---|---|
| B8 | browser ↔ api (endpoint Phase 1) | `/agents*`, `/agent-controls*`, `/agent-usage`, `/agent-runs*`, `/approvals*`, `/notifications*`, `/office/activity`, `PATCH /tasks/{id}` |
| B9 | api ↔ worker | hanya lewat PostgreSQL (`agent_jobs`, run, approval); tidak ada RPC langsung |
| B10 | worker ↔ Anthropic API | HTTPS ke `https://api.anthropic.com` (dipatok); hanya dengan override `docker-compose.anthropic.yml` |
| B11 | output model ↔ aplikasi | ringkasan teks dan blok `tool_use` = usulan, divalidasi sebelum disimpan atau dijalankan |
| B12 | data tersimpan ↔ layar | payload approval, rencana, event, alasan, judul task dirender di UI sebagai teks |

## 4. Ancaman, kontrol, dan bukti

Kolom **Bukti** merujuk ke tes otomatis di `backend/tests/…`, `frontend/tests/…`, `frontend/e2e/phase1.spec.ts`,
atau pemeriksaan yang tercatat di `docs/phase-1/VALIDATION_REPORT.md`.

### 4.1 Agent dan model (LLM-spesifik)

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-AG-01 | Prompt injection lewat brief task (A9) mengarahkan model memakai tool atau argumen berbahaya | brief dibekukan saat run dibuat, di-escape, dan dipagari `<task_brief trust="untrusted">`; system prompt menyatakan brief adalah data; model hanya **mengusulkan**; setiap usulan divalidasi (allowlist, skema strict, permission user peminta, aturan bisnis); satu usulan ditolak → seluruh rencana gagal; langkah MEDIUM/HIGH tetap butuh manusia | `test_the_brief_is_frozen_at_request_time_and_fenced_as_data`, `test_task_brief_is_escaped_and_labelled_untrusted`, `test_system_prompt_states_the_security_rules`, `test_one_disallowed_proposal_rejects_the_whole_plan` | injeksi tetap bisa memengaruhi isi argumen yang *valid* (mis. teks caption); manusia harus membaca payload sebelum approve |
| T-AG-02 | Model memicu eksekusi kode, SQL, shell, atau URL (A10) | tidak ada tool generik; registry di kode, tool terlarang (`run_sql`, `run_shell`, `fetch_any_url`, …) tidak bisa didaftarkan; output model tidak pernah dieksekusi atau di-fetch | `test_registry_grants_only_known_non_prohibited_tools`, `test_one_disallowed_proposal_rejects_the_whole_plan` | — |
| T-AG-03 | *Excessive agency* / *confused deputy*: agent memakai izin yang tidak dimiliki user peminta (A12) | tidak ada token agent; setiap tool mensyaratkan permission **user peminta** di unit run, dicek saat perencanaan **dan** dibaca ulang dari DB sebelum setiap langkah; user yang di-suspend atau kehilangan grant menghentikan eksekusi | `test_risk_decides_approval_and_every_tool_needs_a_unit_permission`, `test_the_requester_losing_access_stops_execution`, `test_read_only_roles_cannot_start_runs` | — |
| T-AG-04 | Argumen tool di luar batas (panjang, enum, field tambahan, bukan JSON) | skema JSON `strict` untuk model + Pydantic `extra=forbid` di server; normalisasi deterministik; tool tidak pernah menerima `business_unit_id` | `test_schemas_shown_to_the_model_are_strict_and_match_the_validator`, `test_invalid_arguments_are_rejected`, `test_missing_arguments_are_rejected`, `test_values_that_are_not_json_are_rejected`, `test_rejected_input_is_kept_as_redacted_evidence` | — |
| T-AG-05 | Loop/pemborosan biaya (A10, A11) | satu panggilan model per rencana (ADR-008); `max_turns`, `max_tool_calls`, `max_runtime_seconds`; reservasi biaya terburuk di ledger **sebelum** memanggil model dengan advisory lock; batas harian workspace dan per run; panggilan yang crash atau timeout diselesaikan pada nilai reservasi, sedangkan request yang terbukti tidak pernah terkirim (koneksi gagal) dilepas tanpa biaya agar gangguan jaringan tidak menghabiskan budget; rate limit 20 run/jam per user | `test_the_run_budget_stops_the_call_before_it_is_made`, `test_the_daily_budget_counts_every_unit`, `test_concurrent_reservations_cannot_overspend_the_day`, `test_a_crashed_call_is_settled_by_the_sweeper_at_the_reserved_amount`, `test_plans_beyond_the_tool_call_limit_are_rejected`, `test_worst_case_reservation_bounds_any_real_call`, `test_run_creation_is_rate_limited_per_user`, `test_create_refuses_once_the_daily_budget_is_spent`, `test_a_timeout_is_billed_at_the_reserved_amount`, `test_a_call_that_never_left_is_released_not_billed`, `test_failing_to_connect_exhausts_the_retries_not_the_budget`, `test_network_failures_are_transient_and_say_whether_the_request_left` | harga di tabel pricing harus diperbarui manual bila harga provider berubah (model tak dikenal dihargai plafon) |
| T-AG-06 | Output model bermusuhan disimpan lalu dirender (teks kontrol, bidi, HTML) | teks model dibersihkan dari karakter kontrol dan bidi sebelum disimpan; UI merender sebagai teks (React escaping, tanpa `dangerouslySetInnerHTML`) dan menampilkan karakter tersembunyi sebagai `⟦U+XXXX⟧` | `test_model_text_is_stored_without_control_or_bidi_characters`, `frontend/tests/runs.test.tsx` (rencana dan argumen sebagai teks), `frontend/tests/safeText.test.ts` | — |
| T-AG-07 | Respons model tak terpakai (refusal, terpotong, kosong) dianggap sukses | `stop_reason` diperiksa: `refusal` → FAILED `MODEL_REFUSED`, `max_tokens` → FAILED `MODEL_OUTPUT_TRUNCATED`; tetap ditagih di ledger; fallback penolakan sisi server ditagih per model yang melayani | `test_unusable_responses_fail_the_run_and_are_still_billed`, `test_stop_reasons_are_passed_through`, `test_billing_uses_every_attempt_of_a_refusal_fallback`, `test_fallback_attempts_are_reported_per_model` | — |
| T-AG-08 | Egress: worker atau tool menghubungi host sembarang (SSRF), atau kunci dikirim ke base URL lain | worker default hanya di jaringan `data` (internal, tanpa internet); override Anthropic menambah satu jaringan egress; base URL dipatok `https://api.anthropic.com` sehingga `ANTHROPIC_BASE_URL` warisan diabaikan; kunci diberikan eksplisit (SDK tidak membaca kredensial dari environment); tidak ada tool yang mengambil URL | `test_base_url_is_pinned_against_inherited_environment`; manual: worker tanpa override tidak punya route keluar (lihat VALIDATION_REPORT) | Docker tidak bisa membatasi egress per nama host: di staging/produksi worker wajib di balik egress proxy/firewall yang hanya mengizinkan `api.anthropic.com:443` |
| T-AG-09 | Kebocoran kunci Anthropic (API, log, error, prompt, bundle, Git) | kunci hanya file secret di container worker (bukan env var); proses API menolak memuat kunci; error/log provider hanya berisi kelas error, status, request id; canary kunci di build frontend; gitleaks | `test_the_api_process_never_loads_the_anthropic_key`, `test_the_api_key_never_reaches_errors_or_logs`, `test_worker_problems_never_echo_the_key`, `make bundle-check` (canary `ANTHROPIC_API_KEY`), `make secret-scan` | kunci yang sudah bocor di luar sistem harus dirotasi manual (runbook) |

### 4.2 Approval (tampering, repudiation, elevation)

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-AP-01 | Payload ditukar setelah dilihat/disetujui approver | payload kanonik disimpan beku; `payload_hash` SHA-256; approve wajib membawa hash yang dilihat (beda → 409 `PAYLOAD_MISMATCH`); executor menghitung ulang hash dari argumen tersimpan sebelum menjalankan | `test_the_approval_shows_exactly_what_will_run`, `test_a_step_changed_after_approval_is_never_executed`; E2E phase1 (hash yang dikirim = hash yang tampil); `frontend/tests/approvals.test.tsx` | — |
| T-AP-02 | Approval dipakai dua kali, diputus dua kali, atau berlomba dengan cancel | row lock run → approval dengan urutan tetap; status CONSUMED setelah dipakai; keputusan ganda → 409 | `test_approve_and_cancel_racing_never_execute_anything`, `test_a_run_waits_for_every_approval`, `test_rejecting_one_approval_cancels_the_others` | — |
| T-AP-03 | Approver tanpa wewenang memadai (unit lain, tanpa izin tool, tanpa MFA baru, self-approval HIGH) | aturan B (ADR-010): MEDIUM = `approvals.decide` + izin tool di unit; HIGH = `approvals.decide_high` global + izin tool + step-up ≤ 15 menit, untuk menyetujui maupun menolak; self-approval HIGH hanya Owner global; dicek ulang saat keputusan tiba (UI tidak memutuskan) | `test_high_risk_step_needs_a_global_approver_with_fresh_mfa`, `test_rejecting_a_high_risk_action_needs_a_fresh_step_up`, `test_self_approval_of_high_risk_is_reserved_to_the_owner`, `test_deciders_also_need_the_tool_permission`, `test_approvals_are_visible_only_within_scope`; E2E stock operator → 404 | aturan B membolehkan self-approval MEDIUM (keputusan pemilik produk) |
| T-AP-04 | Approval menggantung selamanya atau dieksekusi setelah basi | TTL 24 jam; sweeper menandai EXPIRED dan run EXPIRED; executor memeriksa kedaluwarsa sebelum menjalankan | `test_an_undecided_approval_expires` | — |
| T-AP-05 | Approve saat kill switch aktif | approve ditolak 409 `AGENTS_PAUSED` | `test_approving_while_agents_are_paused_is_refused` | — |

### 4.3 Worker dan antrean (tampering, DoS)

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-WK-01 | Dua worker memproses job yang sama → efek ganda | klaim `FOR UPDATE SKIP LOCKED`; token lease unik per klaim di `locked_by`; setiap tulis mensyaratkan lease masih dipegang; satu job terbuka per run | `test_concurrent_workers_never_claim_the_same_job`, `test_each_claim_gets_its_own_lease`, `test_a_worker_that_lost_its_lease_does_nothing`, `test_a_run_has_at_most_one_open_job` | — |
| T-WK-02 | Job beracun membuat worker crash berulang | maksimal `AGENT_JOB_MAX_ATTEMPTS` (3) klaim, backoff eksponensial + jitter, lalu dead-letter dan run FAILED; circuit breaker 5 kegagalan transien beruntun | `test_a_job_whose_worker_keeps_dying_is_buried`, `test_a_job_is_not_claimed_before_its_backoff_elapses`, `test_backoff_is_exponential_capped_and_jittered`, `test_circuit_breaker_opens_after_consecutive_failures_and_recovers`, `test_transient_errors_are_retried_then_exhausted` | — |
| T-WK-03 | Langkah setengah jadi setelah crash | satu langkah = satu transaksi (status + efek + audit); tool yang gagal membatalkan tulisannya sendiri | `test_a_failing_tool_rolls_back_its_own_writes` | — |
| T-WK-04 | Kill switch tidak efektif pada run yang sedang berjalan atau menunggu approval | membalik saklar langsung menggagalkan semua run aktif yang terdampak, termasuk yang menunggu approval; worker memeriksa ulang sebelum dan sesudah panggilan model dan sebelum setiap langkah; sweeper menjadi lapis cadangan; run gagal (tidak ditahan) agar tidak hidup lagi diam-diam; resume butuh step-up | `test_stopping_agents_fails_runs_that_wait_for_approval`, `test_a_plan_that_returns_after_a_switch_flips_is_discarded`, `test_the_sweeper_stops_waiting_runs_the_api_did_not`, `test_kill_switches_stop_runs_before_the_model_and_between_steps`, `test_stopping_is_immediate_and_restarting_needs_a_fresh_step_up`; E2E kill switch | run yang sudah memanggil model tetap ditagih |
| T-WK-05 | Run melewati batas waktu | deadline per fase aktif; sweeper menghentikan run lewat deadline | `test_a_run_past_its_deadline_is_stopped` | — |

### 4.4 Data, isolasi, dan antarmuka

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-DT-01 | Akses run/approval/event/notifikasi unit lain (A2) | scope di service + RLS di semua tabel milik unit; resource unit lain selalu 404 | `test_every_business_unit_table_has_row_level_security`, `test_rls_scopes_agent_history_to_the_units_in_context`, `test_rls_blocks_agent_rows_written_into_another_unit`, `test_run_rows_cannot_point_at_another_units_task`, `test_tasks_and_runs_of_other_units_are_not_found`; E2E stock operator → 404 | pengecualian RLS terdokumentasi: `agent_jobs`, `agent_definitions`, `agent_controls`, `worker_heartbeats` |
| T-DT-02 | Notifikasi user lain terbaca atau berisi tautan eksternal (open redirect/phishing) | RLS per penerima; tautan wajib path internal (CHECK di DB) dan disaring lagi di UI (`internalHref`) | `test_notifications_are_visible_only_to_their_recipient`, `test_users_can_only_mark_their_own_notifications`, `test_notification_links_must_be_internal_paths`, `frontend/tests/notifications.test.tsx` | — |
| T-DT-03 | Riwayat agent diubah atau dihapus (repudiation) | role runtime tanpa DELETE, tanpa UPDATE pada isi event/ledger; audit berantai HMAC mencakup aksi agent | `test_runtime_role_cannot_rewrite_agent_history`, `test_runtime_role_owns_no_phase1_object`, `test_audit_chain_verifies_after_agent_activity`; `make audit-verify` setelah E2E | superuser DB (A7) tetap bisa mengubah; deteksi lewat rantai audit |
| T-DT-04 | Total biaya membocorkan baris unit lain | fungsi `SECURITY DEFINER` `app.model_usage_total` hanya mengembalikan satu angka | `test_daily_spend_function_sees_every_unit_but_returns_one_number` | — |
| T-DT-05 | Run ganda karena retry/double-click; key dipakai ulang dengan isi lain | `Idempotency-Key` wajib, unik per user, sidik jari request (isi beda → 409); satu run aktif per task (indeks unik parsial) | `test_create_is_idempotent_per_user_and_key`, `test_create_requires_a_well_formed_idempotency_key`, `test_database_enforces_one_active_run_per_task`; `frontend/tests/runs.test.tsx` (key sama saat retry) | — |
| T-DT-06 | Edit task menimpa perubahan orang lain (lost update) | `expected_version` wajib; versi beda → 409; transisi status eksplisit | `test_a_stale_version_is_a_conflict`, `test_status_moves_follow_the_reviewed_transitions`, `test_version_must_be_a_strict_positive_integer`; `frontend/tests/taskDetail.test.tsx` | — |
| T-UI-01 | Payload/teks tak tepercaya di layar menipu approver (HTML, markdown, bidi override, karakter tak terlihat) | payload ditampilkan sebagai JSON teks; karakter tersembunyi/bidi ditampilkan sebagai `⟦U+XXXX⟧` disertai peringatan; hash ditampilkan | `frontend/tests/approvals.test.tsx`, `frontend/tests/office.test.tsx`, `frontend/tests/safeText.test.ts`, `frontend/tests/agents.test.tsx` | approver tetap harus membaca isinya |
| T-SC-01 | *Trojan Source*: karakter bidi/tak terlihat di kode sumber menyembunyikan logika berbeda dari yang terbaca reviewer (A8) | pemindai `scripts/check-hidden-unicode.py` atas semua file yang dilacak Git (bidi, zero-width, kontrol C0/C1, tag) di `make check` dan CI; tes memakai escape, bukan karakter literal | `make unicode-scan`; job CI `secret-scan` | file biner tidak dipindai |

## 5. Asumsi

- *(Sejak Phase 8 `publish_social_post` sudah dihapus; penggantinya publikasi yang disetujui dan diunggah orang, ADR-028.)*
- **[Pasti]** Phase 1 tidak punya integrasi eksternal nyata: `send_client_message` dan `publish_social_post`
  hanya mencatat `simulated: true`. Risiko efek eksternal nyata baru muncul di Phase 2+.
- **[Pasti]** Lingkungan lokal dan E2E memakai provider `scripted`; provider `anthropic` hanya aktif lewat
  override dan ditolak oleh validasi konfigurasi bila kunci tidak ada.
- **[Kemungkinan Besar]** Harga per token di `pricing.py` sesuai daftar harga provider per 2026-11; harga
  berubah harus diperbarui lewat review kode.
- **[Menebak]** Volume run awal kecil (puluhan per hari), sehingga polling dan antrean PostgreSQL memadai.

## 6. Ancaman yang wajib dimodelkan sebelum Phase 2

| Ancaman | Kontrol yang diharapkan |
|---|---|
| Hasil tool dibaca kembali oleh model (loop observasi, ADR-008) | hasil tool diberi label tak tepercaya, dibatasi ukuran, dan tidak boleh memperluas allowlist |
| Integrasi nyata (posting, pesan klien, marketplace) | token OAuth terenkripsi/berupa referensi, scope minimum, idempotensi di sisi penyedia, approval tetap wajib |
| Worker berbagi role DB dengan API | role DB terpisah untuk worker dengan grant minimum |
| Egress produksi | egress proxy dengan allowlist host, log koneksi keluar |
| Knowledge base/RAG | dokumen diperlakukan tak tepercaya, ACL per dokumen, kutipan sumber |

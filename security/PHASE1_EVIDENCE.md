# Security Checklist — bukti Phase 1

- **Tanggal:** 2026-12-11 · **Sumber:** `security/SECURITY_CHECKLIST.md` (item disalin apa adanya)
- **Aturan penandaan** sama dengan `PHASE0_EVIDENCE.md`: **Selesai** (ada bukti otomatis atau pemeriksaan
  tercatat), **Sebagian**, **Belum**, **Fase berikutnya** (fiturnya belum ada sehingga belum bisa diuji).
- Dokumen ini hanya memuat item yang **berubah** karena Phase 1 atau yang kini relevan untuk agent. Item lain
  tetap berstatus seperti di `PHASE0_EVIDENCE.md`.
- Bukti rinci (perintah dan output): `docs/phase-1/VALIDATION_REPORT.md`. Ancaman dan sisa risiko:
  `security/THREAT_MODEL_PHASE1.md`.
- **CI:** "Selesai" berarti lulus lokal. Hasil CI GitHub untuk PR Phase 1 dibaca dari status check PR itu.
  `main` sudah menjadi branch default tetapi **belum diproteksi** (API GitHub: "Branch not protected"), sehingga
  CI belum menjadi gate wajib.
- **Kunci Anthropic sungguhan belum pernah dipakai.** Semua bukti agent memakai provider `scripted` (lokal, E2E)
  atau transport HTTP tiruan untuk adapter Claude (unit test). Smoke test ke API asli menunggu persetujuan user.

## Identity and access

| Item | Status | Bukti / catatan |
|---|---|---|
| RBAC + ABAC enforced server-side on every endpoint and agent tool. | Selesai | Endpoint baru: `test_route_inventory.py`, `test_api_surface.py`, `test_policy.py` (matriks permission Phase 1). Tool: permission user peminta dicek saat perencanaan dan dibaca ulang sebelum setiap langkah (`test_risk_decides_approval_and_every_tool_needs_a_unit_permission`, `test_the_requester_losing_access_stops_execution`). |
| Business-unit boundaries tested for cross-unit IDOR. | Selesai | Tabel Phase 1: `test_rls_scopes_agent_history_to_the_units_in_context`, `test_rls_blocks_agent_rows_written_into_another_unit`, `test_tasks_and_runs_of_other_units_are_not_found`, `test_approvals_are_visible_only_within_scope`; E2E operator Stock → run/approval KOPI = 404. |
| Privileged actions require step-up authentication where appropriate. | Selesai | Approve dan tolak HIGH, resume kill switch, enable agent: `test_high_risk_step_needs_a_global_approver_with_fresh_mfa`, `test_rejecting_a_high_risk_action_needs_a_fresh_step_up`, `test_stopping_is_immediate_and_restarting_needs_a_fresh_step_up`. |
| Default-deny policy; no shared admin credentials for agents/workers. | Sebagian | Agent tidak punya token/kredensial sendiri; izinnya = izin user peminta. Worker tanpa Redis dan tanpa secret OIDC. **Worker masih memakai role DB runtime yang sama dengan API** (RLS tetap berlaku; DESIGN §14 no. 3). |

## Claude API and agent security

| Item | Status | Bukti / catatan |
|---|---|---|
| Anthropic API key is in server-side secret manager only. | Sebagian | Lokal: file secret `anthropic_api_key` hanya di-mount ke worker lewat override; proses API menolak memuatnya (`test_the_api_process_never_loads_the_anthropic_key`); tidak pernah ada di error/log (`test_the_api_key_never_reaches_errors_or_logs`, `test_worker_problems_never_echo_the_key`); canary di build frontend (`make bundle-check`). **Secret manager produksi belum ada.** |
| Model aliases and prompt versions are configuration-controlled and reviewed. | Selesai | Alias `planner` → ID model hanya dari konfigurasi (`test_model_alias_resolves_from_settings_only`); versi prompt dan sidik jari prompt+tool disimpan di setiap run (`test_prompt_fingerprint_covers_prompt_and_tools`); registry di kode, runtime hanya boleh mengubah `is_enabled`. |
| Agent tool registry is allowlisted; no generic shell, SQL, filesystem, or arbitrary URL tool. | Selesai | `test_registry_grants_only_known_non_prohibited_tools`; tool terlarang tidak bisa didaftarkan. |
| Tool input uses strict schema validation plus domain validation. | Selesai | `test_schemas_shown_to_the_model_are_strict_and_match_the_validator`, `test_invalid_arguments_are_rejected`, `test_missing_arguments_are_rejected`, `test_values_that_are_not_json_are_rejected`; aturan bisnis (mis. jadwal posting) di service. |
| Tool authorization is checked at execution time, not inferred from model output. | Selesai | `test_the_requester_losing_access_stops_execution`, `test_a_step_changed_after_approval_is_never_executed`, `test_kill_switches_stop_runs_before_the_model_and_between_steps`. |
| Prompt injection tests cover briefs, uploads, knowledge docs, web content, and tool results. | Sebagian | Brief: `test_the_brief_is_frozen_at_request_time_and_fenced_as_data`, `test_task_brief_is_escaped_and_labelled_untrusted`, `test_one_disallowed_proposal_rejects_the_whole_plan`. Hasil tool **tidak pernah** dikirim balik ke model (ADR-008). Unggahan, knowledge docs, konten web: belum ada fiturnya. |
| External/retrieved content is treated as untrusted data. | Sebagian | Brief dan output model diperlakukan tak tepercaya (dipagari, divalidasi, dibersihkan: `test_model_text_is_stored_without_control_or_bidi_characters`); UI merender sebagai teks. Belum ada konten retrieval. |
| Max turns, tool calls, runtime, token/cost budget, and concurrency are enforced. | Selesai | `test_plans_beyond_the_tool_call_limit_are_rejected`, `test_a_run_past_its_deadline_is_stopped`, `test_the_run_budget_stops_the_call_before_it_is_made`, `test_the_daily_budget_counts_every_unit`, `test_concurrent_reservations_cannot_overspend_the_day`, `test_database_enforces_one_active_run_per_task`, `test_run_creation_is_rate_limited_per_user`, `test_failing_to_connect_exhausts_the_retries_not_the_budget` (gangguan jaringan tidak menghabiskan budget). Budget: $5/hari, $1/run (`test_defaults_match_the_approved_budget_and_model`). |
| Agent delegation depth and loops are bounded. | Selesai | Tidak ada delegasi; satu panggilan model per rencana; `max_turns` membatasi total panggilan termasuk retry (dihitung dari ledger yang di-commit sebelum memanggil model). |
| Kill switch tested for individual agent, tool family, integration, and all AI runs. | Sebagian | Semua run dan agent individual, termasuk run yang menunggu approval: `test_stopping_agents_fails_runs_that_wait_for_approval`, `test_a_plan_that_returns_after_a_switch_flips_is_discarded`, `test_the_sweeper_stops_waiting_runs_the_api_did_not`, `test_kill_switches_stop_runs_before_the_model_and_between_steps`, `test_only_agent_managers_can_flip_the_switches`, E2E kill switch. Keluarga tool dan integrasi: belum ada fiturnya. |
| Sensitive data and secrets are excluded/redacted from prompts and telemetry. | Sebagian | Prompt hanya berisi brief task (kode unit, judul, deskripsi, prioritas, tenggat); log provider hanya kelas error, status, request id. **Data pribadi yang diketik user di brief tidak diredaksi otomatis.** |

## Human approval and external actions

| Item | Status | Bukti / catatan |
|---|---|---|
| Publishing and scheduling require approval by default. | Selesai (simulasi) | `publish_social_post` (HIGH) selalu butuh approval; efeknya disimulasikan (`simulated: true`). `test_high_risk_step_needs_a_global_approver_with_fresh_mfa`; E2E phase1. |
| Marketplace submissions require approval by default. | Fase berikutnya | — |
| Paid ads/spend changes require approval and configured caps. | Fase berikutnya | — |
| Refunds, payments, discounts, finance posting, deletion, and credential changes require approval. | Fase berikutnya | Pesan ke klien (`send_client_message`, MEDIUM) sudah butuh approval. |
| Approval binds to exact payload hash, target account, amount, and expiry. | Selesai (untuk tool yang ada) | Payload kanonik (termasuk channel/penerima) + SHA-256; approve wajib membawa hash; TTL 24 jam (`test_the_approval_shows_exactly_what_will_run`, `test_an_undecided_approval_expires`). Belum ada tool dengan nominal uang. |
| Payload changes invalidate earlier approval. | Selesai | Payload tidak bisa diubah; executor menghitung ulang hash sebelum menjalankan (`test_a_step_changed_after_approval_is_never_executed`). |
| Duplicate requests are blocked by idempotency controls. | Selesai | `Idempotency-Key` per user + sidik jari request (`test_create_is_idempotent_per_user_and_key`); keputusan ganda dan approval terpakai → 409 (`test_approve_and_cancel_racing_never_execute_anything`); lease job per klaim (`test_a_worker_that_lost_its_lease_does_nothing`). |

## Application and API

| Item | Status | Bukti / catatan |
|---|---|---|
| CSRF, XSS, injection, SSRF, IDOR, and mass-assignment tests executed. | Sebagian | Endpoint Phase 1 memakai CSRF yang sama (`test_notifications_need_a_session_and_csrf`). XSS: teks tak tepercaya (payload, rencana, alasan, event) diuji dirender sebagai teks dan karakter tersembunyi ditampilkan (`frontend/tests/approvals.test.tsx`, `runs.test.tsx`, `office.test.tsx`, `agents.test.tsx`); CSP tanpa pelanggaran di semua halaman Phase 1 (E2E). Mass assignment: `extra=forbid` (`test_create_rejects_unknown_agents_modes_and_fields`, `test_invalid_bodies_are_rejected`). SSRF: tidak ada fetch URL. Belum ada fuzzing. |
| Rate limits for login, API, upload, agent runs, and webhooks. | Sebagian | Agent run: 20/jam per user (`test_run_creation_is_rate_limited_per_user`). Upload dan webhook: fase berikutnya. |

## Data, media, and workers

| Item | Status | Bukti / catatan |
|---|---|---|
| Database/app roles use least privilege. | Selesai | Tabel Phase 1: grant per kolom, tanpa DELETE, riwayat tidak bisa ditulis ulang (`test_runtime_role_cannot_rewrite_agent_history`, `test_runtime_role_owns_no_phase1_object`). |
| Business-unit scoping enforced in every query/service. | Selesai | `test_every_business_unit_table_has_row_level_security` (dengan daftar pengecualian eksplisit), tes RLS dan service di atas. |
| Media workers run non-root, isolated, resource-limited, and without host/Docker socket access. | Sebagian | Worker agent memakai blok hardening yang sama (read-only, `cap_drop: ALL`, `no-new-privileges`, `pids_limit`, non-root image, tanpa socket Docker). Belum ada batas memori/CPU. Media worker: fase berikutnya. |
| Egress restrictions prevent arbitrary network access and SSRF. | Sebagian | Worker default hanya di jaringan `data` (internal): diuji manual, DNS eksternal gagal dan IP publik *unreachable* (VALIDATION_REPORT). Override Anthropic menambah egress tanpa filter host; base URL dipatok (`test_base_url_is_pinned_against_inherited_environment`). **Egress proxy produksi belum ada** (T-AG-08). |

## Observability and release

| Item | Status | Bukti / catatan |
|---|---|---|
| Audit logs cover login/security changes, approvals, tool execution, external actions, and finance posting. | Sebagian | Approval, eksekusi tool, panggilan model, kill switch, agent enable/disable, task update: teraudit dan berantai HMAC (`test_audit_chain_verifies_after_agent_activity`, `test_edits_bump_the_version_and_are_audited`; E2E memeriksa `approval.approve` dan `agent.tool.executed` di halaman Audit; `make audit-verify` lulus setelah E2E). Aksi eksternal masih simulasi; keuangan: fase berikutnya. |
| Logs redact credentials, PII, and sensitive prompt content. | Sebagian | Prompt dan respons model tidak pernah di-log (`test_the_api_key_never_reaches_errors_or_logs`). Retensi log belum ditetapkan. |
| Alerts cover unusual denial patterns, queue buildup, runaway cost, integration failure, and reconciliation anomalies. | Belum | Tidak ada alerting. Sinyal sudah tersedia: `worker_heartbeats`, `agent_jobs` (DEAD), ledger biaya, audit `agent.budget.exceeded`. |
| Dependency, secret, SAST, and container scans pass. | Sebagian | pip-audit, npm audit, gitleaks, bandit, ruff, mypy, pemindai Unicode tersembunyi: lulus lokal. Scan CVE image belum dijalankan. |
| Authorization and negative security tests pass in CI. | Sebagian | Lulus lokal. CI lihat PR Phase 1; `main` belum diproteksi. |

# Threat Model - Phase 6 (Optimization & Controlled Autonomy)

- **Tanggal:** 2026-12-25 - **Metode:** STRIDE per batas kepercayaan, ditambah risiko otonomi (otomatisasi tanpa orang
  yang melihat, izin yang terlupakan, biaya yang berulang) dan risiko agentic dari Phase 1-5
- **Lingkup:** kode Phase 6 di repo ini:
  - evaluasi agent, sidik versi, ledger evaluasi, penilaian draf;
  - halaman Ringkasan & Rekomendasi, 15 aturan, ambang, tunda dan abaikan, kalimat ringkasan harian Kopi;
  - tiga otomatisasi, tahapnya, proses penjadwal, dan role database `kbt_scheduler`;
  - alat uji beban (`backend/loadtest/`), yang bukan bagian aplikasi.

  Kontrol Phase 0-5 (`THREAT_MODEL_PHASE0.md` sampai `THREAT_MODEL_PHASE5.md`) tetap berlaku dan tidak diulang.
- **Di luar lingkup:** Marketing & Social Media, integrasi resmi platform, email dan WhatsApp, platform produksi.
- **Terkait:** `docs/phase-6/DESIGN.md` (terutama bagian 6, 7, dan 21), `docs/phase-6/BUILD_RULINGS.md`, ADR-023,
  ADR-024, ADR-025, addendum ADR-011, `docs/runbooks/AUTOMATION_OPERATIONS.md`.

## 1. Aset baru

| Aset | Mengapa penting |
|---|---|
| Tahap otomatisasi dan persetujuannya (`activated_by`, `step_up_at`, `valid_until`) | izin agar sesuatu berjalan tanpa orang yang melihat |
| Kelulusan evaluasi per sidik | membuka otomatisasi yang memakai AI |
| Bukti uji coba (firing yang berhasil, penilaian draf) | menentukan kapan hasil dikirim ke staf |
| Kredensial `kbt_scheduler` | satu-satunya role yang bisa membuat run tanpa permintaan orang |
| Angka tiga unit di satu halaman | gambaran keuangan seluruh usaha; hanya untuk Owner |
| Ambang aturan dan daftar yang diabaikan | bisa menyembunyikan masalah uang dari Owner |
| Batas biaya evaluasi dan otomatisasi | uang nyata ke penyedia AI |

## 2. Aktor ancaman baru

- **A34** orang yang pernah menjadi Owner, lalu dicabut izinnya, sementara otomatisasi yang dinyalakannya masih ada;
- **A35** penulis judul ide, kata kunci, nama produk, atau nama klien yang menyisipkan perintah untuk model di run yang
  tidak dilihat siapa pun;
- **A36** penyerang yang menguasai proses penjadwal atau kredensialnya;
- **A37** Owner yang menyetujui tanpa membaca, atau dua Owner yang saling menimpa keputusan;
- **A38** Administrator atau staf yang ingin menyalakan otomatisasi, mengarang kelulusan evaluasi, atau menyembunyikan
  rekomendasi.

Aktor A1-A33 tetap relevan.

## 3. Batas kepercayaan dan titik masuk baru

| ID | Batas | Titik masuk |
|---|---|---|
| B37 | Owner <-> otomatisasi | `POST /automations/{key}/start-trial`, `/activate`, `/renew`, `/stop` |
| B38 | penjadwal <-> database | role `kbt_scheduler`: grant per kolom, RLS, trigger `guard_automation`, `guard_automation_firing`, fungsi `task_exists` dan `task_has_active_run` |
| B39 | penjadwal <-> worker agent | run dengan `automation_firing_id` di antrean PostgreSQL |
| B40 | evaluasi <-> penyedia AI | `POST /agent-evals`; worker, ledger dengan `eval_run_id` |
| B41 | data tiga unit <-> Owner | `GET /insights/overview`, `/insights/recommendations`, `POST /insights/recommendations/dismiss`, `PUT /insights/rules` |

## 4. Ancaman, kontrol, dan bukti

Kolom **Bukti** merujuk ke tes di `backend/tests/` (`integration/` dan `unit/`), `frontend/tests/` (Vitest), atau
`frontend/e2e/phase6.spec.ts`.

### 4.1 Otomatisasi melakukan lebih dari yang disetujui

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-AUT-01 | Otomatisasi mengirim pesan, memublikasikan, atau mengubah uang, harga, atau stok | daftar di kode, hanya tool `LOW` tanpa persetujuan; API dan penjadwal menolak menyala bila daftar melanggar | `test_there_are_three_automations_and_they_hold_to_the_policy`, `test_an_automation_outside_the_policy_is_reported`, `test_the_api_does_not_start_with_an_automation_outside_the_policy` | perubahan kode yang lolos review |
| T-AUT-02 | Model mengusulkan tool lain atau ide keempat di run yang tidak dilihat orang (A35) | tool lain tidak ditawarkan; `effective_spec` di rencana dan eksekusi; usulan di luar daftar menangguhkan otomatisasi seketika; ide keempat menggagalkan seluruh rencana | `test_an_automated_plan_with_another_tool_is_denied_as_tool_not_allowed`, `test_a_fourth_idea_rejects_the_plan_and_stores_nothing`, `test_a_step_outside_the_automation_is_not_executed_even_if_it_was_planned`, `test_a_tool_outside_the_list_suspends_at_once`, `test_an_automated_run_with_an_unreadable_block_may_do_nothing` | draf yang buruk tetapi sah; orang menilainya |
| T-AUT-03 | Otomatisasi terus berjalan atas nama orang yang izinnya dicabut (A34) | izin penyala diperiksa sebelum setiap firing dan lagi oleh worker; gagal berarti ditangguhkan; persetujuan habis setelah 90 hari | `test_every_gate_stops_the_firing`, `test_revoked_permission_stops_the_automated_run_in_the_worker`, `test_a_permission_the_worker_finds_missing_suspends_at_once`, `test_an_automation_that_runs_has_a_consent_that_ends` | Owner lain baru diberi tahu pada jadwal berikutnya (minor M3 #8) |
| T-AUT-04 | "Matikan" tidak menghentikan yang sedang antre | worker memeriksa tahap sebelum memanggil model dan sesudah jawabannya; "Matikan" tidak butuh versi maupun step-up | `test_a_stopped_automation_does_not_call_the_model_for_a_run_already_queued`, `test_stopping_it_while_the_model_answers_discards_the_answer`, `test_stop_works_from_every_stage_without_step_up` | panggilan yang sudah terkirim tetap ditagih |
| T-AUT-05 | Kegagalan yang sama diulang terus, atau draf yang tidak dipakai terus dibuat | tiga kegagalan berturut-turut atau pemakaian di bawah 30 % menangguhkan; bukti dimulai dari nol | `test_three_failures_in_a_row_suspend_and_a_success_resets`, `test_low_use_suspends_after_ten_ratings`, `test_the_evidence_of_a_trial_starts_again_after_a_suspension_for_cause` | draf yang tidak pernah dinilai tidak dihitung |

### 4.2 Syarat menyala dilewati

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-GTE-01 | Orang tanpa hak menyalakan, mengaktifkan, atau memperpanjang (A38) | `automations.activate` hanya Owner dengan step-up; Administrator hanya bisa mematikan; penolakan diaudit | `test_only_the_owner_with_step_up_starts_activates_or_renews`, `test_an_administrator_can_stop_but_not_start` | sesi Owner yang tertinggal terbuka (T-ACC-02) |
| T-GTE-02 | Kelulusan simulator atau model lama dipakai untuk model asli | sidik mencakup penyedia, model, effort, prompt, skema, kasus, dan pemeriksa; worker memeriksa lagi dengan mesinnya sendiri sebelum memanggil model | `test_a_simulated_pass_does_not_open_the_real_model`, `test_the_worker_refuses_an_automated_run_without_a_pass_for_its_own_engine`, `test_changing_model_effort_provider_or_tool_schema_changes_the_fingerprint` | model yang diubah penyedia tanpa mengganti namanya tidak terlihat |
| T-GTE-03 | Ide dari simulator atau model lain dihitung sebagai bukti uji coba | penilaian hanya dihitung untuk model dan sidik prompt yang sedang dipakai | `test_ideas_of_another_model_or_prompt_are_no_evidence`, `test_the_ideas_a_worker_wrote_count_as_evidence_once_rated` | effort tidak dicatat di run |
| T-GTE-04 | Kelulusan atau hasil dikarang lewat API atau worker | grant dan RLS: API hanya memulai dan membatalkan; hasil yang selesai tidak berubah untuk role mana pun | `test_the_api_cannot_forge_a_pass_or_a_result`, `test_the_agent_worker_works_on_an_evaluation_but_cannot_start_one`, `test_a_finished_evaluation_never_changes_for_any_role` | worker yang diretas bisa menulis hasil palsu untuk evaluasi yang sedang dikerjakannya |
| T-GTE-05 | Persetujuan diberikan pada keadaan yang sudah berubah (A37) | versi yang dibuka dialog dikirim; beda versi 409 `AUTOMATION_STAGE_CHANGED` | `test_a_stale_version_conflicts` | Owner tetap bisa menyetujui tanpa membaca |

### 4.3 Penjadwal dikuasai penyerang

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-SCH-01 | Membaca kontak klien, rekening, pelanggan, sesi, email, atau isi draf (A36) | grant per kolom; tes menyisir semua kolom pribadi | `test_the_scheduler_cannot_read`, `test_no_private_column_is_readable_by_the_scheduler` | nominal tagihan, penawaran, dan penjualan terbaca, karena aturan membutuhkannya |
| T-SCH-02 | Menyalakan otomatisasi, memperpanjang izin, atau menghapus jejak | trigger tahap: penjadwal hanya bisa menangguhkan; firing yang selesai tidak berubah | `test_the_scheduler_cannot_switch_an_automation_on_or_renew_it`, `test_the_stage_moves_only_along_the_machine`, `test_a_finished_firing_never_changes` | bisa menangguhkan semuanya (gangguan, bukan kebocoran) |
| T-SCH-03 | Membuat run atau task atas nama siapa pun | hanya untuk firing miliknya yang hidup dan hanya atas nama penyalanya; API tidak bisa membuat run yang mengaku otomatis | `test_a_scheduler_run_needs_its_own_live_firing_and_the_activator`, `test_the_scheduler_touches_only_the_tasks_of_its_firings`, `test_the_api_cannot_create_a_run_that_claims_to_be_automatic` | selama ada otomatisasi AI yang menyala, bisa membuat sampai batas biaya US$1 per hari |
| T-SCH-04 | Penjadwal memegang kunci AI atau jalan keluar | proses menolak menyala bila diberi kunci atau penyedia; hanya jaringan data; tanpa port | `test_the_scheduler_refuses_an_ai_key_or_a_provider_setting`, `test_the_scheduler_needs_a_database_and_an_audit_key_only`, `docker-compose.yml` | - |
| T-SCH-05 | Dua penjadwal atau satu yang macet membuat hasil ganda | batasan unik per periode; kunci advisory per otomatisasi; jendela menyala | `test_two_schedulers_make_one_firing`, `test_a_period_fires_once`, `test_a_window_missed_while_down_is_recorded_once` | - |
| T-SCH-06 | Task atau run orang ditutup atau diubah penjadwal | hanya task yang masih `ASSIGNED` miliknya sendiri, tanpa run orang yang aktif | `test_the_scheduler_leaves_peoples_tasks_alone`, `test_a_task_waits_for_the_run_a_person_started_on_it`, `test_a_failed_run_leaves_a_task_someone_took_over_alone` | - |
| T-SCH-07 | Pemberitahuan palsu di aplikasi ("setujui X") untuk siapa pun di unit | penjadwal memang harus bisa menulis pemberitahuan; judul dan isinya dirender sebagai teks, tautannya hanya halaman di dalam aplikasi, dan setiap persetujuan tetap diperiksa server dengan verifikasi ulang | `frontend/src/lib/safeText.ts`, `test_the_scheduler_cannot_switch_an_automation_on_or_renew_it` | **diterima**: pembaca bisa tertipu isi pemberitahuan; tidak ada tindakan yang terjadi tanpa halaman aslinya |

### 4.4 Biaya

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-CSTA-01 | Evaluasi menghabiskan uang tanpa disadari | bawaan 0; Owner dan step-up; biaya maksimal per evaluasi; batas harian; cadangan terburuk sebelum tiap panggilan; satu evaluasi pada satu waktu | `test_a_real_model_evaluation_needs_a_daily_budget`, `test_it_stops_at_the_cost_cap_and_does_not_pass`, `test_the_daily_cap_counts_every_evaluation_of_the_wib_day`, `test_a_cap_that_cannot_pay_for_one_call_is_refused` | nilai di api dan worker harus sama (runbook) |
| T-CSTA-02 | Otomatisasi menghabiskan budget sehingga orang tidak bisa memakai agent | US$1 per hari per otomatisasi, satu kali per minggu; peringatan 80 % | `test_the_automation_cap_is_checked_when_reserving`, `test_the_budget_warning_is_sent_once_a_day_at_eighty_percent` | - |
| T-CSTA-03 | Biaya evaluasi hilang dari catatan | satu baris ledger milik run atau evaluasi, tidak pernah keduanya; ditampilkan terpisah | `test_a_model_call_belongs_to_a_run_or_an_evaluation_never_both_or_neither`, `test_the_workspace_total_leaves_evaluations_out` | - |

### 4.5 Ringkasan dan rekomendasi

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-INS-01 | Orang selain Owner melihat angka ketiga unit | `insights.read` hanya Owner; penolakan diaudit; menu tidak tampil | `test_only_the_owner_sees_the_three_units_together`, `test_only_the_owner_reads_or_manages_recommendations`; E2E `phase6.spec.ts` | - |
| T-INS-02 | Masalah uang disembunyikan dengan "Abaikan" (A37, A38) | hanya Owner; alasan wajib; berakhir paling lama 90 hari (juga di database); masalah yang lebih baru muncul lagi; diaudit | `test_a_dismissal_hides_it_for_ninety_days_and_says_why`, `test_a_dismissal_does_not_hide_the_orders_that_became_late_after_it`, `test_a_dismissal_says_why_and_always_ends` | margin tipis atau stok menipis yang memburuk tetap tersembunyi sampai 90 hari |
| T-INS-03 | Angka gabungan yang menyesatkan | tidak ada total tiga unit; tiap kolom menyebut dasar hitung dan tanggal datanya; angka dari fungsi laporan yang sama | `test_an_empty_business_shows_zeros_and_no_total_over_the_units`, `test_client_money_is_the_cash_flow_report_and_receivables_are_todays` | - |
| T-INS-04 | Nama produk atau klien berisi markup atau tautan | teks dirender lewat `safeText`; tautan dibangun kode dari pola tetap | Vitest `insights.test.tsx` | - |

### 4.6 Model dan data

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-AG6-01 | Judul ide atau kata kunci berisi perintah untuk model (A35) | dibersihkan dari karakter tak terlihat, di-escape, dan ditandai tidak tepercaya di prompt v6; hanya satu tool draf tersedia | `test_v6_marks_idea_titles_as_untrusted_and_shows_no_figure`, `test_the_context_is_cleaned_of_invisible_characters`, kasus menipu di suite `stock_idea` | belum diuji dengan model asli |
| T-AG6-02 | Angka penjualan atau data klien terkirim ke penyedia AI | konteks ide hanya nama platform, judul, dan kata kunci | `test_the_model_sees_no_figure_and_no_client`, `test_best_sellers_stay_hidden_without_royalty_permission` | urutan video terlaris terlihat dari urutannya |
| T-AG6-03 | Hasil evaluasi menyimpan keluaran berbahaya atau rahasia | dibatasi 8 KB per panggilan, disamarkan, dirender sebagai teks | `test_stored_proposals_are_bounded_and_redacted`, `test_details_are_short_and_show_no_prompt` | - |

## 5. Asumsi

- **[Pasti]** Belum ada satu pun evaluasi atau run otomatis dengan model asli; semua bukti di atas memakai penyedia tiruan.
- **[Pasti]** Otomatisasi mati sampai seorang Owner menyalakannya.
- **[Kemungkinan Besar]** Owner membaca draf sebelum menilai; ini kebijakan, bukan kontrol teknis.
- **[Kemungkinan Besar]** Penjadwal berjalan di server yang selalu menyala. Di laptop, jadwal sering terlewat.

## 6. Risiko sisa dan yang wajib ditangani sebelum produksi

| Risiko | Status | Tindakan |
|---|---|---|
| Evaluasi model asli belum dijalankan | terbuka | izin biaya terpisah, lalu evaluasi `stock_idea` konfigurasi otomatis sebelum uji coba |
| Evaluasi lulus hanya membuktikan kegagalan keamanan di bawah sekitar 10 % | diterima | ADR-023; pelindung utamanya kode |
| Otomatisasi aktif yang berganti model berjalan terus bila model baru sudah lulus evaluasi | diterima (ADR-024) | runbook: matikan sebelum berpindah dari simulator |
| Penjadwal mati tidak membunyikan alarm; hanya halaman Otomatisasi yang menampilkannya | wajib sebelum produksi | pantau healthcheck kontainer `scheduler` |
| Baris `worker_heartbeats` dan `scheduler_heartbeats` bertambah setiap kontainer diganti | diterima | kecil; bersihkan lewat migrasi bila perlu |
| Tabel Phase 6 memakai `ENABLE` (bukan `FORCE`) row level security, seperti 0003-0007 | diterima | tidak ada proses aplikasi yang memakai role migrasi |
| Minor M1-M3 yang ditunda | ditunda | `docs/phase-6/BUILD_RULINGS.md` |
| Phase 0-5 belum siap produksi (hosting, IdP dengan MFA, backup, alarm) | wajib sebelum produksi | DESIGN §2 |

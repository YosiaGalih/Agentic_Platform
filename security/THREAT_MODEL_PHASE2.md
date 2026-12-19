# Threat Model — Phase 2 (Creative Studio & Asset Library)

- **Tanggal:** 2026-12-13 · **Metode:** STRIDE per batas kepercayaan, ditambah risiko media tak tepercaya
  (parser, malware, bomb) dan risiko agentic dari Phase 1
- **Lingkup:** kode Phase 2 di repo ini:
  - object storage, upload intent, media worker, clamd, dan sandbox FFmpeg;
  - Asset Library dan hak pakai;
  - Creative Studio: proyek, brief, storyboard, render, QA, versi;
  - tool agent kreatif;
  - review, persetujuan, buka kembali;
  - link delivery dan halaman unduh publik.

  Kontrol Phase 0 dan Phase 1 (`THREAT_MODEL_PHASE0.md`, `THREAT_MODEL_PHASE1.md`) tetap berlaku dan tidak
  diulang di sini.
- **Di luar lingkup:** generasi video AI, integrasi eksternal nyata (pesan ke klien, posting, marketplace),
  CDN, portal klien, platform produksi (Compose adalah satu-satunya target Phase 2).
- **Terkait:** `docs/phase-2/DESIGN.md`, ADR-012…ADR-015 (dan addendum ADR-008, ADR-011),
  `docs/runbooks/MEDIA_OPERATIONS.md`, `docs/phase-2/VALIDATION_REPORT.md`.

## 1. Aset baru

| Aset | Mengapa penting |
|---|---|
| File media dan materi klien (`CLIENT_PROVIDED`) | milik klien atau unit, bisa memuat wajah dan data pribadi; harus tetap privat |
| Video yang disetujui | yang dikirim ke klien; harus persis versi yang disetujui pemegang izin |
| Rahasia link delivery | siapa pun yang memegangnya bisa mengunduh sampai link mati |
| Kunci storage (`api`, `media`, root) | kunci tanda tangan dan akses objek; root mengatur akun dan policy |
| Keputusan hak pakai | dasar hukum untuk mengirim; delivery bergantung padanya |
| Spool dan sandbox | tempat file tak tepercaya diurai; integritas hasilnya menentukan apa yang dianggap bersih |
| Audit Phase 2 | penerbitan URL resolusi penuh, keputusan hak pakai, review, delivery, redeem |

## 2. Aktor ancaman baru

- **A13** pengunggah file berbahaya: pengguna sah, atau klien yang materinya diunggah pengguna sah (malware,
  polyglot, file yang mengeksploit parser, bomb dekompresi);
- **A14** pemegang link delivery: klien yang dituju, atau siapa pun yang menerima link yang diteruskan atau
  bocor;
- **A15** penyerang anonim terhadap route publik redeem: menebak rahasia, membanjiri, mengunci link, mencari
  oracle;
- **A16** sandbox yang berhasil dieksploit (kode penyerang berjalan di container FFmpeg);
- **A17** insider dengan izin baca yang mencoba mengambil file asli dalam jumlah besar.

Aktor A1–A12 dari Phase 0 dan Phase 1 tetap relevan; A9 (konten tak tepercaya di prompt) kini juga mencakup
judul dan brief proyek serta katalog aset.

## 3. Batas kepercayaan dan titik masuk baru

| ID | Batas | Titik masuk |
|---|---|---|
| B13 | browser ↔ storage lewat edge | `PUT /kbt-incoming/<intent>` dan `GET /kbt-media/…`, hanya dengan URL bertanda tangan |
| B14 | api ↔ storage | menandatangani URL, `HEAD` saat upload selesai; tanpa list, hapus, atau baca incoming |
| B15 | media-worker ↔ storage, clamd, spool | unduh dan unggah objek, `INSTREAM`, `job.json`/`result.json` |
| B16 | dispatcher ↔ sandbox | hanya file di spool; sandbox tanpa jaringan dan tanpa secret |
| B17 | internet ↔ halaman publik | `/d/[id]` dan `POST /api/v1/deliveries/{id}/redeem`, tanpa sesi |
| B18 | data proyek ↔ model | brief, judul, katalog aset sebagai blok data tak tepercaya; tool draf kreatif |
| B19 | data tersimpan ↔ layar | judul, catatan, komentar, alasan, teks overlay, nama file |

## 4. Ancaman, kontrol, dan bukti

Kolom **Bukti** merujuk ke tes di `backend/tests/…`, `frontend/tests/…`, `frontend/e2e/phase2*.spec.ts`, atau
pemeriksaan yang tercatat di `docs/phase-2/VALIDATION_REPORT.md`.

### 4.1 Upload dan ingest

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-UP-01 | Isi file berbeda dari yang diakui (ekstensi/MIME palsu, polyglot JPEG+HTML) (A13) | deklarasi divalidasi (jenis ↔ MIME ↔ ekstensi); magic bytes harus cocok dengan ekstensi; markup di header resource dicari; sandbox membaca dengan demuxer yang dipatok dari format; file asli disajikan sebagai tipe yang divalidasi dan `attachment` | `test_a_declared_kind_that_does_not_match_the_extension_is_refused`, `test_the_sniffed_container_must_match_the_declared_extension`, `test_markup_in_the_resource_header_is_found`, `test_a_file_the_forced_demuxer_cannot_read_is_refused`, `test_the_original_is_served_as_the_type_it_was_validated_as`; E2E `phase2.spec.ts` (file yang isinya bukan namanya ditolak) | markup di luar header resource tidak dicari (`test_markup_past_the_resource_header_is_not_looked_for`); file tidak pernah disajikan inline sebagai HTML |
| T-UP-02 | Byte yang diunggah berbeda dari deklarasi (ukuran, tipe, isi) | URL `PUT` menandatangani `Content-Length` dan `Content-Type`; `complete` memeriksa ukuran; worker menghitung SHA-256 seluruh file (`SHA256_MISMATCH`) | `test_signed_put_refuses_another_size_or_type`, `test_the_signed_url_stores_only_the_declared_bytes`, `test_an_upload_that_fails_validation_is_rejected_with_its_reason`, `test_the_digest_covers_the_whole_file_and_the_head_its_first_bytes` | — |
| T-UP-03 | Malware disimpan dan dibagikan (A13) | clamd `INSTREAM` sebelum apa pun diurai; terdeteksi atau melebihi batas scan → `QUARANTINED`; jawaban selain verdict di-retry, tidak pernah dianggap bersih; clamd mati → tidak ada klaim; signature basi → staging/produksi menolak ingest | `test_an_infected_upload_is_quarantined_and_never_processed`, `test_the_real_scanner_detects_the_eicar_test_file`, `test_anything_but_a_verdict_is_retried_never_clean`, `test_while_clamd_is_down_no_ingest_job_is_claimed`, `test_stale_signatures_never_pass_a_file_in_a_hardened_environment` | deteksi berbasis signature: malware baru tidak terdeteksi; signature hanya dari image (ADR-013) |
| T-UP-04 | Bomb (dimensi raksasa, header yang berbohong soal durasi, banyak gambar) menghabiskan sumber daya atau lolos batas | probe membatasi ukuran tampil dan ukuran kode, frame rate, durasi; setiap video didekode penuh dalam batas; batas decode mengikuti durasi; `prlimit` address space | `test_resolution_limits_apply_to_the_display_size`, `test_the_coded_size_must_fit_the_limits_too`, `test_every_picture_is_decoded_within_the_limits_not_only_the_one_the_probe_saw`, `test_a_clip_lasts_as_long_as_it_plays_whatever_its_headers_claim`, `test_a_decode_gets_three_times_the_probed_duration_within_the_cap`, `test_the_address_space_limit_refuses_large_allocations` | — |
| T-UP-05 | Playlist HLS/`concat` yang disamarkan membuat FFmpeg membaca file atau URL lain | demuxer dipatok per format upload; `-protocol_whitelist file`; sandbox tanpa jaringan | `test_only_pinned_demuxers`, `test_the_demuxers_are_those_of_the_upload_formats`, `test_the_sandbox_has_no_network_no_secrets_and_no_privileges` | — |
| T-UP-06 | Penyalahgunaan upload (unit lain, tanpa izin, kuota, retry ganda) | izin `assets.upload` di unit, penolakan diaudit; `Idempotency-Key` wajib; rate limit per pengguna, gagal-tertutup tanpa Redis; hanya pengunggah yang menyelesaikan | `test_another_units_upload_is_scope_denied_and_audited`, `test_roles_without_assets_upload_are_denied_and_audited`, `test_new_intents_are_rate_limited_per_user`, `test_no_new_upload_url_is_issued_without_redis`, `test_only_the_uploader_can_complete_an_intent`, `test_concurrent_retries_with_one_key_return_the_same_intent` | — |
| T-UP-07 | Objek incoming tertinggal melewati janji retensi | ingest dan purge menghapusnya; pass final purge setelah jendela retensi | `test_an_upload_that_lands_after_its_intent_expired_is_removed_a_retention_window_later`, `test_an_upload_put_after_the_ingest_is_removed_a_retention_window_after_completion` | PUT yang ditahan terbuka lebih dari sehari masih bisa meninggalkan objek; **[PRODUKSI]** lifecycle rule di `kbt-incoming` |

### 4.2 Sandbox dan render

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-SB-01 | Eksploit parser mendapat jaringan, secret, database, atau storage (A16) | sandbox `network_mode: none`, tanpa secret, rootfs read-only, non-root, `cap_drop: [ALL]`, `no-new-privileges`; image tanpa dependensi aplikasi; hanya spool yang dibagi | `test_the_sandbox_has_no_network_no_secrets_and_no_privileges`, `test_the_sandbox_image_holds_no_application_dependencies` | **sandbox yang dikuasai bertahan sampai container di-restart dan membaca input job berikutnya, termasuk unit lain**; mitigasi produksi: satu sandbox per job |
| T-SB-02 | Sandbox memalsukan hasil atau menanam link/file untuk dispatcher (A16) | dispatcher membuka dengan `O_NOFOLLOW`; output harus file biasa dengan satu link, ukuran sesuai dan di bawah batas; salinan privat sebelum diunggah; laporan probe, decode, dan QA divalidasi ulang dan verdict QA dihitung ulang | `test_a_forged_result_is_refused`, `test_a_result_file_that_is_a_link_is_not_followed`, `test_an_output_that_is_not_the_declared_regular_file_is_refused`, `test_the_copies_keep_what_was_validated_when_the_sandbox_rewrites_its_outputs`, `test_remove_does_not_follow_links_the_sandbox_planted`, `test_the_worker_refuses_a_report_the_sandbox_could_not_have_made`, `test_a_qa_pass_its_measures_contradict_fails_the_render_and_removes_what_was_stored` | sandbox yang dikuasai bisa membuat output yang lolos validasi tetapi isinya salah; review manusia sebelum delivery |
| T-SB-03 | Injeksi perintah atau filtergraph lewat teks storyboard, nama, atau angka (A9, A10) | argv dibangun dari enum, angka yang dibatasi, dan path milik sandbox; tanpa shell; teks lewat `textfile` dengan `expansion=none`; karakter tersembunyi dan bidi ditolak | `test_no_text_of_a_storyboard_reaches_an_argv_or_a_filtergraph` (1000 kasus), `test_texts_with_hidden_or_direction_changing_characters_are_refused`, `test_arguments_reach_the_tool_verbatim_without_a_shell`, `test_every_command_is_a_pinned_tool_with_the_mandatory_options`, `test_unsafe_input_names_are_refused` | — |
| T-SB-04 | Kehabisan sumber daya (CPU, memori, disk, proses, waktu) | `prlimit` per proses, timeout yang membunuh process group, batas stdout, cek ruang spool, total input render ≤ 8 GiB | `test_a_timeout_kills_the_tool_and_everything_it_started`, `test_the_cpu_limit_stops_a_busy_tool`, `test_the_file_size_limit_stops_a_growing_file`, `test_ensure_space_refuses_what_the_spool_cannot_hold`, `test_render_inputs_are_counted_once_per_version_against_the_limit` | satu sandbox: render panjang menahan antrean upload |
| T-SB-05 | Job macet atau sandbox mati membuat upload tertahan, atau hasil lama ditulis setelah lease hilang | klaim hanya dengan heartbeat segar; `JobWatch` menghentikan job yang ditinggalkan; reclaim menolak versi tanpa job; lease diperiksa sebelum setiap tulis; dead-letter | `test_without_a_sandbox_heartbeat_no_ingest_job_is_claimed`, `test_main_stops_the_tool_of_an_abandoned_job_and_answers_the_next`, `test_a_version_that_no_job_will_finish_is_rejected_by_the_next_reclaim`, `test_a_worker_that_lost_its_lease_writes_no_outcome`, `test_a_crash_loop_ends_in_the_dead_letter_state` | — |

### 4.3 Storage dan URL bertanda tangan

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-ST-01 | URL bertanda tangan diubah, dipakai setelah kedaluwarsa, atau membuat objek publik | SigV4 dengan TTL 5 menit; edge hanya meneruskan metode yang diizinkan; header ACL tidak berpengaruh; request anonim ditolak | `test_signed_put_refuses_a_changed_url`, `test_signed_put_refuses_an_expired_url`, `test_signed_get_refuses_a_changed_or_expired_url`, `test_acl_headers_cannot_make_an_upload_public`, `test_anonymous_requests_are_refused` | URL yang sudah diterbitkan berlaku sampai habis (≤ 5 menit), juga setelah link dicabut |
| T-ST-02 | Kredensial layanan terlalu luas | akun per layanan dengan policy per bucket (ADR-012); kunci root hanya untuk `storage-init` | `test_each_service_account_has_exactly_the_section_4_grants`, `test_service_accounts_cannot_create_or_list_buckets` | API yang dikuasai bisa menandatangani `GET` untuk objek mana pun di `kbt-media` |
| T-ST-03 | URL atau tanda tangan bocor ke log atau audit | edge mencatat `$uri` tanpa query; error log lokasi storage `crit`; audit mencatat versi dan tujuan, bukan URL | `test_signed_urls_never_reach_the_logs_or_the_audit_log`, `test_a_producer_downloads_the_original_and_the_issue_is_audited_without_the_url` | — |
| T-ST-04 | Pengambilan file asli dalam jumlah besar (A17) | `assets.download_original`; setiap URL resolusi penuh diaudit; 60 URL per pengguna per jam, gagal-tertutup tanpa Redis; tanpa unduhan massal atau ZIP | `test_readers_can_preview_but_not_fetch_originals`, `test_full_resolution_urls_are_limited_per_user_and_hour`, `test_without_redis_no_original_url_is_issued`, `test_version_urls_count_towards_the_hourly_quota`; E2E `phase2.spec.ts` (unduhan dan penolakan tampil di audit) | pemegang izin tetap bisa mengambil 60 file per jam; deteksi lewat audit |
| T-ST-05 | Nama file berbahaya memecah header `Content-Disposition` | nama dinormalisasi, karakter tersembunyi dibuang, bentuk `filename*` | `test_header_injection_attempt_is_neutralised`, `test_hostile_file_names_cannot_break_the_download_header`, `test_invisible_and_bidi_characters_are_dropped` | — |
| T-ST-06 | Secret storage tercetak saat provisioning atau error | `storage-init` tidak mencetak secret; secret salah dilaporkan sebagai error, bukan objek hilang | `test_storage_init_command_provisions_without_printing_secrets`, `test_storage_init_command_fails_closed_without_printing_secrets`, `test_a_wrong_secret_is_an_error_never_a_missing_object` | — |

### 4.4 Studio, hak pakai, dan review

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-CR-01 | Prompt injection lewat brief, judul, atau katalog mengarahkan agent ke aset atau proyek lain (A9) | proyek ditentukan server dari task; katalog hanya aset terpilih yang bisa dipakai, sebagai blok data yang di-escape tanpa karakter tersembunyi; argumen tool tidak bisa memilih proyek atau unit; tool hanya menyusun draf; tool ditawarkan sesuai izin peminta | `test_project_text_reaches_the_model_escaped_and_without_hidden_characters`, `test_a_storyboard_cannot_use_an_asset_outside_its_project`, `test_creative_tool_arguments_cannot_choose_the_project_or_the_unit`, `test_the_project_and_the_creative_tools_follow_the_requesters_permissions` | injeksi masih bisa memengaruhi isi draf yang valid; draf selalu ditinjau manusia |
| T-CR-02 | Worker agent atau media melampaui perannya (menyetujui, memindahkan status, menulis atas nama orang) | grant minimum, policy *restrictive*, dan trigger perpindahan status per role (ADR-013) | `test_agent_worker_inserts_only_drafts_of_its_run`, `test_agent_worker_only_plans_a_project`, `test_agent_worker_drafts_only_into_projects_open_to_drafts`, `test_media_worker_moves_a_project_only_through_qa`, `test_media_worker_names_a_render_output_once` | — |
| T-CR-03 | Aset unit lain, atau materi klien proyek lain, dipakai dalam seleksi, storyboard, atau render | aset satu unit (FK komposit dan RLS); materi klien terikat ke proyeknya; storyboard hanya memakai aset terpilih yang bisa dipakai; permintaan render memeriksa ulang aset saat itu | `test_client_material_is_selectable_only_in_its_own_project`, `test_client_material_must_be_bound_to_its_project`, `test_a_storyboard_uses_only_usable_assets_selected_for_its_project`, `test_the_storyboard_is_checked_again_against_the_assets_as_they_are_now`, `test_links_across_units_are_impossible` | — |
| T-CR-04 | Hak pakai diputuskan tanpa wewenang atau atas informasi yang sudah berubah | hanya `creative.approve` di unit aset, dengan catatan wajib dan `expected_version`; perubahan catatan lisensi mengembalikan status ke `UNCONFIRMED` | `test_a_creative_operator_cannot_decide_rights`, `test_a_unit_administrator_decides_only_in_their_unit`, `test_a_decision_on_a_license_note_the_approver_has_not_seen_is_a_conflict`, `test_changing_the_license_note_puts_decided_rights_back_to_unconfirmed`, `test_a_decision_needs_a_note` | keputusan hak pakai tanpa step-up (keputusan pemilik produk, DESIGN §19 #5) |
| T-CR-05 | Versi disetujui tanpa wewenang, tanpa MFA baru, versi yang salah, atau diputuskan dua kali | `creative.approve` + step-up ≤ 15 menit untuk `APPROVE`; hanya versi terbaru proyek `REVIEW`; kunci baris proyek; `UNIQUE(version_id)` | `test_approving_the_latest_version_needs_a_fresh_step_up`, `test_a_creative_operator_cannot_decide`, `test_an_administrator_approves_in_its_own_unit_only`, `test_only_the_latest_version_of_a_project_in_review_is_decided`, `test_two_decisions_at_once_make_one_decision`, `test_a_version_decided_once_is_never_decided_again`; `frontend/tests/studioReview.test.tsx`; E2E `phase2-studio.spec.ts` (operator ditolak 403) | — |
| T-CR-06 | Render ganda karena retry atau request bersamaan | `Idempotency-Key` wajib; satu render aktif per proyek | `test_requests_at_the_same_time_make_one_render`, `test_retries_at_the_same_time_return_one_render`, `test_one_decision_per_version_and_one_active_render_per_project` | — |
| T-CR-07 | Proyek yang sudah dikirim diubah diam-diam | buka kembali butuh `creative.approve` dan alasan, dicatat di `project_reopenings` dan audit; link tetap ke versi yang disetujui sampai versi lain disetujui | `test_reopening_needs_creative_approve_and_a_reason`, `test_only_an_approved_or_delivered_project_is_reopened`, `test_a_link_delivers_the_approved_version_until_another_is_approved` | — |

### 4.5 Delivery

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-DL-01 | Rahasia ditebak (A15) | 256 bit acak; perbandingan waktu-konstan; rate limit 30 per 10 menit per IP dan per link; link terkunci setelah 10 rahasia salah; gagal-tertutup tanpa Redis; IP klien dari edge saja (uvicorn hanya mempercayai `X-Forwarded-For` dari alamat edge) | `test_a_secret_is_256_random_bits_in_url_safe_base64`, `test_a_secret_is_compared_in_constant_time`, `test_each_address_has_a_redeem_limit`, `test_each_link_has_a_redeem_limit_whatever_the_address`, `test_ten_wrong_secrets_lock_a_link_for_good`, `test_redeem_fails_closed_without_the_rate_limiter` | rate limit per IP memakai alamat penuh: penyerang IPv6 dengan satu /64 punya banyak alamat (dibatasi oleh limit per link dan penguncian 10 rahasia salah) |
| T-DL-02 | Rahasia bocor (database, log, daftar link, URL request, Referer, address bar) | hanya SHA-256 yang disimpan; rahasia di fragment, dikirim di body; daftar tanpa rahasia; ditampilkan sekali; halaman publik menghapus fragment, `referrer: no-referrer`, `noindex` | `test_only_a_sha256_of_the_secret_is_kept`, `test_links_are_listed_without_their_secrets`, `test_a_link_is_made_for_the_approved_version_and_shown_once`; `frontend/tests/redeem.test.tsx`; E2E `phase2-studio.spec.ts` (fragment hilang sebelum klik, rahasia hanya di body, tidak ada di halaman atau daftar) | link yang diteruskan bisa dipakai siapa pun sampai kedaluwarsa atau jatahnya habis; tidak ada autentikasi penerima (portal klien: END_TO_END §14 #11) |
| T-DL-03 | Oracle: jawaban membedakan link tidak ada, salah rahasia, dicabut, atau hak pakai dicabut | semua penolakan 404 `DELIVERY_UNAVAILABLE` dengan body sama; request rusak ditolak sama untuk setiap link; sebab sebenarnya hanya di audit (link yang ada) atau di log (id yang tidak ada, supaya id acak tidak membanjiri rantai audit) | `test_every_refusal_is_the_same_answer`, `test_a_redeem_naming_no_link_is_refused_and_only_logged`, `test_a_malformed_redeem_is_refused_alike_for_every_link`, `test_a_link_id_that_is_not_a_uuid_is_refused` | perbedaan waktu jawaban tidak diukur |
| T-DL-04 | Mengirim versi yang tidak disetujui, sudah digantikan, atau yang hak pakai inputnya dicabut | pembuatan dan setiap redeem memeriksa ulang versi yang disetujui, status file, dan hak pakai semua input; persetujuan versi lain mencabut link lama | `test_only_an_approved_version_is_delivered`, `test_every_input_needs_confirmed_rights`, `test_every_refusal_is_the_same_answer` (termasuk hak pakai dicabut), `test_approving_a_new_version_revokes_the_links_to_older_ones` | — |
| T-DL-05 | Unduhan melebihi jatah, atau link baru melewati batas, karena permintaan bersamaan | baris link dikunci `FOR UPDATE`; hitungan naik dalam transaksi; pembuatan link mengunci baris proyek dulu; persetujuan dan redeem memakai urutan kunci yang sama (proyek, lalu link) | `test_the_last_download_is_handed_out_once`, `test_two_links_at_once_stay_within_the_limit`, `test_an_approval_and_a_redeem_at_once_settle_in_either_order` | — |
| T-DL-06 | Redeem lintas situs atau menumpang sesi | Origin harus origin aplikasi; cookie sesi mewajibkan token CSRF; halaman publik memanggil dengan `credentials: "omit"` | `test_redeem_is_same_origin_only`, `test_a_signed_in_browser_needs_its_csrf_token`; `frontend/tests/redeem.test.tsx`; E2E (Owner yang sedang masuk tetap bisa mengunduh) | — |
| T-DL-07 | Siapa pun yang tahu id link (ada di path URL) mengunci link dengan 10 rahasia salah (A15) | dicatat di audit; link baru dibuat dalam hitungan detik (runbook MEDIA_OPERATIONS §12) | `test_ten_wrong_secrets_lock_a_link_for_good` | **diterima**: DoS terhadap satu link; banyak link terkunci diperlakukan sebagai insiden |
| T-DL-08 | Pembuatan link tanpa wewenang atau tanpa batas | `deliveries.manage` di unit + step-up; maksimal 10 link aktif; masa berlaku 1–720 jam, unduhan 1–20 | `test_a_link_needs_a_fresh_step_up`, `test_only_deliveries_managers_make_links_in_their_unit`, `test_a_project_has_at_most_ten_active_links`, `test_link_terms_are_checked` | pencabutan tanpa step-up (hanya mengurangi akses) |
| T-DL-09 | Pratinjau link (aplikasi chat, crawler) memakai jatah unduhan | fragment tidak pernah dikirim ke server; halaman tidak me-redeem otomatis | `frontend/tests/redeem.test.tsx` (tidak ada `fetch` sebelum klik) | — |
| T-DL-10 | Data pribadi penerima tersimpan berlebihan | `delivery_downloads` hanya menyimpan jaringan (/24 IPv4, /48 IPv6) dan dihapus setelah satu tahun | `test_a_download_keeps_only_the_clients_network`, `test_delivery_downloads_are_deleted_after_their_retention` | audit menyimpan IP lengkap setiap event (keputusan terbuka ADR-005) |

### 4.6 Data, role, dan isolasi

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-DT-07 | Akses lintas unit ke tabel Phase 2 (A2) | RLS di setiap tabel milik unit; FK komposit unit; resource unit lain 404 | `test_every_phase2_business_unit_table_has_row_level_security`, `test_assets_of_other_units_are_invisible`, `test_another_units_project_is_not_found_and_naming_that_unit_is_refused`, `test_another_unit_sees_no_review_history_and_reopens_nothing`; E2E `phase2-studio.spec.ts` (unit lain 404) | — |
| T-DT-08 | Role worker berhak berlebihan atau memiliki objek | role tanpa atribut istimewa dan tanpa kepemilikan; grant per tabel dan per kolom | `test_worker_roles_are_not_privileged_and_own_nothing`, `test_media_role_cannot_touch_what_it_is_not_trusted_with`, `test_agent_worker_cannot_touch_what_it_is_not_trusted_with` | role worker membaca `audit_logs` untuk kepala rantai |
| T-DT-09 | API yang buggy atau dikuasai menulis keadaan yang hanya boleh diputuskan worker (versi bersih, hasil render) | policy INSERT *restrictive* dan grant kolom | `test_runtime_role_cannot_insert_what_the_media_worker_decides`, `test_runtime_role_cannot_insert_how_a_render_ends`, `test_runtime_role_cannot_rewrite_media_history` | — |
| T-DT-10 | Redeem publik membaca data unit sebelum konteks unit ada | fungsi `SECURITY DEFINER` hanya mengembalikan unit link | `test_delivery_link_unit_reveals_only_the_unit` | — |

### 4.7 Antarmuka

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-UI-02 | Teks tak tepercaya (judul, komentar, catatan, alasan, teks overlay, nama file) menipu pengguna | dirender sebagai teks lewat `safeText.ts`; karakter tersembunyi tampil sebagai `⟦U+XXXX⟧` | `frontend/tests/studioReview.test.tsx` (riwayat dan status link dengan RLO), `frontend/tests/safeText.test.ts` | — |
| T-UI-03 | URL dari API membawa browser ke origin lain | `openSignedUrl` hanya mengikuti URL origin yang sama | `frontend/tests/redeem.test.tsx` (URL lintas origin ditolak) | — |
| T-UI-04 | Skrip atau media dari origin lain | CSP nonce; `media-src`/`img-src` hanya origin sendiri | E2E `phase2.spec.ts` dan `phase2-studio.spec.ts` (tanpa pelanggaran CSP, termasuk halaman publik) | — |

## 5. Asumsi

- **[Pasti]** Lokal dan CI memakai VersityGW dan Docker Compose. Penyedia storage dan platform produksi belum
  dipilih; sifat isolasi ADR-013 harus diuji ulang di platform itu.
- **[Pasti]** Tidak ada integrasi eksternal nyata: link delivery dikirim manusia lewat kanal mereka sendiri.
- **[Kemungkinan Besar]** ClamAV hanya mendeteksi malware yang sudah dikenal signature-nya.
- **[Kemungkinan Besar]** Edge adalah satu-satunya jalan masuk ke API dan storage; port layanan lain tidak
  dipublikasikan (ADR-007).
- **[Menebak]** Volume awal: puluhan upload dan beberapa render per hari.

## 6. Risiko sisa dan yang wajib ditangani sebelum produksi

| Risiko | Status | Tindakan |
|---|---|---|
| Sandbox yang dikuasai bertahan sampai restart dan membaca input job berikutnya | diterima untuk Phase 2 (Compose) | **[PRODUKSI]** satu sandbox sekali pakai per job |
| API memegang kunci tanda tangan untuk seluruh `kbt-media` | diterima | **[PRODUKSI]** kunci per prefix atau layanan penanda tangan terpisah |
| Objek incoming dari PUT yang ditahan > 1 hari | diterima | **[PRODUKSI]** lifecycle rule di `kbt-incoming` |
| Signature ClamAV hanya dari image | diterima (gagal-tertutup di staging/produksi) | **[PRODUKSI]** rebuild image berkala atau freshclam lewat egress proxy |
| Role worker membaca `audit_logs` | diterima | ditinjau bersama penyimpanan kepala rantai di luar tabel audit |
| Link dikunci oleh siapa pun yang tahu id-nya | diterima | runbook: buat link baru; banyak link terkunci = insiden |
| Link yang diteruskan bisa dipakai siapa pun | diterima | masa berlaku dan jatah unduhan kecil; portal klien kelak (END_TO_END §14 #11) |
| IP lengkap di audit | keputusan terbuka (ADR-005) | masa simpan dan pseudonimisasi diputuskan sebelum produksi |
| Route publik tanpa WAF/CDN di depannya | diterima untuk Phase 2 | **[PRODUKSI]** rate limit di edge atau WAF untuk `/api/v1/deliveries/*/redeem` |
| Rate limit redeem per IP memakai alamat IPv6 penuh, jadi satu /64 memberi banyak alamat | diterima (limit per link dan penguncian tetap berlaku) | kunci rate limit per /64 untuk IPv6 (tindak lanjut tercatat di VALIDATION_REPORT Phase 2) |

Batas mutu yang diketahui (bukan kerentanan): font overlay tidak memuat huruf CJK, Arab, dan emoji (tampil
sebagai kotak), dan `freezedetect` bisa menggagalkan klip yang memang diam (ADR-014).

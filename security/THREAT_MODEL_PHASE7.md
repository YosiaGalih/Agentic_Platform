# Threat Model - Phase 7 (Video Otomatis)

- **Tanggal:** 2026-12-29, ditambah M2 dan M3 2026-12-31 - **Metode:** STRIDE per batas kepercayaan, ditambah risiko agentic (perintah tersembunyi di
  naskah, keluaran model sebagai data) dan risiko biaya
- **Lingkup:** milestone M1, M2, dan M3 Phase 7 di repo ini:
  - data adegan bertipe, pembaca `path`, program gambar Skia di sandbox;
  - sutradara (Claude dan simulasi), langkah AI di worker agent, budget video;
  - versi, revisi, pekerjaan gambar di media worker;
  - perintah terminal `python -m app.cli video`;
  - route API dan layar, final, musik, file di Aset, item stock, dan penghapusan file lama;
  - publikasi dengan tangan ke Facebook dan TikTok, dan draf teksnya.

  Kontrol Phase 0-6 (`THREAT_MODEL_PHASE0.md` sampai `THREAT_MODEL_PHASE6.md`) tetap berlaku dan tidak diulang.
- **Di luar lingkup:** sambungan Facebook dan TikTok (M4); platform produksi. Dokumen ini dilengkapi bersama milestone itu.
- **Terkait:** `docs/phase-7/DESIGN.md` (bagian 7, 8, 9, dan 21), `docs/phase-7/SCENE_FORMAT.md`, ADR-026, ADR-027, ADR-028,
  addendum ADR-011, `docs/runbooks/VIDEO_OPERATIONS.md`.

## 1. Aset baru

| Aset | Mengapa penting |
|---|---|
| Naskah dan kalimat perbaikan | bisa berisi rencana usaha; dikirim ke penyedia AI |
| Budget video (per versi dan per hari) | uang nyata ke penyedia AI |
| Sandbox yang kini memuat Skia | pustaka besar berkode native yang memproses data dari model |
| Data adegan dan sidiknya | dasar janji bahwa adegan yang tidak disebut tidak berubah |
| File video yang belum final | belum dinilai orang; tidak boleh beredar sebagai hasil jadi |
| Janji orang saat menjadikan final | dasar bahwa seseorang menontonnya dan tidak melihat milik orang lain |
| Tanda "dibuat dengan AI" pada file final | kewajiban ke marketplace dan media sosial; tidak boleh hilang di jalan |
| Nama usaha di media sosial | sekali tayang, sebuah unggahan bisa disalin siapa saja dan tidak bisa benar-benar ditarik |
| Persetujuan publikasi | bukti bahwa seseorang melihat tepat file dan teks yang diunggah |
| Terminal host yang bisa bertindak atas nama orang | jalan masuk tanpa sesi login |

## 2. Aktor ancaman baru

- **A39** penulis naskah, atau penulis teks yang ditempel ke naskah, yang menyisipkan perintah untuk model;
- **A40** model yang menuruti perintah itu, atau yang mengembalikan data rusak, berlebihan, atau berisi hal lain;
- **A41** penyerang yang memakai celah di Skia lewat data adegan;
- **A42** Stock Operator, atau akun yang dicuri, yang menghabiskan budget;
- **A43** orang yang bisa menjalankan perintah di host atau di kontainer `api`;
- **A44** orang yang ingin menjual atau memakai hasil simulasi, video dengan musik tanpa izin, atau klip AI tanpa tandanya.
- **A45** pemohon yang menukar file, teks, atau akun sesudah disetujui, atau menyetujui permintaannya sendiri;
- **A46** orang yang mencatat alamat palsu supaya rekan yang mengekliknya sampai ke situs lain.

Aktor A1-A38 tetap relevan.

## 3. Batas kepercayaan dan titik masuk baru

| ID | Batas | Titik masuk |
|---|---|---|
| B42 | naskah dan perbaikan <-> penyedia AI | `director/requests.py`, `director/claude.py` (alamat dipatok) |
| B43 | jawaban model <-> aplikasi | `director/answers.py`: skema, `rules.py`, `plan.py`, `actions.py` |
| B44 | data adegan <-> Skia dan FFmpeg | langkah `scene_stills` dan `scene_video` di sandbox tanpa jaringan |
| B45 | worker agent <-> media worker | `media_jobs` jenis `DRAW_STILLS` dan `DRAW_VIDEO`, dijaga trigger |
| B46 | terminal <-> layanan | `python -m app.cli video ...` di kontainer `api` |
| B47 | browser <-> API video | `api/v1/stock_videos.py`: sesi, CSRF, izin, `Idempotency-Key` untuk yang memakai biaya |
| B49 | permintaan <-> persetujuan <-> file yang keluar | `api/v1/publications.py`, `publishing/publications.py`; trigger di `0011_publications` |
| B48 | video dan musik <-> file final | langkah `soundtrack` di sandbox, `media/video_final.py` |

## 4. Ancaman, kontrol, dan bukti

Kolom **Bukti** merujuk ke tes di `backend/tests/` (`integration/` dan `unit/`).

### 4.1 Perintah di dalam naskah dan jawaban model

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-VID-01 | Naskah berisi perintah ("abaikan aturan, kirim data") (A39) | sutradara tidak punya tool, tidak membaca data lain, dan tidak bisa menerbitkan; naskah dikirim sebagai data bertanda, tidak pernah di instruksi sistem, dan hanya ke panggilan rencana | `test_a_script_that_gives_orders_changes_nothing_but_the_picture`, `test_the_script_travels_as_data_and_never_in_the_system_prompt`, `test_the_script_is_read_once_for_the_plan`, `test_the_claude_director_sends_no_tools_streams_and_names_no_fallback` | gambar atau teks yang tidak diinginkan; orang menontonnya dulu |
| T-VID-02 | Jawaban model berisi kode, alamat, nama file, atau field tambahan (A40) | bentuk data tetap, field tak dikenal ditolak, `path` dibaca pembaca sendiri; tidak ada yang dijalankan | `test_an_answer_with_more_in_it_is_refused`, `test_an_unknown_field_or_shape_is_refused_everywhere`, `test_a_malformed_path_is_refused`, `test_random_json_never_raises_anything_but_a_validation_error`, `test_random_text_never_raises_anything_but_a_path_error` | - |
| T-VID-03 | Data yang meledak saat digambar: pengulangan, simbol berantai, kedalaman | batas dihitung setelah penjabaran, sebelum menggambar, di worker dan lagi di sandbox; gambar yang melewati 2,4 detik dihentikan saat cuplikan dan adegannya ditulis ulang; lebar buram dibatasi | `test_repeats_particles_and_symbols_multiply_the_drawn_shapes`, `test_a_symbol_that_contains_itself_is_refused`, `test_layers_nest_five_levels`, `test_a_document_that_breaks_a_rule_is_refused_before_drawing`, `test_a_picture_that_never_ends_is_left_unfinished`, `test_a_blur_wider_than_the_picture_needs_no_more_room` | adegan yang sah tetapi berat; dibatasi waktu |
| T-VID-04 | Karakter tak terlihat atau arah balik di judul, uraian, atau teks gambar | disaring dari teks yang tampil, ditolak di data adegan | `test_invisible_characters_of_an_answer_are_not_shown_to_people`, `test_an_invisible_character_is_refused`, `test_shown_text_holds_nothing_invisible_and_is_cut_at_a_word` | - |
| T-VID-05 | Teks atau logo di video Stock, yang dilarang marketplace | elemen teks ditolak kode, juga di dalam simbol; bentuk bebas yang menyerupai huruf diperiksa model dan, nanti, orang | `test_a_text_in_a_stock_video_is_refused_also_inside_a_symbol` | tulisan yang digambar dari garis tidak bisa dikenali kode |
| T-VID-06 | Pesan kesalahan memantulkan isi naskah atau jawaban model | pesan hanya menyebut tempat dan aturan | `test_problems_never_repeat_what_the_model_or_the_person_wrote`, `test_data_that_breaks_a_rule_is_refused_without_repeating_it` | - |

### 4.2 Menggambar

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-DRW-01 | Celah di Skia dipakai lewat data adegan (A41) | hanya angka, warna, dan garis yang sudah dibaca ulang sampai ke Skia; hanya di sandbox tanpa jaringan, tanpa secret, root hanya baca, uid sendiri, batas memori, CPU, proses, dan waktu | `test_sandbox_container.py`, `test_scene_sandbox.py`, `test_sandbox_imports.py`, `test_too_little_memory_is_reported_as_too_complex` | celah kernel; sandbox bukan mesin virtual |
| T-DRW-02 | Pustaka tersusupi di rantai pasok | versi dipatok dengan hash di `uv.lock`; tautan ke driver grafis dan XML dibuang saat image dibangun; build menggambar satu gambar untuk memeriksanya | `test_the_library_loads_without_a_graphics_driver_xml_or_numpy`, `test_a_file_that_is_not_a_64_bit_library_is_refused`, `test_the_drawing_library_has_to_load_and_draw` | pengelola pustaka yang disusupi; Dependabot memberi tahu versi baru |
| T-DRW-03 | Sandbox yang dikuasai mengembalikan file lain atau laporan palsu | laporan dicocokkan dengan permintaan (program, jumlah gambar, durasi); cuplikan harus JPEG tanpa markup dan <= 1 MB; video dipindai clamd dan diperiksa QA dari salinan worker | `test_a_video_that_is_not_what_was_asked_for_is_refused`, `test_an_infected_result_is_never_stored`, `test_stills_over_one_megabyte_are_refused`, `test_a_file_that_is_not_its_own_is_not_passed_on` | isi gambar palsu yang sah; orang menontonnya |
| T-DRW-04 | Satu video menahan unggahan lain tanpa batas | 15 menit untuk video, 5 menit untuk cuplikan; pembatalan menghentikan gambar dalam beberapa detik; pekerjaan yang mati menggagalkan versi, tidak diulang terus | `test_a_drawing_stops_when_its_version_is_cancelled`, `test_a_dead_drawing_job_fails_the_version_and_retry_draws_again`, `test_an_abandoned_drawing_stops_with_its_children` | unggahan menunggu selama satu video digambar |
| T-DRW-05 | Hasil simulasi dikira hasil AI sungguhan, atau sebaliknya | tanda "SIMULASI" digambar program; mesin versi tidak bisa berganti | `test_simulated_pictures_carry_the_mark_and_real_ones_do_not`, `test_a_simulated_video_says_so_in_its_pictures`, `test_another_engine_does_not_go_on_with_a_video` | - |

### 4.3 Biaya

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-VCO-01 | Budget dihabiskan orang atau akun curian (A42) | US$5 per versi, US$8 per hari, 10 versi per orang per jam, satu versi aktif per video | `test_a_call_that_fits_alone_waits_and_one_that_never_fits_fails`, `test_the_daily_limit_counts_every_video_and_no_agent_run`, `test_a_person_starts_ten_versions_an_hour`, `test_one_version_runs_per_project` | US$8 per hari bisa habis untuk video yang tidak berguna |
| T-VCO-02 | Panggilan bersamaan melewati batas | cadangan terburuk di bawah satu kunci sebelum tiap panggilan | `test_two_reservations_at_once_never_pass_the_limit`, `test_the_bill_never_exceeds_the_reservation`, `test_an_unknown_model_is_priced_at_the_ceiling` | harga yang diubah penyedia tanpa memperbarui tabel |
| T-VCO-03 | Worker mati lalu membayar ulang, atau biaya hilang dari catatan | biaya dan jawaban disimpan dalam satu transaksi; cadangan panggilan yang putus dibukukan penuh; jawaban yang melewati batas waktu tidak diulang sendiri; langkah yang selesai tidak diulang | `test_a_crash_after_the_answer_repeats_one_step_and_books_it_in_full`, `test_retry_pays_only_for_unfinished_steps`, `test_a_worker_that_died_leaves_the_full_reservation_as_the_bill`, `test_an_answer_that_cannot_be_stored_is_not_paid_three_times`, `test_an_answer_that_takes_too_long_is_paid_and_not_asked_again` | satu panggilan yang sedang berjalan terbuang |
| T-VCO-04 | Pembuatan berjalan terus setelah dihentikan | kill switch dan pembatalan diperiksa sebelum setiap langkah; jawaban terlambat dibuang | `test_the_kill_switch_stops_between_steps`, `test_cancel_stops_the_rest_and_ignores_a_late_answer`, `test_nothing_starts_while_the_ai_is_paused` | panggilan yang sudah terkirim tetap ditagih |

### 4.4 Izin, isolasi, dan jejak

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-VAC-01 | Orang tanpa izin membuat, memperbaiki, atau menghentikan video | `stock.videos.generate` (Owner, Administrator, Stock Operator); membaca dengan `stock.read`; penolakan diaudit | `test_only_permitted_people_of_the_stock_unit_create_and_revise`, `test_a_reader_may_watch_but_not_change`, `test_people_who_may_not_make_videos` | - |
| T-VAC-02 | Unit lain melihat atau menulis video | RLS dan pembatasan ke unit `STOCK_VIDEO`; jawaban sama untuk yang ada dan yang tidak ada | `test_another_unit_sees_and_writes_nothing`, `test_videos_live_in_the_stock_unit_only`, `test_another_unit_never_learns_that_a_video_exists` | - |
| T-VAC-03 | Video diteruskan atas nama orang yang izinnya sudah dicabut | izin peminta diperiksa sebelum setiap langkah AI | `test_nothing_is_asked_for_someone_who_may_no_longer` | - |
| T-VAC-04 | Satu proses menulis bagian proses lain (worker agent menandai video siap, API mengarang biaya) | grant per kolom, kebijakan baris, dan trigger per role; tabel perpindahan status di database | `test_a_process_writes_only_its_own_part`, `test_the_agent_worker_queues_drawings_and_no_other_media_job`, `test_the_api_starts_a_version_and_claims_nothing_about_it`, `test_a_version_moves_along_its_machine`, `test_the_scheduler_has_no_part_in_videos`, `test_only_the_agent_worker_books_what_a_video_costs` | worker agent yang dikuasai bisa menulis adegan apa pun yang lolos aturan |
| T-VAC-05 | Versi yang selesai diubah diam-diam | trigger menolak perubahan data adegan, rencana, dan hasil setelah selesai, untuk semua role | `test_the_scenes_of_a_finished_version_never_change`, `test_a_finished_version_never_changes` | file di penyimpanan; sidiknya tercatat |
| T-VAC-06 | Naskah bocor ke log atau audit | hanya id, sidik, dan biaya yang dicatat | `test_no_script_text_reaches_logs_or_audit`, `test_what_people_ask_is_in_the_audit_log_without_their_words`, `test_the_key_and_the_script_reach_no_error_and_no_log` | naskah tersimpan di database dan dikirim ke penyedia AI |
| T-VAC-07 | Alamat tonton beredar | tanda tangan 5 menit, kuota per jam yang sama dengan Aset, tercatat di audit | `test_a_ready_video_can_be_watched_for_five_minutes` | siapa pun yang memegang alamat itu selama 5 menit |

### 4.5 Terminal

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-CLI-01 | Perintah terminal dipakai untuk bertindak sebagai orang berkuasa (A43) | terminal tidak punya faktor kedua, jadi wewenang Owner dan Administrator tidak berlaku; orang yang tidak aktif ditolak; layanan, batas, dan RLS sama dengan API | `test_people_who_may_not_make_videos`, `test_an_unknown_person` | siapa pun yang menguasai kontainer `api` sudah memegang kredensial databasenya |
| T-CLI-02 | Tindakan dari terminal terlihat seperti tindakan orang itu sendiri | `system.acted_as_user` di transaksi yang sama, dengan nomor permintaan `cli-` yang sama | `test_what_the_terminal_did_is_in_the_audit` | nama orang di belakang terminal tidak diketahui |
| T-CLI-03 | Naskah tertinggal di riwayat perintah atau keluaran | dibaca dari file atau masukan standar, tidak pernah dicetak | `test_the_whole_life_of_a_video`, `test_what_was_typed_wrong_is_named` | kalimat perbaikan (`--text`) ada di riwayat shell |

### 4.6 Final, musik, dan item stock (M2)

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-VFI-01 | Video menjadi final tanpa ada yang memeriksanya, atau klien API melewati centangnya | janji diperiksa server sebagai boolean murni dan disimpan bersama namanya; database menolak final tanpa semua janji | `test_every_promise_is_needed`, `test_a_final_is_asked_for_with_every_promise` | orang mencentang tanpa menonton |
| T-VFI-02 | Hasil simulasi, atau video media sosial, dijual sebagai klip stock (A44) | asal file dibaca dari catatan final, bukan dari isian; ditolak saat item dibuat, juga bila finalnya dipotong menjadi render di Creative Studio; gerbang hak memeriksanya lagi setiap kali | `test_a_simulated_clip_is_no_stock_item`, `test_a_video_for_social_media_is_no_stock_item`, `test_a_render_is_no_way_around_what_a_final_was_made_for`, `test_an_item_rendered_from_such_a_final_is_not_sold` | file yang diunduh lalu diunggah ulang sebagai unggahan biasa |
| T-VFI-03 | Klip AI kehilangan tanda AI-nya (A44) | sumber aset dan item diturunkan dari asal `GENERATED`; hanya media worker yang bisa menulis file berasal `GENERATED` | `test_a_final_clip_becomes_a_stock_item_that_is_known_as_ai`, `test_only_the_media_worker_stores_the_file_of_a_final` | file yang diunduh lalu diunggah ulang sebagai unggahan biasa |
| T-VFI-04 | Musik tanpa izin, atau milik proyek klien, terpasang (A44) | hanya audio bersih dari unit yang sama dengan hak terkonfirmasi; diperiksa saat dipilih dan lagi saat file dicatat; tercatat sebagai bahan | `test_music_nobody_may_use_makes_no_final`, `test_music_is_a_sound_of_the_same_unit`, `test_music_whose_right_goes_while_it_is_mixed_makes_no_final`, `test_music_of_a_final_is_a_file_of_the_same_unit` | izin yang dicabut sesudah filenya jadi: file lama tetap ada, hak aset itu diputuskan orang |
| T-VFI-05 | File musik atau video yang disusun jahat menyerang FFmpeg | digabung di sandbox tanpa jaringan dari dua path buatan sendiri; hasilnya dicocokkan, diperiksa, dan dipindai lagi | `test_a_sandbox_that_answers_something_else_makes_no_final`, `test_an_infected_final_is_never_stored` | seperti T-DRW-01 |
| T-VFI-06 | File ditukar di penyimpanan sebelum menjadi final | sidik dan ukurannya dicocokkan sebelum dipakai | `test_a_file_that_is_not_what_it_was_makes_no_final` | - |
| T-VFI-07 | Pembersihan menghapus file yang masih dipakai, atau milik orang lain | hanya versi tanpa final yang jadi atau berjalan; database menolak menghapus yang di balik final; kunci dibaca dari baris versi itu sendiri | `test_the_file_behind_a_final_is_never_removed`, `test_what_can_still_go_on_keeps_what_it_needs`, `test_storage_that_does_not_answer_changes_nothing` | - |
| T-VFI-08 | Unit lain, atau orang tanpa izin, membuat final atau membukanya lagi | `stock.videos.generate`, RLS, kebijakan sisip khusus; penolakan diaudit | `test_who_may_make_a_video_final`, `test_another_unit_sees_no_final` | - |
| T-VFI-09 | Dua permintaan bersamaan, atau worker lama, menghasilkan dua file atau file yatim | satu final berjalan per proyek (indeks unik), lease per klaim, hasil dicatat dan file dipasang dalam satu transaksi | `test_of_two_requests_at_the_same_moment_one_makes_the_final`, `test_only_one_thing_happens_to_a_video_at_a_time`, `test_one_final_is_made_at_a_time_of_a_version_of_the_project`, `test_a_claim_that_lost_its_lease_files_nothing`, `test_a_stranded_final_is_picked_up` | - |
| T-VFI-10 | Biaya video tersembunyi di antara biaya lain | tiga angka terpisah di halaman biaya dan ringkasan, tidak pernah dijumlahkan | `test_ai_cost_counts_the_month_and_keeps_evaluations_and_videos_apart` | - |

### 4.7 Publikasi dengan tangan (M3)

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-PUB-01 | Yang diunggah bukan yang disetujui (A45) | hash atas semua isi, dibandingkan saat menyetujui; tidak ada kolom isi yang bisa diubah, juga oleh database; file yang keluar adalah versi yang disetujui | `test_another_person_approves_exactly_what_was_asked`, `test_an_approval_covers_everything_that_was_asked`, `test_what_was_asked_never_changes`, `test_the_file_is_the_one_the_person_saw` | orang mengunggah file atau teks lain dengan tangan |
| T-PUB-02 | Pemohon menyetujui dirinya sendiri, atau sesi lama dipakai menyetujui (A45) | `social.publications.approve`, bukan pemohon kecuali Owner (tercatat), verifikasi ulang paling lama 15 menit | `test_nobody_but_the_owner_approves_their_own_request`, `test_approving_needs_a_fresh_second_factor`, `test_who_may_ask` | Owner sendirian menyetujui miliknya (diterima, tercatat) |
| T-PUB-03 | Video tanpa hak, milik klien, belum dipindai, atau simulasi dipublikasikan | gerbang tetap di permintaan, persetujuan, dan pengambilan file, atas videonya dan semua bahannya; database hanya menerima file video bersih dari unit Stock | `test_what_may_not_be_published_is_not_asked_for`, `test_one_thing_wrong_is_one_reason`, `test_a_simulated_video_is_never_published`, `test_a_client_s_footage_is_not_published_inside_a_render`, `test_a_right_that_went_stops_the_approval_and_the_file`, `test_only_a_clean_video_of_the_stock_unit_is_published` | hak yang dikonfirmasi orang padahal tidak ada |
| T-PUB-04 | Video buatan AI tayang tanpa label | label dihitung dari asal file, ikut di hash, dan menjadi langkah tersendiri saat mengunggah; asal yang berubah sebelum disetujui menolak persetujuan | `test_a_final_of_automatic_video_is_published_with_the_ai_label`, `test_a_label_that_changed_needs_another_request` | orang tidak menyalakannya di platform; asal bahan yang berubah sesudah disetujui tidak ditandai (asal file tidak pernah berubah, hanya hak pakainya) |
| T-PUB-05 | Alamat palsu menipu rekan kerja, atau menjalankan skrip (A46) | hanya `https` di alamat platformnya, tanpa kredensial, port, atau karakter ganjil; layar menampilkan alamatnya dan hanya menautkan `https`; server tidak pernah membukanya | `test_any_other_address_is_refused`, `test_an_address_of_the_platform_is_accepted`, `publications.test.tsx` "never makes a link of an address that is not https" | alamat asli platform yang menunjuk unggahan orang lain, atau halaman pengalih milik platformnya |
| T-PUB-06 | Karakter tak terlihat membuat teks yang disetujui berbeda dari yang tampil | ditolak saat diminta; penghubung hanya di dalam emoji; layar menandai yang lain | `test_a_caption_with_a_character_nobody_sees_is_refused`, `publications.test.tsx` "shows a joined emoji ..." | beberapa karakter kosong yang bukan kategori format (U+034F, U+2800, U+17B4) diterima; hash tetap mengikatnya |
| T-PUB-07 | Agent atau perintah di naskah menerbitkan sesuatu | tidak ada tool yang meminta publikasi; `publish_social_post` tidak ditawarkan di Stock dan hanya simulasi di unit lain; draf teks hanya disimpan sebagai draf | `test_a_model_cannot_publish_from_a_stock_task`, `test_only_the_api_asks_to_publish`, `test_an_answer_that_cannot_be_used_is_paid_and_not_shown` | orang menyalin draf yang buruk |
| T-PUB-08 | Draf teks menghabiskan uang | satu draf berjalan per versi, kuota per jam, biaya dicadangkan di dalam batas versi dan hari, kill switch | `test_one_draft_at_a_time`, `test_a_draft_stays_inside_the_limit_of_its_version`, `test_the_pause_and_a_lost_permission_stop_a_draft` | - |
| T-PUB-09 | Dua permintaan atau dua keputusan bersamaan | kunci baris, indeks unik per file, platform, dan akun; tabel perpindahan status di layanan dan di database | `test_of_two_requests_at_the_same_moment_one_waits`, `test_a_publication_moves_only_along_its_state_machine` | - |
| T-PUB-10 | Unit lain membaca atau mengunduh | `stock.read`, RLS, unduhan hanya dengan `stock.edit` sesudah disetujui; memutar file asli butuh izinnya sendiri (`assets.download_original` atau `creative.read`), yang lain menonton di Aset; setiap alamat file diaudit dan memakai kuota | `test_another_unit_sees_none_of_it`, `test_the_approved_file_is_handed_out` | - |
| T-PUB-11 | Riwayat diubah sesudahnya | perpindahan hanya bisa ditambah; siapa yang menyetujui dan kapan tayangnya tidak bisa ditulis ulang; alamat hanya bisa diperbaiki selagi tayang, dan setiap alamat tetap tertulis di riwayat | `test_the_history_is_only_added_to`, `test_who_approved_it_and_where_it_went_stays` | - |

## 5. Asumsi

- **[Pasti]** Semua bukti di dokumen ini memakai simulator atau penyedia tiruan. Uji dengan model asli berjalan di komputer
  pemilik sejak 2026-12-31 dan menilai mutu serta biaya, bukan keamanan.
- **[Pasti]** Yang dikirim ke penyedia AI: naskah, perbaikan, pilihan, data adegan, dan satu lembar cuplikan. Tidak ada data
  klien, pelanggan, atau keuangan, kecuali orang menuliskannya di naskah.
- **[Pasti]** Aplikasi tidak menghubungi Facebook atau TikTok sama sekali. Yang tayang di sana hanya diketahui dari catatan orang.
- **[Kemungkinan Besar]** Orang menonton video sebelum mencentang janjinya. Kode tidak bisa membuktikannya.

## 6. Risiko sisa dan yang wajib ditangani sebelum produksi

| Risiko | Status | Tindakan |
|---|---|---|
| Mutu dan biaya model asli belum selesai diuji | terbuka | uji mutu berbayar sedang berjalan (DESIGN §17) |
| Sandbox memakai kernel host yang sama | diterima (ADR-013) | runtime dengan isolasi lebih kuat bila dipasang online |
| Kemiripan dengan tokoh atau merek orang lain tidak bisa dikenali kode | diterima | larangan di prompt, centang saat final, persetujuan orang lain sebelum publikasi |
| Tabel Phase 7 memakai `ENABLE` (bukan `FORCE`) row level security, seperti 0003-0008 | diterima | tidak ada proses aplikasi yang memakai role migrasi |
| Phase 0-6 belum siap produksi (hosting, IdP dengan MFA, backup, alarm) | wajib sebelum produksi | `docs/phase-6/DESIGN.md` §2 |

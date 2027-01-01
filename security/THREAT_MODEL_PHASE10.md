# Threat Model - Phase 10 (Data pribadi, kesehatan sistem, salinan video, paket server)

- **Tanggal:** 2027-01-01 - **Metode:** STRIDE per batas kepercayaan, ditambah orang dalam dan kelalaian (server yang diurus bukan ahli)
- **Lingkup:** permintaan data pribadi dan penghapusan; halaman kesehatan dan alarm; salinan video tanpa lokasi; login sungguhan (Keycloak), pintu depan (Caddy),
  TLS di dalam server, cadangan terenkripsi, dan pemulihan. Kontrol Phase 0-9 tetap berlaku dan tidak diulang.
- **Di luar lingkup:** pengerasan sistem operasi server dan akun di penyedia server (milik yang menyewanya); layanan pemantau luar; isi hukum kebijakan privasi.
- **Terkait:** `docs/phase-10/DESIGN.md`, `docs/phase-10/BUILD_RULINGS.md`, ADR-032, ADR-033, ADR-034, `docs/runbooks/PRODUCTION.md`,
  `docs/runbooks/PRIVACY_OPERATIONS.md`, `docs/runbooks/SYSTEM_HEALTH.md`.

## 1. Aset baru

| Aset | Mengapa penting |
|---|---|
| Permintaan data pribadi | menunjukkan siapa yang meminta apa; buktinya dijawab tepat waktu |
| Salinan data seseorang (CSV) | semua yang diketahui tentang satu orang dalam satu file |
| Daftar yang sudah dihapus | tanpa daftar ini, cadangan lama menghidupkan orangnya lagi |
| Kata sandi dan rahasia kode HP (di Keycloak) | siapa memilikinya, masuk sebagai orang itu |
| Sandi cadangan dan isi cadangan | satu folder itu berisi seluruh perusahaan, termasuk semua rahasia server |
| CA dalam dan sertifikatnya | menentukan siapa yang dipercaya sebagai database, Redis, storage, dan login |
| Akun terminal server | siapa pun di sana membuka akun mana pun |
| Alamat masuk (`masuk.…`) | semua akun terikat padanya |

## 2. Aktor ancaman baru

- **A56** seseorang yang meminta data atau penghapusan atas nama orang lain;
- **A57** orang luar yang mencoba masuk, menebak kata sandi, atau mencari halaman administrasi;
- **A58** orang yang mendapat salinan folder cadangan, disk lama, atau snapshot;
- **A59** orang dalam yang menutupi jejaknya dengan memotong audit atau mematikan cadangan;
- **A60** pemilik domain atau penyedia server yang mengalihkan alamat.

Aktor A1-A55 tetap relevan.

## 3. Batas kepercayaan dan titik masuk baru

| ID | Batas | Titik masuk |
|---|---|---|
| B63 | browser <-> API data pribadi | `api/v1/privacy.py`, `privacy/requests.py` |
| B64 | penghapusan <-> catatan AI, pesanan, hari yang ditutup | `privacy/erasure.py`, fungsi `app.erase_client_traces`, trigger `0018_privacy` |
| B65 | layanan <-> catatan kesehatannya | `service_heartbeats`, `system_records`, `scripts/system-record.sh` |
| B66 | video asli <-> salinannya | langkah sandbox dan pekerjaan `COPY_VIDEO`, `media/video_copy` |
| B67 | internet <-> pintu depan | `infra/front/Caddyfile`, port 80 dan 443 |
| B68 | pintu depan <-> Keycloak | daftar jalur di `Caddyfile`; `infra/login` |
| B69 | terminal server <-> akun orang | `scripts/server.sh owner`, `akun`, `reset-akun`; `app/login_cli.py` |
| B70 | layanan <-> layanan di dalam server | TLS, `infra/postgres/pg_hba.server.conf`, `app/infrastructure/tls.py` |
| B71 | server <-> cadangannya | `scripts/server-backup.sh`, `backups/server/repo` |

## 4. Ancaman, kontrol, dan bukti

Kolom **Bukti** merujuk ke `backend/tests/` dan `frontend/`. **Latihan** berarti dijalankan sungguhan oleh `scripts/rehearse-server.sh`.

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-PRV-01 | Orang meminta data atau penghapusan atas nama orang lain (A56) | tidak ada salinan atau penghapusan sebelum Owner menyatakan identitasnya sudah dipastikan, di API dan di database; runbook menyuruh menghubungi nomor yang tersimpan | `test_nothing_happens_before_the_person_was_recognised`, `test_nothing_is_done_for_a_person_nobody_recognised` | Owner yang tertipu; pemastiannya di luar aplikasi |
| T-PRV-02 | Selain Owner melihat, menyalin, atau menghapus | `privacy.manage` hanya Owner; RLS per unit; worker dan penjadwal tidak punya hak baca tabelnya selain hitungan tenggat; menghapus meminta verifikasi ulang | `test_nobody_but_the_owner_sees_or_answers_a_request`, `test_a_request_is_read_and_written_in_its_unit_only`, `test_neither_worker_reads_what_people_asked` | Owner yang berniat buruk; tercatat di audit |
| T-PRV-03 | Salinan memuat orang lain, atau diam-diam tidak lengkap | setiap bagian disaring dengan id orangnya; setiap kolom punya keputusan tertulis; yang tidak ada di file dihitung di file | `test_the_copy_of_a_customer_holds_their_orders_and_nobody_elses`, `test_the_copy_of_a_client_holds_their_money_and_names_what_is_not_in_it`, `test_every_column_with_words_about_a_person_has_a_decision` | catatan bebas yang menyebut orang lain; runbook menyuruh membacanya dulu |
| T-PRV-04 | Yang dihapus kembali: diedit lagi, ditulis balapan, atau lewat cadangan | trigger membekukan barisnya untuk semua peran; run AI mengunci kliennya saat snapshot dibuat; daftar penghapusan di samping setiap cadangan dan `privacy-reapply` | `test_an_erased_person_never_changes_again`, `test_a_run_asked_for_during_an_erasure_is_not_shown_the_old_name`, `test_a_restored_database_erases_again_from_the_list`; **Latihan** | cadangan lama memuatnya sampai kedaluwarsa |
| T-PRV-05 | Menghapus dipakai untuk melenyapkan utang, pesanan, atau bukti (A59) | ditolak selama ada yang berjalan; pesanan, jurnal, PDF, dan bukti tetap; yang dihapus hanya kata-kata tentang orangnya | `test_a_client_with_open_work_is_not_erased`, `test_erasing_a_customer_leaves_the_order_and_no_name`, `test_only_the_note_of_an_erased_customers_order_can_be_emptied_on_a_closed_day` | - |
| T-PRV-06 | Fungsi penghapus jejak AI dipakai untuk menghapus run sembarangan | hanya peran API yang boleh memanggilnya; menolak selama kliennya belum dihapus; hanya menyentuh milik klien itu | `test_what_the_agent_was_shown_leaves_with_its_client_and_not_before`, `test_no_other_role_reaches_what_the_agent_was_shown` | - |
| T-PRV-07 | Nama tetap tertinggal dan tidak ada yang tahu | yang tertinggal dihitung di halaman dan jawaban | `test_a_quote_that_was_never_sent_and_our_notes_are_counted` | nama di dalam gambar, suara, dan kalimat bebas |
| T-MKT-20 | Operator Marketing mengunggah foto berhak cipta atau berbahaya | jalur unggah yang sama: ukuran, jenis, pemindaian, karantina; hak pakai tetap dipastikan Owner atau Administrator | matriks izin di `test_policy.py`, `phase8.spec.ts` | ia juga bisa mengubah judul aset di unitnya |
| T-SYS-01 | Halaman kesehatan membocorkan nama, pekerjaan, atau alamat | hanya hitungan dari fungsi database; tanpa nama orang atau mesin; hanya Owner dan Administrator | `test_the_page_names_nobody_and_no_machine`, `test_the_owner_and_the_administrator_see_it_and_nobody_else` | - |
| T-SYS-02 | Layanan melaporkan dirinya atau cadangan sehat padahal tidak | setiap peran hanya menulis barisnya sendiri; cadangan hanya ditulis administrator database setelah berhasil | `test_the_media_worker_speaks_for_itself_only`, `test_the_api_records_the_night_and_no_backup`, `test_the_scheduler_reads_all_of_it_and_writes_none` | proses yang dikuasai bisa mengaku hidup |
| T-SYS-03 | Audit dipotong di ujungnya (A59) | panjang rantai yang dulu dibandingkan setiap malam, dan yang gagal tetap gagal | `test_an_audit_log_cut_short_is_found_and_stays_found` | pemegang akun administrator database bisa menghapus keduanya |
| T-SYS-04 | Alarm membanjiri, jadi diabaikan | sekali sehari per pemeriksaan; akibat dari gangguan lain tidak diberitahukan | `test_every_owner_is_told_once_a_day_and_again_when_it_gets_worse`, `test_what_follows_from_another_trouble_is_not_told_by_itself` | - |
| T-SYS-05 | Server mati atau penuh tanpa ada yang tahu | sisa disk diperiksa; `/readyz` untuk pemantau luar | `test_a_disk_that_fills_up_is_said_before_everything_stops`; **Latihan** | pemantau luarnya harus dipasang orang |
| T-VID-20 | Video yang diunggah ke media sosial memuat lokasi rumah atau toko | yang keluar adalah salinan tanpa metadata, dibuat di sandbox dan diperiksa per kotak berkasnya; tanpa salinan tidak ada tautan unduh atau tonton; yang dipotong tanpa diekspor ulang ditolak bila lebih dari 3 detik masih tersembunyi di filenya | `test_a_phone_video_goes_out_as_it_looks_and_without_its_place`, `test_what_an_editor_left_in_the_file`, `test_a_place_written_anywhere_in_it_is_found`, `test_anything_besides_pictures_and_sound_is_a_fault_of_the_sandbox` | yang terlihat dan terdengar di videonya; sampai 3 detik yang dibuang dari awalnya; unggahan unit Stock tetap file aslinya dan halamannya mengatakannya |
| T-VID-21 | File video mengerjai FFmpeg | sandbox tanpa jaringan, daftar argumen dari kode, batas waktu dan ukuran | `test_pictures_and_sound_are_copied_and_nothing_else`, `test_a_copy_is_never_larger_than_the_scanner_reads` | celah FFmpeg sendiri; terkurung di sandbox |
| T-LOG-01 | Menebak kata sandi atau kode (A57) | kunci akun setelah lima kali, makin lama; batas per alamat di API; jawaban yang sama untuk orang yang tidak ada | `test_guessing_the_password_locks_the_account_for_a_while`, `test_guessing_the_code_locks_the_account_for_a_while`, `test_a_wrong_password_and_an_unknown_person_look_the_same` | orang lain bisa mengunci akun seseorang selama 15 menit; alamat masuk tidak punya batas per pengunjung, jadi satu mesin bisa mencoba banyak akun, masing-masing lima kali |
| T-LOG-02 | Kata sandi saja cukup untuk masuk, atau faktor kedua dilewati | kode dari HP wajib untuk semua; aplikasi membaca `amr` dan menolak Owner atau Administrator tanpa bukti faktor kedua; verifikasi ulang meminta keduanya lagi; masuk tanpa browser dimatikan | `test_an_invited_owner_gets_in_with_a_password_and_a_code`, `test_a_step_up_asks_for_the_password_and_a_new_code`, `test_a_password_alone_is_no_login_for_a_program_either`; **Latihan** | sesi pertama peran lain berbukti kata sandi saja, sesudah memasang kode |
| T-LOG-03 | Halaman administrasi Keycloak ditemukan dari luar | Caddy meneruskan hanya daftar jalur untuk masuk; jalur ganjil ditolak lebih dulu | **Latihan** (18 jalur) | pemegang terminal server |
| T-LOG-04 | Orang mendaftar atau mereset sendiri, atau akun tanpa undangan masuk | keduanya dimatikan; aplikasi menolak yang tidak diundang; email dicocokkan sekali lalu terikat | `test_nobody_registers_or_resets_a_password_alone`, `test_an_account_without_an_invitation_opens_nothing` | - |
| T-LOG-05 | Kode masuk dicuri dari alamat, log, atau tautan palsu | PKCE wajib, alamat kembali tepat satu, rahasia klien; log depan tanpa pertanyaan dan header | `test_only_a_code_bound_to_the_browser_is_given`, `test_only_the_application_may_ask_for_a_login`; **Latihan** ("what the logs keep") | - |
| T-LOG-06 | Orang berikutnya di komputer yang sama masuk sebagai orang sebelumnya | login server tidak mengingat siapa pun; setiap kali kata sandi dan kode | `test_the_next_person_at_the_same_computer_is_asked_who_they_are` | - |
| T-LOG-07 | Kelonggaran yang diubah dengan tangan di Keycloak bertahan | pengaturannya ditulis ulang setiap menyala | `test_setting_up_again_puts_back_what_was_loosened` | sampai menyala berikutnya |
| T-LOG-08 | Akun orang yang sudah pergi, atau HP yang dicuri | menangguhkan di aplikasi memutus semuanya seketika; `reset-akun` membuang kata sandi dan HP lama | `test_a_lost_telephone_is_replaced_by_the_owner_of_the_server`; **Latihan** bagian 5 | harus ada yang melakukannya |
| T-SRV-01 | Layanan pengembangan atau login simulasi ikut terpasang di server | file Compose berdiri sendiri; konfigurasi produksi menolak alamat dan rahasia contoh | `test_nothing_of_the_laptop_is_in_the_package`, `test_every_process_accepts_what_siapkan_made` | - |
| T-SRV-02 | Database, Redis, atau storage terjangkau dari luar | hanya Caddy yang membuka port; jaringan dalam tanpa jalan keluar; setiap layanan hanya bertetangga dengan yang dibutuhkannya | `test_only_the_front_door_is_open_and_few_reach_the_internet`; **Latihan** | firewall penyedia tetap disarankan |
| T-SRV-03 | Penyusup di satu container menyadap atau menyamar di jaringan dalam | TLS dengan pemeriksaan nama; CA yang kuncinya dibuang; PostgreSQL menolak sambungan tanpa TLS | `test_certificates_are_for_one_name_each_and_signed_by_this_server`, `test_a_named_authority_is_trusted_and_an_unknown_one_is_not` | nginx dan web di belakang Caddy tanpa TLS, di jaringan berdua |
| T-SRV-04 | Satu proses yang dikuasai memegang semua rahasia | setiap proses hanya diberi yang dibutuhkannya; kunci AI hanya di worker; rahasia administrasi login tidak pernah di API | `test_each_process_holds_the_secrets_it_needs_and_no_other` | - |
| T-SRV-05 | Alamat pemanggil dipalsukan untuk melewati batas | setiap lapisan hanya percaya pada satu tetangga beralamat tetap | `test_who_asks_is_believed_from_the_neighbour_in_front_only`; **Latihan** | - |
| T-SRV-06 | Cadangan dicuri (A58) | terenkripsi; sandinya tidak di folder yang sama | **Latihan** (isi tidak terbaca, sandi salah ditolak) | siapa pun yang mendapat cadangan **dan** sandinya memiliki segalanya |
| T-SRV-07 | Cadangan ternyata tidak bisa dipulihkan | uji pulih setiap minggu dan setelah cadangan pertama; umur cadangan dan umur uji pulihnya membunyikan alarm | **Latihan** | salinan di tempat lain hanya diuji bila orangnya menjalankan pemeriksaan di `PRODUCTION.md` §6 |
| T-SRV-08 | Memulihkan menimpa server yang masih hidup, atau meninggalkan setengah data | ditolak bila ada data; penanda menahan semua perintah sampai selesai; `mundur` menyimpan keadaan sekarang dulu | `test_server_backup.py`; **Latihan** (ditolak di atas data, sandi salah, listrik putus di tengah, pembaruan dibatalkan) | yang dicatat sesudah cadangan hilang dari aplikasi pada `mundur` |
| T-SRV-09 | Rahasia tercetak ke layar atau log | perintah hanya menampilkan kata sandi sementara, sekali; log diperiksa | `test_an_account_shows_its_temporary_password_once`, `test_a_wrong_administration_secret_is_said_without_showing_it`; **Latihan** | riwayat layar terminal orang itu |
| T-SRV-10 | Alamat dialihkan (A60) | HTTPS dan HSTS; alamat masuk terikat pada akun | `infra/front/Caddyfile` | pemilik DNS bisa mendapat sertifikat sah; faktor kedua di penyedia domain |

## 5. Asumsi

- **[Pasti]** Tidak ada data pelanggan, kata sandi, atau cadangan yang dikirim ke pihak luar oleh aplikasi. Menyalin cadangan keluar dilakukan orang.
- **[Pasti]** Yang menjadi `root` di server, atau anggota grup `docker`, menguasai semuanya. Tidak ada kontrol di aplikasi yang menahannya.
- **[Kemungkinan Besar]** Yang mengurus server bukan ahli. Karena itu setiap perintah memeriksa dulu, menolak dengan kalimat yang bisa ditindaklanjuti, dan tidak pernah
  menimpa data.
- **[Menebak]** Penyedia server dan domainnya dipilih yang wajar dan memakai faktor kedua untuk akunnya.

## 6. Risiko sisa dan yang wajib ditangani sebelum produksi

| Risiko | Status | Tindakan |
|---|---|---|
| Aturan data pribadi belum dibaca ahli hukum (PP 33/2026 berlaku 16 Januari 2027) | terbuka | pemilik meminta tinjauan |
| Salinan cadangan di tempat lain bergantung pada orang | terbuka | dijadwalkan oleh yang mengurus server; aplikasi tidak bisa tahu apakah salinannya ada |
| Sertifikat publik dan unduhan daftar virus belum terbukti | terbuka | diperiksa pada hari pertama di server sungguhan (`PRODUCTION.md` §12) |
| Satu server adalah satu titik rusak | diterima | pemulihan sudah dicoba; RPO satu hari |
| Nama yang diketik pada login yang gagal tersimpan di log lokal | diterima | bisa berisi kata sandi yang salah kotak; log dirotasi dan tidak keluar dari server |
| Kode HP (TOTP) bisa dipancing halaman palsu | diterima | passkey bisa ditambahkan di Keycloak nanti; akunnya sedikit dan alamatnya tetap |
| Image pihak luar (Keycloak, Caddy, restic, ClamAV, PostgreSQL, Redis, nginx) | diterima | semuanya dipaku dengan digest; pembaruannya lewat perubahan kode |
| Pengerasan SSH, pembaruan OS, dan firewall | milik yang mengurus server | langkahnya di `PRODUCTION.md` §2 dan §8 |

# Threat Model - Phase 9 (Keuangan lintas unit, Knowledge Base)

- **Tanggal:** 2026-12-31 - **Metode:** STRIDE per batas kepercayaan, ditambah kecurangan orang dalam (uang dicatat, disembunyikan,
  atau disetujui sendiri)
- **Lingkup:** milestone 1, biaya dan tagihan, bukti, bulan yang dikunci, hasil per unit, arus kas, piutang, dan pengingat Owner; milestone 2,
  dokumen Knowledge Base, pencariannya, dan pemakaiannya oleh AI. Kontrol Phase 0-8 tetap berlaku dan tidak diulang.
- **Di luar lingkup:** sambungan bank atau aplikasi akuntansi (tidak ada); platform produksi.
- **Terkait:** `docs/phase-9/DESIGN.md`, `docs/phase-9/BUILD_RULINGS.md`, ADR-030, ADR-031, `docs/runbooks/FINANCE_OPERATIONS.md`,
  `docs/runbooks/KNOWLEDGE_OPERATIONS.md`.

## 1. Aset baru

| Aset | Mengapa penting |
|---|---|
| Biaya dan penerimanya | gaji menyebut orang; sewa dan jasa menyebut hubungan usaha |
| Hasil dan arus kas | menunjukkan sehat tidaknya usaha; dasar keputusan |
| Biaya "Bersama" | tentang seluruh perusahaan, tidak untuk role satu unit |
| Struk dan tagihan | bisa memuat nama, alamat, nomor rekening |
| Kunci bulan | sesudahnya laporan yang sudah dibaca tidak boleh berubah |
| Dokumen yang berlaku | orang dan AI bekerja mengikutinya; isinya bisa rahasia dagang |
| Draf dokumen | belum disetujui; bisa salah atau sengaja menyesatkan |

## 2. Aktor ancaman baru

- **A51** orang dalam yang mencatat biaya palsu, memecahnya agar tidak perlu persetujuan, atau menyetujui catatannya sendiri;
- **A52** orang dalam yang mengubah bulan yang sudah dilaporkan;
- **A53** pemegang role satu unit yang ingin tahu uang unit lain atau perusahaan;
- **A54** pengirim struk berbahaya (file) atau teks yang menjadi rumus di aplikasi spreadsheet;
- **A55** orang dalam yang menulis perintah untuk AI di dalam dokumen, atau menempelkan teks dari luar yang memuatnya.

Aktor A1-A50 tetap relevan.

## 3. Batas kepercayaan dan titik masuk baru

| ID | Batas | Titik masuk |
|---|---|---|
| B55 | browser <-> API keuangan | `api/v1/finance_expenses.py`, `finance_months.py`, `finance_reports.py` |
| B56 | struk <-> pemindai <-> pengunduh | `finance/proofs.py`, pekerjaan `SCAN_DOCUMENT` |
| B57 | laporan <-> data tiga unit | `finance/lines.py`, `statement.py`, `cash_flow.py`, `receivables.py` |
| B58 | penjadwal <-> uang | kolom yang boleh dibaca `kbt_scheduler` (`0015_finance`) |
| B59 | browser <-> API dokumen | `api/v1/knowledge.py`, `knowledge/documents.py`, `knowledge/search.py` |
| B60 | dokumen <-> prompt model | `knowledge/passages.py`, `agents/knowledge.py`, `agents/prompts.py` |
| B61 | browser <-> pencarian semua modul | `api/v1/search.py`, `search/service.py`, `search/sources.py` |
| B62 | browser <-> keadaan layanan luar | `api/v1/integrations.py`, `integrations/service.py` |

## 4. Ancaman, kontrol, dan bukti

Kolom **Bukti** merujuk ke tes di `backend/tests/integration/` (`test_finance_expenses.py`, `test_finance_reports.py`,
`test_finance_db_security.py`, `test_scheduler_db_security.py`, `test_knowledge_*.py`, `test_agent_adversarial.py`) dan `frontend/tests/`.

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-FIN-01 | Biaya besar masuk tanpa dilihat siapa pun (A51) | di atas Rp 2.000.000 menunggu, oleh kode dan trigger; penyetuju bukan pencatat, dengan verifikasi ulang; Owner dikecualikan dan tercatat `own_request` | `test_a_large_cost_waits_for_the_owner`, `test_more_than_the_limit_waits_for_every_writer`, `test_the_owner_decides_an_own_cost_and_it_says_so` | biaya kecil palsu; Owner melihatnya di daftar |
| T-FIN-02 | Satu pembayaran dipecah (A51) | yang dicatat orang, hari, jenis, dan penerima yang sama dijumlahkan, di bawah satu kunci per orang, lintas kampanye | `test_one_payment_is_not_cut_into_pieces`, `test_neither_are_several_campaigns`, `test_two_pieces_at_the_same_moment` | dipecah ke hari, jenis, atau penerima lain, atau oleh dua orang |
| T-FIN-03 | Batas dihindari lewat biaya kampanye | tabel, batas, dan trigger yang sama | `test_a_campaign_is_no_way_around_the_limit` | - |
| T-FIN-04 | Biaya diubah atau dihapus sesudah dicatat | hanya status, tanggal dan cara bayar yang boleh bergerak, sekali; koreksi lewat baris cermin | `test_a_bill_is_paid_once_and_nothing_else_of_a_cost_changes`, `test_only_a_booked_cost_is_taken_back_once_by_its_mirror` | - |
| T-FIN-05 | Persetujuan Owner dibatalkan diam-diam | yang disetujui Owner hanya dibalik pemegang izin menyetujui, dengan verifikasi ulang | `test_a_cost_is_taken_back_once_and_never_changed` | - |
| T-FIN-06 | Bulan yang sudah dilaporkan berubah (A52) | trigger menolak untuk setiap role; penulis dan pengunci memakai kunci yang sama; tidak ada pembuka kunci | `test_a_locked_month_takes_nothing_dated_in_it_and_never_opens_again`, `test_a_month_is_locked_while_somebody_writes_in_it`, `test_a_campaign_cost_does_not_slip_into_a_locked_month` | kunci hanya menjaga biaya; pesanan dan pembayaran klien mengikuti aturan modulnya |
| T-FIN-07 | Role satu unit tahu biaya unit lain atau "Bersama" (A53) | RLS; "Bersama" hanya untuk sesi yang melihat semua unit; angka gabungan, jumlah yang menunggu, dan ekspor dikosongkan untuk role satu unit | `test_a_shared_cost_is_for_who_sees_every_unit`, `test_costs_of_the_company_are_for_company_roles`, `test_a_role_in_one_unit_sees_that_unit_and_nothing_of_the_others`, `test_costs_of_a_unit_stay_in_the_unit` | - |
| T-FIN-08 | Laporan membuka nama klien atau pesanan bagi yang tidak berhak | baris sumber hanya bagi pemegang izin baca modul asalnya; yang lain melihat jumlahnya | `test_the_auditor_sees_the_figures_but_opens_only_what_their_role_reads` | jumlahnya sendiri terbaca oleh pemegang `finance.read` |
| T-FIN-09 | Angka salah atau dihitung dua kali | satu query untuk angka dan barisnya; pembulatan per baris di SQL; tidak ada LLM | `test_the_result_of_each_unit_is_the_sum_worked_out_by_hand`, `test_the_cash_flow_counts_rupiah_that_moved`, `test_a_figure_opens_the_rows_it_was_added_up_from` | biaya yang tidak dicatat; ditandai |
| T-FIN-10 | Struk berbahaya (A54) | ukuran, jenis dari isinya, pemindaian sebelum bisa diunduh, tidak pernah ditampilkan di halaman | `test_a_proof_is_scanned_and_belongs_to_its_cost`, `test_the_media_worker_takes_a_proof_of_a_cost_like_any_other` | - |
| T-FIN-11 | Bukti biaya bersama terbaca lewat unit yang menampungnya | tujuan file sendiri; lewat Klien jawabannya 404 | `test_a_proof_of_the_company_is_for_company_roles` | - |
| T-FIN-12 | Rumus di CSV (A54) | setiap sel dikutip, awalan rumus diberi tanda | `test_the_pages_are_exported_with_safe_cells` | - |
| T-FIN-13 | Penjadwal yang dikuasai membaca keuangan | per kolom: jenis, jumlah, hari, keadaan; tidak pernah penerima, catatan, alasan, atau judul; hanya membaca | `test_only_the_api_touches_the_money_of_the_company`, `test_scheduler_db_security.py` | **jumlah uang perusahaan terbaca** oleh proses itu (tanpa jaringan keluar, tanpa kunci AI) |
| T-FIN-14 | Worker AI atau media membaca atau menulis biaya | tidak punya grant sama sekali; tidak ada tool agent untuk keuangan | `test_only_the_api_touches_the_money_of_the_company` | - |
| T-FIN-15 | Tombol ditekan dua kali mencatat dua biaya | kunci idempotensi per orang | `test_a_cost_is_recorded_once`, `financeExpenses.test.tsx` ("is sent once with what was paid") | - |
| T-FIN-16 | Uang yang sudah keluar hilang dari laporan karena biayanya menunggu atau ditolak | arus kas menyebut jumlah dan banyaknya di bulan bayarnya, di halaman dan CSV | `test_money_that_left_without_being_a_cost_is_named_beside_the_cash_flow` | - |
| T-FIN-17 | Penerimaan barang dibatalkan untuk menutupi barang yang hilang (A51) | pembatal adalah pemutus opname, bukan pencatatnya; alasan, verifikasi ulang, sekali; penerimaannya tetap tampil; audit `kopi.receipt.voided` | `test_kopi_receipt_voids.py`, `test_a_receipt_is_called_off_once_in_its_own_unit_and_with_a_reason` | Owner membatalkan catatannya sendiri; tercatat `own_request` |
| T-KB-01 | Dokumen menyuruh AI mengirim, membayar, atau memakai tool lain (A55) | potongan berpagar, di-escape, disebut data; tool dan izin ditentukan kode, bukan prompt; hasil AI selalu draf | `test_an_approved_document_cannot_order_the_model_to_send_or_to_leave_its_fence`; tiga jebakan di suite `company_documents` | draf yang jelek; model asli belum diuji |
| T-KB-02 | Dokumen keluar dari pagarnya, atau memuat perintah yang tidak terlihat orang | escape `<` dan `>`; karakter tak terlihat dibuang saat disimpan (yang disetujui = yang tersimpan) dan sekali lagi sebelum ke model | tes yang sama; `test_a_document_says_something_in_text_that_can_be_seen` | - |
| T-KB-03 | Draf, versi lama, atau dokumen unit lain sampai ke model | hanya yang berlaku, unit task dan "Semua unit"; tabelnya hanya terbaca API | `test_a_draft_a_replaced_version_and_another_unit_never_reach_the_model`, `test_only_the_api_reaches_the_documents` | - |
| T-KB-04 | AI membacakan dokumen kepada orang yang tidak boleh membacanya | potongan hanya bila pemohon memegang `knowledge.read` di unit task | `test_nothing_is_read_out_to_a_requester_who_may_not_read_it` | siapa pun yang membaca run (`agent.runs.read`) melihat potongannya; ia anggota unit yang sama |
| T-KB-05 | Penulis menyetujui tulisannya sendiri, atau lewat orang yang menambah satu koma | trigger mengingat semua penulis versi itu; keputusan penulis atau pengirim ditolak kecuali ditandai `own_request`. Bahwa tanda itu hanya untuk Owner diperiksa API | `test_nobody_approves_their_own_and_the_owner_is_said_to`, `test_everybody_who_wrote_in_a_draft_leaves_it_to_somebody_else`, `test_who_ever_wrote_in_a_version_is_remembered_and_does_not_approve_it` | Owner menyetujui tulisannya sendiri |
| T-KB-06 | Isi diganti sesudah dibaca penyetuju, juga selama verifikasi ulang | setiap langkah menyebut `revision`, juga di alamat halaman; satu revisi = satu teks, dihitung di seluruh versi dokumen dan dijaga trigger; yang menunggu tidak bisa diubah | `test_approving_takes_a_fresh_sign_in_and_the_text_that_was_read`, `test_what_was_read_of_a_draft_that_was_put_away_decides_nothing_about_the_next`, `test_a_version_starts_as_a_draft_of_its_own_document`, `test_the_text_that_waits_is_the_text_that_was_sent_in` | - |
| T-KB-07 | Versi yang berlaku diubah diam-diam, atau potongan pencariannya berbeda dari teksnya | trigger: versi disetujui beku; potongan harus bagian persis dari teksnya | `test_an_approved_version_never_changes`, `test_what_is_searched_is_part_of_the_text_that_was_approved` | - |
| T-KB-08 | Orang di luar unit tahu bahwa sebuah dokumen atau drafnya ada | RLS; jawaban 404 yang sama; draf tidak disebut kepada pembaca | `test_a_document_of_another_unit_does_not_exist_here`, `test_a_document_of_a_unit_is_read_and_written_there_only` | - |
| T-KB-09 | Teks menjadi kode di browser | digambar sebagai teks React; alamat bukan tautan | `knowledge.test.tsx` ("shows markup, addresses and hidden characters as text"), `test_marks_in_a_text_stay_text` | - |
| T-KB-10 | Dokumen panjang menghabiskan budget run | potongan dilepas sebelum panggilan bila reservasi tidak muat, yang terjauh dari tugas lebih dulu | `test_agent_prompts_pricing.py` | - |
| T-KB-11 | Keputusan memakai sesi yang ditinggal terbuka | setujui, kembalikan, dan berhenti dipakai meminta verifikasi ulang | `test_every_decision_asks_who_signed_in_long_ago_to_sign_in_again` | - |
| T-KB-12 | Pemberitahuan membocorkan isi draf | hanya judul, hanya kepada yang boleh memutuskan dan para penulisnya | `test_who_decides_is_told_that_a_document_waits_and_its_writer_what_was_decided` | judul terbaca di daftar pemberitahuan |
| T-SRC-01 | Pencarian menampilkan data unit atau modul yang tidak boleh dibuka | setiap modul ditanya dengan izin halamannya sendiri, hanya di unit tempat izin itu berlaku, dan RLS di bawahnya; tidak ada indeks gabungan | `test_somebody_with_two_roles_finds_in_each_unit_only_what_that_role_reads`, `test_a_person_finds_what_they_may_read_and_the_answer_names_where_it_looked`, `test_somebody_without_a_role_finds_nothing`, `phase9.spec.ts` | - |
| T-SRC-02 | Orang dicari lewat nomor telepon, jumlah, atau catatan | kolom itu tidak ada di sumber mana pun | `test_telephones_amounts_and_notes_are_not_searched` | nama pelanggan terbaca oleh yang boleh membaca pesanan, seperti di halamannya |
| T-SRC-03 | Pertanyaan menjadi pola atau perintah | parameter terikat, `%` dan `_` hanya huruf biasa, 2-100 huruf | `test_every_word_has_to_be_there_and_marks_are_only_marks`, `test_the_question_has_a_length` | pencarian membaca seluruh tabel unitnya; batas permintaan per alamat berlaku |
| T-SRC-04 | Yang dicari orang tersimpan di log | jalur dicatat tanpa pertanyaannya, di tepi dan di API; galat nginx memuat seluruh baris permintaan, jadi tidak dicatat di jalur yang menerima ketikan | `test_what_somebody_looks_for_is_in_no_log`, `test_edge_config.py`; `log_format edge` di `nginx.conf` | tersimpan di riwayat browser orang itu |
| T-INT-01 | Halaman Integrasi membuka kunci, alamat, atau galat | jawaban hanya nama, keadaan, model, dan waktu; tidak ada isian | `test_shows_no_address_and_no_secret`, `test_is_for_those_who_look_after_the_office` | - |
| T-INT-02 | "Tersambung" padahal kuncinya salah, dicabut, atau habis saldonya | hanya bila panggilan asli terbaru dijawab; selain itu "belum terbukti" | `test_the_ai_is_connected_only_while_the_newest_call_was_answered` | kunci yang dicabut baru terlihat sesudah panggilan berikutnya |

## 5. Asumsi

- **[Pasti]** Tidak ada data keuangan yang dikirim ke penyedia AI atau pihak luar mana pun, kecuali orang menuliskannya sendiri di sebuah dokumen.
- **[Pasti]** Potongan dokumen yang cocok dikirim ke penyedia AI bersama task-nya.
- **[Pasti]** Jumlah dan jenis biaya ada di log audit, seperti pembayaran Kopi dan Klien; nama penerimanya tidak.
- **[Kemungkinan Besar]** Orang akan memakai hasil bulanan untuk keputusan gaji dan harga. Karena itu halaman lebih memilih menandai "biaya
  belum dicatat" daripada diam.

## 6. Risiko sisa dan yang wajib ditangani sebelum produksi

| Risiko | Status | Tindakan |
|---|---|---|
| Auditor membaca log audit yang memuat jumlah biaya | pertanyaan kebijakan | pemilik memutuskan; sekarang sama dengan modul lain |
| Batas Rp 2.000.000 tertanam di database | diterima | mengubahnya butuh migrasi; itu disengaja |
| Orang menulis rahasia atau data pribadi di dokumen | terbuka | runbook melarangnya; tidak ada pemeriksa otomatis |
| Model asli belum diuji dengan dokumen berbahaya | terbuka | jalankan suite `company_documents` setelah biayanya diizinkan |
| Masa simpan struk dan nama penerima | terbuka | ikut keputusan masa simpan data (sama dengan data klien) |

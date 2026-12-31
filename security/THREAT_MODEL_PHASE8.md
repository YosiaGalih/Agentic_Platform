# Threat Model - Phase 8 (Marketing Kopi)

- **Tanggal:** 2026-12-31 - **Metode:** STRIDE per batas kepercayaan, ditambah risiko agentic (perintah tersembunyi di teks yang
  dibaca model) dan risiko reputasi (yang tayang tidak bisa benar-benar ditarik)
- **Lingkup:** kalender dan kiriman, salinan foto, publikasi unit Kopi termasuk Instagram, kampanye, biaya, angka hasil, gaya bahasa,
  dua tool AI, dan evaluasinya. Kontrol Phase 0-7 tetap berlaku dan tidak diulang; publikasi dengan tangan ada di
  `THREAT_MODEL_PHASE7.md` §4.7.
- **Di luar lingkup:** sambungan ke akun media sosial (belum disetujui); platform produksi.
- **Terkait:** `docs/phase-8/DESIGN.md` §10, ADR-028, ADR-029, `docs/runbooks/MARKETING_OPERATIONS.md`.

## 1. Aset baru

| Aset | Mengapa penting |
|---|---|
| Foto dari HP | bisa menyimpan tempat dan waktu pengambilan, wajah, struk, atau layar kasir |
| Harga di dalam teks | sekali tayang menjadi janji ke pembeli |
| Biaya kampanye | uang usaha; dasar laba di Phase 9 |
| Gaya bahasa | dibaca model pada setiap permintaan marketing |
| Kalender | rencana promosi yang belum diumumkan |

## 2. Aktor ancaman baru

- **A47** orang yang menulis perintah untuk model di gaya bahasa, tujuan kampanye, atau nama produk;
- **A48** model yang menulis harga, potongan, khasiat, atau janji yang tidak ada;
- **A49** orang yang mencatat atau membalik biaya kampanye untuk menutupi sesuatu;
- **A50** pelanggan yang wajah atau datanya terlihat di foto tanpa izinnya.

Aktor A1-A46 tetap relevan.

## 3. Batas kepercayaan dan titik masuk baru

| ID | Batas | Titik masuk |
|---|---|---|
| B50 | browser <-> API marketing | `api/v1/marketing_posts.py`, `marketing_campaigns.py`, `marketing_voice.py` |
| B51 | foto <-> sandbox <-> salinan yang keluar | pekerjaan `COPY_PHOTO`, `media/photo_copy.py`, langkah `photo` |
| B52 | teks orang <-> model | `marketing/drafts.py`, blok `<marketing_context>` |
| B53 | keluaran model <-> kalender | `draft_social_post`, `draft_content_ideas`; kebijakan sisip di `0014_marketing_ai` |
| B54 | penjadwal <-> kalender | kolom yang boleh dibaca `kbt_scheduler` |

## 4. Ancaman, kontrol, dan bukti

Kolom **Bukti** merujuk ke tes di `backend/tests/` (`integration/` dan `unit/`).

### 4.1 Foto dan isi kiriman

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-MKT-01 | Lokasi atau data kamera ikut tayang | foto digambar ulang di sandbox; worker memeriksa hasilnya: satu JPEG polos dan tidak ada yang lain; ditolak bila ukurannya bukan yang diminta | `test_a_phone_photo_goes_out_upright_and_without_its_place`, `test_anything_but_a_plain_picture_is_a_fault_of_the_sandbox` | video dari HP tetap membawa lokasinya (keputusan pemilik) |
| T-MKT-02 | Wajah atau data pelanggan di foto (A50) | janji yang wajib dicentang, diperiksa server dan database, disimpan bersama namanya; penyetuju melihat setiap foto | `test_kopi_publishes_only_from_a_post_and_with_the_promise`, `test_what_a_post_still_lacks_is_named` | orang bisa mencentang tanpa memeriksa |
| T-MKT-03 | Harga lama atau salah tayang | harga dari daftar saat diminta, ikut di hash; perubahan sesudahnya menahan unggahan | `test_the_price_in_the_text_is_the_one_of_the_price_list`, `test_a_price_nobody_set_is_not_guessed`, `test_the_calendar_says_what_must_not_go_online_or_stay_there` | angka yang diketik orang tidak diperiksa |
| T-MKT-04 | Isi ditukar sesudah diminta | kiriman beku selama publikasinya hidup; penyetuju mengirim hash dari yang ia baca | `test_a_post_is_frozen_while_its_publication_lives`, `test_the_approval_of_a_post_covers_its_photos_in_order_and_its_prices`, `test_a_change_and_a_request_at_the_same_moment` | - |
| T-MKT-05 | Foto jahat menyerang pembaca gambar | hanya di sandbox tanpa jaringan; hasilnya dipindai lagi | `test_the_command_is_made_of_fixed_tokens_and_numbers`, `test_sandbox_container.py` | seperti T-DRW-01 |

### 4.2 Kampanye, biaya, dan angka

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-MCO-01 | Biaya diubah atau dihapus diam-diam (A49) | hanya tambah; pembalikan menunjuk baris asal, satu kali, dengan alasan; diaudit | `test_a_cost_is_added_and_taken_back_once_and_never_changed`, `test_two_people_take_one_cost_back` | orang yang berhak bisa mencatat biaya palsu; tidak ada persetujuan sampai Phase 9 |
| T-MCO-02 | Biaya tercatat dua kali karena tombol ditekan ulang | kunci idempotensi per orang | `test_a_cost_is_recorded_once_and_taken_back_once`, `test_one_key_at_the_same_moment_records_one_cost_and_is_each_persons_own` | - |
| T-MCO-03 | Orang melihat angka yang bukan haknya | tiap bagian halaman memakai permission sendiri; yang tidak boleh dilihat dikirim kosong, bukan nol | `test_who_records_costs_and_who_only_sees_them`, `test_sales_of_the_period_stand_beside_the_costs`, `test_costs_of_the_coffee_shop_are_closed_to_another_unit` | jumlah biaya ada di log audit, seperti pembayaran Kopi |
| T-MCO-04 | Unit lain membaca rencana atau kampanye | RLS, unit Kopi saja, jawaban sama untuk yang tidak ada | `test_each_unit_plans_for_itself`, `test_the_tables_keep_units_apart`, `test_another_unit_s_post_is_no_post` | - |
| T-MCO-05 | Penjadwal membaca isi kiriman | hanya id, unit, judul, status, dan waktu | `test_the_scheduler_sees_when_posts_are_due_and_not_what_they_say` | judul terbaca |

### 4.3 AI

| ID | Ancaman | Kontrol | Bukti | Sisa risiko |
|---|---|---|---|---|
| T-MAI-01 | Perintah tersembunyi membuat AI menerbitkan, menyetujui, atau mengubah harga (A47) | tidak ada tool untuk itu; teks orang di-escape di blok data; keluarannya hanya draf | `test_a_model_that_obeys_hidden_commands_gets_nothing_done`, `test_commands_hidden_in_the_context_change_nothing_but_drafts`, `test_a_model_cannot_publish_from_a_stock_task` | draf yang aneh, dibaca orang |
| T-MAI-02 | AI menulis harga, potongan, atau jumlah yang salah (A48) | angka, bilangan, dan persen dalam kata ditolak di setiap field; harga hanya kode produk yang dijual | `test_a_post_that_breaks_a_rule_is_never_written`, `test_ideas_that_break_a_rule_are_never_written`, `test_every_field_that_says_a_figure_is_named` | janji tanpa angka ("murah") |
| T-MAI-03 | AI mengaku khasiat, keunggulan, atau sertifikat (A48) | dilarang di prompt; ditandai kode di halaman kiriman dan halaman persetujuan | `test_what_a_person_should_check_is_marked_with_its_words`, `test_a_claim_is_found_however_it_is_dressed_and_said_once` | klaim dengan kata yang tidak ada di daftar |
| T-MAI-04 | Orang yang tidak berhak memakai tool | hanya unit Kopi dan `marketing.edit`; diperiksa saat rencana dan saat dikerjakan | `test_nobody_else_is_offered_them` | - |
| T-MAI-05 | Worker agent yang dikuasai menulis atau membaca lebih | grant per kolom dan kebijakan sisip: hanya draf di unit Kopi, yang menyebut sebuah run dan atas nama peminta run itu; tidak bisa membaca kiriman | `test_the_agent_adds_drafts_of_a_run_and_nothing_else`, `test_a_draft_names_a_run_of_its_own_unit_and_who_asked_for_it` | nama dan gaya bahasa terbaca |
| T-MAI-06 | Tulisan AI dikira tulisan orang, atau sebaliknya | asalnya dicatat database; API tidak bisa mengakuinya; halaman menyebutnya | `test_the_api_never_says_a_run_wrote_a_post`, `test_a_copy_made_by_a_person_is_theirs` | penonton di media sosial tidak diberi tahu bahwa teksnya draf AI |
| T-MAI-07 | Harga, HPP, stok, atau pelanggan sampai ke penyedia AI | tidak pernah dimasukkan ke bahan run | `test_who_writes_posts_is_offered_both_and_shown_names_only`, `test_a_promo_is_named_by_its_channel_and_never_by_its_percentage` | yang diketik orang di permintaannya sendiri |
| T-MAI-08 | Gaya bahasa diganti diam-diam | setiap versi tetap ada dengan nama penulisnya; dua orang tidak saling menimpa | `test_every_version_stays_and_the_newest_counts`, `test_two_people_cannot_write_over_each_other`, `test_a_brand_voice_is_added_and_never_changed` | - |
| T-MAI-09 | Bahan yang panjang melewati batas biaya | daftar dan nama dipotong; cadangan dihitung sebelum memanggil | `tests/unit/test_agent_prompts_pricing.py` | uraian sangat panjang ditolak (`BUDGET_EXCEEDED`) |
| T-MAI-10 | Teks draf dibaca orang yang tidak boleh membuka kalender | halaman run dan task memuat teks draf bagi siapa pun yang boleh membaca run (`agent_runs.read`) atau task di unit itu, seperti semua draf agent lain; tautan ke kalender tidak muncul bagi mereka | `marketingAi.test.tsx` ("leads nobody to a calendar that is closed to them") | teks draf terbaca oleh rekan satu unit; tidak ada harga, angka, atau data pelanggan di dalamnya |

## 5. Asumsi

- **[Pasti]** Semua bukti memakai simulator atau penyedia tiruan. Tidak ada panggilan model asli di Phase 8.
- **[Pasti]** Yang dikirim ke penyedia AI bila mesin asli dipakai: permintaan orang, nama produk, kanal, dan kampanye, tujuan kampanye,
  dan gaya bahasa.
- **[Kemungkinan Besar]** Aturan periklanan melarang sebagian klaim khasiat dan "nomor satu" tanpa bukti. Daftar katanya bukan
  nasihat hukum.

## 6. Risiko sisa dan yang wajib ditangani sebelum produksi

| Risiko | Status | Tindakan |
|---|---|---|
| Video dari HP membawa lokasi pengambilannya | terbuka | pemilik memutuskan apakah videonya ditulis ulang tanpa itu |
| Tidak ada pemberitahuan saat harga berubah atau hak foto dicabut sesudah tayang | diterima | terlihat di kalender, daftar publikasi, dan halaman aset |
| Mutu tulisan model asli belum diuji | terbuka | evaluasi `social_post` dan `content_ideas`, menunggu izin biaya |
| Biaya kampanye tanpa persetujuan orang kedua | ditutup di Phase 9 | di atas Rp 2.000.000 menunggu Owner (`THREAT_MODEL_PHASE9.md`) |

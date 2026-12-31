# Threat Model - Phase 9 (Keuangan lintas unit)

- **Tanggal:** 2026-12-31 - **Metode:** STRIDE per batas kepercayaan, ditambah kecurangan orang dalam (uang dicatat, disembunyikan,
  atau disetujui sendiri)
- **Lingkup milestone 1:** biaya dan tagihan, bukti, bulan yang dikunci, hasil per unit, arus kas, piutang, dan pengingat Owner. Knowledge
  Base dan pencarian ditambahkan bersama milestone-nya. Kontrol Phase 0-8 tetap berlaku dan tidak diulang.
- **Di luar lingkup:** sambungan bank atau aplikasi akuntansi (tidak ada); platform produksi.
- **Terkait:** `docs/phase-9/DESIGN.md`, `docs/phase-9/BUILD_RULINGS.md`, ADR-030, `docs/runbooks/FINANCE_OPERATIONS.md`.

## 1. Aset baru

| Aset | Mengapa penting |
|---|---|
| Biaya dan penerimanya | gaji menyebut orang; sewa dan jasa menyebut hubungan usaha |
| Hasil dan arus kas | menunjukkan sehat tidaknya usaha; dasar keputusan |
| Biaya "Bersama" | tentang seluruh perusahaan, tidak untuk role satu unit |
| Struk dan tagihan | bisa memuat nama, alamat, nomor rekening |
| Kunci bulan | sesudahnya laporan yang sudah dibaca tidak boleh berubah |

## 2. Aktor ancaman baru

- **A51** orang dalam yang mencatat biaya palsu, memecahnya agar tidak perlu persetujuan, atau menyetujui catatannya sendiri;
- **A52** orang dalam yang mengubah bulan yang sudah dilaporkan;
- **A53** pemegang role satu unit yang ingin tahu uang unit lain atau perusahaan;
- **A54** pengirim struk berbahaya (file) atau teks yang menjadi rumus di aplikasi spreadsheet.

Aktor A1-A50 tetap relevan.

## 3. Batas kepercayaan dan titik masuk baru

| ID | Batas | Titik masuk |
|---|---|---|
| B55 | browser <-> API keuangan | `api/v1/finance_expenses.py`, `finance_months.py`, `finance_reports.py` |
| B56 | struk <-> pemindai <-> pengunduh | `finance/proofs.py`, pekerjaan `SCAN_DOCUMENT` |
| B57 | laporan <-> data tiga unit | `finance/lines.py`, `statement.py`, `cash_flow.py`, `receivables.py` |
| B58 | penjadwal <-> uang | kolom yang boleh dibaca `kbt_scheduler` (`0015_finance`) |

## 4. Ancaman, kontrol, dan bukti

Kolom **Bukti** merujuk ke tes di `backend/tests/integration/` (`test_finance_expenses.py`, `test_finance_reports.py`,
`test_finance_db_security.py`, `test_scheduler_db_security.py`) dan `frontend/tests/`.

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

## 5. Asumsi

- **[Pasti]** Tidak ada data keuangan yang dikirim ke penyedia AI atau pihak luar mana pun.
- **[Pasti]** Jumlah dan jenis biaya ada di log audit, seperti pembayaran Kopi dan Klien; nama penerimanya tidak.
- **[Kemungkinan Besar]** Orang akan memakai hasil bulanan untuk keputusan gaji dan harga. Karena itu halaman lebih memilih menandai "biaya
  belum dicatat" daripada diam.

## 6. Risiko sisa dan yang wajib ditangani sebelum produksi

| Risiko | Status | Tindakan |
|---|---|---|
| Auditor membaca log audit yang memuat jumlah biaya | pertanyaan kebijakan | pemilik memutuskan; sekarang sama dengan modul lain |
| Batas Rp 2.000.000 tertanam di database | diterima | mengubahnya butuh migrasi; itu disengaja |
| Masa simpan struk dan nama penerima | terbuka | ikut keputusan masa simpan data (sama dengan data klien) |

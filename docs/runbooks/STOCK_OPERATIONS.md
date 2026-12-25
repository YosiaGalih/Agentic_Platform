# Runbook — Operasi Stock Video (Phase 3)

- **Lingkup:** rule set marketplace, mengaktifkan marketplace, pengajuan dan persetujuan, upload manual ke
  marketplace, status dan takedown, impor/posting/void royalti, laporan, draf agent stock. Berlaku untuk lokal
  (Docker Compose). Bagian produksi ditandai **[PRODUKSI]**.
- **Terkait:** `docs/phase-3/DESIGN.md`, ADR-016, ADR-017, addendum #2 ADR-008, `security/THREAT_MODEL_PHASE3.md`,
  `AGENT_OPERATIONS.md`, `INCIDENT_RESPONSE.md`.
- **Halaman:** `/stock` (ringkasan: persetujuan tertunda, takedown, royalti belum dicocokkan), `/stock/ideas`,
  `/stock/items`, `/stock/submissions`, `/stock/royalties`, `/stock/reports`, `/settings/stock-platforms`.

## 1. Verifikasi ulang rule set marketplace

Rule set adalah kode (`backend/app/domains/stock/rules/`), bukan pengaturan. UI menampilkan tanggal verifikasi
dan peringatan "periksa ulang aturan" bila lebih dari 180 hari (`STALE_AFTER`). Lakukan setiap kuartal, dan
segera bila marketplace menolak klip dengan alasan aturan.

1. Buka sumber resmi yang dicantumkan di rule set (`sources`). Bandingkan durasi, codec, resolusi, batas judul,
   deskripsi, kata kunci, kategori, kolom CSV, dan kebijakan AI.
2. Bila tidak ada yang berubah, tetap buat versi baru agar tanggal verifikasi maju (rule set immutable):
   salin modul ke konstanta baru dengan `version = "<platform>.video.<YYYY-MM-DD>"` dan `verified_at` hari itu.
3. Daftarkan versi baru di `_SHIPPED` dan jadikan `RULE_SETS[...]` (`rules/__init__.py`). **Jangan hapus** versi
   lama: pengajuan menyimpan label versinya dan `rule_set()` harus tetap bisa membacanya.
4. Tes batas di `tests/unit/test_stock_rules.py` untuk setiap nilai yang berubah (kedua sisi batas), lalu
   `make check`. Deploy.
5. Pengajuan yang sudah disetujui dengan versi lama **tidak** dibatalkan (ADR-016). Pengajuan `READY_FOR_APPROVAL`
   yang diminta dengan versi lama ditolak `RULES_CHANGED` saat disetujui (operator mengatestasi checklist lama):
   penyetuju menolaknya (decline) dan operator mengajukan ulang dengan aturan baru.

**Daftar kategori.** Sampai daftar disalin dari halaman resmi, Adobe memakai ATTEST "pilih kategori di portal"
(kolom `Category` CSV kosong) dan Shutterstock tidak bisa diaktifkan (`enableable=False`). Jaringan sesi
pembangunan saat ini menolak `helpx.adobe.com` dan `submit.shutterstock.com`; izinkan keduanya, salin daftar
lengkap, buat rule set versi baru dengan `categories=(...)`, dan tambahkan tes keanggotaan.

## 2. Mengaktifkan atau menonaktifkan marketplace

- `/settings/stock-platforms` (izin `stock.platforms.manage`: Owner, Administrator unit). Semua marketplace
  mulai nonaktif. Perubahan diaudit (`stock.platform.enabled|disabled`); menekan tombol tanpa perubahan tidak
  membuat baris maupun audit.
- Menonaktifkan marketplace: pengajuan baru ditolak; persetujuan menolak `PLATFORM_DISABLED`; unduh file paket dan
  CSV juga ditolak `409 PLATFORM_DISABLED`. Pengajuan yang sudah `SUBMITTED`/`ACCEPTED` tetap tercatat, dan impor
  royalti tetap diterima (royalti terus datang setelah marketplace dimatikan).
- Marketplace yang rule set-nya `enableable=False` ditolak dengan pesan "aturan belum terverifikasi".

## 3. Pengajuan dan persetujuan

1. Operator (`stock.edit`): item aktif, fakta konten diatestasi, metadata versi manusia ("Simpan sebagai versi
   saya"), checklist hijau, semua atestasi dicentang → "Minta persetujuan".
2. Penyetuju (`stock.approve`: Owner atau Administrator unit) membuka antrean `/stock/submissions`, memeriksa
   klip (tautan "Buka item"), metadata, nama release, dan atestasi, lalu menyetujui dengan step-up MFA
   (≤ 15 menit). Peminta tidak bisa menyetujui permintaannya sendiri kecuali Owner global.

| Kode | Arti | Tindakan |
|---|---|---|
| `PAYLOAD_CHANGED` | data berubah sejak dialog dibuka | tutup dialog, buka ulang, periksa lagi |
| `FACTS_CHANGED`, `RULES_CHANGED` | rilis item, atau rule set yang berlaku, berbeda dari permintaan | tolak (decline); operator mengajukan ulang |
| `CHECKLIST_FAILED`, `RIGHTS_BLOCKED` | checklist AUTO atau gerbang hak pakai gagal sekarang | perbaiki item (atau hak pakai di Asset Library), ajukan ulang |
| `SELF_APPROVAL` | penyetuju = peminta | penyetuju lain; penolakan tercatat di audit |
| `STEP_UP_REQUIRED` | MFA lebih dari 15 menit lalu | login ulang dengan MFA, dialog terbuka lagi |
| `SUBMISSION_APPROVED` (saat ubah fakta) | fakta konten dikunci selama pengajuan disetujui | tarik (withdraw) pengajuan, koreksi fakta, ajukan ulang |

## 4. Upload manual ke marketplace

Sistem tidak memegang kredensial marketplace dan tidak meng-upload (ADR-016).

1. Di pengajuan `APPROVED_TO_SUBMIT`: "Unduh file" (signed URL 5 menit, nama `kbt_xxxxxxxxxxxx.mp4|mov`, ikut kuota
   unduhan resolusi penuh per jam) dan "Unduh CSV" (per marketplace; satu pengajuan, atau semua yang disetujui di
   antrean).
2. **Adobe Stock:** upload file lewat portal Contributor atau SFTP. Unggah CSV di portal (Upload CSV) agar judul,
   kata kunci, dan release terisi. Untuk klip AI: centang **"Created using generative AI tools"**; bila klip
   memuat orang atau properti, centang juga **"People and Property are fictional"**. Pilih kategori di portal
   (daftar kategori belum ada di sistem). Kirim untuk review.
3. **Shutterstock** (hanya klip non-AI, setelah diaktifkan): upload lewat web atau FTPS; unggah CSV; ajukan dalam
   21 hari setelah upload.
4. Kembali ke aplikasi: "Tandai sudah dikirim" dengan waktu upload (antara waktu persetujuan dan sekarang).
   Kemudian catat `UNDER_REVIEW`, lalu `ACCEPTED` dengan ID aset marketplace, atau `REJECTED` dengan kode dan
   catatan. Setiap pencatatan memakai `Idempotency-Key` dan diaudit beserta pencatatnya.

**`PACKAGE_CSV_TOO_LARGE`:** CSV melebihi 1 MB atau 500 pengajuan. Unduh CSV per pengajuan, atau kurangi pilihan.
Sistem tidak memecah CSV otomatis.

**`EXTERNAL_ID_TAKEN`:** ID aset sudah tercatat untuk pengajuan lain di unit + marketplace yang sama. Periksa
apakah ID salah ketik atau klip yang sama diajukan dua kali. Jangan memakai ID lain agar lolos.

## 5. Hak pakai dicabut: takedown

Banner takedown muncul di item dan antrean ketika gerbang hak pakai gagal untuk pengajuan `SUBMITTED`,
`UNDER_REVIEW`, atau `ACCEPTED` (`needs_takedown`). `/stock` menghitung jumlahnya.

1. **`SUBMITTED`/`UNDER_REVIEW`:** batalkan atau tarik klip di portal marketplace. Catat hasilnya: `REJECTED`
   (kode `OTHER`, catatan "ditarik: hak pakai dicabut"), atau `ACCEPTED` lalu `REMOVED` bila marketplace sudah
   menerimanya.
2. **`ACCEPTED`:** hapus klip dari portofolio di portal marketplace, lalu catat `REMOVED` dengan catatan.
3. Royalti yang masuk setelah `REMOVED` tetap dicocokkan ke pengajuan itu (pengajuan `REMOVED` ikut dicocokkan).
4. Bila klip sempat dijual dengan hak yang tidak sah: perlakukan sebagai insiden (`INCIDENT_RESPONSE.md`), simpan
   audit `stock.submission.status_recorded` dan keputusan hak pakai sebagai bukti.

**[PRODUKSI]** Tinjau banner takedown setiap hari kerja; takedown yang tertunda lebih dari 2 hari kerja = insiden.

## 6. Impor royalti

1. `/stock/royalties` (izin `stock.royalties.import`): pilih marketplace dan pemetaan (atau buat pemetaan baru
   dari header file). Unggah CSV (≤ 1 MB).
2. Preview menampilkan setiap baris `OK`, `ERROR(kode)`, `DUPLICATE`, atau `SKIPPED`. Satu `ERROR` menahan
   pengajuan posting.
3. "Ajukan posting" → penyetuju (`stock.royalties.approve`: Owner, Administrator, Finance; bukan importir atau
   peminta kecuali Owner global) memeriksa jumlah baris dan total per mata uang, lalu menyetujui dengan step-up.

| Kode | Arti | Tindakan |
|---|---|---|
| `ENCODING` | file bukan UTF-8 (atau berisi byte NUL) | di Excel: Save As → **"CSV UTF-8 (Comma delimited)"**; atau ekspor ulang dari marketplace |
| `MAPPING_MISMATCH`, `MAPPING_COLUMN_MISSING` | header file tidak cocok dengan pemetaan | buat versi pemetaan baru dari header file ini |
| `MAPPING_COLUMN_AMBIGUOUS` | nama kolom muncul dua kali di header | ubah nama kolom di file, atau minta ekspor lain |
| `TOO_LARGE`, `TOO_MANY_ROWS`, `TOO_MANY_COLUMNS`, `CELL_TOO_LONG` | melewati batas parser | pecah laporan per periode |
| `MALFORMED_CSV` | kutip tak tertutup atau rusak | ekspor ulang dari marketplace |
| `BAD_AMOUNT`, `SCALE_TOO_LARGE`, `BAD_DATE` | baris salah format | periksa pemisah desimal dan format tanggal pemetaan |
| `EXTRA_CELLS` | baris punya sel terisi di luar header | file rusak atau delimiter salah |
| `DUPLICATE_FILE` | file yang sama sudah diimpor (belum dibuang/di-void) | buka impor yang ada; buang (discard) bila salah |
| `DUPLICATES_CHANGED` | impor lain diposting atau di-void sejak pengajuan | tolak (reject) → impor kembali ke preview dengan duplikat baru → ajukan ulang |
| `NOTHING_TO_POST` | tidak ada baris `OK` | periksa apakah semua baris duplikat atau baris ringkasan |

**Peringatan `overlapping_lines`.** Angka ini menghitung baris yang klip, hari, dan mata uangnya sudah diposting
dengan jumlah lain. Biasanya ini dua laporan agregat yang mencakup penjualan yang sama. Sistem tidak menolaknya.
Penyetuju membandingkan periode kedua laporan sebelum menyetujui.

**Pembayaran berbeda yang ditandai `DUPLICATE`.** Baris yang faktanya identik dengan baris yang sudah diposting
dianggap duplikat, kecuali kedua baris punya `transaction_ref` dan referensinya berbeda. Laporan yang diekspor ulang
setelah kolom referensi dipetakan tetap menemukan baris lama yang diposting tanpa referensi. Bila memang dua pembayaran, catat baris itu lewat impor manual
(≤ 50 baris, jumlah sebagai teks dengan titik desimal, tanpa pemisah ribuan).

**Pencocokan.** Setelah posting, baris dicocokkan ke pengajuan `ACCEPTED|REMOVED` lewat ID aset marketplace, atau
lewat nama file paket bila laporan tidak punya ID dan tepat satu pengajuan memakainya. Baris `UNMATCHED` dicocokkan
manual di detail impor; pencocokan bisa diganti dan setiap penggantian diaudit.

## 7. Void dan koreksi

- Tidak ada edit atau hapus baris. Koreksi = void + impor ulang.
- Void (`stock.royalties.approve` + step-up + alasan) dilakukan orang lain, seperti posting: importir dan peminta
  posting ditolak `SELF_APPROVAL` (kecuali Owner global) dan tombol void tidak ditampilkan untuk mereka. Impor
  menjadi `VOIDED`, baris tetap tersimpan, keluar dari laporan.
- Dialog void menampilkan **baris impor lain yang hanya ditandai `DUPLICATE` karena impor ini**. Setelah void, baris
  itu tidak terhitung di mana pun. Untuk memulihkannya, void juga impor tersebut lalu impor ulang filenya.
  Audit void mencatat jumlahnya (`dependent_duplicate_lines`, `dependent_imports`).
- Impor `PREVIEW` yang salah: "Buang" (discard). File mentahnya langsung dihapus dan SHA-256-nya tetap tercatat
  sebagai jejak; file yang sama boleh diimpor ulang.

## 8. Laporan

`/stock/reports` (izin `stock.royalties.read`): per item, marketplace, kategori, atau bulan; per mata uang; bruto,
potongan, dan neto terpisah. Hanya baris `OK` dari impor `POSTED`. Ekspor CSV (UTF-8 dengan BOM, untuk Excel)
diaudit (`stock.report.exported`). Tidak ada kurs.

## 9. Draf agent stock

- Task di unit STOCK_VIDEO bisa dijalankan agent `orchestrator` (`AGENT_OPERATIONS.md`). Agent hanya membuat ide
  `PROPOSED` dan draf metadata. Draf metadata tidak pernah menjadi versi aktif; orang menyimpannya ulang sebagai
  "versi saya" setelah membacanya.
- `draft_stock_metadata` hanya ditawarkan bila **tepat satu** item aktif terhubung ke task. Hubungkan item ke task
  di halaman item ("Task") atau saat membuat item.
- Run gagal `PLAN_REJECTED_BY_POLICY` dengan alasan `invalid_arguments:<KODE>` (mis. `FORMULA_PREFIX`,
  `COMMA_NOT_ALLOWED`, `INVISIBLE_CHARACTER`, `TOO_MANY`): model mengusulkan teks yang ditolak aturan stock.
  Tidak ada yang tertulis. Jalankan ulang, atau tulis metadata sendiri.
- Langkah `TOOL_FAILED` dengan `business_rule:item_archived|no_stock_item`: item diarsipkan atau dilepas dari task
  di antara rencana dan eksekusi.
- Model tidak melihat isi video. Kualitas draf bergantung pada `content_note` di fakta konten.

## 10. Database lokal dengan migrasi `0005` lama

`0005_stock_video` diubah di tempat selama Phase 3 karena belum dirilis (grant `task_id` untuk `kbt_app`, kolom
`stock_submissions.release_names`, dan lainnya). Database lokal yang sudah menerapkan versi lama tidak punya
kolom atau grant baru. Jalankan langkah ini setiap kali `0005` berubah. **Hanya untuk database lokal:** downgrade
menghapus semua tabel stock dan royalti beserta isinya (`CASCADE`); di lingkungan lain, backup dulu
(`docs/runbooks/BACKUP_RESTORE.md`) dan jangan downgrade data royalti yang sudah diposting.

```bash
docker compose run --rm --no-deps migrate alembic downgrade 0004_review_after_failed_render
make up        # migrate menjalankan alembic upgrade head
```

Gejala yang sama untuk Phase 2: `0003_creative_studio` juga diubah di tempat (tabel `app.project_reopenings`
ditambahkan di commit `bfa523b`). Database lokal yang dimigrasi dari cabang Phase 2 sebelum commit itu tidak punya
tabelnya, dan `GET /api/v1/creative-projects/{id}/reopenings` gagal 500 dengan
`relation "app.project_reopenings" does not exist` di log `api`. Periksa dengan
`SELECT to_regclass('app.project_reopenings');` (hasil kosong = basi). Perbaikannya sama, satu tingkat lebih dalam,
dan juga hanya untuk database lokal: downgrade ini menghapus semua tabel studio, aset, delivery, stock dan royalti.

```bash
docker compose run --rm --no-deps migrate alembic downgrade 0002_agents
make up
```

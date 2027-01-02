# Laporan Validasi — Phase 8 (Marketing KOPI BUKA TUTUP)

- **Tanggal:** 2026-12-31.
- **Kode yang divalidasi:** branch `claude/vibrant-wozniak-5rf6hg`. Milestone 1 dan 2 pada `6c1ce89`, milestone 3 dan seluruh putaran akhir
  pada `dfc87d4`, lalu satu penyesuaian tes browser (§3, catatan E2E).
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan ada di §7. Label
  keyakinan seperti di [`../phase-7/VALIDATION_REPORT_M1.md`](../phase-7/VALIDATION_REPORT_M1.md).
- **Persetujuan:** desain Phase 8 beserta tabel izinnya disetujui pemilik pada 2026-12-31.

## 0. Hal yang perlu diketahui lebih dulu

1. **Tulisan AI untuk Marketing belum pernah dicoba dengan model asli.** Semua hasil di bawah memakai simulator. Kasus ujinya sudah ada
   (13 suite, 94 kasus), tetapi biayanya belum diizinkan. Sampai lulus, anggap draf AI sebagai bahan mentah.
2. **Aplikasi tetap tidak mengunggah apa pun.** Orang yang mengunggah; aplikasi menjaga persetujuan, file, dan catatannya.
3. **Marketing Operator belum bisa mengunggah foto sendiri.** Desain tidak memberi izin itu. Foto datang dari Owner, Administrator, atau
   Creative Operator, dan haknya dikonfirmasi Owner atau Administrator.
4. **Lokasi hanya dihapus dari foto.** Video dari ponsel yang diserahkan untuk diunggah masih membawa data aslinya.
5. **Aplikasi belum siap produksi**, seperti di laporan Phase 6 §0.

## 1. Ringkasan

| Area | Status | Bukti utama |
|---|---|---|
| Kalender dan kiriman: ide, draf, salin, simpan, kirim untuk disetujui | selesai | `test_marketing_posts.py`, `test_post_publications.py`, `marketing.test.tsx`, `phase8.spec.ts` |
| Yang tayang adalah yang disetujui: teks, harga, dan file terkunci | selesai | `test_post_publications.py`, `test_marketing_db_security.py` |
| Salinan foto tanpa lokasi | selesai | `test_photo_copy.py`, `test_photo_copies.py` (sandbox asli), `phase8.spec.ts` |
| Kampanye, biaya, dan penjualan di sampingnya | selesai | `test_campaigns.py`, `test_campaigns_db_security.py`, `campaigns.test.tsx` |
| Angka tiap kiriman; yang tidak dicatat ditulis "belum dicatat" | selesai | `test_campaigns.py`, `campaigns.test.tsx` |
| Dua aturan baru di halaman pemilik | selesai | `test_insight_rules.py`, `test_insight_facts.py` |
| Gaya bahasa dengan riwayat | selesai | `test_brand_voice.py`, `marketingAi.test.tsx` |
| AI menulis draf dan ide | selesai; model asli belum | `test_agent_marketing_tools.py`, `test_marketing_ai_text.py`, `phase8.spec.ts` |
| Alat publikasi simulasi dan izinnya dicabut | selesai | `test_agent_tools.py`, `test_policy.py`, `phase1.spec.ts` |

## 2. Lingkungan uji lokal

- Docker Compose project `kbt-office` (12 service) dibangun ulang dari `dfc87d4` dengan **database kosong**. Untuk pytest: empat klaster
  PostgreSQL, Redis, VersityGW, ClamAV, dan sandbox media terpisah.
- Mesin: 4 inti, 15 GB RAM, linux/amd64.
- Tidak ada panggilan ke model asli dan tidak ada biaya.

## 3. Gate otomatis (lokal)

| Gate | Hasil |
|---|---|
| ruff (lint + format), mypy strict | lulus; `no issues found in 414 source files` |
| pytest backend, seluruhnya, milestone 1 dan 2 (`6c1ce89`) | **7.186 lulus, 0 gagal** |
| pytest backend, seluruhnya, milestone 3 sebelum perbaikan review (`3cacb7e`) | tiga bagian, 7.297 tes. Dua bagian lulus penuh. Di bagian ketiga 137 tes terganggu karena saya menjalankan tes lain pada database yang sama; semuanya diulang sendiri: 135 lulus, **2 gagal sungguhan** dan diperbaiki (§5) |
| pytest backend sesudah perbaikan review (`dfc87d4`) | 4.432 tes unit dan lebih dari 350 tes integrasi yang tersentuh lulus. Seluruh suite pada kode akhir dijalankan CI (§8), **belum** di sini |
| pytest dev-idp | 36 lulus |
| eslint `--max-warnings 0`, `tsc --noEmit` | lulus |
| Vitest | **1.029 tes** lulus |
| bandit | tidak ada temuan |
| pip-audit / npm audit | `No known vulnerabilities found, 1 ignored` (pengecualian Pillow Phase 4) / 0 |
| Bundle canary | 3.791 file build dan 360 file sumber: bersih |
| gitleaks, pemindai Unicode tersembunyi, `nginx -t` | lulus |

E2E Playwright (`--trace off`) **[Pasti]**: 105 skenario pada database kosong, 7 menit. Putaran penuh: **99 lulus, 1 gagal, 5 tidak
dijalankan** karena berada setelah yang gagal di berkas yang sama. Yang gagal ada di `phase1.spec.ts`: ia masih menunggu usulan kiriman
sosial berisiko tinggi, padahal alatnya sengaja dicabut di milestone ini. Skenarionya sekarang memeriksa keadaan baru (di Client
Services pesan dan kiriman ditinggalkan untuk orang, dan tidak ada yang perlu disetujui). Berkas itu lalu diulang seluruhnya pada stack
yang sama: **7 lulus**. Jadi setiap skenario pernah lulus pada kode ini, tetapi tidak semuanya dalam satu putaran.

## 4. Pemeriksaan operasional

- **Jejak audit** **[Pasti]**: `make audit-verify` → `entries_checked 474, first_bad_seq null, ok true` setelah semua E2E.
- **Kesehatan** **[Pasti]**: `/readyz` siap, keempat pemeriksaannya `true`; 12 service sehat. `kopi-verify-stock`: 11 barang, tidak ada
  yang berbeda. Semua job media `DONE`. Tidak ada galat di log api, worker, media-worker, dan scheduler.
- **Backup dan pemulihan** **[Pasti]**: `make backup` dan `make restore-drill` → `entries_checked 514, ok true`; `make backup-storage` dan
  `make storage-restore-drill` lulus.
- **Migrasi** **[Pasti]**: `alembic downgrade -1` pada database yang sudah punya gaya bahasa dan draf AI **ditolak** (`a brand voice or a
  drafted post exists: roll forward, or restore from backup`) dan versinya tetap `0014_marketing_ai`. Turun dan naik pada database kosong
  diuji di `test_migrations.py` untuk ketiga migrasi.
- **Layar** **[Pasti]**: layar gaya bahasa dan Minta AI difoto pada lebar 375 dan 1280 dan dilihat; layar milestone 1 dan 2 dilihat waktu milestone itu selesai.

## 5. Bukti bahwa pemeriksaan bisa gagal (non-vakum)

| Pemeriksaan | Kegagalan yang terjadi |
|---|---|
| Perbaikan review milestone 3 | semua tes barunya gagal lebih dulu |
| Suite penuh milestone 3 | menemukan dua kesalahan di tes: kolom kampanye yang memang boleh dibaca worker, dan satu tes yang bergantung pada urutan |
| E2E penuh | menemukan harapan lama di `phase1.spec.ts` (§3) |

## 6. Temuan review dan statusnya

Tiga review independen, satu per milestone. Semua temuan Critical dan Important diperbaiki, masing-masing dengan tes yang gagal lebih
dulu. Perbaikannya sendiri dijaga tes, tidak dibaca ulang oleh reviewer.

| Milestone | Critical | Important | Minor |
|---|---|---|---|
| 1. Kiriman, foto, publikasi | 0 | 2 | 7 |
| 2. Kampanye, biaya, angka | 0 | 2 | 10 |
| 3. Gaya bahasa dan AI | 0 | 4 | 11 |

| Temuan penting | Akibat bila dibiarkan |
|---|---|
| 1: halaman kiriman yang sudah dikirim menghitung ulang harganya | catatan palsu tentang apa yang tayang, dan teks yang tidak disetujui siap disalin |
| 1: "turunkan" dan "jangan diunggah" tidak terlihat di kalender | foto yang haknya dicabut tetap tayang tanpa ada yang tahu |
| 2: angka yang tidak dicatat dijumlahkan sebagai nol | hasil kampanye terlihat lebih buruk daripada kenyataannya |
| 2: kartu di halaman kantor dan daftar di baliknya menghitung hal yang berbeda | orang tidak bisa menemukan yang dihitung kartu |
| 3: "Minta AI" ditawarkan kepada Owner juga di unit Stock Video | membayar satu proses AI yang tidak bisa menulis kiriman |
| 3: keterangan gambar yang kosong dari model menghentikan perencanaan | catatan dan biaya proses hilang, dan prosesnya diulang |
| 3: angka dalam kata yang disambung atau di dalam tagar lolos ("#DiskonLimaPuluhPersen") | penawaran yang tidak pernah dibuat siapa pun |
| 3: kalimat biasa ditolak karena kata yang tidak pernah disebut kepada model | orang membayar dan tidak mendapat apa-apa |

Minor diperbaiki atau dicatat sebagai keputusan (20–23, 37–44, 63–73).

Keputusan pembangun, nomor 1 sampai 73, tercantum di [`BUILD_RULINGS.md`](BUILD_RULINGS.md).

## 7. Belum divalidasi atau belum dikerjakan

- **Mutu tulisan AI dengan model asli** (§0.1).
- **Unggahan sungguhan** ke Instagram, Facebook, atau TikTok. Halaman unggahnya tidak bisa dibuka dari lingkungan ini.
- **Seluruh suite backend pada kode akhir**, sampai CI selesai (§8).
- **Video dari ponsel tetap membawa lokasi.** Menghapusnya berarti menulis ulang video; keputusan pemilik.
- **Sambungan otomatis** (M4) dan penerbitan iklan: tidak disetujui.

## 8. Status GitHub

PR draft 31. Hasil CI untuk commit ini tercantum di PR; laporan ini ditulis sebelum CI selesai. Job backend memakai 63 dari 90 menit
batasnya sebelum Phase 8, dan tesnya bertambah sekitar lima persen.

## 9. Mengulang validasi

```bash
make check
```

```bash
make up
```

```bash
make e2e
```

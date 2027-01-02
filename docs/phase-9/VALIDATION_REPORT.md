# Laporan Validasi — Phase 9 (Keuangan, Knowledge Base, Pencarian, Integrasi)

- **Tanggal:** 2026-12-31 dan 2027-01-01 (WIB).
- **Kode yang divalidasi:** branch `claude/vibrant-wozniak-5rf6hg`. Milestone 1 (Keuangan) pada `451212b` dan `4ff5f62`, milestone 2 dan 3
  pada `1ba5197`.
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan ada di §7. Label
  keyakinan seperti di [`../phase-7/VALIDATION_REPORT_M1.md`](../phase-7/VALIDATION_REPORT_M1.md).
- **Persetujuan:** desain Phase 9 beserta tabel izinnya disetujui pemilik pada 2026-12-31.

## 0. Hal yang perlu diketahui lebih dulu

1. **Angka hasil hanya sebaik biaya yang dicatat.** Selama gaji, sewa, atau listrik belum dicatat, untungnya terlihat terlalu besar. Halamannya
   mengatakannya, tetapi tidak bisa mengisinya.
2. **Ini bukan laporan pajak dan bukan pembukuan resmi.** CSV-nya bahan untuk konsultan pajak.
3. **Apakah AI benar-benar menuruti dokumen belum pernah dicoba dengan model asli.** Semua hasil di bawah memakai simulator. Kasus ujinya ada
   (14 suite, 101 kasus), tetapi biayanya belum diizinkan.
4. **Dokumen yang cocok dikirim ke penyedia AI.** Kata sandi, nomor rekening, dan data pelanggan tidak boleh ditulis di Knowledge Base; aplikasi
   tidak bisa mengenalinya sendiri.
5. **Aplikasi belum siap produksi**, seperti di laporan Phase 6 §0.

## 1. Ringkasan

| Area | Status | Bukti utama |
|---|---|---|
| Biaya dan tagihan, persetujuan di atas Rp 2.000.000, bukti | selesai | `test_finance_expenses.py`, `test_finance_db_security.py`, `financeExpenses.test.tsx`, `phase9.spec.ts` |
| Bulan yang dikunci, tanpa pembuka | selesai | `test_finance_expenses.py`, `test_finance_db_security.py`, `phase9.spec.ts` |
| Hasil per unit, arus kas, piutang, asal setiap angka, CSV | selesai | `test_finance_reports.py`, `finance.test.tsx`, `phase9.spec.ts` |
| Pembatalan penerimaan barang yang salah | selesai | `test_kopi_receipt_voids.py` |
| Knowledge Base: draf, persetujuan orang lain, versi, "Semua unit" | selesai | `test_knowledge_documents.py`, `test_knowledge_db_security.py`, `knowledge.test.tsx`, `phase9.spec.ts` |
| AI membaca potongan dokumen dan menyebut yang dibacanya | selesai; model asli belum | `test_knowledge_passages.py`, `test_agent_adversarial.py`, `phase9.spec.ts` |
| Satu kotak pencarian untuk semua modul | selesai | `test_search.py`, `search.test.tsx`, `phase9.spec.ts` |
| Halaman Integrasi | selesai | `test_integrations.py`, `integrations.test.tsx`, `phase9.spec.ts` |

## 2. Lingkungan uji lokal

- Docker Compose project `kbt-office` (12 service) dibangun ulang dari kode akhir dengan **database kosong**. Untuk pytest: klaster PostgreSQL, Redis,
  VersityGW, ClamAV, dan sandbox media terpisah.
- Mesin: 4 inti, 15 GB RAM, linux/amd64.
- Tidak ada panggilan ke model asli dan tidak ada biaya.

## 3. Gate otomatis (lokal)

| Gate | Hasil |
|---|---|
| ruff (lint + format), mypy strict | lulus; 452 file sumber backend |
| pytest backend, seluruhnya, milestone 1 (`451212b`) | **7.467 lulus, 0 gagal** |
| pytest backend, seluruhnya, kode akhir | **7.861 lulus, 0 gagal**, dibagi tiga jalur paralel |
| eslint `--max-warnings 0`, `tsc --noEmit` | lulus |
| Vitest | **1.148 lulus** (69 berkas) |
| bandit | tidak ada temuan |
| pip-audit / npm audit | `No known vulnerabilities found, 1 ignored` (pengecualian Pillow Phase 4) / `npm audit --omit=dev`: 0 |
| Bundle canary | lulus: 4.199 berkas hasil build, 4 nilai canary |
| gitleaks (seluruh riwayat), pemindai Unicode tersembunyi, `nginx -t` | lulus |

Suite backend terakhir berjalan dari 00:59 sampai 01:43 WIB pada 1 Januari 2027. Container dimulai ulang di tengahnya: dua jalur sudah selesai,
jalur ketiga terputus dan diulang **seluruhnya** pada kode yang sama. Tidak ada tes yang dilewati.

E2E Playwright (`--trace off`) **[Pasti]**: **118 skenario lulus dalam satu putaran**, 7,9 menit, pada database kosong. Putaran itu berjalan
sesudah tengah malam WIB dan sebelum hari kedai berganti pukul 04.00, pada pergantian bulan dan tahun: waktu yang paling sering membuka
kesalahan tanggal.

## 4. Pemeriksaan operasional

- **Jejak audit** **[Pasti]**: `make audit-verify` → `entries_checked 542, first_bad_seq null, ok true` setelah semua E2E.
- **Kesehatan** **[Pasti]**: `/readyz` siap, keempat pemeriksaannya `true`; 12 service sehat. `kopi-verify-stock`: 11 barang, tidak ada yang
  berbeda. Ke-33 job media `DONE`. Tidak ada galat di log api, worker, media-worker, dan scheduler.
- **Backup dan pemulihan** **[Pasti]**: `make backup` dan `make restore-drill` → `entries_checked 542, ok true`; `make backup-storage` dan
  `make storage-restore-drill` → 56 dari 56 berkas sama persis.
- **Migrasi** **[Pasti]**: `alembic downgrade -1` pada database yang sudah punya dokumen **ditolak** (`documents were written: roll forward, or
  restore from backup`) dan versinya tetap `0017_knowledge`. Turun dan naik pada database kosong diuji di `test_migrations.py`.
- **Layar** **[Pasti]**: pencarian, Integrasi, dan Knowledge Base difoto pada lebar 375 dan 1440 dan dilihat; layar Keuangan dilihat waktu
  milestone 1 selesai.

## 5. Bukti bahwa pemeriksaan bisa gagal (non-vakum)

| Pemeriksaan | Kegagalan yang terjadi |
|---|---|
| Perbaikan review milestone 1, 2, dan 3 | tes barunya gagal lebih dulu |
| Suite penuh milestone 3, putaran pertama (dihentikan di tengah karena kodenya berubah) | sepuluh tes gagal. Sembilan menjual sesuatu "hari ini" lalu membaca "bulan ini", dan sesudah tengah malam itu dua hari yang berbeda bagi kedai; aplikasinya benar, tesnya sekarang memakai pukul 12 siang hari usaha yang berjalan. Satu belum mengenal dua izin Knowledge Base |
| CI pada `f05fce7` | satu skenario kampanye gagal pada pukul 00:38 WIB dengan sebab yang sama; diperbaiki |
| `test_edge_config.py` | gagal selama satu saja route pencarian masih menulis kata yang dicari ke log galat |

## 6. Temuan review dan statusnya

Tiga review independen, satu per milestone. Semua temuan Critical dan Important diperbaiki, masing-masing dengan tes yang gagal lebih dulu.
Perbaikannya sendiri dijaga tes, tidak dibaca ulang oleh reviewer.

| Milestone | Critical | Important | Minor |
|---|---|---|---|
| 1. Keuangan | 0 | 5 | 5 |
| 2. Knowledge Base | 0 | 11 | 14 |
| 3. Pencarian, Integrasi, dan perbaikan milestone 2 | 0 | 2 | 11 |

| Temuan penting | Akibat bila dibiarkan |
|---|---|
| 1: penerimaan barang yang salah ketik hanya bisa dikoreksi dengan hitung stok | rugi yang tidak pernah terjadi, dan barang yang terlihat dibayar dua kali |
| 1: uang yang sudah keluar tetapi biayanya masih menunggu atau ditolak tidak disebut | arus kas terlihat lebih baik daripada isi rekening |
| 1: batas persetujuan Rp 2.000.000 dihitung terpisah untuk setiap kampanye | satu biaya besar bisa dipecah ke beberapa kampanye tanpa keputusan pemilik |
| 1: royalti yang hanya melaporkan angka kotor terlihat sebagai nol | pendapatan yang ada dibaca sebagai tidak ada |
| 2: panduan pendek hanya dikirim potongan pembukanya | larangannya tidak pernah sampai ke AI |
| 2: hanya penulis terakhir yang tidak boleh menyetujui | dua orang bisa saling menyetujui tulisan sendiri lewat satu koma |
| 2: versi baru dimulai dari yang sedang berlaku, bukan dari yang terakhir disetujui | koreksi kecil membatalkan versi yang sudah disetujui, tanpa pemberitahuan |
| 2: teks tempelan dari Word ditolak dengan kode yang tidak dimengerti | dokumen tidak pernah masuk |
| 3: nomor revisi draf mulai lagi dari 1 setelah draf dibuang | halaman yang masih terbuka bisa menyetujui teks yang belum dibaca siapa pun di situ |
| 3: Claude disebut "Tersambung" selama prosesnya hidup | kunci yang dicabut atau habis saldonya tetap terlihat baik |

Tabel ini memuat yang paling berat; semuanya, termasuk Minor, ada di keputusan 33–39, 58–67, dan 76–81.

Keputusan pembangun, nomor 1 sampai 81, tercantum di [`BUILD_RULINGS.md`](BUILD_RULINGS.md).

## 7. Belum divalidasi atau belum dikerjakan

- **Apakah AI menuruti dokumen**, dengan model asli (§0.3).
- **Angka Keuangan terhadap pembukuan sungguhan.** Contoh yang diuji dihitung dengan tangan; toko yang sebenarnya belum pernah dicatat.
- **Log audit memuat jumlah biaya**, termasuk gaji, dan dibaca Auditor serta Administrator (keputusan 39). Itu pertanyaan kebijakan untuk pemilik.
- **Integrasi resmi** (media sosial, marketplace, pembayaran, pesan): tidak disetujui.
- **Dokumen dibuat dua kali** bila tombolnya terklik dua kali (keputusan 66); salah satunya dibuang. Tidak ada uang yang ikut.
- **Perbedaan antara dua versi dokumen** tidak ditandai (keputusan 67).
- **Kotak pencarian tanpa indeks** (keputusan 68): cukup untuk ukuran usaha sekarang, belum diukur pada ratusan ribu baris.
- **Dua kelemahan sedang (moderate) di alat pemeriksa kode**, `minimatch` di dalam typescript-eslint. Tidak ikut ke aplikasi; menunggu pembaruan
  Dependabot.

## 8. Status GitHub

PR draft 31. Hasil CI untuk commit ini tercantum di PR; laporan ini ditulis sebelum CI selesai.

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

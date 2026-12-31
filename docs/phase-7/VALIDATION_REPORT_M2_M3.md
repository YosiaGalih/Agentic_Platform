# Laporan Validasi — Phase 7, Milestone 2 dan 3 (Layar, Final, Publikasi dengan Tangan) dan halaman Pelanggan Kopi

- **Tanggal:** 2026-12-31.
- **Kode yang divalidasi:** branch `claude/vibrant-wozniak-5rf6hg` di atas `main` `dfae135`; kepala kode `27fa55d`, lalu satu
  perbaikan kecil di layar koreksi alamat (§3, catatan E2E).
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan ada di §7.
  Label keyakinan seperti di [`VALIDATION_REPORT_M1.md`](VALIDATION_REPORT_M1.md).
- **Persetujuan:** desain Phase 7 disetujui 2026-12-29, kecuali M4. Pemilik meminta semua fitur yang belum jadi dilanjutkan
  (2026-12-31), jadi M2 dan M3 dibangun sebelum uji mutu selesai.

## 0. Hal yang perlu diketahui lebih dulu

1. **Uji mutu belum memutuskan apa pun.** Baru satu dari empat naskah yang jadi dan dinilai layak. Naskah kedua berhenti di batas
   biaya harian. Bila hasil akhirnya kurang dari tiga dari empat, mesin gambarnya harus diganti (DESIGN §17). Layar, final, dan
   publikasi tetap terpakai; tampilan data adegan tidak.
2. **Video dengan banyak adegan lebih mahal dari perkiraan.** Naskah 45 detik dengan sepuluh adegan sudah memakai US$3,77 dan belum
   selesai, sedangkan DESIGN memperkirakan US$2,5–4 untuk dua belas adegan. Perkiraan biaya bulanan kemungkinan besar terlalu
   rendah [Kemungkinan Besar].
3. **Aplikasi tidak mengunggah ke Facebook atau TikTok.** Orang yang mengunggah; aplikasi menjaga persetujuan dan catatannya.
   Sambungan otomatis (M4) butuh akun, pendaftaran developer, dan persetujuan sendiri.
4. **Semua hasil di bawah memakai simulator**, bukan model asli. Tidak ada biaya.
5. **Aplikasi belum siap produksi**, seperti di laporan Phase 6 §0.

## 1. Ringkasan

| Area | Status | Bukti utama |
|---|---|---|
| Layar Video Otomatis: buat, ikuti, tonton, perbaiki, batal, lanjut | selesai | `test_video_api.py`, Vitest, `phase7.spec.ts` |
| Final: file di Aset, unduh, musik, buka lagi | selesai | `test_video_finals.py`, `test_video_final_job.py` (sandbox asli), `phase7.spec.ts` |
| Item stock dari final; yang simulasi atau untuk medsos ditolak | selesai | `test_video_stock_item.py`, tabel gerbang hak |
| Penghapusan file lama (30/90 hari) dan gambar ulang tanpa biaya AI | selesai | `test_video_retention.py` |
| Biaya video terpisah dari agent di halaman biaya dan halaman pemilik | selesai | `test_insights_overview.py`, `insights.test.tsx` |
| Publikasi dengan tangan: minta, setujui, unduh, catat, perbaiki alamat, turunkan | selesai | `test_publications.py`, `test_publications_db_security.py`, `test_publishing_rules.py`, `phase7.spec.ts` |
| Draf teks dari AI | selesai; model asli belum | `test_video_captions.py` (penyedia tiruan) |
| Kopi: halaman Pelanggan dengan tagihan yang belum lunas | selesai | `test_kopi_customers.py`, `kopiCustomers.test.tsx`, `phase5.spec.ts` |

## 2. Lingkungan uji lokal

- Docker Compose project `kbt-office` (12 service) dibangun ulang dari `42cdc76` dengan **database kosong**, lalu image web dibangun
  sekali lagi setelah perbaikan layar koreksi alamat. Untuk pytest: tiga klaster PostgreSQL, Redis, VersityGW, ClamAV, dan sandbox
  media terpisah.
- Mesin: 4 inti, 16 GB RAM, linux/amd64.
- Tidak ada panggilan ke model asli dan tidak ada biaya.

## 3. Gate otomatis (lokal)

| Gate | Hasil |
|---|---|
| ruff (lint + format) | lulus, 656 file sudah terformat |
| mypy strict | `no issues found in 385 source files` (+ 1 file dev-idp) |
| pytest backend, seluruhnya (`e7f5dd4`, sebelum perbaikan review M3) | tiga proses, 1.376 s: **6.960 lulus, 0 gagal** |
| pytest backend, berkas yang tersentuh perbaikan review (`27fa55d`) | **228 lulus**, dan `test_migrations.py` 11 lulus. Seluruh suite pada kode akhir dijalankan CI (§8), **belum** di sini |
| pytest dev-idp | 36 lulus |
| eslint `--max-warnings 0`, `tsc --noEmit` | lulus |
| Vitest | 60 file, **931 tes** lulus |
| bandit | tidak ada temuan |
| pip-audit / npm audit | `No known vulnerabilities found, 1 ignored` (pengecualian Pillow Phase 4) / 0 |
| Bundle canary | 3.556 file build dan 327 file sumber: bersih |
| gitleaks, pemindai Unicode tersembunyi, `nginx -t` | lulus |

E2E Playwright (`--trace off`) **[Pasti]**: **98 passed** (6,2 menit) pada database kosong. Putaran pertama, pada `963b4ed`,
menemukan satu kegagalan: `phase1.spec.ts` masih mengharapkan tool publikasi simulasi di tugas Stock, padahal M3 sengaja
mencabutnya. Tesnya disesuaikan. Setelah foto layar menunjukkan bahwa formulir koreksi alamat memakai nama yang sama dengan
formulir pertama dan tidak punya jalan mundur, keduanya diperbaiki, dan `phase7.spec.ts` diulang: 7 lulus.

## 4. Pemeriksaan operasional

- **Jejak audit** **[Pasti]**: `make audit-verify` → `entries_checked 510, first_bad_seq null, ok true` setelah semua E2E.
- **Kesehatan** **[Pasti]**: `/readyz` 200, keempat pemeriksaannya `true`; 12 service sehat. `kopi-verify-stock`: 11 barang, tidak ada
  yang berbeda. Tidak ada job media yang tertinggal atau gagal, dan tidak ada galat di log api, worker, media-worker, dan scheduler.
- **Backup dan pemulihan** **[Pasti]**: `make backup` (2,2 MB), lalu `make restore-drill` → rantai audit salinan cocok, `OK`.
- **Migrasi** **[Pasti]**: `alembic downgrade -1` pada database yang pernah menyetujui publikasi **ditolak** (`publications were
  approved: roll forward, or restore from backup`) dan versinya tetap `0011_publications`. Itu yang dirancang: catatan publikasi
  tidak boleh hilang karena rollback. Turun dan naik pada database tanpa publikasi diuji di `test_migrations.py`.
- **Layar** **[Pasti]**: layar publikasi dan pelanggan difoto pada lebar 375 dan 1280 dan dilihat satu per satu.

## 5. Bukti bahwa pemeriksaan bisa gagal (non-vakum)

| Pemeriksaan | Kegagalan yang terjadi |
|---|---|
| Perbaikan review M3: tes sebelum kode | 16 tes backend dan 7 tes layar gagal; satu berkas tes unit tidak bisa dimuat karena fungsinya belum ada |
| Perbaikan review M2: tes sebelum kode | keempat temuan penting ditiru dengan tes yang gagal lebih dulu |
| Formulir koreksi alamat | tesnya gagal (`Unable to find … "Batal"`) sebelum tombolnya ada |
| E2E penuh | menemukan harapan lama di `phase1.spec.ts` (§3) |

## 6. Temuan review dan statusnya

Dua review independen, satu per milestone. Semua temuan penting diperbaiki, masing-masing dengan tes yang gagal lebih dulu.
Perbaikannya sendiri dijaga tes, tidak dibaca ulang oleh reviewer.

**M2: 0 Critical, 4 Important.**

| Temuan | Akibat bila dibiarkan |
|---|---|
| Final untuk media sosial atau hasil simulator bisa lolos menjadi barang jualan lewat render Creative Studio | menjual yang tidak boleh dijual |
| Gambar ulang yang gagal tidak bisa dilanjutkan saat AI dijeda | video macet padahal tidak butuh AI |
| Catatan pemeriksaan cuplikan ikut terhapus bersama filenya | alasan "bisa lebih baik" hilang |
| Tindakan yang ditolak membiarkan halaman menampilkan keadaan lama | orang mencoba lagi tanpa tahu sebabnya |

**M3: 0 Critical, 4 Important, 15 Minor.**

| Temuan | Akibat bila dibiarkan |
|---|---|
| Rekaman milik klien bisa terbit bila dibungkus dalam video hasil render | melanggar hak klien |
| Alamat unggahan yang salah tidak bisa diperbaiki | catatan salah selamanya |
| Mengarsipkan aset memunculkan perintah "turunkan" | unggahan yang sah diturunkan |
| Tidak ada tes bahwa file yang disetujui, bukan yang terbaru, yang diserahkan | kerusakan di sana tidak akan ketahuan |

Minor yang ditunda dan keputusan pembangun tercantum di [`BUILD_RULINGS.md`](BUILD_RULINGS.md).

## 7. Belum divalidasi atau belum dikerjakan

- **Mutu, biaya, dan waktu dengan model asli.** Uji mutu berjalan di komputer pemilik. Naskah 4 yang diulang (2026-12-31) melewati
  titik gagalnya yang lama, jadi empat gambar per panggilan cukup kecil untuk model asli, lalu berhenti dengan
  `VIDEO_DAILY_BUDGET_EXCEEDED` setelah US$3,77 [Pasti: keluaran perintah yang disalin pemilik].
- **Draf teks unggahan dengan model asli.** Bentuk permintaannya sama dengan langkah lain; mutunya belum pernah dilihat.
- **Halaman unggah Facebook dan TikTok.** Alamatnya konstanta di layar dan tidak bisa dibuka dari lingkungan ini.
- **Seluruh suite backend pada kode akhir**, sampai CI selesai (§8).
- **Mengubah nama dan telepon pelanggan.** Hanya tambah dan arsip; ini masuk Phase 9.
- **M4** (unggah otomatis), modul Marketing (Phase 8), Keuangan lintas unit, Knowledge Base, pencarian, dan halaman Integrasi (Phase 9):
  baru desain, menunggu persetujuan.

## 8. Status GitHub

PR draft 31. Kepala sebelumnya (`fce62eb`) lulus semua enam job CI; job backend memakai 63 dari 90 menit batasnya, jadi pertumbuhan
tes berikutnya perlu dibagi. Hasil untuk commit ini tercantum di PR; laporan ini ditulis sebelum CI selesai.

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

`phase5.spec.ts` menutup hari usaha, jadi satu database hanya cukup untuk satu putaran E2E per hari. Cara mengosongkan database
lokal ada di `docs/runbooks/KOPI_OPERATIONS.md`.

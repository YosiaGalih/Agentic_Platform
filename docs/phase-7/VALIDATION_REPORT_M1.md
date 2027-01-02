# Laporan Validasi — Phase 7, Milestone 1 (Mesin Video Otomatis)

- **Tanggal:** 2026-12-29.
- **Kode yang divalidasi:** branch `claude/vibrant-wozniak-5rf6hg` di atas `main` `dfae135`; kepala kode `98468fe`
  (`b6143cb` ditambah perbaikan tes; sesudahnya hanya dokumen).
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan ada di §7.
  Label keyakinan: **[Pasti]** berarti ada output perintah, **[Kemungkinan Besar]** berarti inferensi kuat, **[Menebak]**
  berarti asumsi.
- **Persetujuan:** pemilik produk menyetujui `docs/phase-7/DESIGN.md` dengan "Setujui, mulai M1" (2026-12-29). Yang **tidak**
  termasuk: belanja untuk uji mutu, dan sambungan ke Facebook atau TikTok (M4).

## 0. Hal yang perlu diketahui lebih dulu

1. **Belum ada satu pun video yang dibuat dengan model asli lewat aplikasi.** Semua hasil di bawah memakai simulator, yang
   menggambar pola tetap bertanda "SIMULASI". Bukti di laporan ini adalah tentang alur, batas, dan keamanan, bukan tentang mutu
   gambar, kecocokan dengan naskah, atau biaya nyata.
2. **M1 belum punya layar.** Video dibuat lewat perintah terminal (`docs/runbooks/VIDEO_OPERATIONS.md`). Menjadikan final,
   menyimpan ke Aset, mengunduh, dan musik ada di M2; publikasi manual di M3.
3. **Berikutnya bukan M2, melainkan titik keputusan:** uji mutu berbayar, paling banyak US$15, dengan izin terpisah. Bila kurang
   dari tiga dari empat video layak dipakai, pembangunan berhenti di sini (DESIGN §17).
4. **Aplikasi belum siap produksi**, seperti di laporan Phase 6 §0.
5. **Kunci Anthropic yang pernah ditempel di percakapan belum terkonfirmasi dicabut.**

## 1. Ringkasan

| Area | Status | Bukti utama |
|---|---|---|
| Data adegan: bentuk tetap, batas keras, pembaca `path` sendiri, pesan tanpa isi | selesai | `tests/unit/scene/test_model.py`, `test_path.py`, `test_rules.py` |
| Program gambar (Skia) dan pemeriksaan cuplikan | selesai | `tests/unit/scene/test_draw.py`, `test_measure.py`, gambar acuan di `scene/references/` |
| Langkah gambar di sandbox tanpa jaringan | selesai | `test_scene_sandbox.py`, `test_sandbox_container.py`, `test_sandbox_imports.py` |
| Sutradara: simulator dan Claude, satu koreksi, tanpa tool | selesai; model asli belum | `test_video_director*.py` (penyedia tiruan) |
| Anggaran: US$5 per versi, US$8 per hari, cadangan sebelum panggilan | selesai | `test_video_budget.py`, `test_video_pricing.py` |
| Alur versi: pecah adegan otomatis, tiga adegan bersamaan, pemeriksaan, perbaikan | selesai | `test_video_lane.py`, `test_video_projects.py`, `test_video_flow.py` |
| Skema, RLS, izin per proses | selesai | `test_video_db_security.py`, matriks izin |
| Perintah terminal | selesai | `test_video_cli.py`; dijalankan di stack (§4) |

## 2. Lingkungan uji lokal

- Docker Compose project `kbt-office` (12 service) dibangun ulang dari `b6143cb`: PostgreSQL 18, Redis 8, VersityGW, ClamAV,
  sandbox media tanpa jaringan. Container tes terpisah untuk pytest, dengan image sandbox dari kode yang sama.
- Mesin: 4 inti, 16 GB RAM, linux/amd64. Tes backend lokal dibagi ke tiga proses, masing-masing dengan klaster PostgreSQL
  sendiri; CI menjalankannya dalam satu proses.
- Tidak ada panggilan ke model asli dan tidak ada biaya.

## 3. Gate otomatis (lokal)

| Gate | Hasil |
|---|---|
| ruff (lint + format) | `All checks passed!`, 628 file sudah terformat (+ 2 file dev-idp) |
| mypy strict | `no issues found in 366 source files` (+ 1 file dev-idp) |
| pytest backend (PostgreSQL + Redis nyata) | 6.609 tes dalam tiga proses (1.145 s): **6.599 lulus, 10 gagal**. Kesepuluhnya kesalahan di tes, bukan di aplikasi: dua harapan lama dan satu alat bantu tes (8 kasus). Diperbaiki di `98468fe`; berkas terkait dan semua tes video diulang: **971 lulus, 0 gagal** (43 + 414 + 514). Seluruh suite dalam satu proses dijalankan CI (§8) |
| pytest dev-idp | 36 passed (pada `57d6352`; kodenya tidak berubah sejak itu) |
| eslint `--max-warnings=0`, `tsc --noEmit` | lulus |
| Vitest | 56 file, **845 tes** lulus (pada `57d6352`; frontend tidak berubah sejak itu) |
| bandit | tidak ada temuan |
| pip-audit / npm audit | `No known vulnerabilities found, 1 ignored` (pengecualian Pillow Phase 4) / `found 0 vulnerabilities` |
| Bundle canary | 3.349 file build dan 294 file sumber: bersih (pada `57d6352`) |
| gitleaks | `no leaks found` |
| Pemindai Unicode tersembunyi | `no hidden Unicode characters in source files` |
| `nginx -t` (konfigurasi edge) | lulus |

E2E Playwright (`--trace off`) terhadap stack di §2 **[Pasti]**: **89 passed** (4,6 menit). Suite ini menjaga
Phase 0-6; M1 tidak menambah layar, jadi tidak ada E2E baru.

## 4. Pemeriksaan operasional

- **Satu video per ukuran** **[Pasti]**, dibuat lewat perintah di runbook oleh Stock Operator, naskah empat kalimat, 20 detik,
  empat adegan yang dipecah otomatis; kelimanya `READY`:

  | Tujuan, ukuran | Hasil |
  |---|---|
  | Media sosial, vertikal | 1080×1920, 30 gambar/detik, 600 gambar, 1,23 MB |
  | Media sosial, kotak | 1080×1080, 1,07 MB |
  | Media sosial, lanskap | 1,13 MB |
  | Stock, lanskap | 1920×1080, 30 gambar/detik, 600 gambar, 1,00 MB, tanpa tulisan |
  | Stock, vertikal | 1,02 MB |

  Tiga di antaranya diunduh dari alamat tontonnya dan diperiksa dengan `ffprobe` dan mata. Waktunya 27 detik untuk video
  pertama sampai 2 menit 20 detik untuk yang kelima: kelimanya diminta bersamaan, digambar satu per satu, dan tes lain
  sedang berjalan di mesin yang sama. Model asli akan jauh lebih lama, karena yang ini tidak menunggu jawaban AI.
- **Perbaikan** **[Pasti]**: "hapus adegan 2" menghasilkan versi 2 dengan tiga adegan lama yang disalin (`TETAP`), 14 detik,
  `READY`. Versi 1 tetap ada.
- **Penolakan** **[Pasti]**: perbaikan kedua saat satu versi berjalan → `VERSION_IN_PROGRESS`; `retry` pada versi yang tidak
  gagal → `VERSION_NOT_FAILED`; Owner lewat terminal → `PERMISSION_DENIED` (seperti rancangan). `cancel` → `CANCELLED`.
- **Migrasi** **[Pasti]**: pada database berisi data E2E dan delapan versi video, `0009 → 0008 → 0009` berhasil dan semua service
  kembali sehat. Turunnya menghapus semua video dan catatan biayanya, seperti yang ditulis di rencana rollback.
- **Rantai audit** **[Pasti]**: `make audit-verify` → `entries_checked 829, first_bad_seq null, ok true` setelah E2E, dan sama
  setelah migrasi diturunkan dan dinaikkan. `/readyz`: semua pemeriksaan `true`. `kopi-verify-stock`: 22 barang, tidak ada
  yang berbeda. Tidak ada job yang tertinggal di kedua antrean.
- **Backup dan pemulihan** **[Pasti]**: `make backup` (2,9 MB, berisi data video), lalu `make restore-drill` → rantai audit salinan
  cocok, `restore-drill: OK`.
- **Adegan terberat** **[Pasti]**: 1.000 bidang penuh yang diburamkan, dahulu lebih dari tujuh menit tanpa selesai, sekarang
  dihentikan setelah 2,5 detik prosesor dan adegannya disebut terlalu berat.

## 5. Bukti bahwa pemeriksaan bisa gagal (non-vakum)

| Pemeriksaan | Kegagalan yang terjadi |
|---|---|
| Alur versi (Task 6) dan gambar (Task 7) | mutasi sengaja pada kode; yang lolos menghasilkan tes baru |
| Perbaikan review: tes sebelum kode | 18 tes baru atau yang diperketat gagal sebelum kodenya diperbaiki; satu lagi (adegan berat) berjalan lebih dari tujuh menit tanpa selesai |
| Perbaikan review: mutasi | 15 kerusakan sengaja: 13 langsung ketahuan, 2 setelah tesnya dipertajam (prompt yang tidak menjelaskan jawaban yang dikembalikan, dan jam yang tetap menyala setelah satu gambar dihentikan) |
| Tes penuh | menemukan tiga harapan lama yang belum diperbarui: izin Stock Operator, batas waktu jawaban, dan aturan akses di catatan biaya |

## 6. Temuan review dan statusnya

**Review independen M1** (`dfae135..57d6352`): 0 Critical, 5 Important, 12 Minor (2 dinaikkan). Diperbaiki di `b6143cb`, setiap
temuan dengan tes yang gagal lebih dulu:

| Temuan | Akibat bila dibiarkan | Perbaikan |
|---|---|---|
| A. Batas 10 menit untuk satu jawaban terlalu pendek | jawaban panjang diputus, dibayar penuh, dan diulang sampai tiga kali | 20 menit, 10 menit tanpa tanda hidup; jawaban yang melewati batas tidak diulang sendiri |
| B. Ruang jawaban pemeriksaan dan perbaikan tidak memuat proses berpikir model | pemeriksaan dibayar lalu terbuang | 16.000 token |
| C. Koreksi tidak menyertakan jawaban yang ditolak | model menggambar ulang dari nol | jawabannya ikut dikirim (sampai 64 KB) |
| D. Adegan yang sah tetapi sangat berat | seluruh video gagal setelah dibayar, tanpa jalan keluar | gambar dihentikan setelah 2,4 detik, adegannya ditulis ulang; versi yang gagal digambar bisa diperbaiki |
| E. Tidak ada yang menjaga uji mutu di US$15 | dua hari kali US$8 melewati batas | setelan tepatnya di runbook §5 |
| F. "Pindahkan adegan 2 dan 3 ke awal" menghasilkan urutan terbalik | perbaikan berbayar yang keliru | urutan mengikuti kalimat |
| M. Dokumen keamanan menyatakan API tidak bisa mengarang biaya, padahal bisa | batas biaya bisa diakali bila API dikuasai | ditolak database |

Sepuluh minor ditunda dan 59 keputusan pembangun tercantum di [`BUILD_RULINGS.md`](BUILD_RULINGS.md). Perbaikan ini dibuat setelah
review dan dijaga tesnya sendiri, bukan oleh reviewer.

## 7. Belum divalidasi atau belum dikerjakan

- **Mutu, biaya, dan waktu dengan model asli** (sebagian sudah: §10). Termasuk apakah penyedia menerima permintaan persis seperti dibangun, dan apakah
  model bisa menilai satu lembar cuplikan berisi 12 adegan. Butuh izin biaya (maks US$15) dan kunci baru.
- **Komputer pemilik (arm64).** Image sandbox dibangun dan diperiksa di arm64 oleh CI (§8). Sejak 2026-12-31 aplikasinya terbukti
  berjalan di sana (§10).
- **Video 60 detik dengan 12 adegan di stack penuh.** Diuji di tes gambar, belum lewat perintah terminal.
- **Pencabutan kunci Anthropic** yang pernah ditempel di percakapan.

## 8. Status GitHub

PR draft 31. Hasil CI untuk commit yang dikirim tercantum di PR itu; laporan ini tidak menyalinnya karena ditulis sebelum CI
selesai.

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

Untuk videonya, ikuti `docs/runbooks/VIDEO_OPERATIONS.md` §2.

## 10. Uji mutu berbayar: keadaan 2026-12-31 (belum selesai)

Dijalankan pemilik di komputernya sendiri (arm64) dengan model asli. Angkanya dari keluaran `scripts/uji-video.sh` yang disalin
pemilik; penilaiannya dari pemilik.

| Naskah | Hasil | Adegan | Biaya | Waktu | Layak |
|---|---|---|---|---|---|
| 3 (promosi, tegak) | `READY`, prompt `director.v1` | 6, 21 detik | US$1,70 | 7 menit | ya |
| 4 (banyak adegan) | `FAILED` (`SCENE_INVALID`) saat menggambar benda bersama | 10 direncanakan | US$1,78 | 13 menit | belum bisa dinilai |

- **Naskah 4 gagal karena cacat rancangan, bukan karena mutu gambar.** Semua gambar bersama diminta dalam satu jawaban, dan
  jawabannya terpotong [Pasti: `ANSWER_CUT` pada langkah `SYMBOLS` di database pemilik], dua kali di batas 40.000 token
  [Kemungkinan Besar: dua jawaban sepanjang itu berharga US$1,68, sama dengan yang tercatat]. Diperbaiki seperti di DESIGN §21 dan ADR-027 "Perubahan".
- Bukti perbaikannya: empat tes di `test_video_lane.py` gagal pada kode lama dan lulus sekarang; `test_video_drawings.py` menjaga
  pembagian ruangnya untuk 1 sampai 32 gambar. Suite video lengkap 237 tes dan seluruh 4.142 tes unit lulus; di stack lokal
  `ulang` membuat video baru dengan simulator setelah kegagalan yang ditiru.
- CI pada `d9b14d0` merah karena satu dari empat tes itu: caranya menangkap log hanya jalan bila tes lain belum memakai pencatat
  yang sama. Kesalahan di tes, bukan di aplikasi; ditiru dengan urutan CI dan diperbaiki.
- **Belum terbukti:** bahwa empat gambar per panggilan cukup kecil untuk model asli. Tes memakai penyedia tiruan; hanya naskah 4
  yang dibuat ulang yang bisa memastikannya.
- **Sudah terjawab (2026-12-31, siang):** naskah 4 yang diulang melewati langkah gambar bersama dan mulai menulis adegan, lalu berhenti
  di batas biaya harian setelah US$3,77. Lihat [`VALIDATION_REPORT_M2_M3.md`](VALIDATION_REPORT_M2_M3.md) §7.

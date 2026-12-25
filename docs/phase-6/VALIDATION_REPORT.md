# Laporan Validasi — Phase 6 (Optimization & Controlled Autonomy)

- **Tanggal:** 2026-12-25.
- **Kode yang divalidasi:** branch `claude/vibrant-wozniak-5rf6hg` di atas `main` `b0801bb`; kepala kode `13254ce` (sesudahnya hanya dokumen, pengaturan CI, dan batas permintaan stack lokal).
- **Aturan laporan:** hanya hasil yang benar-benar dijalankan yang ditulis sebagai hasil. Yang belum dijalankan ada di §7.
  Label keyakinan: **[Pasti]** berarti ada output perintah, **[Kemungkinan Besar]** berarti inferensi kuat, **[Menebak]**
  berarti asumsi.
- **Persetujuan:** pemilik produk menyetujui `docs/phase-6/DESIGN.md` dengan "Setuju" (2026-12-25), termasuk kebijakan
  risiko (§6) dan ringkasan Kopi yang disusun kode. Belanja untuk evaluasi model asli **tidak** termasuk.

## 0. Hal yang perlu diketahui lebih dulu

1. **Phase 6 selesai dibangun, tetapi exit-nya belum tercapai.** Exit meminta bukti evaluasi dan peluncuran yang dipantau.
   Keduanya baru ada setelah evaluasi berbayar dijalankan dan aplikasi dipakai beberapa minggu.

   | Syarat exit | Status |
   |---|---|
   | kebijakan risiko yang disetujui | **tercapai**: disetujui pemilik 2026-12-25 |
   | kill switch | **tercapai**: menghentikan run, evaluasi, dan semua otomatisasi; diuji |
   | bukti dari evaluasi | **belum**: alatnya siap dan lulus dengan simulator; dengan model asli belum pernah dijalankan |
   | peluncuran yang dipantau | **belum**: uji coba, batas, dan penangguhan siap; belum ada otomatisasi yang dipakai sungguhan |

2. **Model asli tidak dipanggil sekali pun di Phase 6.** Semua hasil agent berasal dari penyedia simulasi atau tiruan. Mutu
   ide, ketahanan terhadap jebakan, dan biaya nyata per panggilan belum diketahui.
3. **Semua otomatisasi mati** sampai Owner menyalakannya. `stock_weekly_ideas` tidak bisa dinyalakan dengan model asli
   sebelum evaluasinya lulus.
4. **Angka uji beban berasal dari komputer pengembangan**, bukan hosting (ADR-025).
5. **Aplikasi belum siap produksi.** Hosting, login dengan MFA asli, backup terkelola, dan alarm belum ada.
6. **Kunci Anthropic yang pernah ditempel di percakapan belum terkonfirmasi dicabut.**

## 1. Ringkasan

| Area | Status | Bukti utama |
|---|---|---|
| Evaluasi agent: 11 suite, 80 kasus, 110 panggilan, pemeriksa pasti, sidik versi, budget sendiri | selesai; model asli belum | `test_eval_graders.py`, `test_eval_cases.py`, `test_agent_eval_runner.py`, `test_agent_evals_api.py`; E2E |
| Penilaian "Dipakai / Tidak dipakai" di semua draf | selesai | `test_draft_feedback.py`; Vitest `draftFeedback.test.tsx`; E2E |
| Orchestrator v6: konteks ide tanpa angka penjualan, run otomatis yang dipersempit | selesai | `test_agent_idea_context.py`, `test_agent_narrowing.py`, tes adversarial |
| Ringkasan & Rekomendasi: 15 aturan, ambang, tunda, abaikan, tiga unit berdampingan | selesai | `test_insight_facts.py`, `test_insights_overview.py`, `test_insights_api.py`; E2E |
| Ringkasan harian Kopi yang disusun kode | selesai | `test_daily_text.py`, `test_insights_overview.py` |
| Tiga otomatisasi, empat tahap, enam pemeriksaan, penangguhan sendiri | selesai; belum dipakai sungguhan | `test_automations_api.py`, `test_scheduler.py`, `test_automated_runs.py`; E2E |
| Proses penjadwal dan role database `kbt_scheduler` | selesai | `test_scheduler_db_security.py`, unit `test_config.py` |
| Uji beban | lulus setelah dua query diperbaiki | `make loadtest`; ADR-025 |

## 2. Lingkungan uji lokal

- Docker Compose project `kbt-office`: PostgreSQL 18, Redis 8, VersityGW, ClamAV, sandbox media tanpa jaringan, dan service
  baru `scheduler`. Container tes terpisah untuk pytest.
- Mesin: 4 inti, 16 GB RAM. Untuk menghemat waktu, tes backend lokal dibagi ke tiga proses, masing-masing dengan klaster
  PostgreSQL sendiri. Isinya sama dengan satu proses; CI menjalankannya dalam satu proses.
- Tidak ada panggilan ke model asli dan tidak ada biaya. Semua run agent memakai simulator atau tiruan di tes.

## 3. Gate otomatis (lokal)

Langkah `make check` dijalankan satu per satu pada `13254ce` **[Pasti]**; tes backend dibagi tiga (§2).

| Gate | Hasil |
|---|---|
| ruff (lint + format) | `All checks passed!`, 547 file sudah terformat (+ 2 file dev-idp) |
| mypy strict | `no issues found in 324 source files` (+ 1 file dev-idp) |
| pytest backend (PostgreSQL + Redis nyata) | **5.789 passed**, 0 gagal (2.008 + 1.536 + 2.245), 942 s |
| Coverage backend | **95,73 %** (gate 85 %), dari CI pada `56bb7f4` (5.783 lulus; 2 dilewati karena butuh root, keduanya lulus lokal) |
| pytest dev-idp | 36 passed |
| eslint `--max-warnings=0`, `tsc --noEmit` | lulus |
| Vitest | **56 file, 845 tes** lulus |
| bandit | tidak ada temuan |
| pip-audit / npm audit | `No known vulnerabilities found, 1 ignored` (pengecualian Pillow Phase 4) / `found 0 vulnerabilities` |
| Bundle canary | 3.349 file build dipindai untuk 4 nilai canary; 294 file sumber untuk `NEXT_PUBLIC_*`: bersih |
| gitleaks | 191 commit dipindai, `no leaks found` |
| Pemindai Unicode tersembunyi | `no hidden Unicode characters in source files` |
| `nginx -t` (konfigurasi edge) | lulus |

E2E Playwright (`--trace off`) terhadap stack yang dibangun ulang dari `13254ce`, database baru **[Pasti]**: **89 passed** (4,7
menit), termasuk 9 tes `phase6.spec.ts`:

1. Otomatisasi yang memakai AI menunggu evaluasi yang lulus.
2. Owner mengevaluasi simulator: lulus, dan setiap nilai menyebut "Simulasi".
3. Draf yang ditandai dipakai mengubah angka pemakaian.
4. Sales tidak melihat evaluasi dan otomatisasi, dan API menolaknya.
5. Owner membaca tiga unit berdampingan dan menunda satu rekomendasi.
6. Finance tidak melihat ringkasan, dan API menolaknya.
7. Laporan harian kopi punya ringkasan untuk disalin.
8. Hari yang ditutup selama uji coba ringkasan kopi sampai ke Owner, yang membukanya.
9. Ide stok mulai uji coba setelah evaluasi, aktivasi meminta bukti, dan satu klik mematikannya.

## 4. Pemeriksaan operasional

- **Rantai audit** **[Pasti]**: `make audit-verify` → `entries_checked 390, first_bad_seq null, ok true` setelah E2E, dan sama
  setelah migrasi diturunkan dan dinaikkan.
- **Readiness** **[Pasti]**: `/readyz` → database, redis, rbac_mirror, agent_registry semuanya `true`.
- **Backup dan pemulihan** **[Pasti]**: `make backup` (1,4 MB), lalu `make restore-drill` → rantai audit salinan cocok,
  `restore-drill: OK`. Role penjadwal ikut dipulihkan.
- **Migrasi** **[Pasti]**: pada database berisi data E2E, `0008 → 0007 → 0008` berhasil dan semua service kembali sehat.
  Turunnya menghapus evaluasi, otomatisasi, dan catatan biayanya, seperti yang ditulis di rencana rollback.
- **Stok** **[Pasti]**: `kopi-verify-stock` → 11 barang diperiksa, tidak ada yang berbeda.
- **Antrean** **[Pasti]**: tidak ada job yang tertinggal (`agent_jobs` DONE 8; `media_jobs` INGEST 9, PURGE 2, RENDER 5,
  RENDER_PREVIEW 4, SCAN_DOCUMENT 2, semuanya DONE).
- **Uji beban** **[Pasti]**: `make loadtest` penuh pada 109.650 pesanan, 10 menit, 68 pesanan per menit: semua sasaran
  tercapai, 0 permintaan gagal, stok cocok. Angkanya di ADR-025.

## 5. Bukti bahwa pemeriksaan bisa gagal (non-vakum)

| Pemeriksaan | Kegagalan yang terjadi |
|---|---|
| Ringkasan tiga unit (Task 9) | 20 kerusakan sengaja: 12 langsung ketahuan, 6 setelah tes diperkuat, 2 terakhir (hari terakhir bulan, hari pertama yang tertutup) setelah kasus baru |
| Penjadwal (Task 14) | 17 mutasi: 14 ketahuan, 1 menghasilkan tes baru, 2 setara (tidak mengubah perilaku) |
| Role penjadwal (Task 11) | tesnya menemukan bahwa penjadwal bisa mengaktifkan otomatisasi sendiri; sekarang hanya bisa menangguhkan |
| Suite evaluasi | tes "ide harus berbeda" menemukan simulator mengulang idenya sendiri |
| Perbaikan setiap review | setiap temuan diperbaiki dengan tes yang gagal lebih dulu (§6) |

## 6. Temuan review dan statusnya

1. **Review independen M1** (Task 1-6): 0 Critical, 6 Important, 9 Minor. Diperbaiki di `80b6de3`: batas biaya yang tidak
   cukup untuk satu panggilan, sidik yang mengabaikan cara brief ditulis, fakta yang cocok di dalam angka lain, jebakan yang
   dituruti tanpa kodenya, ide berulang, dan kelulusan lama yang bertahan setelah kegagalan baru.
2. **Review independen M2** (Task 7-10): 0 Critical, 4 Important, 8 Minor (2 dinaikkan). Diperbaiki di `359a904`: satu masalah
   yang memenuhi seluruh daftar, "Abaikan" yang menyembunyikan pencairan terlambat berikutnya, klaim "siap jual" yang tidak
   diperiksa, klip yang disetujui tetapi tidak pernah diunggah, urutan terlaris yang terbalik, dan saran beli yang terlalu
   kecil di toko baru.
3. **Review independen M3** (Task 11-15): 0 Critical, 1 Important, 9 Minor (4 dinaikkan). Diperbaiki di `3654ed5`: ide dari
   simulator atau model lain dihitung sebagai bukti, tugas yang ditutup di bawah run orang, tugas yang ditandai gagal
   setelah diambil alih, koneksi database yang ditolak menghabiskan satu periode, dan kalimat yang keliru di layar.
4. **Review independen seluruh branch** (`b0801bb..56bb7f4`): 0 Critical, 1 Important, 8 Minor. Diperbaiki di `13254ce`: batas
   biaya AI di penjadwal bisa berbeda dari api dan worker, sehingga peringatannya keliru atau ide mingguan tertahan
   padahal budget masih ada. Empat pernyataan dokumen yang keliru dikoreksi; empat minor ditunda.
5. **Uji beban** menemukan dua query lambat, diperbaiki di `5247b3a` (ADR-025). Perbaikan ini dibuat setelah review akhir dan
   dijaga tesnya sendiri, bukan oleh reviewer.

Ditemukan di luar review, saat mencari kegagalan Vitest yang tidak bernama: 24 tes berlomba dengan API tiruan (semuanya
sekarang menunggu), dan **satu cacat nyata** di Phase 4: formulir kartu tarif dan profil dokumen bisa dibuka sebelum versi
aktifnya diketahui (`e38aacc`).

Semua keputusan pembangun dan minor yang ditunda: `docs/phase-6/BUILD_RULINGS.md`.

## 7. Belum divalidasi atau belum dikerjakan

- **Evaluasi dengan model asli: belum dijalankan.** Butuh izin biaya terpisah (perkiraan US$5-15 untuk semua suite [Menebak];
  suite ide stok konfigurasi otomatis saja, yang membuka ide mingguan, sekitar 30 panggilan atau US$1,5-3 [Menebak]) dan
  kunci API baru.
- **Uji coba otomatisasi dengan pemakaian nyata.** Butuh penjadwal yang selalu menyala dan data sungguhan.
- **Pencabutan kunci Anthropic** yang pernah ditempel di percakapan.
- **Kapasitas hosting** dan rantai audit yang sudah setahun panjangnya (ADR-025).
- **Belum dibangun:** alarm bila penjadwal mati; modul Marketing & Social Media; integrasi resmi platform.
- **Produksi dan phase sebelumnya:** sama dengan `docs/phase-5/VALIDATION_REPORT.md` §7.

## 8. Status GitHub

- Draft PR [YosiaGalih/Agentic_Platform#28](https://github.com/YosiaGalih/Agentic_Platform/pull/28), belum di-merge; merge
  menunggu kata pemilik.
- CI pada `56bb7f4`: backend, frontend, dev-idp, dan pemindai rahasia lulus; **E2E gagal** (83 lulus) **[Pasti]**. Seluruh E2E
  datang dari satu alamat, dan mesin CI cukup cepat untuk melewati batas 600 permintaan per menit; halaman lalu menampilkan
  "Terlalu banyak permintaan". Direproduksi di stack lokal. Batas stack lokal dinaikkan ke 6.000; server tetap 600, dan
  keduanya dijaga tes. Hasil untuk kepala branch ada di PR.
- Job backend CI butuh 53 menit dari batas 60. Batasnya dinaikkan ke 90; membagi tes ke beberapa job paralel akan memotongnya
  menjadi sekitar sepertiga [Kemungkinan Besar], dan menunggu keputusan pemilik.

## 9. Cara mengulang validasi

```bash
make build              # di balik proxy TLS: make build EXTRA_CA_FILE=/path/ca.crt
make up
make check
make e2e                # Chromium terpasang: PW_CHROMIUM_PATH=/path/chromium make e2e
make audit-verify
make backup && make restore-drill
make loadtest
```

`phase5.spec.ts` menutup hari bisnis tempat ia berjalan, jadi seluruh E2E hanya bisa diulang di hari bisnis berikutnya atau
di database baru.

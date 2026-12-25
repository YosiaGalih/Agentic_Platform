# ADR-025 - Uji beban setahun data, dan layanan tetap satu

- Status: Accepted (Phase 6)
- Date: 2026-12-25
- Terkait: `docs/phase-6/DESIGN.md` bagian 5.5; IMPLEMENTATION_PLAN Task 16; `backend/loadtest/` (dan README-nya);
  ADR-001 (modular monolith), ADR-021 (stok sebagai catatan pergerakan), ADR-003 (RLS).

## Context

Desain induk menyebut pemecahan layanan "bila perlu". Tanpa angka, memecah layanan hanya menambah biaya operasi, titik
gagal, dan jalan data baru yang harus dijaga. DESIGN §5.5 menetapkan aturannya: layanan dipecah hanya bila sasaran waktu
gagal, **dan** perbaikan indeks atau query tidak cukup, **dan** satu modul terbukti memakai sebagian besar CPU atau
database.

## Pengukuran

`make loadtest`, 2026-12-25, komputer pengembangan (4 inti, 16 GB; API dua proses, PostgreSQL 18.7, Redis, dan pengunjung
di mesin yang sama), database sendiri dengan role produksi dan RLS.

- **Data:** 365 hari x 300 pesanan: 109.650 pesanan, 324.702 baris, 1.010.804 pergerakan stok, 200 proyek klien, 360
  klip, 6.000 baris royalti; 948 MB.
- **Beban:** 10 kasir, 5 pembaca laporan, dan 10 penonton halaman Owner selama 10 menit. Kasir menyelesaikan **68 pesanan per
  menit**. Puncak kedai sekitar satu per menit, jadi ini jauh di atas sepuluh kali puncak yang diminta.
- **Hasil akhir: lulus.** Tidak ada permintaan yang gagal atau ditolak; `kopi-verify-stock` cocok sebelum dan sesudahnya.

| Permintaan | Jumlah | Median (ms) | p95 (ms) | Maks (ms) | Sasaran p95 (ms) |
|---|---:|---:|---:|---:|---:|
| konfirmasi pesanan | 681 | 100 | 154 | 505 | 500 |
| menu kasir | 681 | 45 | 69 | 425 | 300 |
| laporan harian | 326 | 199 | 289 | 849 | 1000 |
| laporan 31 hari | 326 | 113 | 165 | 263 | 3000 |
| ringkasan tiga unit | 429 | 179 | 279 | 497 | 3000 |
| rekomendasi | 429 | 271 | 407 | 663 | 3000 |

Di tengah pengukuran (satu sampel 20 detik) CPU mesin terpakai sekitar 31 %. Dua proses API memakai kira-kira sebanyak
seluruh proses PostgreSQL; tidak ada satu modul yang menonjol.

**Putaran pertama tidak lulus.** Percobaan satu menit dengan data yang sama melewati dua sasaran. Penyebabnya dua query,
bukan kekurangan kapasitas:

| Permintaan | p95 sebelum | p95 sesudah (10 menit) | Penyebab dan perbaikan |
|---|---:|---:|---|
| rekomendasi | 5.959 ms | 407 ms | umur setiap bahan yang menipis dicari dengan membaca seluruh riwayat stoknya (97 ribu halaman per permintaan); sekarang cukup pergerakan pertamanya, lewat indeks yang sudah ada |
| menu kasir | 489 ms | 69 ms | harga dibaca satu per satu, tiga query per produk; sekarang sekaligus (`prices_on_channel`). Jumlah query tidak lagi bertambah dengan jumlah produk, dan itu dijaga tes |

Angka "sebelum" berasal dari 68 pesanan dalam satu menit, termasuk saat semua orang mulai bersamaan, jadi perbandingannya
kasar. Untuk satu orang tanpa beban lain, rekomendasi turun dari 617 ms ke 285 ms.

## Decision

1. **Aplikasi tetap satu (ADR-001).** Ketiga syarat pemecahan tidak terpenuhi: sasaran tercapai setelah dua query
   diperbaiki, tanpa indeks baru.
2. **Uji beban tidak masuk CI.** Ia butuh sekitar 13 menit, mesin yang tenang, dan angkanya bergantung pada mesin.
   Dijalankan sebelum rilis besar, setelah mengubah query kasir, laporan, atau rekomendasi, dan setelah hosting dipilih.
3. **Satu permintaan yang ditolak pun menggagalkan uji.** Kasir yang ditolak belum terlayani.

## Consequences

- Memecah layanan di kemudian hari butuh angka yang memenuhi ketiga syarat itu.
- **Yang tidak dibuktikan:** kapasitas hosting; jalur lewat proksi dan TLS; login; upload dan render video; riwayat dengan
  pembatalan, refund, produksi, dan opname; serta rantai audit yang sudah setahun panjangnya (uji mulai dengan log kosong).
- Semua orang di skenario memakai alamat IP sendiri. Sebuah kedai di balik satu alamat berbagi batas 600 permintaan per
  menit. Sepuluh kasir pada laju uji ini (68 pesanan per menit) memakai sekitar 340; pada puncak nyata jauh lebih sedikit.
- Dua query rekomendasi (hari yang belum ditutup, pencairan yang belum dicatat) masih membaca seluruh pesanan: sekitar 90
  ms dan 55 ms pada setahun data, dan tumbuh lurus dengan umur kedai. Perlu diperiksa lagi setelah beberapa tahun data.

# Uji beban

Menjawab satu pertanyaan dari `docs/phase-6/DESIGN.md` §5.5: apakah aplikasi tetap cepat pada **setahun data** dan
**lebih dari sepuluh kali** jam tersibuk kedai (300 pesanan per hari, sekitar satu pesanan per menit saat ramai)?

```bash
make loadtest
```

Perintah itu membuat PostgreSQL dan Redis khusus (`kbt-loadtest-pg`, `kbt-loadtest-redis`), mengisi database
`kbt_loadtest`, menyalakan API (dua proses, tanpa proksi), menjalankan skenario 10 menit, lalu menulis
`backend/loadtest/out/report.md` dan `report.json`. Kode keluar 0 hanya bila **semua** sasaran tercapai, tidak ada satu
pun permintaan gagal atau ditolak, dan `kopi-verify-stock` cocok sebelum dan sesudahnya. Database pengembangan dan
database tes tidak disentuh.

| Variabel | Bawaan | Arti |
|---|---|---|
| `LOADTEST_MINUTES` | 10 | lamanya skenario |
| `LOADTEST_DAYS` | 365 | hari riwayat |
| `LOADTEST_ORDERS_PER_DAY` | 300 | pesanan per hari riwayat |
| `LOADTEST_KEEP_DATA` | – | `1`: ukur lagi dengan data run terakhir (hanya pada hari bisnis yang sama) |

Percobaan singkat: `make loadtest LOADTEST_MINUTES=1 LOADTEST_DAYS=30`. Hapus wadahnya dengan `make loadtest-down`.

## Isi

- `database.py`: database dengan role produksi, migrasi asli, dan RLS; tanpa role superuser untuk API.
- `history.py`: riwayat kedai, dihitung dengan `costing.py` milik aplikasi sehingga stok, HPP, dan total cocok.
- `other_units.py`: data klien (240 penawaran, 200 proyek) dan stock (360 klip, 12 laporan royalti).
- `seed.py`: orang dan sesinya, katalog lewat API, lalu riwayat lewat `COPY`.
- `scenario.py`: 10 kasir, 5 pembaca laporan, 10 penonton halaman Owner, dengan jeda seperti orang di depan layar.
- `report.py`: sasaran dan putusannya (unit test: `tests/unit/test_loadtest_report.py`).

## Yang tidak dibuktikan

- Angkanya dari komputer pengembangan (4 inti, API, database, dan pengunjung di mesin yang sama), **bukan** kapasitas
  hosting yang nanti dipilih. Yang terbukti: query dan penguncian sehat pada ukuran data itu.
- Riwayatnya tanpa pembatalan, refund, produksi, dan opname; log audit mulai kosong.
- Setiap orang memakai alamat IP sendiri. Kedai di balik satu alamat berbagi batas 600 permintaan per menit; sepuluh
  kasir di skenario ini memakai jauh di bawah itu.

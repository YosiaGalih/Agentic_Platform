# ADR-024 - Kebijakan risiko otomatisasi, tahap, dan proses penjadwal

- Status: Accepted (Phase 6)
- Date: 2026-12-25
- Terkait: `docs/phase-6/DESIGN.md` bagian 5.4, 6, 8, 9 dan 21; IMPLEMENTATION_PLAN Task 11-15 dan review M3;
  `backend/app/domains/automations/`, `backend/app/scheduler.py`, `agents/narrowing.py`, `agents/run_creation.py`;
  migrasi `0008_controlled_autonomy`; ADR-003 (RLS), ADR-008, ADR-009, ADR-010, ADR-013 (role per proses), ADR-023.

## Context

Desain induk meminta otomatisasi berisiko rendah setelah evaluasi. CLAUDE.md melarang token agent serbaguna (aturan 7),
mewajibkan persetujuan orang untuk tindakan keluar (aturan 4), dan mewajibkan gagal tertutup (aturan 12). Otomatisasi
yang salah berbahaya karena tidak ada orang yang sedang melihat: ia bisa mengulang kesalahan, menghabiskan biaya, atau
terus berjalan atas nama orang yang sudah tidak berwenang.

## Decision

1. **Otomatisasi hanya membuat draf dan pemberitahuan di dalam aplikasi.** Tidak pernah mengirim pesan, memublikasikan,
   mengajukan, menyentuh uang, harga, stok, status, izin, atau menyetujui apa pun. Daftarnya ada di kode
   (`registry.py`), hanya boleh memakai tool berisiko `LOW` tanpa persetujuan, dan API serta penjadwal menolak menyala bila
   daftar itu melanggar. Menambah otomatisasi adalah perubahan kode, ADR, dan persetujuan pemilik.

2. **Tiga otomatisasi:** `kopi_daily_summary` (setelah tutup hari, kalimat dari kode), `stock_weekly_ideas` (Senin 08.00
   WIB, sampai tiga draf ide dari AI), `morning_recommendations` (07.00 WIB, jumlah rekomendasi per unit).

3. **Berjalan atas nama Owner yang menyalakan, bukan akun sistem.** Izin orang itu diperiksa penjadwal setiap akan
   menyala dan diperiksa lagi oleh worker. Izin menyalakan berlaku paling lama 90 hari dan diingatkan tujuh hari
   sebelumnya.

4. **Tahap `OFF` -> `TRIAL` -> `ACTIVE`, dan `SUSPENDED`.** Menyalakan, mengaktifkan, dan memperpanjang butuh Owner dan
   step-up; mematikan boleh Owner atau Administrator kapan saja, tanpa step-up dan tanpa versi. Naik ke aktif butuh bukti
   yang tidak bisa dilewati Owner sekalipun: tiga kali berhasil, atau untuk AI enam ide dinilai, 50 % dipakai, dan nol
   pelanggaran. **Ide hanya menjadi bukti bagi model dan prompt yang menulisnya**, jadi uji coba dengan simulator tidak
   mengaktifkan model asli.

5. **Enam pemeriksaan sebelum menyala** (`gates.py`): tahap dan unit, kill switch, izin penyala, masa berlaku, evaluasi,
   batas per hari dan biaya. Yang tidak bisa dipastikan berarti menunggu, bukan menyala. Kill switch global menghentikan
   otomatisasi tanpa AI juga.

6. **Menangguhkan diri:** langsung bila model mengusulkan tool di luar daftar atau izin kurang; setelah tiga kegagalan
   berturut-turut; atau bila kurang dari 30 % dari sepuluh draf terakhir yang dinilai dipakai. Penghentian oleh orang,
   biaya, atau kill switch bukan kegagalan otomatisasi. Setelah ditangguhkan karena sebab, bukti dimulai dari nol.

7. **Penjadwal adalah proses sendiri dengan role database sendiri (`kbt_scheduler`).** Tanpa kunci AI, tanpa jalan ke
   internet, tanpa port. Role itu membaca kolom yang dibutuhkan aturan (tanpa kontak, rekening, nama pelanggan, atau isi
   draf) dan hanya bisa menulis yang diizinkan otomatisasi yang sedang menyala:
   - tahap hanya bisa digeser ke `SUSPENDED`;
   - task dan run hanya untuk firing yang hidup, atas nama penyalanya, dan API tidak bisa membuat run yang mengaku
     otomatis;
   - satu firing per otomatisasi per periode (batasan unik), jadi dua penjadwal tidak menghasilkan dua;
   - tentang run milik orang ia hanya bisa bertanya "adakah yang aktif di task ini" (`app.task_has_active_run`).

   Yang tidak dibatasi per otomatisasi adalah pemberitahuan di aplikasi: penjadwal yang dikuasai penyerang bisa menulis
   pemberitahuan palsu. Itu diterima sebagai risiko sisa (T-SCH-07), karena tidak ada tindakan yang terjadi dari
   pemberitahuan itu sendiri.

8. **Run otomatis lebih sempit dari run biasa.** Snapshot membekukan daftar tool dan jumlah usulan; `effective_spec`
   menerapkannya di worker untuk rencana dan eksekusi. Blok yang tidak terbaca berarti tidak ada tool sama sekali.

9. **Yang terlewat tidak dikejar.** Tiap jadwal punya jendela (24 jam, sampai 12.00, atau tiga hari); selebihnya dicatat
   "Terlewat". Gangguan database (koneksi hilang atau ditolak, pool penuh) diulang pada putaran berikut dan tidak dihitung
   sebagai kegagalan.

10. **Tugas milik otomatisasi ditutup penjadwal hanya selama masih `ASSIGNED`** dan tidak ada run orang yang aktif di
    atasnya. Memindahkannya ke "dikerjakan" berarti mengambil alih.

## Consequences

- (+) Kesalahan terburuk otomatisasi adalah draf atau pemberitahuan yang tidak berguna; tidak ada akibat di luar aplikasi.
- (+) Penjadwal yang diretas tidak bisa menyalakan apa pun, membaca kontak atau rekening, atau mengubah uang.
- (-) Satu kontainer dan satu secret tambahan.
- (-) Penjadwal hanya bekerja saat server menyala. Di laptop, jadwal pagi sering terlewat; penyelesaiannya hosting.
- (-) Otomatisasi yang sudah aktif lalu berganti model berjalan terus bila model barunya sudah lulus evaluasi sebelum
  jadwal berikutnya, tanpa uji coba baru. Batas biaya, evaluasi, dan aturan 30 % tetap menahan. Sebelum berpindah dari
  simulator ke model asli, matikan dulu otomatisasinya (runbook).
- (-) Owner yang menilai "Dipakai" tanpa membaca tidak bisa dicegah kode.

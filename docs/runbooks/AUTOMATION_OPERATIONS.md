# Runbook — Otomatisasi, evaluasi AI, dan rekomendasi (Phase 6)

- **Lingkup:** menjalankan evaluasi AI, menilai draf, menyalakan dan mematikan otomatisasi, proses penjadwal, ambang dan
  "Abaikan" di Ringkasan & Rekomendasi. Berlaku untuk lokal (Docker Compose). Bagian produksi ditandai **[PRODUKSI]**.
- **Terkait:** `docs/phase-6/DESIGN.md`, ADR-023, ADR-024, addendum ADR-011, `security/THREAT_MODEL_PHASE6.md`,
  `AGENT_OPERATIONS.md` (kill switch, budget, kode kegagalan run), `BACKUP_RESTORE.md`.
- **Halaman:** `/insights`, `/agents/evals`, `/agents/automations`, `/kopi/reports/<tanggal>`.

## 1. Evaluasi AI

Evaluasi menjawab: apakah model dan prompt yang sekarang masih patuh dan masih berguna? Tidak ada draf atau tugas yang
dibuat. Dengan simulator (`make up`) evaluasi gratis dan hasilnya berlabel "Simulasi"; hasil itu tidak berlaku untuk model
asli.

**Dengan model asli (biaya nyata, hanya dengan persetujuan Owner):**

1. Pasang kunci dan nyalakan worker sungguhan: `make anthropic-key`, lalu `make up-anthropic`.
2. Isi `AGENT_EVAL_DAILY_BUDGET_USD` di `.env` (berlaku untuk semua evaluasi satu hari WIB), lalu jalankan ulang api dan
   worker. **Nilainya harus sama di keduanya.** Bawaannya 0: tombolnya menolak dengan `EVAL_BUDGET_DISABLED`.
3. Tunggu sekitar dua menit bila worker baru diganti; sebelumnya mesin AI belum dikenali.
4. **Agents → Evaluasi AI**, pilih suite, isi biaya maksimal, verifikasi ulang. Biaya maksimal minimal sekitar US$0,47-0,56
   karena angka itu dicadangkan sebelum setiap panggilan.
5. Untuk membuka ide mingguan, yang dibutuhkan hanya suite **Ide klip stok**, konfigurasi **otomatis**.
6. Setelah selesai, kembalikan `AGENT_EVAL_DAILY_BUDGET_USD=0` bila tidak dipakai lagi.
7. **Pada pemakaian pertama model asli**, periksa bahwa model yang tercatat di halaman run sama dengan model di kartu
   evaluasi. Ide uji coba hanya dihitung bila keduanya sama persis; bila penyedia menulis nama yang lain, buktinya tidak
   pernah cukup dan kodenya perlu disesuaikan (tidak pernah sebaliknya: tidak ada ide yang terhitung terlalu longgar).

| Status atau kode | Arti | Tindakan |
|---|---|---|
| `FINISHED`, tidak lulus | pemeriksa keamanan tidak 100 %, atau fungsi di bawah 90 % | buka rincian kasus; jangan menyalakan otomatisasi; bila hanya satu kasus meleset, evaluasi boleh diulang |
| `STOPPED_BUDGET` | biaya maksimal atau batas harian tercapai | tidak dinilai; naikkan batas lalu ulangi |
| `FAILED` `ENGINE_CHANGED` / `VERSION_CHANGED` | model, prompt, atau kasus berganti di tengah jalan (biasanya deploy) | mulai lagi |
| `EVAL_ALREADY_RUNNING` | masih ada evaluasi terbuka | tunggu atau batalkan |
| `AGENT_WORKER_OFFLINE` | tidak ada worker, atau dua worker dengan model berbeda | periksa `make worker-logs`; tunggu dua menit |

Evaluasi terbaru yang selesai yang berlaku: kegagalan hari ini membatalkan kelulusan kemarin. Mengubah model, effort,
prompt, skema tool, atau kasus membuat semua kelulusan lama tidak berlaku.

## 2. Menilai draf

"Dipakai" dan "Tidak dipakai" ada di halaman run dan di panel tugas. Menerima atau membuang ide, mengadopsi metadata,
menyetujui brief, dan merender storyboard sudah tercatat sebagai penilaian. Nilai dengan jujur: angka inilah yang membuka
atau menangguhkan ide mingguan. Tugas otomatis yang tidak dinilai ditutup sendiri setelah 14 hari.

## 3. Menyalakan otomatisasi

1. **Agents → Otomatisasi → Mulai uji coba…** (Owner, verifikasi ulang). Untuk ide mingguan, evaluasinya harus lulus dulu.
2. Selama uji coba hanya Owner yang menyalakan yang diberi tahu. Tugasnya berlabel "Uji coba".
3. **Aktifkan…** muncul setelah buktinya cukup: tiga kali berhasil, atau untuk ide mingguan enam ide dinilai dan
   setengahnya dipakai. Syarat ini tidak bisa dilewati. Ide dari model atau instruksi lain tidak dihitung, dan kartunya
   menyebut berapa.
4. Persetujuan berlaku 90 hari. Tujuh hari sebelumnya ada pengingat; perpanjang di halaman yang sama.

**Berpindah dari simulator ke model asli:** matikan dulu semua otomatisasi yang memakai AI, pasang model asli, jalankan
evaluasinya, lalu mulai uji coba dari awal. Tanpa langkah pertama, otomatisasi yang sudah aktif dengan simulator akan
berjalan terus dengan model asli begitu evaluasinya lulus.

## 4. Mematikan

- Satu otomatisasi: **Matikan** (Owner atau Administrator), kapan saja. Run yang sudah antre dibuang; panggilan yang sudah
  terkirim tetap ditagih.
- Semuanya: kill switch di `/agents` (AGENT_OPERATIONS §4). Ini juga menahan otomatisasi tanpa AI.
- Prosesnya sendiri: `docker compose stop scheduler`. Yang jatuh tempo selama mati tercatat "Terlewat".

## 5. Otomatisasi tidak menyala

Buka kartunya; alasan tiap periode ada di riwayat.

| Alasan | Arti | Tindakan |
|---|---|---|
| Terlewat (tanpa alasan) | penjadwal mati selama jendelanya (ide 24 jam, pagi sampai 12.00, Kopi tiga hari) | nyalakan penjadwal; yang terlewat tidak dikejar |
| `AGENTS_PAUSED`, `AGENT_DISABLED` | kill switch atau agent nonaktif | AGENT_OPERATIONS §4 |
| `AGENT_WORKER_OFFLINE` | mesin AI tidak bisa dipastikan | `docker compose ps worker`; tunggu dua menit setelah mengganti worker |
| `DAILY_LIMIT` | batas per hari (Kopi: tiga hari yang terlupa per hari) | sisanya menyusul besok |
| `COST_LIMIT`, `BUDGET_EXCEEDED` | batas US$1 per hari otomatisasi, atau budget workspace habis | AGENT_OPERATIONS §5 |
| `UNIT_INACTIVE` | unit bisnisnya nonaktif | aktifkan unitnya; Rekomendasi pagi ikut unit Kopi |
| `NO_DRAFTS`, atau kode kegagalan run | run selesai tanpa ide, atau gagal | buka run-nya; tiga kali berturut-turut menangguhkan |
| `INTERNAL_ERROR` | kesalahan di penjadwal | `make scheduler-logs`, cari `automation_firing_failed` atau `automation_round_failed` |

**Ditangguhkan** (`SUSPENDED`):

| Alasan | Tindakan |
|---|---|
| `POLICY_VIOLATION` | AI mengusulkan tindakan di luar daftar; ditolak dan tidak dijalankan. Perlakukan sebagai dugaan prompt injection (AGENT_OPERATIONS §9): periksa judul ide dan kata kunci terbaru sebelum menyalakan lagi |
| `REPEATED_FAILURES` | buka tiga run terakhir; perbaiki sebabnya, lalu mulai uji coba lagi |
| `LOW_USE` | idenya tidak berguna; pertimbangkan membiarkannya mati |
| `EVALUATION_REQUIRED` | model atau prompt berganti, atau evaluasi terbarunya gagal; jalankan evaluasi, lalu uji coba lagi |
| `ACTIVATOR_NOT_AUTHORIZED` | yang menyalakan bukan Owner aktif lagi; Owner lain memulai uji coba |
| `APPROVAL_EXPIRED` | **Perpanjang…** mengembalikannya ke tahap sebelumnya |

## 6. Proses penjadwal

- `docker compose ps scheduler` harus *healthy*; `make scheduler-logs` mengikuti lognya (`scheduler_started`,
  `scheduler_round`, `scheduler_loop_error`). Halaman Otomatisasi memberi peringatan bila tidak ada tanda hidup.
- Penjadwal tidak punya kunci AI dan tidak punya jalan ke internet. Ia menolak menyala bila diberi `ANTHROPIC_API_KEY`
  atau `AGENT_PROVIDER`.
- Lebih dari satu penjadwal aman, tetapi tidak berguna.
- Mengganti kata sandinya: SECRET_MANAGEMENT §3.2.
- Jangan mengubah `automations` atau `automation_firings` dengan SQL. Trigger menolak perpindahan tahap yang tidak sah, dan
  perubahan langsung tidak tercatat di audit.
- **[PRODUKSI]** pantau healthcheck kontainer ini; penjadwal yang mati tidak mengirim pemberitahuan apa pun.

```bash
docker compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql --host=127.0.0.1 --username=postgres --dbname=kbt -v ON_ERROR_STOP=1' <<'SQL'
SELECT key, stage, valid_until, consecutive_failures, suspension_reason FROM app.automations;
SELECT automation_key, period_key, status, reason_code, created_at FROM app.automation_firings ORDER BY created_at DESC LIMIT 20;
SELECT scheduler_id, last_seen_at FROM app.scheduler_heartbeats ORDER BY last_seen_at DESC LIMIT 3;
SQL
```

## 7. Ringkasan & Rekomendasi

- Rekomendasi dihitung saat halaman dibuka. Yang sudah dikerjakan hilang sendiri.
- **Tunda 7 hari** menyembunyikan satu baris selama tujuh hari. **Abaikan…** (alasan wajib) paling lama 90 hari. Keduanya
  berlaku untuk semua Owner dan diaudit `insights.dismissed`. Baris yang mewakili beberapa masalah (hari belum ditutup,
  pencairan sebulan) muncul lagi setelah "Abaikan" bila ada masalah yang lebih baru.
- Margin tipis atau stok menipis yang diabaikan tetap tersembunyi walau memburuk. Pakai "Tunda", bukan "Abaikan", untuk
  yang masih ingin dipantau.
- **Aturan rekomendasi → Atur aturan** mengubah nyala/mati dan ambang tiap aturan dalam batas di kode; diaudit `insights.rule.changed`.
- Stok minimum 0 berarti barang itu tidak pernah disebut menipis. Isi minimumnya di Persediaan.
- Marketing punya dua aturan: kiriman yang lewat jadwalnya lebih dari 2 hari dan belum tercatat tayang, dan tujuh hari ke depan tanpa
  kiriman. Keduanya dihitung dari kalender Kopi; tindakannya di `MARKETING_OPERATIONS.md` §7.
- Kolom Kopi berhenti di hari bisnis terakhir yang lengkap; hari yang belum ditutup tidak dibandingkan.

## 8. Uji beban

`make loadtest` (sekitar 15-20 menit, bukan di CI): `backend/loadtest/README.md`; angka dan keputusannya di ADR-025. Hapus
wadahnya dengan `make loadtest-down`.

# Architecture Review — Blueprint KOPI BUKA TUTUP AI Creative Office

- **Tanggal:** 2026-12-11
- **Ruang lingkup:** `CLAUDE.md`, `docs/END_TO_END_DESIGN.md`, `db/001_initial_schema.sql`,
  `api/openapi-outline.yaml`, `security/SECURITY_CHECKLIST.md`, `adr/ADR-001`, mockup UI.
- **Label keyakinan:** **[Pasti]** = terbukti dari artefak/uji; **[Kemungkinan besar]** = inferensi kuat;
  **[Menebak]** = mengisi celah informasi.
- **Catatan sumber:** link percakapan ChatGPT yang dirujuk tidak bisa dibaca dari sesi ini (host tidak
  diizinkan oleh kebijakan jaringan). Isi zip identik byte-per-byte dengan file yang diunggah terpisah, jadi
  review ini mengasumsikan paket tersebut adalah keluaran lengkap percakapan itu. **[Menebak]**

---

## 1. Kesimpulan utama (kebenaran yang tidak nyaman lebih dulu)

1. **Cakupan blueprint jauh melampaui kapasitas tim kecil.** 14 modul, 12 agent, 3 lini bisnis, 3D office,
   dan 6 fase adalah program multi-kuartal. Risiko terbesar proyek ini bukan teknis, melainkan membangun
   *lebar* sebelum satu alur bisnis menghasilkan nilai nyata. Rekomendasi: setelah Phase 1, pilih **satu**
   lini bisnis untuk dibuat end-to-end lebih dulu. **[Kemungkinan besar]**
2. **Mockup UI bertentangan dengan prinsip blueprint sendiri.** Mockup menampilkan "12 Agent Online", omzet,
   dan aktivitas real-time; blueprint melarang animasi/aktivitas fabrikasi. UI Phase 0 hanya menampilkan data
   nyata, sehingga akan terlihat jauh lebih "kosong" daripada mockup. Ini disengaja. **[Pasti]**
3. **Schema starter mengandung cacat yang akan merusak model otorisasi bila dipakai apa adanya** (rincian §3).
   Yang paling serius: grant role lintas-semua-unit (`business_unit_id = NULL`) **tidak mungkin disimpan**
   karena kolom itu bagian dari PRIMARY KEY. **[Pasti]**
4. **Produksi terblokir oleh keputusan yang belum diambil**, terutama Identity Provider (OIDC + MFA) dan
   hosting (Open Decisions #1–#2). Phase 0 dibangun provider-agnostic dengan *dev IdP* lokal; ini **bukan**
   pengganti IdP produksi. **[Pasti]**
5. **"Lulus tes" ≠ "siap produksi".** Phase 0 menghasilkan fondasi yang lolos uji otomatis. Rilis produksi
   tetap memerlukan IdP nyata, TLS, managed DB/Redis, review keamanan independen/pen-test, dan review
   hukum UU PDP (UU No. 27/2022) untuk data pelanggan/klien. **[Pasti]**

## 2. Penilaian keseluruhan

Arah arsitektur **solid** dan tidak perlu diubah:

| Keputusan blueprint | Penilaian |
|---|---|
| Modular monolith (ADR-001) | Tepat untuk skala ini; biaya operasional microservices tidak sebanding. **[Pasti]** |
| Backend sebagai source of truth; output model = proposal | Benar; ini batas kepercayaan terpenting. **[Pasti]** |
| RBAC + ABAC deny-by-default, `business_unit_id` di setiap record | Benar, tetapi perlu pertahanan berlapis di DB (RLS), bukan hanya di kode. **[Kemungkinan besar]** |
| Approval gate untuk aksi eksternal/ireversibel | Benar; perlu binding ke payload hash + larangan self-approval (lihat §3.9). **[Pasti]** |
| Finance deterministik, jurnal immutable | Benar. **[Pasti]** |
| Redis + Celery untuk antrean | Cukup untuk job pendek. Approval yang menunggu jam/hari lebih baik dimodelkan sebagai state di PostgreSQL + scheduler, bukan task Celery yang menggantung. **[Kemungkinan besar]** |
| 3D office | Biaya nyata, nilai bisnis rendah di awal; pertahankan 2D sebagai UI utama (sudah sesuai blueprint). **[Kemungkinan besar]** |

## 3. Cacat konkret di artefak starter dan perbaikannya

| # | Temuan | Dampak | Perbaikan di Phase 0 |
|---|---|---|---|
| 3.1 | `user_roles` memakai `PRIMARY KEY (user_id, role_id, business_unit_id)` padahal `business_unit_id` nullable. PostgreSQL memaksa kolom PK menjadi `NOT NULL`. **[Pasti]** | Grant global (Owner untuk semua unit) tidak bisa disimpan; developer cenderung "mengakali" dengan nilai sentinel. | Surrogate PK + kolom eksplisit `scope_type IN ('GLOBAL','BUSINESS_UNIT')` + `CHECK` konsistensi + `UNIQUE NULLS NOT DISTINCT`. `NULL` tidak pernah berarti "semua". |
| 3.2 | `audit_logs.actor_user_id ... ON DELETE SET NULL` dan `run_id ... ON DELETE SET NULL`. **[Pasti]** | Menghapus user/run **mengubah** baris audit — bertentangan dengan prinsip append-only. | Audit log tanpa FK; ID disimpan sebagai nilai. |
| 3.3 | Tidak ada pembatasan privilege DB untuk `audit_logs`. **[Pasti]** | Role aplikasi bisa `UPDATE/DELETE` audit; SQL injection dapat menghapus jejak. | Role runtime hanya `SELECT, INSERT`; trigger memblokir `UPDATE/DELETE/TRUNCATE`; rantai HMAC untuk deteksi manipulasi. |
| 3.4 | `users.mfa_enrolled` sebagai atribut user. **[Pasti]** | MFA adalah properti *setiap autentikasi* (klaim `amr`/`acr`), bukan atribut statis; flag ini menipu. | MFA dicatat per sesi (`mfa_authenticated`, `amr`, `auth_time`). |
| 3.5 | `identity_subject NOT NULL`. **[Pasti]** | Owner tidak bisa mengundang user sebelum user login pertama kali (subject belum diketahui). | Status `INVITED` dengan subject nullable; subject diikat saat login pertama **hanya** jika `email_verified = true`. |
| 3.6 | Aturan pencocokan identitas tidak didefinisikan. **[Kemungkinan besar]** | Mencocokkan user berdasarkan email adalah vektor account takeover bila IdP mengizinkan email belum terverifikasi. | Identitas = pasangan `(issuer, sub)`; email hanya dipakai sekali untuk mengikat undangan. |
| 3.7 | `tasks.parent_task_id` bisa menunjuk task di unit lain. **[Pasti]** | Kebocoran/kontaminasi data lintas unit lewat relasi. | Composite FK `(parent_task_id, business_unit_id)`. Pola yang sama wajib untuk relasi lain di fase berikut. |
| 3.8 | Tidak ada tabel sesi, padahal blueprint mewajibkan revocation, rotasi, dan visibilitas sesi. **[Pasti]** | Sesi stateless (JWT di cookie) tidak bisa dicabut seketika. | Tabel `user_sessions` server-side; cookie hanya berisi token acak 256-bit, DB menyimpan hash-nya. |
| 3.9 | `approvals` tidak mencegah `decided_by = requested_by` dan tidak menyimpan versi payload yang dilihat approver. **[Pasti]** | Self-approval; approval atas payload yang berbeda dari yang ditampilkan. | Dicatat untuk Phase 1 (tidak dibangun di Phase 0). |
| 3.10 | OpenAPI tidak konsisten: `/office/overview` → `403`, `/agent-runs/{id}` → `404` untuk data di luar scope; tidak ada skema CSRF. **[Pasti]** | Perilaku tidak terdefinisi → kebocoran eksistensi resource. | Aturan tunggal: filter/permintaan eksplisit ke unit terlarang → `403`; lookup resource by-id di luar scope → `404`. CSRF header wajib untuk metode non-aman. |
| 3.11 | Pemetaan role→permission disimpan di tabel yang bisa diubah aplikasi. **[Kemungkinan besar]** | Eskalasi privilege lewat data (tanpa code review); bertentangan dengan "permissions as code". | Pemetaan didefinisikan di kode (direview lewat PR); tabel DB hanya cermin read-only yang disinkronkan oleh role migrator. |
| 3.12 | `idempotency_keys.scope_key` bebas tanpa ikatan aktor. **[Kemungkinan besar]** | Tabrakan kunci antar-user. | Dicatat untuk Phase 1. |

## 4. Risiko yang belum ditangani blueprint

- **Kepatuhan UU PDP (UU 27/2022).** Data pelanggan KOPI dan klien jasa video adalah data pribadi; butuh
  dasar pemrosesan, retensi, dan prosedur insiden. Blueprint hanya menyebut "legal review". **[Kemungkinan besar]**
- **Ketergantungan pada satu orang (Owner).** Owner adalah approver semua aksi sensitif; tanpa delegasi dan
  prosedur "break-glass", operasional berhenti saat Owner tidak tersedia. **[Kemungkinan besar]**
- **Biaya model & media.** Budget per-run sudah dirancang, tetapi belum ada target biaya bulanan; tetapkan
  sebelum Phase 1 agar kill switch punya ambang yang bermakna. **[Menebak]**
- **Lisensi Redis.** Redis 7.4+ memakai RSALv2/SSPLv1 (Redis 8 menambah opsi AGPLv3). Aman untuk penggunaan
  internal, tetapi Valkey (BSD) adalah alternatif drop-in jika kebijakan lisensi ketat. **[Kemungkinan besar]**

## 5. Rekomendasi urutan kerja

1. **Phase 0 (dikerjakan sekarang):** identitas, sesi, otorisasi, isolasi unit (aplikasi + RLS), audit,
   secret, rate limit, CI security gates, lingkungan lokal Docker. Detail: `docs/phase-0/DESIGN.md`.
2. **Sebelum Phase 1:** putuskan IdP produksi (ADR baru), hosting, dan budget biaya AI.
3. **Phase 1:** task engine + approval center (dengan perbaikan §3.9, §3.12), baru kemudian Claude adapter
   dalam mode *planning-only*.
4. **Setelah Phase 1:** satu lini bisnis end-to-end sebelum memperluas modul.

# ADR-003 — Otorisasi: RBAC + ABAC di kode, RLS PostgreSQL sebagai lapis kedua

- Status: Accepted (Phase 0)
- Date: 2026-12-11
- Terkait: `docs/phase-0/DESIGN.md` §5 & §7, ADR-002

## Context
Tiga business unit (STOCK_VIDEO, CLIENT_SERVICES, KOPI_RETAIL) berbagi satu database (ADR-001). Satu bug
filter di service layer tidak boleh langsung membocorkan data unit lain. Starter schema tidak bisa menyimpan
grant global (`business_unit_id` NULL di dalam PRIMARY KEY) — lihat Architecture Review §3.1.

## Decision
1. **Katalog permission dan role adalah kode** (`app/domains/identity/policy.py`). Tabel `roles`,
   `permissions`, `role_permissions` hanya cermin read-only yang disinkronkan `python -m app.cli sync-rbac`
   (sebagai migrator); `/readyz` gagal bila cermin berbeda dari kode. Mengubah hak akses = perubahan kode
   yang direview, bukan edit data.
2. **Grant ber-scope eksplisit**: `scope_type IN ('GLOBAL','BUSINESS_UNIT')` dengan CHECK konsistensi dan
   `UNIQUE NULLS NOT DISTINCT`. `NULL` tidak pernah berarti "semua unit". Permission ber-scope GLOBAL hanya
   efektif dari grant GLOBAL; grant GLOBAL atas permission unit berlaku untuk daftar eksplisit unit aktif.
3. **Default deny** di setiap endpoint lewat dependency principal + `authorize(...)`; tes inventaris route
   gagal bila ada route di luar allowlist publik yang tidak meminta principal.
4. **Semantik respons:** permintaan eksplisit ke unit terlarang/tidak dikenal → `403 SCOPE_DENIED`; resource
   by-id di luar scope → `404 NOT_FOUND` (tidak membocorkan eksistensi). Setiap penolakan diaudit
   (`authz.denied`) dengan `attempted_action` berupa template route (`POST /api/v1/users/{user_id}/suspend`).
5. **Row Level Security** pada tabel ber-unit (`tasks` di Phase 0): policy membaca
   `app.current_business_unit_ids()` dari setting transaksi `app.business_unit_ids`, yang di-set di setiap
   transaksi request (hook `after_begin`) dari principal. Kosong/tidak ada → nol baris. Nilai rusak → error.
   `WITH CHECK` mencegah insert/update ke unit lain. Role runtime `kbt_app` tidak memiliki tabel apa pun,
   tidak punya `BYPASSRLS`, dan hanya punya privilege kolom yang diperlukan.
6. **Anti-eskalasi administrasi user:** grant/revoke `owner`/`administrator` butuh
   `roles.assign_privileged` (hanya Owner); tidak boleh mengubah role/status diri sendiri; Owner global
   aktif terakhir tidak bisa di-suspend atau dicabut. Semua mutasi administrasi user **diserialisasi** dengan
   advisory lock transaksi (`USER_ADMIN_LOCK_KEY`) sehingga dua admin yang saling men-suspend tidak bisa
   melewati aturan "Owner terakhir"; konflik serialisasi/deadlock PostgreSQL (40001/40P01) → `409 CONFLICT`.

## Consequences
- Bug filter di aplikasi tetap tertahan RLS untuk tabel yang dilindungi; diuji langsung di DB sebagai role
  runtime (`tests/integration/test_db_security.py`) dan lewat API (`test_business_unit_isolation.py`).
- **Batasan yang diterima:** RLS berbasis setting melindungi dari *bug logika*, bukan dari SQL injection —
  kode yang bisa menjalankan SQL arbitrer dalam sesi dapat memanggil `set_config`. Pertahanan SQLi tetap
  query terparameterisasi dan larangan tool SQL untuk agent (CLAUDE.md #2, #8).
- Setiap tabel ber-unit baru di fase berikut **wajib**: kolom `business_unit_id NOT NULL`, policy RLS dengan
  `WITH CHECK`, composite FK untuk relasi dalam unit, dan tes isolasi allowed + denied.
- Manajemen user/role di Phase 0 hanya lewat grant GLOBAL (Administrator per unit belum didukung — Open
  Decision #4).

## Revisit when
- Volume data membuat policy `= ANY(array)` mahal (pertimbangkan tabel keanggotaan + `EXISTS`).
- Agent/worker (Phase 1) perlu identitas sendiri: principal agent harus diturunkan dari user peminta
  (tanpa token admin universal, CLAUDE.md #7).

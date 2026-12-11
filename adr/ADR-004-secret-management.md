# ADR-004 — Secret management: file secret, validasi fail-closed, tidak pernah di Git/frontend/log

- Status: Accepted (Phase 0)
- Date: 2026-12-11
- Terkait: `docs/runbooks/SECRET_MANAGEMENT.md`, CLAUDE.md aturan #1 dan #10

## Context
Phase 0 memegang secret dengan dampak tinggi: kredensial database, Redis, client secret OIDC, dan kunci HMAC
audit. Phase 1 akan menambah API key Claude dan token OAuth integrasi. Variabel lingkungan mudah bocor
(`docker inspect`, crash dump, log proses, `.env` yang ter-commit).

## Decision
1. **Sumber secret = file**, satu file per secret, di direktori `KBT_SECRETS_DIR` (Docker/Kubernetes secrets,
   `/run/secrets/<nama>`). Variabel lingkungan dari secret manager tetap didukung (pydantic-settings), tetapi
   stack lokal tidak memakainya. Aplikasi **tidak pernah** membaca file `.env`.
2. **Secret lokal dibuat per mesin** oleh `scripts/dev-secrets.sh` ke `./.secrets` (git-ignored, direktori
   0700): nilai acak, tidak ada default bersama. Setiap container hanya me-mount secret yang ia butuhkan.
3. **Validasi startup fail-closed** (`Settings.problems()`, juga `python -m app.cli check-config`):
   di staging/production wajib https, issuer bukan host lokal/dev, DSN DB dengan TLS, `rediss://`, secret
   ≥ 16 karakter dan bukan placeholder, `ALLOWED_HOSTS` eksplisit, docs API nonaktif. Pesan error tidak
   pernah memuat nilai secret.
4. **Redaksi log tidak bisa dimatikan:** kunci sensitif (password, token, secret, cookie, authorization,
   code_verifier, …), pola token (JWT, `Bearer`, `sk-ant-…`, `ghp_…`, AWS key), kredensial di URL, dan pasangan
   `key=value` sensitif. Access log aplikasi dan edge tidak memuat query string (kode OIDC ada di sana).
5. **Frontend tidak menerima secret apa pun.** Tidak ada variabel `NEXT_PUBLIC_*`; build CI memakai nilai
   *canary* di variabel secret server-side dan gagal bila canary muncul di output build (`make bundle-check`).
6. **Database dan Redis hanya menerima hash:** password role PostgreSQL disetel dari file secret di dalam
   `psql` (tidak muncul di daftar proses/argumen), Redis menyimpan SHA-256 password ACL di config tmpfs.
7. **Pemindaian:** gitleaks atas seluruh riwayat git di CI (`.gitleaks.toml` mengizinkan kredensial sintetis
   tes redaksi berdasarkan nilai persis, bukan per file).

## Consequences
- `docker inspect` tidak menampilkan secret (diverifikasi: tidak ada nilai dari `.secrets/` di metadata
  container mana pun).
- File secret lokal bermode 0644 di dalam direktori 0700 agar dapat dibaca user non-root di container lewat
  bind mount; perlindungan di host bergantung pada direktori 0700. Ini diterima untuk mesin developer, **tidak**
  untuk server bersama.
- Rotasi beberapa secret lokal butuh langkah manual (password DB/Redis diterapkan saat container pertama kali
  dibuat) — prosedur di runbook.

## Revisit when
- Lingkungan staging/produksi dipilih: pindah ke secret manager terkelola (AWS Secrets Manager / GCP Secret
  Manager / Vault) dengan audit akses dan rotasi otomatis; kunci audit idealnya di KMS/HSM.
- Phase 1 menambah API key Claude dan token OAuth: token integrasi disimpan sebagai referensi secret atau
  terenkripsi (envelope encryption), tidak pernah plaintext di DB/log.

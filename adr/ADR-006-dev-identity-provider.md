# ADR-006 — Development identity provider untuk lokal dan E2E

- Status: Accepted (Phase 0, hanya local/test)
- Date: 2026-12-11
- Terkait: `tools/dev-idp/`, ADR-002

## Context
Login hanya lewat OIDC (ADR-002), tetapi IdP produksi belum dipilih (Open Decision #1). Developer dan E2E
butuh IdP yang deterministik, ringan, bisa menyimulasikan login dengan/tanpa MFA, dan tidak memakai akun asli.
Alternatif: Keycloak (berat, konfigurasi MFA rumit), mock-oauth2-server (image JVM eksternal, user tidak
deterministik), atau melewati OIDC di mode dev (berbahaya: jalur kode login yang diuji berbeda dari produksi).

## Decision
`tools/dev-idp/dev_idp.py` (FastAPI, satu file) mengimplementasikan subset OIDC yang dipakai aplikasi dengan
aturan seperti IdP sungguhan: discovery, JWKS (RSA 2048 dibuat di memori saat start), `/authorize` dengan
`redirect_uri` exact match, PKCE S256 wajib, `state`/`nonce` wajib, code sekali pakai 60 detik, `/token`
dengan `client_secret_basic` (perbandingan constant-time), ID token RS256 dengan `auth_time`, `nonce`, `amr`
(`["pwd","mfa"]` bila MFA disimulasikan). Tidak ada sesi IdP: setiap otorisasi menampilkan form, sehingga
`prompt=login`/`max_age=0` (step-up) terpenuhi.

**Pengaman:** menolak start kecuali `DEV_IDP_ENABLED=true` **dan** `APP_ENV` ∈ {`local`,`test`}; client secret
dari file; access log dimatikan; HTML di-escape; CSP ketat. Di sisi API, `Settings.problems()` menolak issuer
lokal/`dev-idp` di luar local/test, dan di staging/production endpoint IdP wajib https.

## Consequences
- Jalur login yang diuji E2E identik dengan produksi (aplikasi tidak tahu sedang memakai dev IdP).
- User demo (`owner@kbt.test`, …, `outsider@kbt.test`) hanya ada di dev IdP dan `seed-dev`; `seed-dev` menolak
  berjalan di luar local/test.
- Dev IdP **bukan** IdP: tidak ada password, tidak ada MFA sungguhan, kunci hilang saat restart. Tidak boleh
  dideploy; image-nya diberi label nama `kbt-dev-idp:dev` dan tidak dipublikasikan ke registry.
- Uji: 36 tes di `tools/dev-idp/tests/` (pengaman start, PKCE, code sekali pakai, kedaluwarsa, redirect URI,
  autentikasi client, XSS escaping).

## Revisit when
- IdP produksi dipilih: tambahkan staging yang memakai IdP sungguhan, dan pertimbangkan menjalankan E2E juga
  terhadap tenant uji IdP tersebut.

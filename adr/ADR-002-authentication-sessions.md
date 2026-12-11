# ADR-002 — Autentikasi: OIDC + BFF dengan sesi server-side

- Status: Accepted (Phase 0)
- Date: 2026-12-11
- Terkait: `docs/phase-0/DESIGN.md` §6, ADR-003, ADR-007

## Context
Semua aksi di platform (termasuk agent di Phase 1) berjalan *atas nama* seorang user dalam scope business
unit tertentu. Blueprint §9.3 meminta OIDC + MFA untuk Owner/Admin, cookie aman, dan revocation. Opsi yang
dipertimbangkan: (a) BFF — browser hanya memegang cookie sesi opaque, token IdP tidak pernah sampai ke JS;
(b) SPA memegang access token; (c) password + TOTP buatan sendiri.

## Decision
1. **OIDC Authorization Code + PKCE (S256) + `state` + `nonce`**, client confidential (`client_secret_basic`).
   Transaksi login disimpan di Redis (`oidc:tx:<sha256(state)>`, TTL 600 s, diambil dengan `GETDEL` = sekali
   pakai) dan diikat ke browser lewat cookie `__Host-oidc_tx` (hash-nya disimpan di transaksi).
2. **Validasi ID token ketat:** allowlist algoritma asimetris (default `RS256`, `ES256`; `none`/HS* ditolak),
   kunci dari JWKS dengan algoritma terikat ke kunci, refresh JWKS sekali bila `kid` tidak dikenal; `iss`
   dibandingkan **byte-per-byte** dengan `OIDC_ISSUER` (juga parameter `iss` RFC 9207 di callback); `aud`/`azp`;
   `exp`/`iat` dengan clock skew 60 s; `nonce`; `auth_time` **wajib** (parameter `max_age` selalu dikirim).
3. **Sesi server-side.** Cookie `__Host-session` (Secure, HttpOnly, SameSite=Lax, Path=/, tanpa Domain) berisi
   token acak 256-bit; database hanya menyimpan SHA-256-nya. Idle 30 menit, absolute 12 jam, *touch* paling
   sering tiap 60 s. Sesi dirotasi saat login; dicabut saat logout, oleh user, oleh admin, dan otomatis saat
   role berubah atau user di-suspend.
4. **MFA** dibuktikan per autentikasi (klaim `amr`/`acr`), bukan atribut user. Role `owner` dan `administrator`
   wajib MFA; grant role tersebut diabaikan pada sesi tanpa MFA (fail closed). **Step-up**: aksi privileged
   (kelola user/role, cabut sesi orang lain) butuh sesi MFA dengan `auth_time` ≤ 15 menit, jika tidak
   `401 STEP_UP_REQUIRED`; re-autentikasi memakai `prompt=login&max_age=0`.
5. **CSRF** (middleware untuk semua metode tidak aman di `/api/`, berlaku otomatis untuk endpoint baru):
   `Origin` (atau `Referer`) wajib sama dengan origin `APP_BASE_URL`; `Sec-Fetch-Site`, bila ada, harus
   `same-origin`; bila cookie sesi ada, header `X-CSRF-Token` wajib dan dibandingkan *constant-time*
   dengan turunan token sesi. **SameSite=Lax tidak dianggap cukup**: origin lain pada *site* yang sama
   (mis. port lain di `localhost`, atau subdomain saudara di produksi) tetap mengirim cookie.
6. **Rate limit (Redis, fixed window):** login/callback 20/menit/IP — **fail closed** (Redis mati →
   redirect `/login?error=unavailable`); API umum 600/menit/IP — **fail open** dengan log error, agar
   gangguan Redis tidak memutus user yang sudah login.
7. **Satu origin.** Browser hanya berbicara dengan origin aplikasi; edge proxy meneruskan `/api/*` ke API
   (ADR-007). Tidak ada CORS. API mempercayai `X-Forwarded-For` **hanya** dari alamat edge
   (`FORWARDED_ALLOW_IPS`); edge menimpa header tersebut dengan alamat peer yang sebenarnya.

## Consequences
- Token IdP tidak pernah terekspos ke JavaScript; XSS tidak bisa mencuri sesi (HttpOnly), walau masih bisa
  bertindak dalam sesi selama halaman terbuka — CSP berbasis nonce menekan risiko ini.
- Sesi bisa dicabut seketika; biaya: satu lookup DB per request (indeks pada `token_hash`).
- Redis menjadi dependensi login (fail closed adalah pilihan sadar).
- Uji: `tests/integration/test_auth_flow.py`, `test_sessions.py`, `test_csrf_and_rate_limits.py`,
  `tests/unit/test_oidc_validation.py`, `test_csrf.py`, `test_return_to.py`; E2E `frontend/e2e/phase0.spec.ts`
  (atribut cookie dan CSRF dari origin lain pada site yang sama, diverifikasi tidak vakum).

## Revisit when
- IdP produksi dipilih (Open Decision #1): konfirmasi nilai `amr`/`acr` untuk MFA, dukungan `auth_time`,
  RFC 9207, dan logout di IdP.
- Ada kebutuhan klien non-browser (mobile/CLI): butuh token terpisah dengan scope sempit, bukan cookie.

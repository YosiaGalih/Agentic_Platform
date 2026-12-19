# ADR-015 — Link delivery dan retensi media

- Status: Accepted (Phase 2)
- Date: 2026-12-19
- Terkait: `backend/app/domains/delivery/{tokens,service,links,redeem}.py`,
  `backend/app/domains/creative/review.py`, `backend/app/domains/media/purge.py`,
  `frontend/src/components/delivery/RedeemView.tsx`, `frontend/src/lib/{redeem,media,focus}.ts`,
  `docs/phase-2/DESIGN.md` §5.4, §5.5, §14, §15; END_TO_END_DESIGN §14 #10 dan #11; ADR-005

## Context
Versi video yang disetujui harus sampai ke klien. Phase 2 tidak punya akun klien: portal klien adalah
keputusan terbuka (END_TO_END §14 #11). Klien membuka link dari pesan yang dikirim tim lewat kanal mereka
sendiri, jadi aplikasi tidak mengirim pesan keluar (CLAUDE.md aturan 4).

Link seperti itu adalah *bearer token*. Siapa pun yang memegangnya bisa mengunduh. Karena itu, link harus:
- bisa dicabut;
- dibatasi masa berlaku dan jumlah unduhannya;
- tidak membocorkan rahasianya ke log, database, atau header `Referer`.

Hasil yang dikirim juga harus tetap versi yang disetujui, dengan hak pakai semua input dikonfirmasi (§5.5).
Retensi media dan data unduhan juga harus diputuskan (END_TO_END §14 #10).

## Decision
1. **Link = id publik + rahasia 256-bit di *fragment*.** Bentuknya `https://<host>/d/<link_id>#<secret>`.
   - Browser tidak pernah mengirim fragment, jadi rahasia tidak masuk log edge maupun API.
   - Hanya SHA-256 rahasia yang disimpan, dan rahasia ditampilkan sekali saat link dibuat.
   - Halaman publik membaca fragment, menghapusnya dari address bar dengan `history.replaceState`, lalu
     mengirim rahasia di body `POST /api/v1/deliveries/{id}/redeem` dengan `credentials: "omit"`.
   - Browser mungkin sudah mencatat alamat lengkap sebelum fragment dihapus. Salinan itu dibatasi oleh masa
     berlaku, jatah unduhan, dan pencabutan.
2. **Syarat link.**
   - Dibuat dengan `deliveries.manage` di unit proyek ditambah step-up MFA, hanya untuk versi yang saat ini
     disetujui, dan hanya bila setiap input versi itu berhak pakai `CONFIRMED`.
   - Masa berlaku 1–720 jam (default 72). Unduhan 1–20 (default 5). Maksimal 10 link aktif per proyek.
   - Pencabutan butuh `deliveries.manage` tanpa step-up, karena hanya mengurangi akses.
   - Pembuatan tanpa `Idempotency-Key`. Jawaban ulang harus memuat rahasia yang sama, padahal yang disimpan
     hanya hash-nya. Link yang hilang karena retry tetap terlihat di daftar dan bisa dicabut.
3. **Redeem memeriksa ulang semuanya setiap kali.** Urutannya:
   1. rate limit Redis per IP dan per link (masing-masing 30 per 10 menit), dihitung sebelum link dibaca;
   2. link dikunci `FOR UPDATE`;
   3. link terkunci;
   4. rahasia, dibandingkan dengan waktu konstan;
   5. dicabut, habis, atau kedaluwarsa;
   6. versi masih yang disetujui;
   7. file `CLEAN`;
   8. semua input `CONFIRMED`.

   Bila lolos, hitungan unduhan naik dalam transaksi yang sama, lalu API mengembalikan URL GET bertanda
   tangan 5 menit dengan `Content-Disposition: attachment`. Rahasia salah yang ke-10 mengunci link untuk
   selamanya; hitungan disimpan di database.
4. **Satu jawaban untuk semua penolakan:** 404 `DELIVERY_UNAVAILABLE` dengan body yang sama. Sebab
   sebenarnya dicatat sebagai berikut.
   - Penolakan untuk link yang ada diaudit (`delivery.link.redeem_denied`, lewat `record_independent`).
   - Redeem untuk id yang tidak ada **hanya di-log**. Siapa pun bisa mengirim id acak, dan satu entri audit
     per percobaan akan membanjiri rantai audit yang ditulis berurutan. Phase 0 memperlakukan callback login
     palsu dengan cara yang sama.
   - 429 hanya di-log.
   - Tanpa Redis, redeem gagal-tertutup (503).
5. **Urutan kunci: proyek (`FOR NO KEY UPDATE`), lalu link (`FOR UPDATE`).**
   - Persetujuan versi dan pembuatan link mengikuti urutan itu.
   - Redeem hanya mengunci link dan membaca proyek tanpa kunci, sehingga tidak ada urutan terbalik.
   - Dua pembuatan bersamaan tidak melewati batas 10, dan persetujuan yang bersamaan dengan redeem selesai
     dalam urutan mana pun. Keduanya dikunci tes konkurensi.
6. **Siklus hidup terhadap review.**
   - Menyetujui versi lain mencabut link aktif ke versi lama (`SUPERSEDED`, satu event audit per link).
     Dialog persetujuan menyebut jumlahnya lebih dulu.
   - Membuka kembali proyek **tidak** mencabut link. Proyek tetap menamai versi yang disetujui sampai versi
     lain disetujui, jadi klien masih bisa mengunduh versi yang sudah mereka terima selama revisi berjalan.
7. **Halaman publik tidak me-redeem otomatis.** Membuka link, pratinjau link di aplikasi chat, atau memuat
   ulang halaman tidak memakai jatah.
   - Unduhan memakai klik `<a download>`, sehingga storage yang menolak URL meninggalkan halaman apa adanya.
   - "Unduh lagi" memakai ulang URL yang masih berlaku, dan hanya URL ber-origin sama yang diikuti.
8. **Retensi (default, dapat dikonfigurasi):**
   - objek incoming dan upload intent yang tidak selesai: 24 jam;
   - objek karantina: 30 hari;
   - media versi yang berakhir `REJECTED`/`QUARANTINED`: dihapus saat keputusan itu dibuat;
   - aset bersih dan hasil render: sampai diarsip. Aset yang diarsip tidak dihapus otomatis di Phase 2;
   - `delivery_downloads`: hanya jaringan klien (/24 IPv4, /48 IPv6), dihapus setelah 1 tahun;
   - catatan audit tidak pernah dihapus oleh purge.

## Consequences
- (+) Klien mengunduh tanpa akun, dan rahasia tidak muncul di log, database, daftar link, maupun `Referer`.
- (+) Setiap redeem memeriksa ulang persetujuan dan hak pakai, jadi mencabut hak pakai atau menyetujui versi
  lain langsung menghentikan link lama.
- (+) Semua sebab penolakan terlihat oleh operator (audit atau log), tetapi tidak oleh pemegang link.
- (−) **Link yang diteruskan bisa dipakai siapa pun** sampai kedaluwarsa atau jatahnya habis. Tidak ada
  autentikasi penerima sampai ada portal klien (§14 #11).
- (−) **Siapa pun yang tahu id link bisa menguncinya** dengan 10 rahasia salah. Id ada di path URL dan tidak
  rahasia. Penanganannya adalah membuat link baru; banyak link terkunci diperlakukan sebagai insiden
  (runbook MEDIA_OPERATIONS §12).
- (−) URL unduhan yang sudah diterbitkan tetap berlaku sampai 5 menit setelah link dicabut.
- (−) Rate limit per IP memakai alamat penuh, jadi satu /64 IPv6 memberi banyak alamat. Limit per link dan
  penguncian tetap membatasi tebakan. Kunci per /64 adalah tindak lanjut.
- (−) Route publik belum dilindungi WAF/CDN. **[PRODUKSI]** rate limit di edge atau WAF untuk redeem.
- (−) Audit menyimpan IP lengkap setiap event, termasuk redeem. Masa simpan dan pseudonimisasinya masih
  keputusan terbuka (ADR-005).

## Alternatif yang ditolak
- **URL storage bertanda tangan berumur panjang langsung ke klien:** tidak bisa dicabut, tidak dihitung, dan
  tidak memeriksa ulang persetujuan atau hak pakai.
- **Rahasia di path atau query:** tercatat di log edge dan bisa bocor lewat `Referer`.
- **Redeem otomatis saat halaman dibuka:** bot pratinjau link akan memakai jatah unduhan.
- **Akun klien atau portal sekarang:** menunggu keputusan §14 #11. Link tetap berguna sesudahnya untuk
  penerima tanpa akun.
- **`<dialog>` bawaan browser untuk dialog keputusan:** jsdom (lingkungan Vitest) belum punya `showModal`, jadi
  perilaku fokusnya tidak bisa diuji. Fokus dikelola `useFocusTrap` (`frontend/src/lib/focus.ts`): Tab
  berputar di dalam dialog, dan fokus kembali ke pembukanya saat dialog ditutup.

# Uji mutu video dengan Claude asli

- **Tujuan:** Anda menilai apakah video buatan Claude layak dipakai. Lanjut ke M2 bila minimal **tiga dari empat** layak
  (`docs/phase-7/DESIGN.md` §17).
- **Izin:** paling banyak US$15 (2026-12-29). Perkiraan ±US$11 [Menebak].
- **Tempat:** komputer Anda sendiri. Kunci Anthropic tidak boleh lewat chat, dan sesi cloud tidak punya tempat aman untuknya.
- **Waktu:** ±5-15 menit per video [Menebak]. Batas aplikasi US$8 per hari, jadi ujinya bisa perlu dua hari.

Setiap kotak di bawah adalah satu perintah di terminal VS Code, di folder proyek, dengan Docker Desktop menyala. Bila sebuah
perintah gagal, berhenti di situ dan salin pesan errornya ke percakapan.

## Sisa uji dengan satu perintah (2027-01-02)

Naskah 3 sudah layak, naskah 4 berhenti karena batas harian, naskah 1 belum dibuat. Tiga kotak ini menyelesaikan semuanya. Kunci
dan video yang sudah ada tetap tersimpan, dan database lokal diperbarui sendiri.

1. Ambil aplikasi terbaru.

   ```bash
   git pull
   ```

2. Nyalakan dengan Claude asli. Angka 8 menaikkan batas per video selama uji ini, karena video 10 adegan tidak selesai dengan US$5.
   Batas seluruh uji tetap US$15. Pertama kali agak lama karena membangun ulang.

   ```bash
   VIDEO_VERSION_BUDGET_USD=8.00 make up-anthropic
   ```

3. Selesaikan.

   ```bash
   scripts/uji-video.sh selesaikan
   ```

Perintah itu meneruskan naskah 4, meminta satu perbaikan untuk naskah 3 (`perbaikan-3.txt`), membuat naskah 1, lalu menulis
ringkasannya. Setiap langkah hanya mulai bila sisa uangnya cukup untuk menyelesaikannya.

| Yang tertulis | Yang dilakukan |
|---|---|
| "Batas biaya hari ini habis" | jalankan perintah yang sama besok |
| "BERHENTI" | salin semua teksnya ke percakapan, jangan dicoba lagi dulu |
| "Selesai" | salin semua teksnya, tonton berkas di folder `.uji-video/asli`, lalu jawab layak atau tidak per naskah (bagian D) |

Terminalnya boleh ditutup di tengah jalan: videonya tetap dibuat, dan perintah yang sama melanjutkan dari situ.

## A. Gratis dulu: pastikan aplikasinya jalan

1. Ambil kode mesin videonya.

   ```bash
   git fetch origin claude/vibrant-wozniak-5rf6hg
   ```

   ```bash
   git switch claude/vibrant-wozniak-5rf6hg
   ```

2. Bangun dan nyalakan. Pertama kali bisa lama karena membangun dari awal.

   ```bash
   make up
   ```

3. Aktifkan akun yang membuat videonya. Cukup sekali: buka <http://localhost:3000>, klik **Masuk dengan SSO**, pilih
   `stock@kbt.test` (Stock Operator Demo), lalu **Masuk**. Bila browser masih masuk sebagai akun lain, keluar dulu. Setelah
   halaman depannya terbuka, akun itu aktif dan boleh keluar lagi.

4. Buat satu video latihan. Tidak memakai uang; gambarnya pola tetap bertanda "SIMULASI".

   ```bash
   UJI_SIMULASI=1 scripts/uji-video.sh buat 3
   ```

   Di akhir, videonya tersimpan sebagai berkas di folder `.uji-video` dan tempatnya tertulis. Putar berkas itu; di Mac dengan
   perintah `open` yang ikut tertulis. Bila videonya berjalan, komputer Anda siap. **Bila tidak, jangan lanjut ke B.**

## B. Kunci

Langkah 1-4 di Claude Console, sebagai admin organisasinya. Nama tombolnya dari halaman bantuan Anthropic per 2026-12-31; layarnya
bisa sedikit berbeda.

1. **Cabut kunci lama** yang pernah ditempel di chat: <https://platform.claude.com/settings/keys>, tanda titik tiga di samping
   kuncinya, **Delete API key**.
2. **Buat workspace** khusus uji ini: <https://platform.claude.com/settings/workspaces>, **Create workspace**, misalnya bernama
   `uji-video`.
3. **Pasang batas US$15** di workspace itu: <https://platform.claude.com/spending/spend-limits>, bagian **Workspace limits**, pilih
   `uji-video`, lalu **Set limit** di samping **Monthly spend limit**. Ini penjaga terakhir bila aplikasi salah hitung.
4. **Buat satu kunci**: <https://platform.claude.com/settings/keys>, **Create key**. Isi **Scope** dengan workspace `uji-video`,
   **bukan** organisasi. Kunci untuk seluruh organisasi ditolak (`MODEL_ERROR`), karena aplikasi tidak menyebut workspace di
   setiap permintaan, dan batas US$15 tadi tidak menjaganya.
5. Masukkan kuncinya lewat perintah ini. Ketikannya tidak terlihat; itu memang begitu.

   ```bash
   make anthropic-key
   ```

6. Nyalakan ulang dengan Claude asli. Mulai dari sini setiap video memakai uang. Jangan menjalankan agent lain selama uji.

   ```bash
   make up-anthropic
   ```

## C. Empat video

| Nomor | Jenis | Isi | Bentuk |
|---|---|---|---|
| 1 | stock, tanpa teks | kopi panas di dekat jendela saat hujan | mendatar |
| 2 | stock, tanpa teks | perjalanan pesanan toko kecil sampai ke rumah pembeli | mendatar |
| 3 | promosi | es kopi susu gula aren | tegak |
| 4 | promosi, banyak adegan | sehari di Kopi Buka Tutup | tegak |

Naskahnya di `docs/phase-7/uji-mutu/naskah-1.txt` sampai `naskah-4.txt`. Boleh Anda ganti dengan naskah sendiri **sebelum**
videonya dibuat, asal jenisnya tetap.

Buat satu per satu, ganti angkanya:

```bash
scripts/uji-video.sh buat 3
```

Bila perlu perbaikan, paling banyak dua kali per naskah:

```bash
scripts/uji-video.sh perbaiki 3 "gelasnya lebih besar dan warnanya lebih hangat"
```

| Perlu | Perintah |
|---|---|
| mencari berkas videonya lagi | `scripts/uji-video.sh lihat 3` |
| meneruskan yang berhenti karena batas harian habis (besoknya) | `scripts/uji-video.sh lanjut 3` |
| mulai dari awal bila videonya gagal dan belum pernah jadi | `scripts/uji-video.sh ulang 3` |

**Bila tertulis "Gagal", jangan langsung mencoba lagi.** Salin seluruh teksnya ke percakapan dulu: sebabnya ikut tertulis, dan
mencoba lagi memakai uang. `ulang` membuat video baru dengan batas baru yang utuh; biaya video yang gagal tetap dihitung dalam
US$15.

### Mengambil perbaikan aplikasi di tengah uji

Hanya saat tidak ada video yang sedang dibuat. Kunci dan video yang sudah ada tetap tersimpan.

```bash
git pull
```

```bash
make up-anthropic
```

**Berhenti lebih awal bila dua naskah sudah jelas tidak layak setelah diperbaiki.** Tiga dari empat tidak mungkin tercapai lagi, jadi
sisa uangnya tidak perlu dipakai.

## D. Menilai

Untuk setiap naskah jawab satu pertanyaan: *apakah versi terbaiknya akan saya unggah atau jual apa adanya?* Ya berarti layak.
"Lumayan untuk AI" berarti tidak.

Salin keluaran perintah ini ke percakapan, bersama ya/tidak untuk setiap nomor dan alasannya satu kalimat. Isinya tidak memuat
kunci atau alamat video.

```bash
scripts/uji-video.sh hasil
```

## E. Setelah selesai

```bash
make up
```

```bash
scripts/anthropic-key.sh --remove
```

Lalu cabut kunci uji di Claude Console. Tetap di branch ini sampai pull request-nya digabung: database lokal Anda sudah memakai
susunan baru, dan kode `main` yang lama menolaknya.

## Cara uangnya dijaga

| Penjaga | Batas |
|---|---|
| Aplikasi, dicadangkan sebelum setiap panggilan ke Claude | batas versi yang disebut perintah ujinya, US$8 per hari WIB |
| `scripts/uji-video.sh`: satu per satu, dan setiap versi diberi batas sebesar sisa uang uji, paling banyak US$5 untuk video baru, US$3 untuk perbaikan, US$8 untuk versi yang diteruskan | US$15 seluruh uji |
| Batas belanja workspace di Anthropic | US$15, di luar aplikasi |

Versi baru tidak dimulai bila sisanya di bawah US$2,50 (perbaikan: US$1,50), karena video yang berhenti di tengah hanya
membuang uang. Jadi uji bisa berhenti sebelum US$15 habis. Itu disengaja.

Naskah pembanding dengan model separuh harga (DESIGN §17) **tidak** termasuk di sini. Hasilnya tidak menentukan lulus, jadi
diputuskan sesudah nilai empat video ini ada.

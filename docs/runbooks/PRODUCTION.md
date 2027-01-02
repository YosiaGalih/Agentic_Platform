# Runbook — Memasang dan mengurus kantor di server sungguhan

- **Terkait:** `docker-compose.production.yml`, `scripts/server.sh`, ADR-034, `BACKUP_RESTORE.md`, `SYSTEM_HEALTH.md`, `SECRET_MANAGEMENT.md` §4,
  `INCIDENT_RESPONSE.md`, `PRIVACY_OPERATIONS.md`.
- **Untuk siapa:** orang yang mengurus servernya. Ia mengetik perintah di terminal server; selebihnya dilakukan di browser.
- **Status:** perintah `scripts/server.sh` di §3 sampai §10 dijalankan sungguhan pada 2027-01-01 dalam mode produksi, dengan browser (`scripts/rehearse-server.sh`),
  termasuk pemulihan yang terputus di tengah dan pembaruan yang dibatalkan. Yang **belum** terbukti disebut di §12.

## 1. Yang perlu diketahui sebelum mulai

- **Harus ada satu orang yang mengurus server.** Kata sandi yang lupa dan HP yang hilang hanya bisa dibereskan dari terminal server.
- **Cadangan di server yang sama tidak menolong kalau disknya rusak.** Menyalinnya ke tempat lain adalah tugas Anda (§6).
- **Sandi cadangan yang hilang berarti cadangan hilang.** Tidak ada yang bisa membukanya lagi, juga pembuat aplikasi ini.
- **Alamat masuk tidak bisa diganti setelah kantornya pertama kali menyala.** Semua akun terikat padanya. Alamat kantor bisa (§11).
- **AI tidak ikut menyala.** Kantor berjalan penuh tanpa AI. Memasangnya berarti mulai membayar per pemakaian (§9).
- Aturan data pribadi dan isi dokumen pajak belum diperiksa ahli hukum atau pajak. Periksakan sebelum memakainya dengan pelanggan sungguhan.

## 2. Yang disiapkan

| Apa | Ukuran atau contoh |
|---|---|
| Server (VPS) Ubuntu 24.04 | 4 CPU, **8 GB memori**, disk 80 GB atau lebih (20 GB untuk aplikasi, sisanya video dan cadangan) |
| Satu domain, dua nama di bawahnya | `kantor.domainanda.com` dan `masuk.domainanda.com`, keduanya catatan **A** ke alamat IP server. Jangan membuat catatan AAAA |
| Alamat email | tempat pemberi sertifikat HTTPS menulis bila ada masalah |
| Pengelola kata sandi, atau kertas di tempat aman | untuk sandi cadangan |
| Tempat lain untuk salinan cadangan | komputer kantor, atau penyimpanan di penyedia lain |
| HP setiap orang | dengan Google Authenticator atau sejenisnya |

Diukur saat menganggur: seluruh paket memakai sekitar 2,3 GB memori. Sisanya untuk pengolahan video (sampai 4 GB) dan saat pemindai virus memuat
daftar baru (sekitar dua kali lipat selama semenit).

**Firewall** di panel penyedia server: buka hanya port 22 (terminal), 80, dan 443. Port lain tidak dipakai dari luar.

## 3. Memasang

Masuk ke terminal server. Pakai **pengguna yang sama terus**: `root`, atau pengguna yang boleh memakai Docker. Jangan berganti-ganti dengan `sudo`.

**3.1 Pasang Docker dan alat kecilnya.** Docker dari petunjuk resminya untuk Ubuntu (https://docs.docker.com/engine/install/ubuntu/), lalu:

```bash
sudo apt-get install -y git openssl cron
```

Kalau Anda bukan `root`, izinkan pengguna Anda memakai Docker, lalu keluar dan masuk lagi:

```bash
sudo usermod -aG docker "$USER"
```

Samakan jam server dengan jam toko, supaya cadangan malam benar-benar dibuat malam hari:

```bash
sudo timedatectl set-timezone Asia/Jakarta && sudo systemctl restart cron
```

Beri ruang cadangan memori 4 GB di disk. Batas memori semua layanan bila dijumlah lebih besar dari 8 GB; tanpa ini, video berat yang diolah saat
pemindai virus memuat daftarnya bisa mematikan salah satunya:

```bash
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
```

```bash
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

**3.2 Ambil aplikasinya.**

```bash
git clone https://github.com/YosiaGalih/Agentic_Platform.git
```

```bash
cd Agentic_Platform
```

Semua perintah berikutnya dijalankan dari folder ini.

**3.3 Siapkan.** Ganti ketiga nilainya dengan milik Anda:

```bash
scripts/server.sh siapkan kantor.domainanda.com masuk.domainanda.com anda@domainanda.com
```

Perintah ini membuat semua rahasia dan sertifikat dalam server, lalu menampilkan kedua alamatnya. **Baca sekali lagi sebelum lanjut.** Salah ketik masih bisa
dibetulkan dengan mengulang perintahnya; setelah kantornya menyala, alamat masuk tidak bisa diganti. Rahasia yang sudah ada tidak diganti.

**3.4 Simpan sandi cadangan di luar server.** Sekarang, bukan nanti:

```bash
cat .secrets/server/backup_password
```

**3.5 Nyalakan.** Pertama kali belasan menit:

```bash
scripts/server.sh jalankan
```

Selesai bila tertulis `Kantor menyala: https://…`. Kalau berhenti, daftar layanannya ditampilkan dan sebabnya ada di §11.

**3.6 Jadwalkan cadangan tiap malam** (02.17 menurut jam server):

```bash
scripts/server.sh jadwal
```

**3.7 Buat cadangan pertama sekarang,** sekalian uji pulih:

```bash
scripts/server.sh cadangkan
```

## 4. Orang pertama: Owner

```bash
scripts/server.sh owner anda@domainanda.com "Nama Anda"
```

Yang keluar adalah **kata sandi sementara**, hanya sekali ini. Lalu di browser:

1. Buka `https://kantor.domainanda.com` dan tekan **Masuk dengan SSO**.
2. Isi email dan kata sandi sementara.
3. Pindai gambar kotak dengan aplikasi kode di HP, ketik kodenya.
4. Buat kata sandi sendiri, paling sedikit 12 huruf.
5. Anda kembali ke halaman masuk dengan pesan bahwa kode kedua diperlukan. **Ini wajar dan hanya sekali:** masuk sekali lagi dengan kata sandi baru
   dan kode **berikutnya** dari HP.

Sejak itu setiap masuk meminta kata sandi dan kode, juga setelah setengah jam tidak dipakai. Itu disengaja, karena mesin kasir dipakai bergantian.

## 5. Orang lain

1. Di aplikasi: **Pengguna & Role** → undang dengan email dan nama, lalu **Beri role**.
2. Di terminal server, buat akun masuknya dengan email dan nama yang sama:

```bash
scripts/server.sh akun nama@contoh.com "Nama Orangnya"
```

3. Sampaikan kata sandi sementaranya langsung kepada orangnya, lalu ia mengikuti §4 langkah 1–4. Owner dan Administrator diminta masuk sekali lagi;
   peran lain langsung masuk.

Akun tanpa undangan di aplikasi tidak bisa masuk, dan undangan tanpa akun juga tidak. Keduanya harus ada.

| Kejadian | Yang dilakukan |
|---|---|
| Lupa kata sandi | `scripts/server.sh reset-akun nama@contoh.com` |
| HP hilang atau dicuri | tangguhkan orangnya di **Pengguna & Role** dulu, `reset-akun`, lalu aktifkan lagi |
| Ganti HP | `reset-akun` |
| HP satu-satunya Owner hilang | ia tidak bisa ditangguhkan. `reset-akun`, ia masuk lagi, lalu di **Sesi Login** menekan **Keluar dari semua perangkat lain** |
| Orangnya berhenti | tangguhkan di **Pengguna & Role**. Sesinya putus seketika dan akunnya tidak berguna lagi |
| Salah kata sandi lima kali | akunnya terkunci satu menit, lalu makin lama, paling lama 15 menit. Terbuka sendiri |

`reset-akun` membuat kata sandi sementara baru dan melupakan HP yang lama. Datanya di aplikasi tidak berubah.

## 6. Cadangan

Tiap malam dibuat satu cadangan terenkripsi di `backups/server/repo`: kedua database, semua file, dan semua rahasia server. Yang disimpan: 14 hari
terakhir dan satu per minggu selama 8 minggu. Seminggu sekali cadangan itu dipulihkan ke tempat percobaan, dibandingkan, lalu dibuang.

**Salin foldernya ke tempat lain.** Dari komputer Mac atau Linux, seminggu sekali atau dijadwalkan. `2027-1` adalah nama folder untuk tiga bulan ini:

```bash
mkdir -p cadangan-kantor/2027-1/repo
```

```bash
rsync -a --ignore-existing --exclude=/locks/ pengguna@alamat-ip-server:Agentic_Platform/backups/server/repo/ cadangan-kantor/2027-1/repo/
```

Perintah itu hanya menambah. Jadi kalau isi servernya terhapus atau dirusak orang, salinan Anda tidak ikut terhapus. **Periksa salinannya** sebulan sekali, di komputer
yang memakai Docker; ia menanyakan sandi cadangan, dan yang benar berakhir dengan `no errors were found`:

```bash
docker run --rm -it --network none -v "$PWD/cadangan-kantor/2027-1/repo:/repo:ro" restic/restic:0.18.1 -r /repo --no-cache --no-lock check
```

**Tiap tiga bulan mulai folder baru** (`2027-2`), periksa, lalu hapus yang lama. Salinan yang tidak pernah dihapus menyimpan juga orang yang sudah minta datanya dihapus.

Cadangan disk harian yang dijual penyedia server juga berguna, tetapi itu ikut hilang bila akun Anda di sana hilang. Lebih baik punya keduanya.

| Perintah | Gunanya |
|---|---|
| `scripts/server.sh cadangkan` | cadangan sekarang |
| `scripts/server.sh uji-pulih` | membuktikan sekarang bahwa cadangan terbaru bisa dipulihkan |
| `tail -n 40 backups/server/cadangan.log` | apa yang terjadi malam tadi |

Halaman **Kesehatan Sistem** berubah kuning bila cadangan lebih dari 36 jam, merah bila lebih dari 72 jam, dan Owner mendapat pemberitahuan. Begitu juga uji
pulihnya: kuning setelah 10 hari, merah setelah 30 hari.

Bila sisa disk tidak cukup untuk menaruh semua file sekali lagi, uji mingguannya hanya memulihkan database dan membaca filenya tanpa menaruhnya; tulisannya menyebut itu.

## 7. Pemantau dari luar

Server yang mati tidak bisa melapor. Daftarkan alamat ini di layanan pemantau mana pun (banyak yang gratis), diperiksa tiap satu sampai lima menit, dan minta
ia mengirim pesan bila jawabannya bukan `200`:

```
https://kantor.domainanda.com/readyz
```

Alamat itu tidak memuat rahasia dan menjawab paling banyak satu kali per detik untuk setiap pemanggil.

## 8. Memperbarui aplikasi

Lakukan setelah toko tutup:

```bash
scripts/server.sh perbarui
```

Ia membuat cadangan, mengambil versi terbaru, lalu menyalakannya. Kantor berhenti sekitar satu menit. Sesudahnya buka aplikasinya dan coba beberapa halaman.

**Kalau versi barunya bermasalah,** kembali ke versi dan data sebelum pembaruan itu:

```bash
scripts/server.sh mundur
```

Ia menyebut waktu cadangan yang dituju dan meminta Anda mengetik `MUNDUR`. **Semua yang dicatat sesudah waktu itu hilang dari aplikasi:** pesanan, pembayaran, stok. Karena
itu cobalah versi baru malam itu juga, jangan menunggu toko buka. Yang hilang disimpan dua minggu di folder cadangan, untuk orang teknis (§12). Sesudah mundur:

- periksa halaman **Data Pribadi**: permintaan hapus yang dikerjakan sesudah cadangan itu terbuka lagi dan harus dikerjakan ulang;
- `perbarui` menolak memasang versi yang baru saja ditinggalkan, dan baru jalan lagi bila sudah ada versi yang lebih baru.

Terputus di tengah (listrik, jaringan)? Kantor tidak mau menyala dengan data separuh. Masuk lagi ke server dan ulangi perintah yang sama sampai selesai.

Seminggu sekali, pasang juga pembaruan sistemnya dan nyalakan ulang server bila diminta. Kantornya menyala sendiri setelah itu:

```bash
sudo apt-get update && sudo apt-get upgrade -y
```

## 9. Memasang dan mencabut AI

Kunci Anthropic ditempel di terminal server, tidak pernah di chat atau email:

```bash
scripts/server.sh kunci-ai
```

```bash
scripts/server.sh jalankan
```

Batas biaya bawaan: agen US$5 sehari, satu pekerjaan agen US$1, video US$8 sehari dan US$5 per versi. Mengubahnya keputusan Owner: tulis barisnya di
`.secrets/server/settings.env` (misalnya `AGENT_DAILY_BUDGET_USD=3.00`), lalu `jalankan`. Mencabut kuncinya: `scripts/server.sh kunci-ai --hapus`, lalu `jalankan`, lalu
jeda AI di halaman **AI Agents Office**. Selama belum dipasang, permintaan kepada AI ditolak dengan kalimat "AI belum dipasang di server ini".

## 10. Server rusak atau hilang

Yang dibutuhkan: salinan folder `repo`, sandi cadangan, dan server kosong.

1. Siapkan server baru seperti §2 dan §3.1–§3.2. Jangan jalankan apa pun dulu.
2. Arahkan kedua alamat ke IP server baru.
3. Salin folder cadangannya ke server baru. Di terminal server:

```bash
mkdir -p backups/server/repo
```

Lalu di komputer yang menyimpan salinannya:

```bash
rsync -a cadangan-kantor/2027-1/repo/ pengguna@alamat-ip-server-baru:Agentic_Platform/backups/server/repo/
```

4. Pulihkan. Ia menanyakan sandi cadangan:

```bash
scripts/server.sh pulihkan
```

5. Nyalakan, lalu jadwalkan cadangannya lagi:

```bash
scripts/server.sh jalankan
```

```bash
scripts/server.sh jadwal
```

Semua orang masuk dengan kata sandi dan HP yang sama seperti sebelumnya. Yang dikerjakan setelah cadangan terakhir hilang, paling banyak satu hari. **Periksa halaman
Data Pribadi:** permintaan hapus yang selesai setelah cadangan itu terbuka lagi dan harus dikerjakan ulang.

`pulihkan` tidak pernah menimpa server yang berisi data. Sandi yang salah tidak mengubah apa pun. Kalau terputus di tengah, jalankan `pulihkan` sekali lagi: sisanya
dibersihkan dan diulang dari awal, dan sebelum itu `jalankan` menolak.

## 11. Bila ada yang salah

```bash
scripts/server.sh status
```

```bash
scripts/server.sh log front
```

| Gejala | Sebab yang paling mungkin dan langkahnya |
|---|---|
| Browser bilang sambungan tidak aman, atau tidak menjawab | domainnya belum mengarah ke server ini, atau port 80/443 tertutup. Periksa keduanya, lalu `log front`. Pemberi sertifikat membatasi percobaan: betulkan dulu, baru coba lagi |
| `jalankan` berhenti dengan nama layanan | `log <layanan itu>`. Baris terakhirnya menyebut pengaturan yang salah, tanpa menampilkan isinya |
| "Docker tidak menjawab" | `sudo systemctl start docker` |
| "pekerjaan cadangan lain masih berjalan" | tunggu; cadangan malam belum selesai |
| Masuk berhasil di halaman masuk, lalu ditolak | belum diundang di aplikasi, ditangguhkan, atau email undangan berbeda dari email akun |
| Kode dari HP selalu salah | jam HP meleset. Nyalakan waktu otomatis di HP |
| Unggahan lama "diperiksa" atau ditolak pemindai | pemindai virus baru menyala, atau daftarnya belum terunduh; lihat Kesehatan Sistem, lalu `log virus-list` |
| Ruang disk menipis | perbesar disknya di penyedia server. Aset hanya bisa diarsipkan, tidak dihapus, jadi mengarsipkan tidak memberi ruang. Sementara menunggu: `docker builder prune --force` membuang sisa pembangunan aplikasi |
| "pekerjaan ini terputus dan belum selesai" | jalankan perintah yang disebutnya sekali lagi, sampai selesai |
| Semua mati setelah server dinyalakan ulang | tunggu dua menit; lalu `status`. Yang dihentikan dengan `hentikan` tetap berhenti sampai `jalankan` |

**Mengganti alamat kantor:** ulangi `siapkan` dengan alamat kantor baru dan alamat masuk **yang sama**, lalu `jalankan`. Alamat masuk yang berbeda ditolak.

**Mematikan:** `scripts/server.sh hentikan`. Datanya tetap ada.

## 12. Untuk orang teknis

**Susunannya** ada di kepala `docker-compose.production.yml`: hanya `front` (Caddy) yang membuka port; di dalam, PostgreSQL, Redis, storage, dan Keycloak memakai
TLS dari CA server sendiri; proses media tidak punya internet kecuali `virus-list`.

- **Nama volume:** `kbt-server_pgdata`, `kbt-server_storagedata`, `kbt-server_frontdata` (sertifikat publik), `kbt-server_viruslist`. `docker compose … down --volumes`
  menghapus semuanya; `scripts/server.sh` tidak pernah melakukannya.
- **Sertifikat dalam** berlaku sepuluh tahun dan kunci CA-nya dibuang setelah dipakai. Memperbaruinya dan mengganti rahasia: `SECRET_MANAGEMENT.md` §4.
- **Yang hilang oleh `mundur`** ada di snapshot bertanda `sebelum-mundur` di folder `repo`: kedua database dan semua file, seperti sesaat sebelum mundur. Cadangan
  pertama yang dibuat lebih dari 14 hari kemudian membuangnya.
- **Versi yang terpasang** setelah `mundur` adalah commit yang tertulis di cadangannya, tanpa cabang; `perbarui` kembali ke cabang semula.
- **Cadangan yang lebih lama dari yang terbaru** ada, tetapi tidak ada perintah untuk memulihkannya. `restic snapshots` pada folder `repo` menampilkannya; setelah
  memulihkan yang lama, orang yang sudah dihapus harus dihapus lagi (`PRIVACY_OPERATIONS.md` §5).
- **Keycloak** diatur kode setiap `jalankan` (`login-init`). Yang diubah dengan tangan di sana kembali seperti semula; akun tidak disentuh. Halaman
  administrasinya tidak terjangkau dari luar.
- **Di belakang proxy perusahaan:** `EXTRA_CA_FILE=/path/ca.crt scripts/server.sh jalankan`.
- **Latihan:** `scripts/rehearse-server.sh` menjalankan seluruh halaman ini di mesin tanpa domain, mengganggunya, lalu membuangnya. Ia memasang dari git seperti server dan
  menolak berjalan di mesin yang berisi server sungguhan.

**Yang belum terbukti di sini,** karena mesin latihannya tidak punya domain dan jaringannya dibatasi:

1. penerbitan sertifikat publik oleh Let's Encrypt (latihan memakai CA Caddy sendiri);
2. pengunduhan daftar virus yang terbaru dari `database.clamav.net` (daftar bawaan image
   hanya diterima selama umurnya belum tujuh hari; sesudah itu unggahan ditolak sampai unduhan pertama berhasil);
3. `rsync` antarkomputer (menyalin hanya yang baru, memeriksa salinannya, dan memulihkan darinya sudah dicoba di satu mesin);
4. panggilan AI sungguhan dari server (pekerja AI hanya dibuktikan menyala dan berhenti);
5. pemakaian berhari-hari dan beberapa orang bersamaan di server yang sesungguhnya;
6. langkah §3.1 (jam server dan ruang cadangan memori) dan jadwal `cron`: mesin latihannya container tanpa keduanya.

Periksa nomor 1 dan 2 pada hari pertama: gembok di browser, dan baris **Daftar virus** di Kesehatan Sistem.

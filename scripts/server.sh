#!/bin/sh
# One command for the SERVER PACKAGE (docker-compose.production.yml). How to use it, step by step:
# docs/runbooks/PRODUCTION.md. Messages are in the language of whoever runs the office.
set -eu

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root"
KBT_STACK=server
export KBT_STACK
# shellcheck source=scripts/lib/stack.sh
. "${repo_root}/scripts/lib/stack.sh"
secrets="${repo_root}/.secrets/server"
settings="${secrets}/settings.env"
backups="${repo_root}/backups/server"

help() {
    cat <<'TEXT'
Kantor KOPI BUKA TUTUP di server. Perintahnya:

  scripts/server.sh siapkan <alamat kantor> <alamat masuk> <email>   sekali: pengaturan, rahasia, sertifikat
  scripts/server.sh jalankan                 menyalakan
  scripts/server.sh owner <email> "<nama>"   Owner pertama, beserta akun masuknya
  scripts/server.sh akun <email> "<nama>"    akun masuk untuk orang yang sudah didaftarkan di aplikasi
  scripts/server.sh reset-akun <email>       lupa kata sandi atau HP hilang
  scripts/server.sh cadangkan                cadangan sekarang; seminggu sekali sekalian uji pulih
  scripts/server.sh jadwal                   cadangan otomatis tiap malam
  scripts/server.sh uji-pulih                membuktikan cadangan terbaru bisa dipulihkan
  scripts/server.sh pulihkan                 server kosong: mengembalikan semuanya dari cadangan
  scripts/server.sh perbarui                 versi aplikasi yang terbaru; cadangan dibuat dulu
  scripts/server.sh mundur                   pembaruan bermasalah: kembali ke versi dan data cadangan terbaru
  scripts/server.sh kunci-ai [--hapus]       memasang atau mencabut kunci AI, lalu: jalankan
  scripts/server.sh status                   keadaan layanan dan cadangan terakhir
  scripts/server.sh log [layanan]            catatan layanan
  scripts/server.sh hentikan                 mematikan; data tetap ada
TEXT
}

stop() {
    echo "BERHENTI: $*" >&2
    exit 1
}

# ------------------------------------------------------------------ settings
check_domain() {
    # check_domain VALUE WHAT: a real host name. The application refuses the made-up ones at start; here it is said
    # before anything is built, and in words that help.
    if ! printf '%s' "$1" | grep -Eq '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$'; then
        stop "$2 \"$1\" bukan nama domain. Contoh yang benar: kantor.kopibukatutup.com (huruf kecil, tanpa https://)."
    fi
    case ".$1" in
        *.localhost | *.local | *.test | *.invalid | *.example)
            stop "$2 \"$1\" hanya nama percobaan. Pakai domain sungguhan milik Anda." ;;
        *.domainanda.com)
            stop "$2 \"$1\" masih contoh dari panduannya. Ganti domainanda.com dengan domain milik Anda." ;;
    esac
}

docker_answers() {
    command -v docker >/dev/null 2>&1 || stop "Docker belum terpasang. Langkahnya ada di docs/runbooks/PRODUCTION.md."
    docker info >/dev/null 2>&1 || stop "Docker tidak menjawab. Coba: sudo systemctl start docker (atau jalankan perintah ini dengan sudo)."
}

has_data() {
    docker volume inspect kbt-server_pgdata >/dev/null 2>&1
}

whole() {
    # scripts/server-backup.sh: half of the data is back. Nothing may start, or be made, on top of that.
    if [ -e "${backups}/.belum-selesai" ]; then
        read -r what _ <"${backups}/.belum-selesai" || true
        stop "pekerjaan ini terputus dan belum selesai, jadi data di server ini belum lengkap. Jalankan lagi: scripts/server.sh ${what}"
    fi
}

prepare() {
    [ "$#" -eq 3 ] || stop 'pakai: scripts/server.sh siapkan <alamat kantor> <alamat masuk> <email>'
    check_domain "$1" "Alamat kantor"
    check_domain "$2" "Alamat masuk"
    [ "$1" != "$2" ] || stop "alamat kantor dan alamat masuk harus dua nama yang berbeda, misalnya kantor.… dan masuk.…."
    if [ "${KBT_REHEARSAL:-}" = 1 ]; then
        [ "$3" = internal ] || stop "latihan memakai sertifikat sendiri: email diisi internal."
    else
        printf '%s' "$3" | grep -Eq '^[^@[:space:]{}"]+@[^@[:space:]{}"]+\.[a-zA-Z]{2,}$' ||
            stop "\"$3\" bukan alamat email. Ke sana pemberi sertifikat menulis bila ada masalah."
    fi
    whole
    if [ -e "$settings" ]; then
        # Every account is bound to the address of signing in. Before the first start there is none.
        if ! grep -Fxq "KBT_LOGIN_DOMAIN=$2" "$settings"; then
            docker_answers
            if has_data; then
                stop "server ini sudah berjalan dengan alamat masuk lain, dan semua akun terikat ke sana. Lihat docs/runbooks/PRODUCTION.md."
            fi
        fi
    elif docker info >/dev/null 2>&1 && has_data; then
        stop "server ini berisi data, tetapi rahasianya (${secrets}) tidak ada. Rahasia baru tidak bisa membukanya. Lihat docs/runbooks/PRODUCTION.md bagian 11."
    fi
    scripts/server-secrets.sh
    umask 077
    {
        echo "# Dibuat oleh scripts/server.sh siapkan. Batas biaya AI boleh ditambah di bawah (docs/runbooks/PRODUCTION.md)."
        echo "KBT_OFFICE_DOMAIN=$1"
        echo "KBT_LOGIN_DOMAIN=$2"
        echo "KBT_TLS=$3"
        if [ -e "$settings" ]; then
            grep -Ev '^(#|KBT_OFFICE_DOMAIN=|KBT_LOGIN_DOMAIN=|KBT_TLS=)' "$settings" || true
        fi
    } >"${settings}.new"
    mv -f "${settings}.new" "$settings"
    cat <<TEXT

Siap, dengan dua alamat ini. Baca sekali lagi:

    kantor  $1
    masuk   $2

Salah ketik masih bisa dibetulkan sekarang, dengan mengulang perintah tadi. Setelah kantornya menyala, alamat masuk
tidak bisa diganti lagi. Dua hal sebelum lanjut:
1. Simpan sandi cadangan di luar server ini (pengelola kata sandi, atau kertas di tempat aman). Tanpa sandi itu
   cadangan tidak bisa dibuka oleh siapa pun. Untuk melihatnya: cat .secrets/server/backup_password
2. Arahkan $1 dan $2 ke alamat IP server ini, di tempat Anda membeli domain.

Lalu nyalakan: scripts/server.sh jalankan
TEXT
}

setting() {
    sed -n "s/^$1=//p" "$settings" | tail -n 1
}

ready() {
    docker_answers
    [ -s "$settings" ] || stop "server ini belum disiapkan. Jalankan dulu: scripts/server.sh siapkan"
}

look_around() {
    # What makes a start fail later, said now. Warnings only: the server may know better.
    memory="$(awk '/^MemTotal:/ { printf "%d", $2 / 1024 }' /proc/meminfo 2>/dev/null || echo 0)"
    if [ "${memory:-0}" -gt 0 ] && [ "$memory" -lt 7500 ]; then
        echo "PERHATIAN: memori server ${memory} MB. Paket ini perlu sekitar 8 GB; di bawah itu pemindai virus atau login bisa mati." >&2
    fi
    free="$(df -Pk "$repo_root" | awk 'NR == 2 { printf "%d", $4 / 1048576 }')"
    if [ "$free" -lt 20 ]; then
        echo "PERHATIAN: sisa disk ${free} GB. Sediakan paling sedikit 20 GB, di luar video Anda." >&2
    fi
    for name in "$(setting KBT_OFFICE_DOMAIN)" "$(setting KBT_LOGIN_DOMAIN)"; do
        if [ "${KBT_REHEARSAL:-}" != 1 ] && ! getent hosts "$name" >/dev/null 2>&1; then
            echo "PERHATIAN: ${name} belum mengarah ke mana pun, jadi sertifikat HTTPS-nya belum bisa terbit." >&2
        fi
    done
}

# ------------------------------------------------------------------ start
build() {
    # EXTRA_CA_FILE is for a server behind a company's own proxy (docs/runbooks/LOCAL_DEVELOPMENT.md).
    options=""
    if [ -n "${EXTRA_CA_FILE:-}" ]; then options="--secret id=extra_ca,src=${EXTRA_CA_FILE}"; fi
    options="${options} --label kbt.package=server"
    # An image that did not change keeps its name, so what runs from it is left running.
    export BUILDX_NO_DEFAULT_ATTESTATIONS=1
    echo "Membangun aplikasi (pertama kali bisa belasan menit)..."
    # shellcheck disable=SC2086  # a list of arguments
    {
        docker build --quiet $options -t kbt-api:server backend
        docker build --quiet $options --target sandbox -t kbt-media-sandbox:server backend
        docker build --quiet $options --build-arg API_INTERNAL_URL=http://api:8000 -t kbt-web:server frontend
        docker build --quiet $options -t kbt-storage:server infra/storage
        docker build --quiet $options -t kbt-login:server infra/login
        docker build --quiet $options -t kbt-front:server infra/front
    } >/dev/null
}

start() {
    ready
    whole
    look_around
    build
    ai=""
    KBT_AI=false
    if [ -s "${secrets}/anthropic_api_key" ]; then ai="--profile ai"; KBT_AI=true; fi
    export KBT_AI
    echo "Menyalakan..."
    # shellcheck disable=SC2086  # a command with its arguments
    if ! $compose --progress quiet $ai up -d --no-build --remove-orphans --wait --wait-timeout 600; then
        echo "" >&2
        for service in migrate storage-init login-init; do
            $compose logs --no-log-prefix --tail 20 "$service" 2>/dev/null | grep -A20 '"ok": false' >&2 || true
        done
        $compose ps -a --format 'table {{.Service}}\t{{.Status}}' >&2
        stop "ada layanan yang tidak mau menyala. Yang bermasalah ada di daftar di atas; sebabnya: scripts/server.sh log <layanan>"
    fi
    # What the new images replaced, and what was kept to build them faster; each update would fill the disk further.
    docker image prune --force --filter label=kbt.package=server >/dev/null 2>&1 || true
    docker builder prune --force --filter until=168h >/dev/null 2>&1 || true
    echo "Kantor menyala: https://$(setting KBT_OFFICE_DOMAIN)"
    if ! scheduled; then
        echo "PERHATIAN: cadangan otomatis belum dijadwalkan. Jalankan: scripts/server.sh jadwal" >&2
    fi
}

# ------------------------------------------------------------------ accounts
word() {
    # word REPORT NAME: a text value of the one-line JSON report of a command of the application.
    printf '%s\n' "$1" | sed -n "s/.*\"$2\": \"\([^\"]*\)\".*/\1/p"
}

say_account() {
    # say_account REPORT: the temporary password, once, to whoever sits at the terminal.
    email="$(word "$1" email)"
    password="$(word "$1" temporary_password)"
    [ -n "$password" ] || stop "akun dibuat tetapi kata sandinya tidak terbaca. Jalankan: scripts/server.sh reset-akun ${email}"
    cat <<TEXT

Akun masuk untuk ${email} siap. Kata sandi sementaranya, hanya tampil sekali ini:

    ${password}

Sampaikan langsung kepada orangnya. Saat masuk pertama kali ia memasang kode di HP (Google Authenticator atau
sejenisnya), lalu membuat kata sandinya sendiri.
TEXT
}

account() {
    # account COMMAND ARGUMENTS...: login-add or login-reset in a throw-away container.
    if ! report="$($compose run --rm --no-deps -T login-init python -m app.cli "$@" 2>/dev/null)"; then
        stop "akun tidak dibuat: $(word "$report" reason | grep . || echo "layanan login tidak menjawab (scripts/server.sh status)")"
    fi
    say_account "$report"
}

owner() {
    [ "$#" -eq 2 ] || stop 'pakai: scripts/server.sh owner <email> "<nama>"'
    if ! report="$($compose exec -T api python -m app.cli bootstrap-owner --email "$1" --display-name "$2" 2>/dev/null)"; then
        case "$report" in
            *"an owner already exists"*) stop "sudah ada Owner. Orang lain didaftarkan dari halaman Pengguna di aplikasi. Bila akun masuk Owner belum jadi: scripts/server.sh akun $1 \"$2\"" ;;
            *) stop "Owner tidak dibuat. Periksa email dan namanya, dan apakah kantornya menyala (scripts/server.sh status)." ;;
        esac
    fi
    account login-add --email "$1" --display-name "$2"
}

# ------------------------------------------------------------------ backups
marker="# kbt-server"

scheduled() {
    crontab -l 2>/dev/null | grep -Fq "$marker"
}

schedule() {
    command -v crontab >/dev/null 2>&1 || stop "program penjadwal tidak ada. Pasang dulu: sudo apt-get install -y cron"
    mkdir -p "$backups"
    line="17 2 * * * cd '${repo_root}' && scripts/server.sh cadangkan >>backups/server/cadangan.log 2>&1 ${marker}"
    others="$(crontab -l 2>/dev/null | grep -Fv "$marker" || true)"
    { [ -z "$others" ] || printf '%s\n' "$others"; echo "$line"; } | crontab -
    at="$(TZ=Asia/Jakarta date -d "$(date '+%Y-%m-%d 02:17 %z')" '+%H.%M')"
    echo "Cadangan dijadwalkan tiap hari pukul ${at} WIB. Halaman Kesehatan Sistem memberi tahu bila terlewat."
    if [ "$at" != 02.17 ]; then
        echo "PERHATIAN: jam server bukan WIB, jadi bukan malam hari. Betulkan: sudo timedatectl set-timezone Asia/Jakarta && sudo systemctl restart cron" >&2
    fi
}

backup() {
    echo "--- $(date '+%Y-%m-%d %H:%M %Z')"
    scripts/server-backup.sh buat
    # Once a week a backup is also proven, whatever day the server was off.
    if [ -z "$(find "$backups" -maxdepth 1 -name uji-pulih-terakhir -mtime -6 2>/dev/null)" ]; then
        scripts/server-backup.sh uji
    fi
    cat <<'TEXT'
Salin folder backups/server/repo ke tempat lain (isinya terenkripsi): kalau disk server rusak, hanya salinan itu
yang menolong.
TEXT
}

one_at_a_time() {
    mkdir -p "$backups"
    if command -v flock >/dev/null 2>&1; then
        exec 9>"${backups}/.kunci"
        flock -n 9 || stop "pekerjaan cadangan lain masih berjalan."
    fi
}

last() {
    # last FILE: when it was written, or that it never was.
    if [ -e "${backups}/$1" ]; then date -r "${backups}/$1" '+%Y-%m-%d %H.%M %Z'; else echo "BELUM PERNAH"; fi
}

state() {
    $compose ps -a --format 'table {{.Service}}\t{{.Status}}'
    if [ -e "${backups}/.belum-selesai" ]; then echo "PERHATIAN: ada yang belum selesai: scripts/server.sh $(cut -d ' ' -f 1 "${backups}/.belum-selesai")"; fi
    if scheduled; then echo "Cadangan otomatis: terjadwal"; else echo "Cadangan otomatis: BELUM dijadwalkan"; fi
    echo "Cadangan terakhir: $(last cadangan-terakhir)"
    echo "Uji pulih terakhir: $(last uji-pulih-terakhir)"
}

# ------------------------------------------------------------------ a new version
update() {
    # What is installed is a commit of the repository. A backup names the one it was made with, so "mundur" knows
    # where to go back to.
    [ -z "$(git status --porcelain --untracked-files=no 2>&1)" ] ||
        stop "folder ini bukan salinan git, atau ada berkas aplikasi yang diubah di server ini (git status)."
    branch="$(git symbolic-ref --short --quiet HEAD || echo main)"
    git fetch --quiet origin "$branch" || stop "versi terbaru tidak bisa diambil. Kantornya tetap menyala seperti tadi."
    wanted="$(git rev-parse FETCH_HEAD)"
    if [ "$wanted" = "$(git rev-parse HEAD)" ]; then
        echo "Aplikasinya sudah yang terbaru."
        exit 0
    fi
    if [ "$wanted" = "$(cat "${backups}/mundur-dari" 2>/dev/null || true)" ]; then
        stop "versi terbaru masih yang tadi ditinggalkan. Tunggu sampai ada versi yang membetulkannya."
    fi
    scripts/server-backup.sh buat
    if ! git symbolic-ref --quiet HEAD >/dev/null; then git checkout --quiet "$branch"; fi
    git merge --quiet --ff-only FETCH_HEAD || stop "versi terbaru tidak bisa dipasang di atas yang ada. Kantornya tetap menyala seperti tadi."
    exec scripts/server.sh jalankan
}

ai_key() {
    KBT_KEY_DIR="$secrets" scripts/anthropic-key.sh "$@"
    # It reads the key when it starts: whoever worked with the old one is gone, and "jalankan" makes a new one.
    $compose --profile ai rm --stop --force worker
    if [ "${1:-}" = --hapus ]; then
        echo "Jeda juga AI di halaman AI Agents Office, supaya halaman Kesehatan Sistem tahu bahwa ini disengaja."
    fi
    echo "Lalu: scripts/server.sh jalankan"
}

command="${1:-bantuan}"
if [ "$#" -gt 0 ]; then shift; fi
case "$command" in
    siapkan) prepare "$@" ;;
    siapkan-image) ready; build ;;
    jalankan) start ;;
    owner) ready; whole; owner "$@" ;;
    akun)
        [ "$#" -eq 2 ] || stop 'pakai: scripts/server.sh akun <email> "<nama>"'
        ready; whole; account login-add --email "$1" --display-name "$2" ;;
    reset-akun)
        [ "$#" -eq 1 ] || stop 'pakai: scripts/server.sh reset-akun <email>'
        ready; whole; account login-reset --email "$1" ;;
    cadangkan) ready; one_at_a_time; whole; backup ;;
    uji-pulih) ready; one_at_a_time; whole; scripts/server-backup.sh uji ;;
    pulihkan) docker_answers; one_at_a_time; scripts/server-backup.sh pulihkan ;;
    perbarui) ready; one_at_a_time; whole; update ;;
    mundur)
        ready; one_at_a_time
        scripts/server-backup.sh mundur
        exec scripts/server.sh jalankan ;;
    jadwal) ready; schedule ;;
    kunci-ai) ready; ai_key "$@" ;;
    status)
        ready; state ;;
    log) ready; $compose logs --tail 100 "$@" ;;
    hentikan) ready; $compose --profile ai stop ;;
    bantuan | -h | --help) help ;;
    *) help >&2; stop "perintah \"$command\" tidak dikenal." ;;
esac

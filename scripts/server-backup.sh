#!/bin/sh
# Backups of the SERVER PACKAGE and the ways back (docs/runbooks/PRODUCTION.md). scripts/server.sh calls it, one at
# a time.
#
#   scripts/server-backup.sh buat        the two databases, the files and the secrets, encrypted, into ./backups/server/repo
#   scripts/server-backup.sh uji         restores the newest backup beside the live data, compares, throws it away
#   scripts/server-backup.sh pulihkan    an empty server: brings everything back from the newest backup
#   scripts/server-backup.sh mundur      after an update that went wrong: the version and the data of the newest backup
#
# The store is a restic repository: encrypted with .secrets/server/backup_password, and a file that did not change is
# kept once. That folder may therefore be copied to any other place, and it must be: on the disk of the server alone
# it does not help when the disk is lost. Kept: 14 days and 8 weeks. Older backups are removed, and with them the
# people who were erased since (docs/runbooks/PRIVACY_OPERATIONS.md).
#
# The tools run in throw-away containers without network, with a read-only root and only the capabilities named
# below; the live files are mounted read-only.
#
# Whatever brings data back writes $unfinished before it touches anything and removes it at the very end. While it
# stands, server.sh starts nothing: a server that went down half-way would otherwise open with half of its data.
set -eu

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
KBT_STACK=server
export KBT_STACK
# shellcheck source=scripts/lib/stack.sh
. "${repo_root}/scripts/lib/stack.sh"

restic_image="restic/restic:0.18.1@sha256:39d9072fb5651c80d75c7a811612eb60b4c06b32ffe87c2e9f3c7222e1797e76"
secrets="${repo_root}/.secrets/server"
password_file="${secrets}/backup_password"
home="${repo_root}/backups/server"
store="${home}/repo"
made="${home}/cadangan-terakhir"
proved="${home}/uji-pulih-terakhir"
set_aside="${home}/sebelum-mundur"
left="${home}/mundur-dari"
unfinished="${home}/.belum-selesai"
data_volume="kbt-server_pgdata"
files_volume="kbt-server_storagedata"
mine="kbt.tool=server-backup"
room_to_leave=5242880 # KiB: the page Kesehatan Sistem is red below 3 GB
umask 077
# A lost connection ends like everything else: through the trap on EXIT of whatever was going on.
trap 'exit 130' HUP INT TERM

stop() {
    echo "BERHENTI: $*" >&2
    exit 1
}

restic() {
    # restic "DOCKER-RUN-ARGUMENTS" RESTIC-ARGUMENTS...: root without capabilities but those to read and write what
    # belongs to others; the files of the storage are private to its own user. Without -i: a container that is given
    # the input takes all of it, and with it the answer to the next question.
    extra="$1"
    shift
    # shellcheck disable=SC2086  # a list of arguments, made here
    docker run --rm --network none --read-only --user 0 --cap-drop ALL --cap-add DAC_OVERRIDE --label "$mine" \
        --security-opt no-new-privileges --hostname kbt-server --tmpfs /tmp:size=256m $extra \
        --volume "${store}:/repo" --volume "${password_file}:/run/secrets/backup_password:ro" \
        --env RESTIC_REPOSITORY=/repo --env RESTIC_PASSWORD_FILE=/run/secrets/backup_password \
        "$restic_image" --no-cache --quiet "$@"
}

newest() {
    # newest FILE: what the newest backup of a night holds under /data/database.
    restic "" dump --tag harian latest "/data/database/$1"
}

unlock() {
    # Only one of us runs, so whatever still stands is left of one that was cut off: its container may work on, and
    # its lock would refuse everyone for half an hour.
    leftovers="$(docker ps --all --quiet --filter "label=${mine}")"
    # shellcheck disable=SC2086  # a list
    if [ -n "$leftovers" ]; then docker rm --force $leftovers >/dev/null; fi
    restic "" unlock --remove-all
}

as_postgres() {
    # as_postgres PROGRAM ARGUMENTS...: a PostgreSQL program in the container of the database, as its superuser.
    # shellcheck disable=SC2016  # expanded inside the container
    $compose exec -T postgres sh -ec \
        'program="$1"; shift; PGPASSWORD="$(cat /run/secrets/postgres_password)" exec "$program" --host=127.0.0.1 --username=postgres "$@"' \
        sh "$@"
}

owned_by_me() {
    # owned_by_me DIRECTORY: the container writes as root (and restores what belonged to whoever ran the old server);
    # it must belong to whoever runs this one, or it could be neither read nor copied away.
    if [ "$(id -u)" != 0 ]; then
        docker run --rm --network none --read-only --user 0 --cap-drop ALL --cap-add CHOWN --cap-add DAC_OVERRIDE \
            --label "$mine" --security-opt no-new-privileges --volume "$1:/mine" --entrypoint chown "$restic_image" \
            -R "$(id -u):$(id -g)" /mine
    fi
}

no_open_copy() {
    # The dumps are readable: none outlives the command that made it.
    if [ -d "$out_dir" ]; then find "$out_dir" -mindepth 1 -maxdepth 1 -type f -delete; fi
}

version_here() {
    git -C "$repo_root" rev-parse --verify --quiet HEAD 2>/dev/null || true
}

# ------------------------------------------------------------------ making and proving
make_backup() {
    # make_backup TAG: "harian", or "sebelum-mundur" for what is there before it is replaced by an older one.
    tag="$1"
    [ -s "$password_file" ] || stop "sandi cadangan tidak ada (${password_file})."
    mkdir -p "$store" "$out_dir"
    no_open_copy
    trap no_open_copy EXIT
    if [ -e "${store}/config" ]; then unlock; else restic "" init; fi

    # The databases first: a file is stored before the row that names it, so the files copied after them hold
    # everything the databases name.
    "${repo_root}/scripts/backup.sh" >/dev/null
    for file in "$out_dir"/kbt-*.dump; do mv "$file" "${out_dir}/kbt.dump"; done
    for file in "$out_dir"/kbt-*.erased.jsonl; do
        if [ -e "$file" ]; then mv "$file" "${out_dir}/dihapus.jsonl"; fi
    done
    as_postgres pg_dump --dbname=keycloak --format=custom --compress=6 >"${out_dir}/keycloak.dump"
    version_here >"${out_dir}/versi"

    restic "--volume ${out_dir}:/data/database:ro --volume ${files_volume}:/data/storage:ro --volume ${secrets}:/data/secrets:ro" \
        backup --exclude /data/storage/buckets/.vgwlocks --exclude '/data/storage/buckets/*/.sgwtmp' \
        --exclude /data/storage/iam --tag "$tag" /data/database /data/storage /data/secrets
    if [ "$tag" = harian ]; then
        restic "" forget --tag harian --group-by tags --keep-daily 14 --keep-weekly 8 --prune
        if [ -n "$(find "$home" -maxdepth 1 -name sebelum-mundur -mtime +14)" ]; then
            restic "" forget --tag sebelum-mundur --unsafe-allow-remove-all --prune
            rm -f "$set_aside"
        fi
    fi
    owned_by_me "$store"
    if [ "$tag" = harian ]; then
        "${repo_root}/scripts/system-record.sh" BACKUP_DATABASE "$(wc -c <"${out_dir}/kbt.dump" | tr -d ' ')"
        "${repo_root}/scripts/system-record.sh" BACKUP_STORAGE "$(du -sk "$store" | awk '{ printf "%d", $1 * 1024 }')"
        : >"$made"
        echo "Cadangan dibuat: ${store}"
    else
        : >"$set_aside"
    fi
    no_open_copy
    trap - EXIT
}

room_for_a_trial() {
    # Whether all files fit on the disk of Docker a second time, with room to leave.
    figures="$(docker run --rm --network none --read-only --user 0 --cap-drop ALL --cap-add DAC_READ_SEARCH \
        --label "$mine" --security-opt no-new-privileges --volume "${files_volume}:/data:ro" \
        --volume "${trial_volume}:/restore" --entrypoint sh "$restic_image" \
        -ec 'du -sk /data | cut -f1; df -Pk /restore | tail -n 1 | tr -s " " | cut -d " " -f4')"
    # shellcheck disable=SC2086  # two numbers
    set -- $figures
    [ "$(($1 + room_to_leave))" -le "$2" ]
}

prove_backup() {
    [ -e "${store}/config" ] || stop "belum ada cadangan. Jalankan: scripts/server.sh cadangkan"
    mkdir -p "$out_dir"
    unlock
    trial="${out_dir}/uji.dump"
    trial_volume="kbt-server-uji-pulih"
    trap 'rm -f "$trial"; docker volume rm -f "$trial_volume" >/dev/null 2>&1 || true' EXIT
    docker volume rm -f "$trial_volume" >/dev/null 2>&1 || true
    docker volume create "$trial_volume" >/dev/null
    newest kbt.dump >"$trial"
    "${repo_root}/scripts/restore-drill.sh" "$trial"

    if room_for_a_trial; then
        restic "" check
        restic "--cap-add CHOWN --cap-add FOWNER --volume ${trial_volume}:/restore" \
            restore --tag harian latest:/data/storage --target /restore >/dev/null
        docker run --rm -i --network none --read-only --user 0 --cap-drop ALL --cap-add DAC_READ_SEARCH --label "$mine" \
            --security-opt no-new-privileges --volume "${files_volume}:/data:ro" --volume "${trial_volume}:/restore:ro" \
            --entrypoint python "$api_image" -I - /restore/buckets /data/buckets \
            <"${repo_root}/scripts/lib/compare-storage.py"
        said="Uji pulih berhasil: cadangan terbaru bisa dibuka dan isinya sama dengan yang sedang dipakai."
    else
        # Every part is read and compared with its own fingerprint: nothing is damaged, only not put back.
        restic "" check --read-data
        said="Uji pulih berhasil untuk database. Ruang disk tidak cukup untuk menaruh semua file sekali lagi, jadi
filenya hanya dibaca dan diperiksa: tidak ada yang rusak. Perbesar disknya supaya ujinya kembali lengkap."
    fi
    "${repo_root}/scripts/system-record.sh" RESTORE_DRILL
    : >"$proved"
    echo "$said"
}

# ------------------------------------------------------------------ bringing back
bring_back_databases() {
    mkdir -p "$out_dir"
    for name in kbt keycloak; do
        newest "${name}.dump" >"${out_dir}/pulih.dump"
        as_postgres psql --dbname=postgres --no-psqlrc --quiet -v ON_ERROR_STOP=1 \
            -c "DROP DATABASE IF EXISTS ${name} WITH (FORCE)"
        as_postgres pg_restore --dbname=postgres --create --exit-on-error <"${out_dir}/pulih.dump"
    done
    no_open_copy
    # Who was signed in when the backup was made is not signed in now.
    as_postgres psql --dbname=kbt --no-psqlrc --quiet -v ON_ERROR_STOP=1 -c \
        "UPDATE app.user_sessions SET revoked_at = now(), revoke_reason = 'ADMIN_REVOKED' WHERE revoked_at IS NULL"
}

clear_half_restore() {
    # What a restore made on a server that was empty (that was seen before $unfinished was written, and nothing starts
    # while it stands). Whatever fails here leaves $unfinished, so the next "pulihkan" does it again.
    no_open_copy || return 1
    for label in "$mine" com.docker.compose.project=kbt-server; do
        containers="$(docker ps --all --quiet --filter "label=${label}")" || return 1
        # shellcheck disable=SC2086  # a list
        if [ -n "$containers" ]; then docker rm --force $containers >/dev/null || return 1; fi
    done
    for volume in "$data_volume" "$files_volume"; do
        if docker volume inspect "$volume" >/dev/null 2>&1; then docker volume rm "$volume" >/dev/null || return 1; fi
    done
    rm -rf "$secrets" || return 1
    rm -f "$unfinished"
}

restore_all() {
    [ -e "${store}/config" ] || stop "tidak ada cadangan di ${store}. Salin dulu folder cadangannya ke sana."
    if [ -e "$unfinished" ]; then
        [ "$(cat "$unfinished")" = pulihkan ] || stop "yang belum selesai di sini adalah: scripts/server.sh mundur"
        echo "Pemulihan yang lalu terputus. Sisanya dibersihkan, lalu diulang dari awal."
        clear_half_restore || stop "sisanya tidak bisa dibersihkan. Periksa Docker, lalu ulangi."
    fi
    for volume in "$data_volume" "$files_volume"; do
        if docker volume inspect "$volume" >/dev/null 2>&1; then
            stop "server ini sudah berisi data (${volume}), dan pemulihan tidak pernah menimpanya. Lihat docs/runbooks/PRODUCTION.md."
        fi
    done

    printf 'Sandi cadangan (tidak tampil saat diketik): ' >&2
    if [ -t 0 ]; then stty -echo; trap 'stty echo' EXIT; fi
    IFS= read -r password || true
    if [ -t 0 ]; then stty echo; fi
    printf '\n' >&2

    # Opened beside the secrets that may be here already: they are only replaced once this worked.
    opened="${secrets}.dibuka"
    rm -rf "$opened"
    mkdir -p "$opened"
    trap 'rm -rf "$opened"' EXIT
    password_file="${opened}/backup_password"
    printf '%s' "$password" >"$password_file"
    password=""
    answer=0
    unlock || answer=$?
    if [ "$answer" = 12 ]; then stop "Sandinya salah. Tidak ada yang diubah; ulangi dengan sandi yang benar."; fi
    if [ "$answer" != 0 ] || ! restic "--cap-add CHOWN --cap-add FOWNER --volume ${opened}:/restore" \
        restore --tag harian latest:/data/secrets --target /restore --exclude backup_password >/dev/null; then
        stop "cadangannya tidak bisa dibaca; sebabnya di atas. Mungkin salinannya tidak lengkap. Tidak ada yang diubah."
    fi
    owned_by_me "$opened"

    # No data here belongs to secrets that are already there (somebody prepared this server first): the ones of the
    # backup take their place, and nothing is deleted.
    if [ -e "$secrets" ]; then
        aside="${secrets}.lama-$(date '+%Y%m%d%H%M%S')"
        mv "$secrets" "$aside"
        echo "Rahasia yang dibuat untuk server kosong ini disisihkan: ${aside}"
    fi
    echo pulihkan >"$unfinished"
    # Whatever stops this from here on leaves the server as empty as it was, so that it can simply be tried again.
    trap 'rm -rf "$opened"; clear_half_restore || true' EXIT
    mv "$opened" "$secrets"
    password_file="${secrets}/backup_password"
    "${repo_root}/scripts/server.sh" siapkan-image

    $compose up -d --no-build --wait --wait-timeout 180 postgres
    $compose run --rm --no-deps -T db-roles
    bring_back_databases
    $compose create --no-build storage
    restic "--cap-add CHOWN --cap-add FOWNER --volume ${files_volume}:/restore" \
        restore --tag harian latest:/data/storage --target /restore >/dev/null
    rm -f "$unfinished"
    trap - EXIT
    echo "Data sudah kembali. Nyalakan kantornya: scripts/server.sh jalankan"
}

go_back() {
    if [ -e "$unfinished" ]; then
        read -r what version <"$unfinished"
        [ "$what" = mundur ] || stop "yang belum selesai di sini adalah: scripts/server.sh pulihkan"
        echo "Langkah mundur yang lalu terputus. Dilanjutkan."
        unlock
    else
        [ -e "${store}/config" ] || stop "belum ada cadangan, jadi tidak ada yang dituju."
        unlock
        version="$(newest versi)" || version=""
        here="$(version_here)"
        if [ -n "$(git -C "$repo_root" status --porcelain --untracked-files=no 2>/dev/null)" ]; then
            stop "ada berkas aplikasi yang diubah di server ini (git status). Kembalikan dulu, lalu ulangi."
        fi
        case "$version" in
            "" | *[!0-9a-f]*) stop "cadangan terbaru tidak menyebut versi aplikasinya." ;;
            "$here") stop "cadangan terbaru dibuat dengan versi yang terpasang sekarang. Tidak ada yang lebih lama untuk dituju." ;;
        esac
        git -C "$repo_root" cat-file -e "${version}^{commit}" 2>/dev/null ||
            stop "versi cadangan terbaru (${version}) tidak ada di folder ini."
        at="$(restic "" snapshots --tag harian --latest 1 --json | sed -n 's/.*"time":"\([^"]*\)".*/\1/p')"
        cat <<TEXT
Aplikasi dan datanya kembali seperti pada cadangan terbaru: $(TZ=Asia/Jakarta date -d "$at" '+%d-%m-%Y %H.%M WIB').
Semua yang dicatat sesudah itu hilang dari aplikasi: pesanan, pembayaran, stok, dan seterusnya. Keadaan sekarang
disimpan dulu di folder cadangan selama dua minggu, untuk orang teknis.
TEXT
        printf 'Ketik MUNDUR lalu Enter: ' >&2
        IFS= read -r word || true
        [ "$word" = MUNDUR ] || stop "tidak ada yang diubah."
        # Nobody writes any more, and what is there now is kept before it is replaced.
        $compose --profile ai stop
        $compose up -d --no-build --wait --wait-timeout 180 postgres
        # A process of its own: a function before "||" would go on after an error.
        "${repo_root}/scripts/server-backup.sh" sebelum-mundur ||
            stop "keadaan sekarang tidak bisa disimpan, jadi tidak ada yang diganti."
        echo "$here" >"$left"
        echo "mundur ${version}" >"$unfinished"
    fi
    trap no_open_copy EXIT
    $compose up -d --no-build --wait --wait-timeout 180 postgres
    git -C "$repo_root" checkout --quiet --detach "$version"
    bring_back_databases
    # Files that were deleted since. What is there is the same: a stored file never changes.
    restic "--cap-add CHOWN --cap-add FOWNER --volume ${files_volume}:/restore" \
        restore --tag harian latest:/data/storage --target /restore --overwrite never >/dev/null
    rm -f "$unfinished"
    echo "Aplikasi dan datanya sudah kembali. Jangan jalankan perbarui sebelum ada versi yang membetulkan masalahnya."
}

case "${1:-}" in
    buat) make_backup harian ;;
    sebelum-mundur) make_backup sebelum-mundur ;; # only for "mundur"
    uji) prove_backup ;;
    pulihkan) restore_all ;;
    mundur) go_back ;;
    *) stop "pakai: scripts/server-backup.sh buat|uji|pulihkan|mundur" ;;
esac

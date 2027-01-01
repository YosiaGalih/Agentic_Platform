#!/bin/sh
# Backups of the SERVER PACKAGE (docs/runbooks/PRODUCTION.md). scripts/server.sh calls it.
#
#   scripts/server-backup.sh buat        the two databases, the files and the secrets, encrypted, into ./backups/server/repo
#   scripts/server-backup.sh uji         restores the newest backup beside the live data, compares, throws it away
#   scripts/server-backup.sh pulihkan    an empty server: brings everything back from the newest backup
#
# The store is a restic repository: encrypted with .secrets/server/backup_password, and a file that did not change is
# kept once. That folder may therefore be copied to any other place, and it must be: on the disk of the server alone
# it does not help when the disk is lost. Kept: 14 days and 8 weeks. Older backups are removed, and with them the
# people who were erased since (docs/runbooks/PRIVACY_OPERATIONS.md).
#
# The tools run in throw-away containers without network, with a read-only root and only the capabilities named
# below; the live files are mounted read-only.
set -eu

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
KBT_STACK=server
export KBT_STACK
# shellcheck source=scripts/lib/stack.sh
. "${repo_root}/scripts/lib/stack.sh"

restic_image="restic/restic:0.18.1@sha256:39d9072fb5651c80d75c7a811612eb60b4c06b32ffe87c2e9f3c7222e1797e76"
secrets="${repo_root}/.secrets/server"
home="${repo_root}/backups/server"
store="${home}/repo"
proved="${home}/uji-pulih-terakhir"
files_volume="kbt-server_storagedata"
umask 077

stop() {
    echo "BERHENTI: $*" >&2
    exit 1
}

restic() {
    # restic "DOCKER-RUN-ARGUMENTS" RESTIC-ARGUMENTS...: root without capabilities but those to read and write what
    # belongs to others; the files of the storage are private to its own user.
    extra="$1"
    shift
    # shellcheck disable=SC2086  # a list of arguments, made here
    docker run --rm -i --network none --read-only --user 0 --cap-drop ALL --cap-add DAC_OVERRIDE \
        --security-opt no-new-privileges --hostname kbt-server --tmpfs /tmp:size=256m $extra \
        --volume "${store}:/repo" --volume "${secrets}/backup_password:/run/secrets/backup_password:ro" \
        --env RESTIC_REPOSITORY=/repo --env RESTIC_PASSWORD_FILE=/run/secrets/backup_password \
        "$restic_image" --no-cache --quiet "$@"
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
            --security-opt no-new-privileges --volume "$1:/mine" --entrypoint chown "$restic_image" \
            -R "$(id -u):$(id -g)" /mine
    fi
}

make_backup() {
    [ -s "${secrets}/backup_password" ] || stop "sandi cadangan tidak ada (${secrets}/backup_password)."
    mkdir -p "$store" "$out_dir"
    find "$out_dir" -mindepth 1 -maxdepth 1 -type f -delete
    trap 'find "$out_dir" -mindepth 1 -maxdepth 1 -type f -delete' EXIT
    if [ ! -e "${store}/config" ]; then
        restic "" init
    fi

    # The databases first: a file is stored before the row that names it, so the files copied after them hold
    # everything the databases name.
    "${repo_root}/scripts/backup.sh" >/dev/null
    for file in "$out_dir"/kbt-*.dump; do mv "$file" "${out_dir}/kbt.dump"; done
    for file in "$out_dir"/kbt-*.erased.jsonl; do mv "$file" "${out_dir}/dihapus.jsonl"; done
    as_postgres pg_dump --dbname=keycloak --format=custom --compress=6 >"${out_dir}/keycloak.dump"

    restic "--volume ${out_dir}:/data/database:ro --volume ${files_volume}:/data/storage:ro --volume ${secrets}:/data/secrets:ro" \
        backup --exclude /data/storage/buckets/.vgwlocks --exclude '/data/storage/buckets/*/.sgwtmp' \
        --exclude /data/storage/iam --tag harian /data/database /data/storage /data/secrets
    restic "" forget --tag harian --group-by tags --keep-daily 14 --keep-weekly 8 --prune
    owned_by_me "$store"

    "${repo_root}/scripts/system-record.sh" BACKUP_DATABASE "$(wc -c <"${out_dir}/kbt.dump" | tr -d ' ')"
    "${repo_root}/scripts/system-record.sh" BACKUP_STORAGE "$(du -sk "$store" | awk '{ printf "%d", $1 * 1024 }')"
    echo "Cadangan dibuat: ${store}"
}

prove_backup() {
    [ -e "${store}/config" ] || stop "belum ada cadangan. Jalankan: scripts/server.sh cadangkan"
    mkdir -p "$out_dir"
    restic "" check
    trial="${out_dir}/uji.dump"
    trial_volume="kbt-server-uji-pulih"
    trap 'rm -f "$trial"; docker volume rm -f "$trial_volume" >/dev/null 2>&1 || true' EXIT
    restic "" dump latest /data/database/kbt.dump >"$trial"
    "${repo_root}/scripts/restore-drill.sh" "$trial"

    docker volume rm -f "$trial_volume" >/dev/null 2>&1 || true
    docker volume create "$trial_volume" >/dev/null
    restic "--cap-add CHOWN --cap-add FOWNER --volume ${trial_volume}:/restore" \
        restore latest:/data/storage --target /restore >/dev/null
    docker run --rm -i --network none --read-only --user 0 --cap-drop ALL --cap-add DAC_READ_SEARCH \
        --security-opt no-new-privileges --volume "${files_volume}:/data:ro" --volume "${trial_volume}:/restore:ro" \
        --entrypoint python "$api_image" -I - /restore/buckets /data/buckets \
        <"${repo_root}/scripts/lib/compare-storage.py"
    "${repo_root}/scripts/system-record.sh" RESTORE_DRILL
    : >"$proved"
    echo "Uji pulih berhasil: cadangan terbaru bisa dibuka dan isinya sama dengan yang sedang dipakai."
}

undo_restore() {
    # Only reached on a server that restore_all found empty.
    if [ -s "${secrets}/settings.env" ]; then
        $compose down --volumes --remove-orphans >/dev/null 2>&1 || true
    fi
    rm -rf "$secrets"
    rm -f "${out_dir}/pulih.dump"
}

restore_all() {
    [ -e "${store}/config" ] || stop "tidak ada cadangan di ${store}. Salin dulu folder cadangannya ke sana."
    for volume in kbt-server_pgdata "$files_volume"; do
        if docker volume inspect "$volume" >/dev/null 2>&1; then
            stop "server ini sudah berisi data (${volume}), dan pemulihan tidak pernah menimpanya. Lihat docs/runbooks/PRODUCTION.md."
        fi
    done

    # No data here belongs to secrets that are already there (somebody prepared this server first): the ones of the
    # backup take their place, and nothing is deleted.
    if [ -e "$secrets" ]; then
        aside="${secrets}.lama-$(date '+%Y%m%d%H%M%S')"
        mv "$secrets" "$aside"
        echo "Rahasia yang dibuat untuk server kosong ini disisihkan: ${aside}"
    fi
    printf 'Sandi cadangan (tidak tampil saat diketik): ' >&2
    if [ -t 0 ]; then stty -echo; trap 'stty echo' EXIT INT TERM; fi
    IFS= read -r password || true
    if [ -t 0 ]; then stty echo; fi
    printf '\n' >&2
    # Whatever stops this from here on leaves the server as empty as it was, so that it can simply be tried again.
    restored=""
    trap '[ -n "$restored" ] || undo_restore' EXIT
    trap 'exit 130' INT TERM
    mkdir -p "$secrets"
    printf '%s' "$password" >"${secrets}/backup_password"
    password=""
    if ! restic "--cap-add CHOWN --cap-add FOWNER --volume ${secrets}:/restore" \
        restore latest:/data/secrets --target /restore --exclude backup_password >/dev/null; then
        stop "cadangan tidak bisa dibuka. Periksa sandinya, lalu ulangi."
    fi
    owned_by_me "$secrets"
    "${repo_root}/scripts/server.sh" siapkan-image

    $compose up -d --no-build --wait --wait-timeout 180 postgres
    $compose run --rm --no-deps -T db-roles
    mkdir -p "$out_dir"
    for name in kbt keycloak; do
        restic "" dump latest "/data/database/${name}.dump" >"${out_dir}/pulih.dump"
        as_postgres psql --dbname=postgres --no-psqlrc --quiet -v ON_ERROR_STOP=1 \
            -c "DROP DATABASE ${name} WITH (FORCE)"
        as_postgres pg_restore --dbname=postgres --create --exit-on-error <"${out_dir}/pulih.dump"
    done
    rm -f "${out_dir}/pulih.dump"
    # Who was signed in when the backup was made is not signed in now.
    as_postgres psql --dbname=kbt --no-psqlrc --quiet -v ON_ERROR_STOP=1 -c \
        "UPDATE app.user_sessions SET revoked_at = now(), revoke_reason = 'ADMIN_REVOKED' WHERE revoked_at IS NULL"

    $compose create --no-build storage
    restic "--cap-add CHOWN --cap-add FOWNER --volume ${files_volume}:/restore" \
        restore latest:/data/storage --target /restore >/dev/null
    restored=yes
    echo "Data sudah kembali. Nyalakan kantornya: scripts/server.sh jalankan"
}

case "${1:-}" in
    buat) make_backup ;;
    uji) prove_backup ;;
    pulihkan) restore_all ;;
    *) stop "pakai: scripts/server-backup.sh buat|uji|pulihkan" ;;
esac

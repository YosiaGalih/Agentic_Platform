#!/bin/sh
# Backs up the database of the local stack (custom-format pg_dump) into ./backups (git-ignored). For the server
# package, scripts/server-backup.sh calls it, encrypts what it wrote and records that only then.
#
#   scripts/backup.sh            -> backups/kbt-<UTC timestamp>.dump
#                                   backups/kbt-<UTC timestamp>.erased.jsonl
#
# The dump contains personal data and the audit log: it is written with mode 0600 and must never
# be committed or shared (docs/runbooks/BACKUP_RESTORE.md).
#
# The second file lists who was erased (kind, id, when, by whom; no name). An older dump still knows them:
# after restoring one, work off all the lists with `python -m app.cli privacy-reapply`. A database from before
# migration 0018 knows no erasures, so its dump has no list.
set -eu

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/lib/stack.sh
. "${repo_root}/scripts/lib/stack.sh"

umask 077
mkdir -p "$out_dir"
file="${out_dir}/kbt-$(date -u +%Y%m%dT%H%M%SZ).dump"
erased="${file%.dump}.erased.jsonl"
trap 'rm -f "${file}.partial" "${erased}.partial"' EXIT
trap 'exit 130' HUP INT TERM

# shellcheck disable=SC2016  # expanded inside the container
$compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec pg_dump \
    --host=127.0.0.1 --username=postgres --dbname=kbt --format=custom --compress=6' >"${file}.partial"
mv "${file}.partial" "$file"

query() {
    # shellcheck disable=SC2016  # expanded inside the container
    $compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql \
        --host=127.0.0.1 --username=postgres --dbname=kbt --set=ON_ERROR_STOP=1 --no-psqlrc --tuples-only \
        --no-align --file=-'
}
knows_erasures="$(echo "SELECT count(*) FROM information_schema.columns
    WHERE table_schema = 'app' AND table_name = 'clients' AND column_name = 'erased_at';" | query)"
if [ "$knows_erasures" = 0 ]; then
    echo "backup: this database is from before erasures (migration 0018), so there is no list of them" >&2
else
    query <"${repo_root}/scripts/erased-people.sql" >"${erased}.partial"
    mv "${erased}.partial" "$erased"
fi
bytes="$(wc -c <"$file" | tr -d ' ')"
if [ "${KBT_STACK:-local}" = local ]; then
    "${repo_root}/scripts/system-record.sh" BACKUP_DATABASE "$bytes"
fi
echo "backup written: ${file} (${bytes} bytes)"

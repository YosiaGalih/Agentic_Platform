#!/bin/sh
# Backs up the LOCAL Compose database (custom-format pg_dump) into ./backups (git-ignored).
#
#   scripts/backup.sh            -> backups/kbt-<UTC timestamp>.dump
#                                   backups/kbt-<UTC timestamp>.erased.jsonl
#
# The dump contains personal data and the audit log: it is written with mode 0600 and must never
# be committed or shared. Production uses managed PostgreSQL backups with PITR instead
# (docs/runbooks/BACKUP_RESTORE.md).
#
# The second file lists who was erased (kind, id, when, by whom; no name). An older dump still knows them:
# after restoring one, work off the newest list with `python -m app.cli privacy-reapply`.
set -eu

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
compose="docker compose --project-directory ${repo_root} -f ${repo_root}/docker-compose.yml"
out_dir="${repo_root}/backups"

umask 077
mkdir -p "$out_dir"
file="${out_dir}/kbt-$(date -u +%Y%m%dT%H%M%SZ).dump"

# shellcheck disable=SC2016  # expanded inside the container
$compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec pg_dump \
    --host=127.0.0.1 --username=postgres --dbname=kbt --format=custom --compress=6' >"${file}.partial"
mv "${file}.partial" "$file"

erased="${file%.dump}.erased.jsonl"
# shellcheck disable=SC2016  # expanded inside the container
$compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql \
    --host=127.0.0.1 --username=postgres --dbname=kbt --set=ON_ERROR_STOP=1 --no-psqlrc --tuples-only \
    --no-align --file=-' <"${repo_root}/scripts/erased-people.sql" >"${erased}.partial"
mv "${erased}.partial" "$erased"
bytes="$(wc -c <"$file" | tr -d ' ')"
"${repo_root}/scripts/system-record.sh" BACKUP_DATABASE "$bytes"
echo "backup written: ${file} (${bytes} bytes)"

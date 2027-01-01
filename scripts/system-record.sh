#!/bin/sh
# Records that a backup or a rehearsed restore of the LOCAL Compose stack succeeded, for the page
# "Kesehatan Sistem" and its alarm (docs/runbooks/SYSTEM_HEALTH.md). Called by the scripts that do the work.
#
#   scripts/system-record.sh BACKUP_DATABASE|BACKUP_STORAGE|RESTORE_DRILL [BYTES]
#
# What was done stays done when it cannot be recorded, before migration 0019 for example: this only warns.
set -eu

kind="$1"
bytes="${2:-0}"
case "$kind" in BACKUP_DATABASE | BACKUP_STORAGE | RESTORE_DRILL) ;; *) exit 64 ;; esac
case "$bytes" in '' | *[!0-9]*) exit 64 ;; esac

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
compose="docker compose --project-directory ${repo_root} -f ${repo_root}/docker-compose.yml"

# shellcheck disable=SC2016  # expanded inside the container
if ! echo "INSERT INTO app.system_records (id, kind, ok, finished_at, facts)
    VALUES (gen_random_uuid(), '${kind}', true, clock_timestamp(), jsonb_build_object('bytes', ${bytes}));" |
    $compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql \
        --host=127.0.0.1 --username=postgres --dbname=kbt --set=ON_ERROR_STOP=1 --no-psqlrc --quiet --file=-' \
        >/dev/null 2>&1; then
    echo "system-record: ${kind} succeeded but could not be recorded; Kesehatan Sistem does not know of it" >&2
fi

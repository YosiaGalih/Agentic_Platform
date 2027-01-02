#!/bin/sh
# Restore drill: restores a dump into a scratch database next to the
# live one, checks schema, row-level security, privileges, row counts and the audit hash chain on
# the restored copy, checks the database-level privileges carried by the dump, then drops the copy.
# The live database is only read.
#
#   scripts/restore-drill.sh [backups/kbt-<timestamp>.dump]     (default: the newest dump)
set -eu

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/lib/stack.sh
. "${repo_root}/scripts/lib/stack.sh"
drill_db=kbt_restore_drill

dump="${1:-}"
if [ -z "$dump" ]; then
    dump="$(ls -1t "${out_dir}"/kbt-*.dump 2>/dev/null | head -n 1 || true)"
fi
if [ -z "$dump" ] || [ ! -s "$dump" ]; then
    echo "restore-drill: no dump found; run scripts/backup.sh first" >&2
    exit 1
fi

psql_as_postgres() {
    # psql_as_postgres DATABASE SQL...: runs statements as the bootstrap superuser inside the container.
    database="$1"
    shift
    # shellcheck disable=SC2016
    $compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql \
        --host=127.0.0.1 --username=postgres --no-psqlrc -v ON_ERROR_STOP=1 -At "$@"' sh --dbname="$database" "$@"
}

cleanup() {
    psql_as_postgres postgres -c "DROP DATABASE IF EXISTS ${drill_db} WITH (FORCE)" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' HUP INT TERM

echo "restore-drill: restoring $(basename "$dump") into ${drill_db}"
psql_as_postgres postgres -c "DROP DATABASE IF EXISTS ${drill_db} WITH (FORCE)" -c "CREATE DATABASE ${drill_db}" >/dev/null
# shellcheck disable=SC2016
$compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec pg_restore \
    --host=127.0.0.1 --username=postgres --dbname='"${drill_db}"' --exit-on-error' <"$dump"

checks="
SELECT 'tables in schema app: ' || count(*) FROM pg_tables WHERE schemaname = 'app';
SELECT 'rls enabled on app.tasks: ' || relrowsecurity FROM pg_class WHERE oid = 'app.tasks'::regclass;
SELECT 'rls policies on app.tasks: ' || count(*) FROM pg_policies WHERE schemaname = 'app' AND tablename = 'tasks';
SELECT 'append-only triggers on app.audit_logs: ' || count(*) FROM pg_trigger
    WHERE tgrelid = 'app.audit_logs'::regclass AND NOT tgisinternal;
SELECT 'tables owned by kbt_app: ' || count(*) FROM pg_tables WHERE tableowner = 'kbt_app';
SELECT 'users: ' || count(*) FROM app.users;
SELECT 'tasks: ' || count(*) FROM app.tasks;
SELECT 'audit entries: ' || count(*) FROM app.audit_logs;
"
restored="$(psql_as_postgres "$drill_db" -c "$checks")"
live="$(psql_as_postgres kbt -c "$checks")"
echo "$restored" | sed 's/^/  restored  /'
if [ "$restored" != "$live" ]; then
    echo "restore-drill: the restored copy differs from the live database:" >&2
    echo "$live" | sed 's/^/  live      /' >&2
    echo "  (expected only if data changed after the dump was taken)" >&2
fi

# The scratch copy is restored without --create, so it cannot show the database-level privileges.
# An in-place restore (docs/runbooks/BACKUP_RESTORE.md) uses pg_restore --create: prove the dump
# carries the REVOKE from PUBLIC and the CONNECT grants that initdb applied.
echo "restore-drill: checking the database-level privileges carried by the dump"
db_acl="$($compose exec -T postgres pg_restore --create --schema-only --file=- <"$dump" |
    grep -E '^(REVOKE|GRANT) .* ON DATABASE kbt ' || true)"
echo "$db_acl" | sed 's/^/  dump      /'
if ! echo "$db_acl" | grep -Eq '^REVOKE (ALL|.*CONNECT.*) ON DATABASE kbt FROM PUBLIC;$' ||
    ! echo "$db_acl" | grep -Fxq 'GRANT CONNECT ON DATABASE kbt TO kbt_app;'; then
    echo "restore-drill: the dump does not carry the database privileges (REVOKE PUBLIC, CONNECT for kbt_app)" >&2
    exit 1
fi

echo "restore-drill: verifying the audit hash chain of the restored copy as the runtime role"
# shellcheck disable=SC2016
$compose run --rm --no-deps -T migrate sh -ec '
    DATABASE_URL="$(sed "s#/kbt\(\$\|?\)#/$1\1#" /run/secrets/database_url)"
    case "$DATABASE_URL" in
        */"$1" | */"$1"\?*) ;;
        *) echo "restore-drill: the copy is not what would be checked" >&2; exit 1 ;;
    esac
    export DATABASE_URL
    exec python -m app.cli audit-verify' sh "$drill_db"
if [ "${KBT_STACK:-local}" = local ]; then
    "${repo_root}/scripts/system-record.sh" RESTORE_DRILL
fi
echo "restore-drill: OK (scratch database dropped)"

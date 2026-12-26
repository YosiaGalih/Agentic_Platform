#!/bin/sh
# Provisions the KOPI BUKA TUTUP database roles and schema, idempotently: safe to run on every start.
#
#   kbt_migrator      owns schema "app"; runs Alembic migrations and sync-rbac (never used by a service).
#   kbt_app           runtime role of the API.
#   kbt_media         runtime role of the media worker (Phase 2).
#   kbt_agent_worker  runtime role of the agent worker (Phase 2; until then the worker shared kbt_app).
#   kbt_scheduler     runtime role of the automations' scheduler (Phase 6).
# The runtime roles are not superusers, have no BYPASSRLS and own nothing: the migrations grant each one exactly
# the table and column privileges it needs. This script never grants table privileges.
#
# Two callers:
#   initdb/10-roles.sh  once, on an empty data directory, over the local socket (the image's entrypoint
#                       exports PGPASSWORD for its init scripts);
#   db-roles (compose)  on every start, over TCP before `migrate`, so an existing volume gets the roles added by
#                       later phases, and any rotated role password, without a reset.
# The caller sets PGUSER (the bootstrap superuser) and PGDATABASE; db-roles also sets PGHOST and
# KBT_SUPERUSER_PASSWORD_FILE.
#
# Passwords are read from Docker secret files inside psql (\set with backticks), so they never appear in a process
# list, an environment variable or the logs. The superuser's password goes into a private pgpass file on tmpfs.
set -eu

for name in db_migrator_password db_app_password db_media_password db_agent_worker_password \
    db_scheduler_password; do
    if [ ! -s "/run/secrets/${name}" ]; then
        echo "roles.sh: missing secret /run/secrets/${name}" >&2
        exit 1
    fi
done
: "${PGUSER:?roles.sh: PGUSER must name the bootstrap superuser}"
: "${PGDATABASE:?roles.sh: PGDATABASE must name the application database}"

if [ -n "${KBT_SUPERUSER_PASSWORD_FILE:-}" ]; then
    if [ ! -s "$KBT_SUPERUSER_PASSWORD_FILE" ]; then
        echo "roles.sh: missing secret ${KBT_SUPERUSER_PASSWORD_FILE}" >&2
        exit 1
    fi
    umask 077
    pgpass="$(mktemp /tmp/pgpass.XXXXXX)"
    trap 'rm -f "$pgpass"' EXIT
    # pgpass escapes backslash and colon; printf is a shell builtin, so the value is never a process argument.
    printf '*:*:*:*:%s\n' "$(sed -e 's/\\/\\\\/g' -e 's/:/\\:/g' "$KBT_SUPERUSER_PASSWORD_FILE")" >"$pgpass"
    export PGPASSFILE="$pgpass"
fi

psql --no-psqlrc --quiet -v ON_ERROR_STOP=1 --set=db="$PGDATABASE" <<'SQL'
\set migrator_password `cat /run/secrets/db_migrator_password`
\set app_password `cat /run/secrets/db_app_password`
\set media_password `cat /run/secrets/db_media_password`
\set agent_worker_password `cat /run/secrets/db_agent_worker_password`
\set scheduler_password `cat /run/secrets/db_scheduler_password`
SET client_min_messages = warning;

BEGIN;

-- Create the roles that are missing (a new volume, or one initialised by an earlier phase)...
SELECT format('CREATE ROLE %I', name)
FROM unnest(ARRAY['kbt_migrator', 'kbt_app', 'kbt_media', 'kbt_agent_worker', 'kbt_scheduler']) AS name
WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = name)
\gexec

-- ...then (re)apply every attribute and password, so a rotated secret takes effect on the next start.
ALTER ROLE kbt_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'migrator_password';
ALTER ROLE kbt_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    CONNECTION LIMIT 50 PASSWORD :'app_password';
ALTER ROLE kbt_media LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    CONNECTION LIMIT 20 PASSWORD :'media_password';
ALTER ROLE kbt_agent_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    CONNECTION LIMIT 20 PASSWORD :'agent_worker_password';
ALTER ROLE kbt_scheduler LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    CONNECTION LIMIT 5 PASSWORD :'scheduler_password';

REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO kbt_migrator, kbt_app, kbt_media, kbt_agent_worker, kbt_scheduler;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- gen_random_uuid() is built in; pgcrypto is kept for parity with the schema package.
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE SCHEMA IF NOT EXISTS app AUTHORIZATION kbt_migrator;

COMMIT;

\unset migrator_password
\unset app_password
\unset media_password
\unset agent_worker_password
\unset scheduler_password
SQL

echo "roles.sh: roles kbt_migrator, kbt_app, kbt_media, kbt_agent_worker, kbt_scheduler and schema app are ready"

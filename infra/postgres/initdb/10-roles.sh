#!/bin/sh
# Provisions the KOPI BUKA TUTUP database roles and schema. The official postgres image runs this
# once, on an empty data directory, as the bootstrap superuser (POSTGRES_USER).
#
#   kbt_migrator  owns schema "app"; runs Alembic migrations and sync-rbac (never used by the API).
#   kbt_app       runtime role of the API: no superuser, no BYPASSRLS, owns nothing; migrations
#                 grant it exactly the table/column privileges it needs.
#
# Passwords are read from Docker secret files inside psql (\set with backticks), so they never
# appear in a process list, an environment variable or the logs.
set -eu

for name in db_migrator_password db_app_password; do
    if [ ! -s "/run/secrets/${name}" ]; then
        echo "10-roles.sh: missing secret /run/secrets/${name}" >&2
        exit 1
    fi
done

psql --no-psqlrc -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --set=db="$POSTGRES_DB" <<'SQL'
\set migrator_password `cat /run/secrets/db_migrator_password`
\set app_password `cat /run/secrets/db_app_password`

CREATE ROLE kbt_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'migrator_password';
CREATE ROLE kbt_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    CONNECTION LIMIT 50 PASSWORD :'app_password';
\unset migrator_password
\unset app_password

REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO kbt_migrator, kbt_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- gen_random_uuid() is built in; pgcrypto is kept for parity with the schema package.
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE SCHEMA app AUTHORIZATION kbt_migrator;
SQL

echo "10-roles.sh: roles kbt_migrator and kbt_app and schema app are ready"

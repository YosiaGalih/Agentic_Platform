#!/bin/sh
# Makes the database and the role of the login server (Keycloak), idempotently; the server package runs it after
# roles.sh, with the same settings. The two databases share a server and nothing else: kbt_login cannot connect to
# the database of the office, and no role of the office to that of the login server.
set -eu

for name in postgres_password db_login_password; do
    if [ ! -s "/run/secrets/${name}" ]; then
        echo "login-database.sh: missing secret /run/secrets/${name}" >&2
        exit 1
    fi
done

umask 077
pgpass="$(mktemp /tmp/pgpass.XXXXXX)"
trap 'rm -f "$pgpass"' EXIT
printf '*:*:*:*:%s\n' "$(sed -e 's/\\/\\\\/g' -e 's/:/\\:/g' /run/secrets/postgres_password)" >"$pgpass"
export PGPASSFILE="$pgpass"

psql --no-psqlrc --quiet --dbname=postgres -v ON_ERROR_STOP=1 <<'SQL'
\set login_password `cat /run/secrets/db_login_password`
SELECT 'CREATE ROLE kbt_login' WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'kbt_login')
\gexec
ALTER ROLE kbt_login LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    CONNECTION LIMIT 30 PASSWORD :'login_password';
SELECT 'CREATE DATABASE keycloak OWNER kbt_login'
WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_database WHERE datname = 'keycloak')
\gexec
REVOKE ALL ON DATABASE keycloak FROM PUBLIC;
\unset login_password
SQL

echo "login-database.sh: role kbt_login and database keycloak are ready"

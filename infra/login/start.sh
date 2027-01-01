#!/bin/sh
# Starts Keycloak for the server package. Its secrets come from files and are handed over through the
# environment of this process only (never the environment of the container, which `docker inspect` shows).
# The administration client is made on the very first start; scripts/server.sh uses it for accounts.
set -eu

secret() {
    if [ ! -s "/run/secrets/$1" ]; then
        echo "login start.sh: missing secret /run/secrets/$1" >&2
        exit 1
    fi
    tr -d '\r\n' <"/run/secrets/$1"
}

KC_DB_PASSWORD="$(secret db_login_password)"
KC_BOOTSTRAP_ADMIN_CLIENT_SECRET="$(secret login_admin_secret)"
export KC_DB_PASSWORD KC_BOOTSTRAP_ADMIN_CLIENT_SECRET

exec /opt/keycloak/bin/kc.sh start --optimized

#!/bin/sh
# Makes the secrets and the certificates of the SERVER PACKAGE in ./.secrets/server (git-ignored). Called by
# scripts/server.sh siapkan; what exists is kept, so it may run again at any time.
#
# Every value is random and belongs to this server alone. The certificates of PostgreSQL, Redis, storage and the
# login server are signed by an authority made here, whose key is thrown away as soon as it has signed: nobody can
# make another certificate that the office would trust. They hold for ten years, because nobody watches over them
# and the day they end the office stops; to renew them, remove internal_ca and run this again, then start everything.
#
# The backup copies this whole directory, encrypted with backup_password. That one must also be kept outside this
# server: without it no backup can be opened (docs/runbooks/PRODUCTION.md).
set -eu

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
dir="${KBT_SERVER_DIR:-${repo_root}/.secrets/server}"
# shellcheck source=scripts/lib/secret-files.sh
. "${repo_root}/scripts/lib/secret-files.sh"

if ! command -v openssl >/dev/null 2>&1; then
    echo "server-secrets: perintah openssl tidak ada. Pasang dulu: sudo apt-get install -y openssl" >&2
    exit 1
fi
mkdir -p "$(dirname "$dir")"
secret_directory

for name in postgres db_migrator db_app db_media db_agent_worker db_scheduler db_login redis; do
    ensure_random "${name}_password" 40
done
ensure_random oidc_client_secret 48
ensure_random login_admin_secret 48
ensure_random backup_password 40
ensure_storage_account storage_root_credentials kbt-root
ensure_storage_account storage_api_credentials kbt-api
ensure_storage_account storage_media_credentials kbt-media
ensure_audit_key server

if [ -s "${dir}/internal_ca" ]; then
    echo "kept      internal_ca and the certificates it signed"
else
    work="$(mktemp -d "${dir}/.tls.XXXXXX")"
    trap 'rm -rf "$work"' EXIT
    days=3650
    new_key() {
        openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$1"
    }
    new_key "${work}/ca.key"
    openssl req -x509 -new -key "${work}/ca.key" -days "$days" -subj "/CN=Kopi Buka Tutup internal authority" \
        -addext "basicConstraints=critical,CA:TRUE,pathlen:0" -addext "keyUsage=critical,keyCertSign" \
        -out "${work}/ca.crt"
    for service in postgres redis storage login; do
        new_key "${work}/${service}.key"
        openssl req -new -key "${work}/${service}.key" -subj "/CN=${service}" -out "${work}/${service}.csr"
        printf 'subjectAltName=DNS:%s\nextendedKeyUsage=serverAuth\nbasicConstraints=critical,CA:FALSE\n' \
            "$service" >"${work}/${service}.ext"
        openssl x509 -req -in "${work}/${service}.csr" -CA "${work}/ca.crt" -CAkey "${work}/ca.key" \
            -days "$days" -extfile "${work}/${service}.ext" -out "${work}/${service}.crt" 2>/dev/null
    done
    for service in postgres redis storage login; do
        write_secret "${service}_tls_key" "$(cat "${work}/${service}.key")"
        write_secret "${service}_tls_cert" "$(cat "${work}/${service}.crt")"
    done
    # Last: a run that was cut short starts over.
    write_secret internal_ca "$(cat "${work}/ca.crt")"
    echo "generated internal_ca and the certificates of postgres, redis, storage and login"
fi

# Connection strings are derived from the passwords above (always rewritten, so they stay in sync).
database() {
    # database SECRET ROLE: ssl=verify-full is asyncpg's word for "TLS, and make sure it is our server".
    write_secret "$1" "postgresql://kbt_${2}:$(read_secret "db_${2}_password")@postgres:5432/kbt?ssl=verify-full"
}
database database_url app
database migration_database_url migrator
database agent_worker_database_url agent_worker
database scheduler_database_url scheduler
database media_database_url media
write_secret redis_url \
    "rediss://kbt_api:$(read_secret redis_password)@redis:6379/0?ssl_ca_certs=/run/secrets/internal_ca"
echo "derived   the connection strings"

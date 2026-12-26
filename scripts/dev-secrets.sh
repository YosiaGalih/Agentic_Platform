#!/bin/sh
# Generates the secrets of the LOCAL Docker Compose stack into ./.secrets (git-ignored).
#
#   scripts/dev-secrets.sh          create missing secrets; existing ones are kept
#
# Each secret is one file, mounted read-only into the containers that need it at /run/secrets/<name>
# (KBT_SECRETS_DIR). Values are random per machine; nothing here is a shared default.
# The directory is 0700 (only you can list or open it on the host); files are 0644 because the
# containers read them as unprivileged users (uid 70, 999, 10001) through the bind mount.
#
# Rotation (docs/runbooks/SECRET_MANAGEMENT.md): delete a password file and run this script again,
# then recreate the containers that mount it. Files are replaced (new inode), so a running container
# keeps the old value until it is recreated. The database role passwords are applied by the db-roles
# service (infra/postgres/roles.sh) and the object storage account secrets by storage-init on every
# `make up`, so a new one takes effect without a reset. Never delete audit_hmac_keys: prepend a new
# key instead, or the existing audit chain cannot be verified.
# The Anthropic API key is never generated here: scripts/anthropic-key.sh stores a real one on request.
set -eu

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
dir="${repo_root}/.secrets"

random_token() {
    # $1 characters from [A-Za-z0-9]: safe inside URLs without escaping.
    LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom 2>/dev/null | head -c "$1"
}

random_key_b64url() {
    # 32 random bytes, base64url without padding (an AUDIT_HMAC_KEYS key).
    head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=\n'
}

write_secret() {
    # write_secret NAME VALUE: atomic write, no trailing newline, mode 0644 inside the 0700 directory.
    tmp="${dir}/.${1}.tmp"
    printf '%s' "$2" >"$tmp"
    chmod 0644 "$tmp"
    mv -f "$tmp" "${dir}/${1}"
}

ensure_random() {
    # ensure_random NAME LENGTH: keep an existing value, otherwise generate one.
    if [ -s "${dir}/${1}" ]; then
        echo "kept      ${1}"
    else
        write_secret "$1" "$(random_token "$2")"
        echo "generated ${1}"
    fi
}

ensure_storage_account() {
    # ensure_storage_account NAME ACCESS_KEY: "<access_key>:<random secret>" for an object storage account;
    # an existing value is kept. storage-init applies the secrets on every `make up`.
    if [ -s "${dir}/${1}" ]; then
        echo "kept      ${1}"
    else
        write_secret "$1" "${2}:$(random_token 40)"
        echo "generated ${1}"
    fi
}

read_secret() {
    cat "${dir}/${1}"
}

umask 077
mkdir -p "$dir"
chmod 0700 "$dir"

ensure_random postgres_password 40
ensure_random db_migrator_password 40
ensure_random db_app_password 40
ensure_random db_media_password 40
ensure_random db_agent_worker_password 40
ensure_random db_scheduler_password 40
ensure_random redis_password 40
ensure_random oidc_client_secret 48
ensure_storage_account storage_root_credentials kbt-root
ensure_storage_account storage_api_credentials kbt-api
ensure_storage_account storage_media_credentials kbt-media

if [ -s "${dir}/audit_hmac_keys" ]; then
    echo "kept      audit_hmac_keys"
else
    write_secret audit_hmac_keys "local-$(date -u +%Y%m%d):$(random_key_b64url)"
    echo "generated audit_hmac_keys"
fi

# Connection strings are derived from the passwords above (always rewritten, so they stay in sync).
write_secret database_url "postgresql://kbt_app:$(read_secret db_app_password)@postgres:5432/kbt"
write_secret migration_database_url "postgresql://kbt_migrator:$(read_secret db_migrator_password)@postgres:5432/kbt"
write_secret agent_worker_database_url \
    "postgresql://kbt_agent_worker:$(read_secret db_agent_worker_password)@postgres:5432/kbt"
write_secret scheduler_database_url "postgresql://kbt_scheduler:$(read_secret db_scheduler_password)@postgres:5432/kbt"
write_secret media_database_url "postgresql://kbt_media:$(read_secret db_media_password)@postgres:5432/kbt"
write_secret redis_url "redis://kbt_api:$(read_secret redis_password)@redis:6379/0"
echo "derived   database_url migration_database_url agent_worker_database_url scheduler_database_url"
echo "derived   media_database_url redis_url"
echo "secrets directory: ${dir} (never commit it; it is listed in .gitignore)"

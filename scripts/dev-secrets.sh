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

# shellcheck source=scripts/lib/secret-files.sh
. "${repo_root}/scripts/lib/secret-files.sh"

secret_directory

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

ensure_audit_key local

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

#!/bin/sh
# Starts VersityGW (docs/phase-2/DESIGN.md section 4). The server package adds TLS through VGW_CERT and VGW_KEY:
#   * the root key comes from the secret file storage_root_credentials ("<access_key>:<secret>") and is
#     handed to the gateway through its environment only (never compose environment or argv, which
#     `docker inspect` and `ps` show). Only this process and the storage-init one-shot hold it;
#   * S3 on :7070 (the edge forwards /kbt-incoming/ and /kbt-media/ here); the admin API (accounts) on
#     :7071, which the edge never forwards;
#   * no request logging (--quiet, no access log, log level silent): the query string of a signed URL is
#     a bearer credential;
#   * ACL headers are ignored (--noacl): access comes only from the bucket policies storage-init applies;
#   * objects and directories are private to the gateway user (0600/0700).
set -eu
umask 077

secret_file="${STORAGE_ROOT_CREDENTIALS_FILE:-/run/secrets/storage_root_credentials}"
if [ ! -s "$secret_file" ]; then
    echo "storage start.sh: missing secret ${secret_file}" >&2
    exit 1
fi
credentials="$(tr -d '\r\n' <"$secret_file")"
ROOT_ACCESS_KEY_ID="${credentials%%:*}"
ROOT_SECRET_ACCESS_KEY="${credentials#*:}"
unset credentials
case "$ROOT_ACCESS_KEY_ID" in
    '' | *[!A-Za-z0-9-]*)
        echo "storage start.sh: the root access key must be letters, digits and '-'" >&2
        exit 1
        ;;
esac
if [ "${#ROOT_SECRET_ACCESS_KEY}" -lt 16 ] || [ "$ROOT_SECRET_ACCESS_KEY" = "$ROOT_ACCESS_KEY_ID" ]; then
    echo "storage start.sh: the root secret is missing or too short" >&2
    exit 1
fi
export ROOT_ACCESS_KEY_ID ROOT_SECRET_ACCESS_KEY

data="${STORAGE_DATA_DIR:-/var/lib/versitygw}"
mkdir -p "$data/buckets" "$data/iam"

exec /usr/local/bin/versitygw \
    --port :7070 \
    --admin-port :7071 \
    --health /health \
    --quiet \
    --log-level silent \
    --noacl \
    --iam-dir "$data/iam" \
    posix --dir-perms 0700 --file-perms 0600 "$data/buckets"

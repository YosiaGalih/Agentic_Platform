# shellcheck shell=sh
# One secret per file, for the scripts that make them (dev-secrets.sh, server-secrets.sh). The caller sets $dir.
# The directory is 0700 (only its owner can list or open it on the host); the files are 0644 because the
# containers read them as unprivileged users (uid 70, 999, 10001) through the bind mount.

secret_directory() {
    umask 077
    mkdir -p "$dir"
    chmod 0700 "$dir"
}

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
    # an existing value is kept. storage-init applies the secrets on every start.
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

ensure_audit_key() {
    # ensure_audit_key PREFIX: the key that signs the audit chain. Without it the chain cannot be verified, so it
    # is never made again: a new key is put in front of the old one (docs/runbooks/SECRET_MANAGEMENT.md).
    if [ -s "${dir}/audit_hmac_keys" ]; then
        echo "kept      audit_hmac_keys"
    else
        write_secret audit_hmac_keys "${1}-$(date -u +%Y%m%d):$(random_key_b64url)"
        echo "generated audit_hmac_keys"
    fi
}

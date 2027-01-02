#!/bin/sh
# Stores the Anthropic API key of the LOCAL agent worker in .secrets/anthropic_api_key (git-ignored).
#
#   scripts/anthropic-key.sh            prompt for the key (input hidden) or read it from a pipe
#   scripts/anthropic-key.sh --remove   delete the stored key, then recreate the worker
#
# For the server package: scripts/server.sh kunci-ai, which names its own directory (KBT_KEY_DIR).
#
# The key is never printed, logged or put on a command line. Only the worker container mounts it, and
# only when docker-compose.anthropic.yml is used (docs/runbooks/AGENT_OPERATIONS.md). The API, the web
# app and the browser never see it. dev-secrets.sh never creates it: a real key is a deliberate choice.
set -eu

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
dir="${KBT_KEY_DIR:-${repo_root}/.secrets}"
next="start with: make up-anthropic"
if [ -n "${KBT_KEY_DIR:-}" ]; then next="start with: scripts/server.sh jalankan"; fi
target="${dir}/anthropic_api_key"
umask 077
mkdir -p "$dir"
chmod 0700 "$dir"

if [ "${1:-}" = "--remove" ] || [ "${1:-}" = "--hapus" ]; then
    rm -f "$target"
    echo "removed   anthropic_api_key"
    if [ -z "${KBT_KEY_DIR:-}" ]; then echo "now run: docker compose up -d --force-recreate worker"; fi
    exit 0
fi

key=""
if [ -t 0 ]; then
    printf 'Anthropic API key (input hidden): ' >&2
    trap 'stty echo' EXIT INT TERM
    stty -echo
    IFS= read -r key || true
    stty echo
    trap - EXIT INT TERM
    printf '\n' >&2
else
    IFS= read -r key || true
fi

case "$key" in
    sk-ant-*) ;;
    *)
        echo "refused: an Anthropic API key starts with sk-ant-" >&2
        exit 1
        ;;
esac
if [ "${#key}" -lt 40 ] || printf '%s' "$key" | grep -q '[[:space:]]'; then
    echo "refused: the key looks truncated or contains whitespace" >&2
    exit 1
fi

tmp="${dir}/.anthropic_api_key.tmp"
printf '%s' "$key" >"$tmp"
key=""
# 0644 like the other secrets: the worker reads it as an unprivileged user through the bind mount;
# the directory itself stays 0700, so other host users cannot reach it.
chmod 0644 "$tmp"
mv -f "$tmp" "$target"
echo "stored    anthropic_api_key in ${dir} (never commit it); ${next}"

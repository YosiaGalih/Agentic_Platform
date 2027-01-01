#!/bin/sh
# Starts Redis with a generated configuration:
#   * the "default" user is disabled; the API authenticates as "kbt_api" (password: Docker secret);
#   * kbt_api may only run the commands the API uses, on its own key prefixes (oidc:tx:*, rl:*);
#     note that redis-py sends INCRBY for incr(). tests/integration/test_redis_acl.py runs the real
#     login flow and rate limiter through this exact rule;
#   * no persistence: Redis only holds short-lived OIDC transactions and rate-limit counters.
#   * with a certificate at /run/secrets/tls_cert (the server package) it speaks TLS and nothing else.
# Only the SHA-256 of the password is written to the configuration file (tmpfs, mode 0600).
set -eu
umask 077

secret_file="${REDIS_PASSWORD_FILE:-/run/secrets/redis_password}"
if [ ! -s "$secret_file" ]; then
    echo "redis start.sh: missing secret ${secret_file}" >&2
    exit 1
fi
password_sha256="$(tr -d '\r\n' <"$secret_file" | sha256sum | cut -d ' ' -f 1)"

listen="port 6379"
if [ -e /run/secrets/tls_cert ]; then
    listen="port 0
tls-port 6379
tls-cert-file /run/secrets/tls_cert
tls-key-file /run/secrets/tls_key
tls-ca-cert-file /run/secrets/internal_ca
tls-auth-clients no
tls-protocols TLSv1.3"
fi

conf=/tmp/redis.conf
cat >"$conf" <<CONF
bind * -::*
${listen}
protected-mode yes
dir /tmp
save ""
appendonly no
maxmemory 128mb
maxmemory-policy noeviction
timeout 300
tcp-keepalive 60
loglevel notice
user default off resetkeys resetchannels -@all
user kbt_api on #${password_sha256} resetkeys ~oidc:tx:* ~rl:* resetchannels -@all +ping +client|setinfo +set +getdel +incrby +expire +multi +exec +discard
CONF

exec redis-server "$conf"

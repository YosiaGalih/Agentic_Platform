#!/bin/sh
# Starts PostgreSQL for the server package: TLS with a certificate of this server's own authority, and no
# connection without it (infra/postgres/pg_hba.server.conf). PostgreSQL refuses a key that others could read,
# so the key is copied into a private place in memory first.
set -eu
umask 077

mkdir -p /tmp/tls
cp /run/secrets/tls_key /tmp/tls/server.key
cp /run/secrets/tls_cert /tmp/tls/server.crt

exec docker-entrypoint.sh postgres \
    -c ssl=on \
    -c ssl_cert_file=/tmp/tls/server.crt \
    -c ssl_key_file=/tmp/tls/server.key \
    -c ssl_min_protocol_version=TLSv1.3 \
    -c hba_file=/opt/kbt/pg_hba.conf

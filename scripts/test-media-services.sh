#!/bin/sh
# Throw-away object storage and virus scanner for the backend test suite (make test-services), bound to
# 127.0.0.1 only. tests/conftest.py expects them at its defaults:
#   TEST_S3_URL        http://127.0.0.1:57070   VersityGW S3 API
#   TEST_S3_ADMIN_URL  http://127.0.0.1:57071   VersityGW admin API (accounts)
#   TEST_CLAMD_ADDR    127.0.0.1:53310          clamd
# The storage gateway runs with the flags of infra/storage/start.sh; the tests provision its accounts,
# buckets and policies themselves (app.infrastructure.storage_admin) with the fixed root key below, which
# guards nothing but this disposable container. Data lives in tmpfs and is gone when it stops.
#
# Usage: scripts/test-media-services.sh [up|start|down]
#   up     start the containers (if needed) and wait until both answer
#   start  start them without waiting (CI starts early: clamd needs a minute to load its signatures)
set -eu

S3_CONTAINER=kbt-test-s3
CLAMD_CONTAINER=kbt-test-clamav
VERSITYGW_IMAGE="versity/versitygw:v1.12.0@sha256:6c597c8e9f7aa4ea25ebc1c414349949d1b385a08eac84705e1ec2a876bb8158"
CLAMAV_IMAGE="clamav/clamav:1.5.5@sha256:cc5dfc094ba3afcec914ce00a860e9263d24ac6625131fc69c943cdd2bae5f56"
TEST_ROOT_ACCESS_KEY="kbt-test-root"
TEST_ROOT_SECRET="kbt-test-root-secret-0123456789"
repo_root="$(cd "$(dirname "$0")/.." && pwd)"

exists() { docker inspect "$1" >/dev/null 2>&1; }

wait_for() {
    # wait_for NAME SECONDS COMMAND...: retry COMMAND until it succeeds or SECONDS pass.
    name="$1" seconds="$2"
    shift 2
    elapsed=0
    until "$@" >/dev/null 2>&1; do
        if [ "$elapsed" -ge "$seconds" ]; then
            echo "test-media-services: $name did not become ready in ${seconds}s" >&2
            docker logs --tail 20 "$name" >&2 || true
            exit 1
        fi
        sleep 2
        elapsed=$((elapsed + 2))
    done
}

start() {
    exists "$S3_CONTAINER" || docker run -d --name "$S3_CONTAINER" \
        --read-only --cap-drop ALL --security-opt no-new-privileges:true --user 10001:10001 \
        --tmpfs /data:rw,size=512m,uid=10001,gid=10001,mode=0700 \
        -e ROOT_ACCESS_KEY_ID="$TEST_ROOT_ACCESS_KEY" -e ROOT_SECRET_ACCESS_KEY="$TEST_ROOT_SECRET" \
        -p 127.0.0.1:57070:7070 -p 127.0.0.1:57071:7071 \
        --entrypoint /bin/sh "$VERSITYGW_IMAGE" -c \
        'mkdir -p /data/buckets /data/iam && exec /usr/local/bin/versitygw --port :7070 --admin-port :7071 \
            --health /health --quiet --log-level silent --noacl --iam-dir /data/iam \
            posix --dir-perms 0700 --file-perms 0600 /data/buckets' >/dev/null
    exists "$CLAMD_CONTAINER" || docker run -d --name "$CLAMD_CONTAINER" \
        --read-only --cap-drop ALL --security-opt no-new-privileges:true --user 100:101 \
        --tmpfs /tmp:rw,size=256m,uid=100,gid=101,mode=0700 \
        -v "$repo_root/infra/clamav/clamd.conf:/etc/kbt/clamd.conf:ro" \
        -p 127.0.0.1:53310:3310 \
        --entrypoint clamd "$CLAMAV_IMAGE" --foreground --config-file=/etc/kbt/clamd.conf >/dev/null
    docker start "$S3_CONTAINER" "$CLAMD_CONTAINER" >/dev/null
}

up() {
    start
    wait_for "$S3_CONTAINER" 60 docker exec "$S3_CONTAINER" wget -q -O /dev/null http://127.0.0.1:7070/health
    # clamd loads its signatures (about 1 GiB of memory) before it answers.
    wait_for "$CLAMD_CONTAINER" 180 sh -c "docker exec $CLAMD_CONTAINER sh -c 'echo PING | nc 127.0.0.1 3310' | grep -q PONG"
    echo "test media services ready on 127.0.0.1:57070/57071 (storage) and 127.0.0.1:53310 (clamd)"
}

case "${1:-up}" in
    up) up ;;
    start) start ;;
    down) docker rm -f "$S3_CONTAINER" "$CLAMD_CONTAINER" >/dev/null 2>&1 || true ;;
    *)
        echo "usage: $0 [up|start|down]" >&2
        exit 2
        ;;
esac

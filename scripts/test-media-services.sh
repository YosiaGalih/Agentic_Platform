#!/bin/sh
# Throw-away object storage, virus scanner and media sandbox for the backend test suite (make test-services),
# bound to 127.0.0.1 only. tests/conftest.py expects them at its defaults:
#   TEST_S3_URL             http://127.0.0.1:57070   VersityGW S3 API
#   TEST_S3_ADMIN_URL       http://127.0.0.1:57071   VersityGW admin API (accounts)
#   TEST_CLAMD_ADDR         127.0.0.1:53310          clamd
#   TEST_MEDIA_SPOOL_DIR    ${TMPDIR:-/tmp}/kbt-test-spool   spool shared with the sandbox container
#   TEST_SANDBOX_CONTAINER  kbt-test-sandbox         the media sandbox (backend/Dockerfile, target sandbox)
# The sandbox image is built from this checkout; behind a TLS-intercepting proxy set EXTRA_CA_FILE to the
# proxy's CA bundle. The container runs with the isolation of docker-compose.yml (no network, read-only,
# no capabilities, its own uid 10100) and joins the caller's group, which owns the spool directory.
# The storage gateway runs with the flags of infra/storage/start.sh; the tests provision its accounts,
# buckets and policies themselves (app.infrastructure.storage_admin) with the fixed root key below, which
# guards nothing but this disposable container. Data lives in tmpfs and is gone when it stops.
#
# Usage: scripts/test-media-services.sh [up|start|down]
#   up     start the containers (if needed) and wait until they answer
#   start  build the sandbox and start the containers without waiting (CI starts early: clamd needs a minute
#          to load its signatures)
set -eu

S3_CONTAINER=kbt-test-s3
CLAMD_CONTAINER=kbt-test-clamav
SANDBOX_CONTAINER="${TEST_SANDBOX_CONTAINER:-kbt-test-sandbox}"
SANDBOX_IMAGE=kbt-media-sandbox:dev
SPOOL_DIR="${TEST_MEDIA_SPOOL_DIR:-${TMPDIR:-/tmp}/kbt-test-spool}"
VERSITYGW_IMAGE="versity/versitygw:v1.12.0@sha256:6c597c8e9f7aa4ea25ebc1c414349949d1b385a08eac84705e1ec2a876bb8158"
CLAMAV_IMAGE="clamav/clamav-debian:1.5.5@sha256:e5e9d956ed5e67841bb82c082f65ffd0057b15d70cbcf3a4524ce2f2ce8fd72e"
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
    # Besides the image's signatures, a test-only one (tests/fixtures/clamav/kbt-test.ndb) that matches a
    # marker anywhere in a file: the ingest tests quarantine a valid PNG with it. EICAR is only detected as
    # a whole file, which no media format check lets through. Never mounted outside the test suite.
    exists "$CLAMD_CONTAINER" || docker run -d --name "$CLAMD_CONTAINER" \
        --read-only --cap-drop ALL --security-opt no-new-privileges:true --user 1000:1000 \
        --tmpfs /tmp:rw,size=256m,uid=1000,gid=1000,mode=0700 \
        -v "$repo_root/infra/clamav/clamd.conf:/etc/kbt/clamd.conf:ro" \
        -v "$repo_root/backend/tests/fixtures/clamav/kbt-test.ndb:/var/lib/clamav/kbt-test.ndb:ro" \
        -p 127.0.0.1:53310:3310 \
        --entrypoint clamd "$CLAMAV_IMAGE" --foreground --config-file=/etc/kbt/clamd.conf >/dev/null
    start_sandbox
    docker start "$S3_CONTAINER" "$CLAMD_CONTAINER" "$SANDBOX_CONTAINER" >/dev/null
}

start_sandbox() {
    if [ -n "${EXTRA_CA_FILE:-}" ]; then
        docker build --quiet --secret "id=extra_ca,src=$EXTRA_CA_FILE" --target sandbox \
            -t "$SANDBOX_IMAGE" "$repo_root/backend" >/dev/null
    else
        docker build --quiet --target sandbox -t "$SANDBOX_IMAGE" "$repo_root/backend" >/dev/null
    fi
    # A container from an older build is replaced.
    if exists "$SANDBOX_CONTAINER" && [ "$(docker inspect -f '{{.Image}}' "$SANDBOX_CONTAINER")" != \
        "$(docker image inspect -f '{{.Id}}' "$SANDBOX_IMAGE")" ]; then
        docker rm -f "$SANDBOX_CONTAINER" >/dev/null
    fi
    # The spool belongs to the caller; the sandbox reaches it through the caller's group (setgid keeps new
    # files in that group, and the sandbox's umask 007 gives the group read and write). Sticky, as in the
    # images: neither side may rename or remove the other's entries (backend/app/domains/media/spool.py).
    mkdir -p "$SPOOL_DIR/jobs"
    chmod 3770 "$SPOOL_DIR" "$SPOOL_DIR/jobs"
    exists "$SANDBOX_CONTAINER" || docker run -d --name "$SANDBOX_CONTAINER" --init \
        --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true \
        --user 10100:10100 --group-add "$(id -g)" \
        --pids-limit 64 --memory 4g --memory-swap 4g --cpus 2 \
        --tmpfs /tmp:rw,size=64m,mode=1777 \
        -v "$SPOOL_DIR:/spool" "$SANDBOX_IMAGE" >/dev/null
}

up() {
    start
    wait_for "$S3_CONTAINER" 60 docker exec "$S3_CONTAINER" wget -q -O /dev/null http://127.0.0.1:7070/health
    # clamd loads its signatures (about 1 GiB of memory) before it answers.
    wait_for "$CLAMD_CONTAINER" 180 sh -c "docker exec $CLAMD_CONTAINER sh -c 'echo PING | nc 127.0.0.1 3310' | grep -q PONG"
    # The runner touches its heartbeat (in the spool, where the media worker looks) once it has found its
    # tools and watches the spool.
    wait_for "$SANDBOX_CONTAINER" 60 test -f "$SPOOL_DIR/sandbox-heartbeat"
    echo "test media services ready on 127.0.0.1:57070/57071 (storage), 127.0.0.1:53310 (clamd)" \
        "and $SPOOL_DIR (media sandbox)"
}

case "${1:-up}" in
    up) up ;;
    start) start ;;
    down)
        docker rm -f "$S3_CONTAINER" "$CLAMD_CONTAINER" "$SANDBOX_CONTAINER" >/dev/null 2>&1 || true
        rm -rf "$SPOOL_DIR"
        ;;
    *)
        echo "usage: $0 [up|start|down]" >&2
        exit 2
        ;;
esac

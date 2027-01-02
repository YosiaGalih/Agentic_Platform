#!/bin/sh
# Throw-away login server (Keycloak) for the backend test suite (make test-services), bound to 127.0.0.1
# only. tests/integration/test_login_server.py expects it at its defaults:
#   TEST_LOGIN_URL      http://127.0.0.1:58080   Keycloak in development mode, in memory, without TLS
#   TEST_LOGIN_SECRET   see below                the secret of its administration client, which guards nothing
#                                                but this disposable container
# The tests create a realm of their own with the code the server package uses (app.infrastructure.login_admin)
# and remove it afterwards. The image is the one of docker-compose.production.yml.
#
# Usage: scripts/test-login-service.sh [up|start|down]
#   up     start the container (if needed) and wait until it answers
#   start  start it without waiting (CI starts early: Keycloak needs half a minute)
set -eu

CONTAINER=kbt-test-login
IMAGE="keycloak/keycloak:26.8.4@sha256:d6fa62cdbf02f731d58ecc23d26dc90d3696a7bd839d6452189ad19b454bb165"

start() {
    docker inspect "$CONTAINER" >/dev/null 2>&1 || docker run -d --name "$CONTAINER" \
        --cap-drop ALL --security-opt no-new-privileges:true --memory 1500m \
        -p 127.0.0.1:58080:8080 \
        -e KC_BOOTSTRAP_ADMIN_CLIENT_ID=kbt-login-admin \
        -e KC_BOOTSTRAP_ADMIN_CLIENT_SECRET=kbt-test-login-secret-0123456789 \
        "$IMAGE" start-dev --hostname=http://127.0.0.1:58080 >/dev/null
    docker start "$CONTAINER" >/dev/null
}

case "${1:-up}" in
    up)
        start
        elapsed=0
        until curl --silent --fail --noproxy '*' --output /dev/null \
            http://127.0.0.1:58080/realms/master/.well-known/openid-configuration; do
            if [ "$elapsed" -ge 180 ]; then
                echo "test-login-service: the login server did not become ready in 180s" >&2
                docker logs --tail 20 "$CONTAINER" >&2 || true
                exit 1
            fi
            sleep 2
            elapsed=$((elapsed + 2))
        done
        echo "test login server ready on 127.0.0.1:58080"
        ;;
    start) start ;;
    down) docker rm -f "$CONTAINER" >/dev/null 2>&1 || true ;;
    *)
        echo "usage: $0 [up|start|down]" >&2
        exit 2
        ;;
esac

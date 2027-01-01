#!/bin/sh
# A rehearsal of the SERVER PACKAGE on a machine without real addresses: everything docs/runbooks/PRODUCTION.md tells
# the operator to do, done for real, with a browser in front (docs/phase-10/DESIGN.md section 7).
#
#   scripts/rehearse-server.sh              the whole rehearsal; what it made is removed at the end
#   scripts/rehearse-server.sh --biarkan    the same, and the package is left running to look at
#   scripts/rehearse-server.sh --bersihkan  removes what an earlier rehearsal left
#
# Needs Docker, curl, Node with the frontend's packages, a Chromium, and the ports 80 and 443. It never runs on a
# machine that holds a real server: it stops when it finds anything of one.
set -eu

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root"
KBT_STACK=server
KBT_REHEARSAL=1
KBT_COMPOSE_EXTRA="${repo_root}/infra/server-rehearsal.yml"
export KBT_STACK KBT_REHEARSAL KBT_COMPOSE_EXTRA
# shellcheck source=scripts/lib/stack.sh
. "${repo_root}/scripts/lib/stack.sh"

office=kantor.latihan.internal
login=masuk.latihan.internal
owner=owner@latihan.internal
second=stock@latihan.internal
secrets="${repo_root}/.secrets/server"
backups="${repo_root}/backups/server"
authority="${repo_root}/.secrets/server-rehearsal-ca.crt"
state="$(mktemp -d)"
server="${repo_root}/scripts/server.sh"

say() { printf '\n== %s\n' "$*"; }
stop() {
    echo "REHEARSAL FAILED: $*" >&2
    exit 1
}

is_rehearsal() {
    grep -Fxq "KBT_OFFICE_DOMAIN=${office}" "${secrets}/settings.env" 2>/dev/null
}

clean() {
    is_rehearsal || stop "${secrets} is not of a rehearsal; nothing was removed."
    $compose --profile ai down --volumes --remove-orphans >/dev/null 2>&1
    rm -rf "$secrets" "${secrets}".lama-* "$backups" "$authority"
}

case "${1:-}" in
    --bersihkan) clean; exit 0 ;;
    "" | --biarkan) ;;
    *) stop "unknown argument $1" ;;
esac

if [ -e "$secrets" ] || [ -e "$backups" ]; then
    stop "this machine holds a server or an earlier rehearsal (${secrets}, ${backups}). Of a rehearsal: --bersihkan"
fi
if docker volume ls --quiet | grep -q '^kbt-server_'; then
    stop "there are volumes of a server package here (docker volume ls)."
fi
trap 'rm -rf "$state"' EXIT

outside() {
    # outside PATH-OR-URL [CURL ARGUMENTS]: the status code somebody on the internet gets, the certificate checked.
    address="$1"
    shift
    curl --silent --show-error --noproxy '*' --cacert "$authority" --path-as-is --output /dev/null \
        --resolve "${office}:443:127.0.0.1" --resolve "${login}:443:127.0.0.1" \
        --resolve "${office}:80:127.0.0.1" --resolve "${login}:80:127.0.0.1" \
        --write-out '%{http_code}' "$@" "$address"
}

expect() {
    # expect CODE URL
    got="$(outside "$2")" || stop "$2 did not answer"
    [ "$got" = "$1" ] || stop "$2 answered ${got}, expected $1"
}

browser() {
    # browser PART [TEMPORARY PASSWORD]
    (cd frontend && REHEARSE_STATE="${state}/memory.json" REHEARSE_OFFICE="$office" REHEARSE_LOGIN="$login" \
        REHEARSE_OWNER="$owner" REHEARSE_SECOND="$second" REHEARSE_TEMPORARY="${2:-}" \
        npx playwright test --config playwright.server.config.ts --grep "^.*$1 " </dev/null)
}

temporary() {
    # temporary COMMAND...: runs an account command of the operator and gives the password it showed.
    "$server" "$@" >"${state}/said" || stop "server.sh $1"
    sed -n 's/^    \([^ ]*\)$/\1/p' "${state}/said"
}

front_first() {
    # The front makes the trial authority at its first start; the API must know it before it starts.
    mkdir -p "$(dirname "$authority")"
    [ -e "$authority" ] || : >"$authority"
    $compose up -d --no-build --no-deps --wait --wait-timeout 60 front >/dev/null 2>&1
    $compose exec -T front cat /data/caddy/pki/authorities/local/root.crt >"$authority"
    chmod 644 "$authority"
}

say "siapkan"
"$server" siapkan "$office" "$login" internal
"$server" siapkan-image
front_first

say "jalankan"
"$server" jalankan

say "from outside: only the office and the pages of signing in, over HTTPS"
expect 308 "http://${office}/"
expect 200 "https://${office}/login"
expect 200 "https://${office}/readyz"
expect 401 "https://${office}/api/v1/me"
expect 404 "https://${office}/healthz"
expect 200 "https://${login}/realms/kbt/.well-known/openid-configuration"
for path in / /admin /admin/ /admin/realms /admin/master/console/ /realms/master /realms/kbt/account /health /metrics \
    /realms/kbt/protocol/openid-connect/userinfo /realms/kbt/clients-registrations/openid-connect \
    '/realms/kbt/..;/..;/admin/realms' /realms/kbt/%2e%2e/%2e%2e/admin/realms /realms/kbt/%252e%252e/admin \
    //admin/realms /resources/../admin/realms /resources/%2f..%2f..%2fadmin/realms /ADMIN/realms; do
    expect 404 "https://${login}${path}"
done

say "the first Owner"
password="$(temporary owner "$owner" "Owner Latihan")"
if "$server" owner "$second" "Owner Kedua" >/dev/null 2>"${state}/said"; then stop "two first Owners"; fi
grep -q "sudah ada Owner" "${state}/said" || stop "the refusal of a second first Owner does not say why"
browser 1 "$password"

say "the second person"
browser 2 "$(temporary akun "$second" "Stock Latihan")"

say "cadangkan, and the restore drill that comes with the first one"
"$server" cadangkan
if grep -rFq "$owner" "${backups}/repo"; then stop "the backup can be read without its password"; fi
if find "${backups}/kerja" -type f | grep -q .; then stop "an open copy of the database was left behind"; fi
browser 3

say "what the logs keep"
$compose logs --no-color >"${state}/logs" 2>&1
for word in "$password" kopi-pagi-buka-lagi-27 stock-sore-tutup-rapi-31 X-Amz-Signature session_code= 'code='; do
    if grep -Fq "$word" "${state}/logs"; then stop "the logs hold ${word}"; fi
done

say "the server is lost: no container, no volume, no secret; only the copied backup folder and the password"
backup_password="$(cat "${secrets}/backup_password")"
cp -a "${backups}/repo" "${state}/copy"
$compose down --volumes --remove-orphans >/dev/null 2>&1
rm -rf "$secrets" "$backups" "$authority"
mkdir -p "$backups"
cp -a "${state}/copy" "${backups}/repo"

say "pulihkan: refused with a wrong password, then with the right one"
if printf 'bukan-sandinya' | "$server" pulihkan >/dev/null 2>"${state}/said"; then stop "restored with a wrong password"; fi
grep -q "Periksa sandinya" "${state}/said" || stop "a wrong password is not named"
[ ! -e "$secrets" ] || stop "a refused restore left secrets behind"
# Somebody who follows the first page of the runbook prepares the new server first.
"$server" siapkan "$office" "$login" internal >/dev/null
printf '%s' "$backup_password" | "$server" pulihkan
front_first
"$server" jalankan
if "$server" pulihkan </dev/null >/dev/null 2>"${state}/said"; then stop "restored over a server with data"; fi
grep -q "sudah berisi data" "${state}/said" || stop "the refusal to overwrite does not say why"
browser 4
$compose exec -T api python -m app.cli audit-verify
$compose exec -T api python -m app.cli kopi-verify-stock

say "reset-akun: a lost telephone"
browser 5 "$(temporary reset-akun "$second")"

say "the rehearsal is complete"
if [ "${1:-}" = --biarkan ]; then
    echo "Left running. Remove it with: scripts/rehearse-server.sh --bersihkan"
else
    clean
fi

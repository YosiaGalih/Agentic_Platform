#!/bin/sh
# A rehearsal of the SERVER PACKAGE on a machine without real addresses: everything docs/runbooks/PRODUCTION.md tells
# the operator to do, done for real, with a browser in front (docs/phase-10/DESIGN.md section 7), and with the
# mishaps it promises to survive: a backup that was cut off, a server that is lost, a restore that the power
# interrupted, and an update that has to be taken back.
#
#   scripts/rehearse-server.sh              the whole rehearsal; what it made is removed at the end
#   scripts/rehearse-server.sh --biarkan    the same, and the package is left running to look at
#   scripts/rehearse-server.sh --bersihkan  removes what an earlier rehearsal left
#
# It installs the commit that is checked out here, from a repository of its own, the way a server gets it; what is not
# committed is not rehearsed, so it asks for a clean checkout. Needs Docker, curl, git, setsid, Node with the
# frontend's packages, a Chromium, and the ports 80 and 443. It never runs on a machine that holds a real server.
set -eu

here="$(cd "$(dirname "$0")/.." && pwd)"
work="${here}/.latihan-server"
origin="${work}/asal.git"
repo_root="${work}/server"
state="${work}/ingatan"
KBT_STACK=server
KBT_REHEARSAL=1
KBT_COMPOSE_EXTRA="${repo_root}/infra/server-rehearsal.yml"
export KBT_STACK KBT_REHEARSAL KBT_COMPOSE_EXTRA
# shellcheck source=scripts/lib/stack.sh
. "${here}/scripts/lib/stack.sh"

office=kantor.latihan.internal
login=masuk.latihan.internal
owner=owner@latihan.internal
second=stock@latihan.internal
secrets="${repo_root}/.secrets/server"
backups="${repo_root}/backups/server"
authority="${repo_root}/.secrets/server-rehearsal-ca.crt"
server="${repo_root}/scripts/server.sh"
restic_image="$(sed -n 's/^restic_image="\(.*\)"$/\1/p' "${here}/scripts/server-backup.sh")"

say() { printf '\n== %s\n' "$*"; }
stop() {
    echo "REHEARSAL FAILED: $*" >&2
    exit 1
}

clean() {
    [ -d "$work" ] || stop "there is no rehearsal here (${work}); nothing was removed."
    if [ -e "${secrets}/settings.env" ]; then
        $compose --profile ai down --volumes --remove-orphans >/dev/null 2>&1
    fi
    for volume in $(docker volume ls --quiet | grep '^kbt-server[_-]' || true); do docker volume rm "$volume" >/dev/null; done
    rm -rf "$work"
}

case "${1:-}" in
    --bersihkan) clean; exit 0 ;;
    "" | --biarkan) ;;
    *) stop "unknown argument $1" ;;
esac

[ ! -e "$work" ] || stop "an earlier rehearsal is still here (${work}). Remove it with --bersihkan"
if [ -e "${here}/.secrets/server" ] || docker volume ls --quiet | grep -q '^kbt-server_'; then
    stop "this machine holds a server."
fi
[ -z "$(git -C "$here" status --porcelain)" ] || stop "commit first: a server gets a commit, and so does the rehearsal."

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
    (cd "${here}/frontend" && REHEARSE_STATE="${state}/memory.json" REHEARSE_OFFICE="$office" REHEARSE_LOGIN="$login" \
        REHEARSE_OWNER="$owner" REHEARSE_SECOND="$second" REHEARSE_TEMPORARY="${2:-}" \
        npx playwright test --config playwright.server.config.ts --grep "^.*$1 " </dev/null)
}

temporary() {
    # temporary COMMAND...: runs an account command of the operator and gives the password it showed.
    "$server" "$@" >"${state}/said" || stop "server.sh $1"
    sed -n 's/^    \([^ ]*\)$/\1/p' "${state}/said"
}

refused() {
    # refused WORDS COMMAND...: a command of the operator that must not work, and says this.
    words="$1"
    shift
    if "$server" "$@" </dev/null >"${state}/said" 2>&1; then stop "server.sh $1 was not refused"; fi
    grep -q "$words" "${state}/said" || {
        cat "${state}/said" >&2
        stop "server.sh $1 was refused without saying \"${words}\""
    }
}

front_first() {
    # The front makes the trial authority at its first start; the API must know it before it starts.
    mkdir -p "$(dirname "$authority")"
    [ -e "$authority" ] || : >"$authority"
    $compose up -d --no-build --no-deps --wait --wait-timeout 60 front >/dev/null 2>&1
    $compose exec -T front cat /data/caddy/pki/authorities/local/root.crt >"$authority"
    chmod 644 "$authority"
}

publish() {
    # publish FILE MESSAGE: a new version at the place a server gets its versions from; its text comes from stdin.
    next="${work}/penulis"
    [ -d "$next" ] || git clone --quiet "$origin" "$next"
    cat >"${next}/$1"
    git -C "$next" add "$1"
    git -C "$next" -c user.name=Latihan -c user.email=latihan@latihan.internal commit --quiet --message "$2"
    git -C "$next" push --quiet origin main
}

new_table() {
    # new_table: whether the table of the made-up update is in the database: t or f.
    # shellcheck disable=SC2016  # expanded inside the container
    $compose exec -T postgres sh -ec 'PGPASSWORD="$(cat /run/secrets/postgres_password)" exec psql --host=127.0.0.1 \
        --username=postgres --dbname=kbt --no-psqlrc -Atc "SELECT to_regclass('"'app.latihan'"') IS NOT NULL"'
}

mkdir -p "$state"
git init --quiet --bare --initial-branch=main "$origin"
git -C "$here" -c push.negotiate=false push --quiet "$origin" HEAD:refs/heads/main
git clone --quiet "$origin" "$repo_root"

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
    //admin/realms /resources/../admin/realms /resources/%2f..%2f..%2fadmin/realms /ADMIN/realms \
    /a/../realms/kbt/.well-known/openid-configuration //realms/kbt/.well-known/openid-configuration \
    /a/%2e%2e/realms/kbt/.well-known/openid-configuration; do
    expect 404 "https://${login}${path}"
done

say "the first backup, of an office without a file, and the restore drill that comes with it"
"$server" cadangkan

say "the first Owner"
password="$(temporary owner "$owner" "Owner Latihan")"
refused "sudah ada Owner" owner "$second" "Owner Kedua"
browser 1 "$password"

say "the second person"
browser 2 "$(temporary akun "$second" "Stock Latihan")"

say "a backup that was cut off: its container works on and holds the store. Then cadangkan and uji-pulih"
docker run --detach --interactive --network none --user 0 --label kbt.tool=server-backup --hostname kbt-server \
    --volume "${backups}/repo:/repo" --volume "${secrets}/backup_password:/run/secrets/backup_password:ro" \
    --env RESTIC_REPOSITORY=/repo --env RESTIC_PASSWORD_FILE=/run/secrets/backup_password \
    "$restic_image" --no-cache backup --stdin >/dev/null
sleep 5
[ -n "$(find "${backups}/repo/locks" -type f)" ] || stop "the trial backup holds no lock, so this proves nothing"
"$server" cadangkan
"$server" uji-pulih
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

say "pulihkan: refused with a wrong password"
if printf 'bukan-sandinya' | "$server" pulihkan >/dev/null 2>"${state}/said"; then stop "restored with a wrong password"; fi
grep -q "Sandinya salah" "${state}/said" || stop "a wrong password is not named"
[ ! -e "$secrets" ] || stop "a refused restore left secrets behind"

say "pulihkan: the power goes off half-way, so nothing starts until it is done again"
# Somebody who follows the first page of the runbook prepares the new server first.
"$server" siapkan "$office" "$login" internal >/dev/null
printf '%s' "$backup_password" >"${state}/password"
setsid "$server" pulihkan <"${state}/password" >"${state}/said" 2>&1 &
restore=$!
waited=0
until docker volume inspect kbt-server_pgdata >/dev/null 2>&1; do
    waited=$((waited + 1))
    [ "$waited" -lt 300 ] || stop "the restore never reached the database: $(cat "${state}/said")"
    sleep 1
done
kill -s KILL -- "-${restore}"
wait "$restore" 2>/dev/null || true
[ -e "${backups}/.belum-selesai" ] || stop "the restore was over before it was interrupted, so this proves nothing"
refused "terputus dan belum selesai" jalankan
refused "terputus dan belum selesai" cadangkan
"$server" pulihkan <"${state}/password"
front_first
"$server" jalankan
refused "sudah berisi data" pulihkan
browser 4
$compose exec -T api python -m app.cli audit-verify
$compose exec -T api python -m app.cli kopi-verify-stock

say "reset-akun: a lost telephone"
browser 5 "$(temporary reset-akun "$second")"

say "perbarui: a new version with a table of its own"
"$server" perbarui | grep -q "sudah yang terbaru" || stop "perbarui does not say that nothing is newer"
refused "dibuat dengan versi yang terpasang sekarang" mundur
head="$(basename "$(find "${repo_root}/backend/migrations/versions" -name '[0-9]*.py' | sort | tail -n 1)" .py)"
publish backend/migrations/versions/9999_latihan.py "Latihan: pembaruan" <<PYTHON
"""A made-up update of scripts/rehearse-server.sh."""

from alembic import op

revision = "9999_latihan"
down_revision = "${head}"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE app.latihan (id integer PRIMARY KEY)")


def downgrade() -> None:
    op.execute("DROP TABLE app.latihan")
PYTHON
before="$(git -C "$repo_root" rev-parse HEAD)"
"$server" perbarui
[ "$(new_table)" = t ] || stop "the update did not reach the database"
browser 6

say "mundur: back to the version and the data before it"
if printf 'tidak' | "$server" mundur >/dev/null 2>"${state}/said"; then stop "went back without the word"; fi
grep -q "tidak ada yang diubah" "${state}/said" || stop "a refusal to go back does not say that nothing changed"
printf 'MUNDUR' | "$server" mundur
[ "$(new_table)" = f ] || stop "the table of the update is still there"
[ "$(git -C "$repo_root" rev-parse HEAD)" = "$before" ] || stop "the version did not go back"
browser 7
refused "masih yang tadi ditinggalkan" perbarui

say "perbarui: the version that puts it right"
publish LATIHAN "Latihan: pembaruan yang dibetulkan" </dev/null
"$server" perbarui
[ "$(new_table)" = t ] || stop "the corrected update did not reach the database"
expect 200 "https://${office}/readyz"
$compose exec -T api python -m app.cli audit-verify
"$server" status

say "the rehearsal is complete"
if [ "${1:-}" = --biarkan ]; then
    echo "Left running. Remove it with: scripts/rehearse-server.sh --bersihkan"
else
    clean
fi

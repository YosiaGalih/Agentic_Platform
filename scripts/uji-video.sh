#!/bin/sh
# Uji mutu video berbayar (docs/phase-7/uji-mutu/PANDUAN.md): empat naskah dengan Claude, paling banyak US$15.
#
#   scripts/uji-video.sh selesaikan                  mengerjakan semua sisa uji berurutan, lalu menulis ringkasannya
#   scripts/uji-video.sh buat 1                      membuat video dari naskah 1 (1 sampai 4), lalu mengikutinya
#   scripts/uji-video.sh lihat 1                     kemajuan, biaya, dan tempat berkas videonya
#   scripts/uji-video.sh perbaiki 1 "gelasnya lebih besar"   paling banyak dua kali per naskah
#   scripts/uji-video.sh lanjut 1                    meneruskan versi yang gagal; yang sudah selesai tidak dibayar lagi
#   scripts/uji-video.sh ulang 1                     mulai dari awal bila videonya gagal dan belum pernah jadi
#   scripts/uji-video.sh hasil                       ringkasan semua naskah, untuk disalin ke percakapan
#
# It starts one version at a time and tells the application what that version may cost: never more than what is left of
# the whole test, and nothing starts that could not be finished with it. It never sees the API key. Free rehearsal with
# the simulator: UJI_SIMULASI=1 scripts/uji-video.sh buat 1
set -eu
LC_ALL=C # a decimal point in every amount, whatever the language of the computer
export LC_ALL

LIMIT_TEST=15.00
# For a new video, for a revision, and for a version that goes on: the most it may cost, and the least that has to be
# left for it to be worth starting.
MOST_NEW=5.00 LEAST_NEW=2.50
MOST_REVISION=3.00 LEAST_REVISION=1.50
MOST_ON=8.00 LEAST_ON=1.00
MAX_REVISIONS=2
PERSON=stock@kbt.test
EVERY="${UJI_JEDA:-60}" # seconds; every look at a finished video counts towards 60 watch links an hour

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
scripts_dir="${repo_root}/docs/phase-7/uji-mutu"
simulated="${UJI_SIMULASI:-0}"
state="${UJI_CATATAN:-${repo_root}/.uji-video}/asli" # which videos belong to which script, the newest last
[ "$simulated" != 1 ] || state="${state%asli}simulasi"
cd "$repo_root"
umask 077
mkdir -p "$state"

stop() {
    echo "BERHENTI: $*" >&2
    exit 1
}

refused() { # $1: the answer of the application
    case "$1" in
    *USER_NOT_ACTIVE*)
        stop "akun ${PERSON} belum aktif di komputer ini. Buka http://localhost:3000, klik 'Masuk dengan SSO'," \
            "pilih ${PERSON}, masuk sekali, lalu ulangi perintah ini"
        ;;
    *) stop "ditolak: $1" ;;
    esac
}

video() { docker compose exec -T api python -m app.cli video "$@" --as "$PERSON"; }

# One line per question, asked of the answers of `video show` on standard input.
ask() {
    docker compose exec -T api python -c '
import json, sys
from decimal import ROUND_DOWN, Decimal as D
question, args, shown = sys.argv[1], sys.argv[2:], []
for line in sys.stdin:
    if line.strip().startswith("{"):
        shown.append(json.loads(line))
def usd(value):
    return D(value).quantize(D("0.01"))
FINISHED = ("READY", "FAILED", "CANCELLED")
if question == "field":
    print(shown[0].get(args[0]) or "")
    sys.exit()
if any(not one["ok"] for one in shown):
    sys.exit("video show: " + next(one["reason"] for one in shown if not one["ok"]))
versions = [version for one in shown for version in one["versions"]]
newest = shown[0]["versions"][0] if shown else None
if question == "spent":
    print(sum((D(v["cost_usd"]) for v in versions), D(0)))
elif question == "running":
    print(sum(v["status"] not in FINISHED for v in versions))
elif question == "limit":  # what one more version may cost; one that goes on brings what it cost already
    total, most, least, already = map(D, args)
    others = sum((D(v["cost_usd"]) for v in versions), D(0)) - already
    limit = min(most, total - others).quantize(D("0.01"), ROUND_DOWN)
    print(limit if limit - already >= least else "")
elif question == "newest":
    print(newest["id"], newest["status"], newest["cost_usd"], newest["failure_code"] or "-")
elif question == "ready":
    print(next((v["id"] for v in newest and shown[0]["versions"] if v["status"] == "READY"), ""))
elif question == "revisions":
    print(sum(v["number"] > 1 and v["status"] == "READY" for v in shown[0]["versions"]))
elif question == "report":
    for v in reversed(shown[0]["versions"]):
        took = ""
        if v["finished_at"]:
            from datetime import datetime as T
            took = f", {round((T.fromisoformat(v["finished_at"]) - T.fromisoformat(v["created_at"])).total_seconds() / 60)} menit"
        length = f", {D(v["duration_seconds"]):.0f} detik" if v["duration_seconds"] else ""
        code = f" ({v["failure_code"]})" if v["failure_code"] else ""
        print(f"  versi {v["number"]}: {v["status"]}{code}, {len(v["scenes"])} adegan{length}, US${usd(v["cost_usd"])}{took}")
        if v["instruction"]:
            print(f"    perbaikan: {v["instruction"]}")
        for note in v["notes"]:
            print("    catatan:", json.dumps(note, ensure_ascii=False))
elif question == "watch":
    watch = shown[0].get("watch")
    print(f"{watch["version"]} {watch["url"]}" if watch else "")
' "$@"
}

# $1: the script, $2: what `video show` answered. The newest finished video becomes a file on this computer: its
# signed address does not play when it is opened as a page (infra/edge/kbt-storage-proxy.conf), and it is a secret
# for five minutes, so it is neither shown nor put on a command line.
keep() {
    watch="$(printf '%s\n' "$2" | ask watch)"
    [ -n "$watch" ] || return 0
    file="${state}/naskah-$1-versi-${watch%% *}.mp4"
    if [ ! -s "$file" ]; then
        printf 'url = "%s"\n' "${watch#* }" | curl -fsS --max-time 120 -K - -o "${file}.part" 2>/dev/null || {
            rm -f "${file}.part"
            stop "videonya sudah jadi, tetapi berkasnya belum bisa diambil. Ulangi: scripts/uji-video.sh lihat $1"
        }
        mv "${file}.part" "$file"
    fi
    printf '\n  Versi %s tersimpan di komputer ini:\n  %s\n' "${watch%% *}" "$file"
    [ "$(uname)" != Darwin ] || printf '\n  Untuk memutarnya:\n  open "%s"\n' "$file"
    echo
}

project_of() {
    [ -s "${state}/$1" ] || stop "naskah $1 belum pernah dibuat: scripts/uji-video.sh buat $1"
    tail -n 1 "${state}/$1"
}

# What the worker noted about failures: codes and ids, never a text of a script or of a model.
failed() { # $1: the script, $2: the failure code
    if [ "$2" = VIDEO_DAILY_BUDGET_EXCEEDED ]; then
        echo "  Batas biaya hari ini habis. Teruskan besok: scripts/uji-video.sh ${again:-lanjut $1}"
        return 0
    fi
    echo "  Gagal. Salin semua teks ini ke percakapan sebelum mencoba lagi, karena mencoba lagi memakai uang."
    docker compose logs --no-log-prefix --tail 400 worker 2>/dev/null |
        grep -E 'video_step_given_up|video_step_failed|model_call_failed' | tail -n 4 || true
}

everything() {
    for number in 1 2 3 4; do
        [ -s "${state}/${number}" ] || continue
        for project in $(cat "${state}/${number}"); do
            if shown="$(video show "$project" </dev/null)"; then
                printf '%s\n' "$shown"
                continue
            fi
            case "$shown" in
            *NOT_FOUND*) gone "$number" ;;
            *) stop "keadaan video lain tidak bisa dibaca; coba lagi sebentar" ;;
            esac
        done
    done
}

gone() { # $1: the script whose video is not in this database: with it the record of what was spent is gone
    [ "$simulated" = 1 ] || stop "video naskah $1 tidak ada di database ini, jadi biaya yang sudah terpakai tidak bisa" \
        "dihitung. Jangan mulai yang baru; salin baris ini ke percakapan"
    stop "video naskah $1 tidak ada di database ini (pernah dikosongkan?). Hapus folder ${state}, lalu mulai lagi"
}

real_model() {
    provider="$(docker compose exec -T worker printenv AGENT_PROVIDER 2>/dev/null || true)"
    if [ "$simulated" = 1 ]; then
        [ "$provider" = scripted ] || stop "latihan hanya untuk simulasi: jalankan make up dulu"
    else
        [ "$provider" = anthropic ] || stop "worker belum memakai Claude: jalankan make anthropic-key, lalu make up-anthropic"
    fi
}

# $1: the most the next version may cost, $2: the least that is worth starting with, $3: what a version that goes on has
# cost already. Sets limit, which the application then holds the version to.
may_start() {
    all="$(everything)" || exit 1
    [ "$(printf '%s\n' "$all" | ask running)" = 0 ] || stop "masih ada video yang sedang dibuat; tunggu sampai selesai"
    allowed="$(docker compose exec -T api printenv VIDEO_VERSION_BUDGET_USD </dev/null 2>/dev/null)" ||
        stop "batas biaya aplikasi tidak bisa dibaca; coba lagi sebentar"
    limit="$(printf '%s\n' "$all" | ask limit "$LIMIT_TEST" "$1" "$2" "$3")"
    [ -n "$limit" ] ||
        stop "sisa uang uji tidak cukup untuk satu versi lagi (batas US\$${LIMIT_TEST}). Jalankan: scripts/uji-video.sh hasil"
    limit="$(printf '%s\n' "$all" | ask limit "$LIMIT_TEST" "$(lower "$1" "$allowed")" "$2" "$3")"
    [ -n "$limit" ] ||
        stop "aplikasi hanya mengizinkan US\$${allowed} per versi, tidak cukup untuk meneruskan. Jalankan dulu:" \
            "VIDEO_VERSION_BUDGET_USD=8.00 make up-anthropic"
}

lower() { # of two amounts
    awk -v a="$1" -v b="$2" 'BEGIN { printf "%.2f", (b + 0 < a + 0) ? b : a }'
}

follow() {
    echo "Sedang dibuat. Biasanya 5-15 menit; jangan matikan Docker. Ctrl+C hanya menutup tampilan ini, videonya tetap jalan."
    last=""
    while :; do
        sleep "$EVERY"
        shown="$(video show "$2" 2>/dev/null)" || continue
        # shellcheck disable=SC2046  # four words without spaces
        set -- "$1" "$2" $(printf '%s\n' "$shown" | ask newest)
        if [ "$4" != "$last" ]; then
            echo "$(date +%H:%M)  $4  US\$$(printf '%.2f' "$5")"
            last="$4"
        fi
        case "$4" in READY | FAILED | CANCELLED) break ;; esac
    done
    printf '%s\n' "$shown" | ask report
    keep "$1" "$shown"
    outcome="$4" code="$6"
    [ "$4" != FAILED ] || failed "$1" "$6"
}

create() { # $1: the script
    case "$1" in
    1 | 2) purpose=stock format=landscape ;;
    3 | 4) purpose=social format=vertical ;;
    esac
    answer="$(video create --purpose "$purpose" --format "$format" --limit-usd "$limit" --script-file - <"${scripts_dir}/naskah-$1.txt")" ||
        refused "$answer"
    printf '%s\n' "$answer" | ask field project >>"${state}/$1"
    follow "$1" "$(project_of "$1")"
}

revise() { # $1: the script, $2: the version, $3: what should be different
    answer="$(video revise "$2" --text "$3" --limit-usd "$limit")" || refused "$answer"
    follow "$1" "$(project_of "$1")"
}

go_on() { # $1: the script, $2: the version
    answer="$(video retry "$2" --limit-usd "$limit")" || refused "$answer"
    follow "$1" "$(project_of "$1")"
}

summary() {
    all="$(everything)" || exit 1
    for one in 1 2 3 4; do
        [ -s "${state}/${one}" ] || continue
        echo "Naskah ${one}"
        tries="$(grep -c . "${state}/${one}")"
        try=0
        for project in $(cat "${state}/${one}"); do
            try=$((try + 1))
            [ "$tries" = 1 ] || echo "  Percobaan ${try}:"
            video show "$project" </dev/null | ask report
        done
    done
    printf 'Terpakai seluruhnya: US$%.2f dari US$%s\n' "$(printf '%s\n' "$all" | ask spent)" "$LIMIT_TEST"
    echo "Rincian (kode dan angka saja, tanpa isi naskah):"
    numbers || echo "  tidak bisa dibaca"
}

# What every step of every version did and what every call used: enough to judge the limits without asking again.
numbers() {
    # shellcheck disable=SC2016  # the password is read inside the container
    docker compose exec -T postgres sh -c \
        'PGPASSWORD="$(cat /run/secrets/postgres_password)" psql -U postgres -d kbt -At' <<'SQL' | sed 's/^/  /'
WITH v AS (SELECT id, row_number() OVER (ORDER BY created_at) AS n FROM app.video_versions)
SELECT v.n, s.kind, s.round, s.status, coalesce(s.error_code, '-'), count(*),
       coalesce(string_agg(s.position::text, ',' ORDER BY s.position), '-')
FROM v JOIN app.video_steps s ON s.version_id = v.id GROUP BY 1, 2, 3, 4, 5 ORDER BY 1, min(s.created_at);
WITH v AS (SELECT id, symbols, row_number() OVER (ORDER BY created_at) AS n FROM app.video_versions)
SELECT v.n, l.agent_key, l.outcome, count(*), round(sum(l.cost_usd), 3), sum(l.input_tokens),
       sum(l.cache_write_tokens), sum(l.cache_read_tokens), sum(l.output_tokens), max(l.output_tokens),
       round(max(l.reserved_usd), 2), max(length(v.symbols))
FROM v JOIN app.model_usage_ledger l ON l.video_version_id = v.id GROUP BY 1, 2, 3 ORDER BY 1, min(l.created_at);
SQL
}

# One script of the rest of the test, as far as it can go now. $1: the script, $2: a file with its revision, or nothing.
finish() {
    outcome="" code=""
    if [ ! -s "${state}/$1" ]; then
        echo "== Naskah $1: dibuat"
        may_start "$MOST_NEW" "$LEAST_NEW" 0
        create "$1"
    else
        look "$1"
        case "$status" in
        READY | CANCELLED) outcome="$status" ;;
        FAILED)
            outcome=FAILED code="$failure"
            case "$failure" in
            # Nothing was wrong with the work: it goes on where it stopped.
            VIDEO_BUDGET_EXCEEDED | VIDEO_DAILY_BUDGET_EXCEEDED | MODEL_UNAVAILABLE | DRAWING_UNAVAILABLE)
                echo "== Naskah $1: diteruskan"
                may_start "$MOST_ON" "$LEAST_ON" "$cost"
                go_on "$1" "$version"
                ;;
            *) printf '%s\n' "$shown" | ask report ;;
            esac
            ;;
        *)
            echo "== Naskah $1: masih dibuat"
            follow "$1" "$(project_of "$1")"
            ;;
        esac
    fi
    wait_or_stop "$1"
    [ -n "$2" ] || return 0
    look "$1"
    ready="$(printf '%s\n' "$shown" | ask ready)"
    [ -n "$ready" ] && [ "$(printf '%s\n' "$shown" | ask revisions)" = 0 ] || return 0
    echo "== Naskah $1: satu perbaikan"
    may_start "$MOST_REVISION" "$LEAST_REVISION" 0
    revise "$1" "$ready" "$(cat "$2")"
    wait_or_stop "$1"
}

look() { # $1: the script. Sets shown, version, status, cost and failure.
    shown="$(video show "$(project_of "$1")")" || stop "tidak bisa dibaca: ${shown}"
    # shellcheck disable=SC2046  # four words without spaces
    set -- $(printf '%s\n' "$shown" | ask newest)
    version="$1" status="$2" cost="$3" failure="$4"
}

wait_or_stop() { # $1: the script
    [ "$outcome" = FAILED ] || return 0
    if [ "$code" = VIDEO_DAILY_BUDGET_EXCEEDED ]; then
        summary
        exit 0
    fi
    summary
    stop "naskah $1 berhenti karena ${code}. Salin semua teks di atas ke percakapan sebelum mencoba lagi"
}

action="${1:-}"
number="${2:-}"
case "$action" in
hasil | selesaikan) ;;
buat | lihat | perbaiki | lanjut | ulang)
    case "$number" in 1 | 2 | 3 | 4) ;; *) stop "sebut nomor naskah, 1 sampai 4" ;; esac
    ;;
*)
    sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac

case "$action" in
buat)
    [ ! -s "${state}/${number}" ] || stop "naskah ${number} sudah dibuat. Pakai: lihat, perbaiki, lanjut, atau ulang"
    real_model
    may_start "$MOST_NEW" "$LEAST_NEW" 0
    create "$number"
    ;;
ulang)
    project_of "$number" >/dev/null
    real_model
    look "$number"
    [ -z "$(printf '%s\n' "$shown" | ask ready)" ] || stop "naskah ${number} sudah punya video yang jadi. Pakai: perbaiki"
    [ "$status" = FAILED ] || stop "video naskah ${number} tidak gagal (${status})"
    may_start "$MOST_NEW" "$LEAST_NEW" 0
    create "$number"
    ;;
perbaiki)
    text="${3:-}"
    [ -n "$text" ] || stop "tulis perbaikannya di dalam tanda kutip"
    project_of "$number" >/dev/null
    real_model
    may_start "$MOST_REVISION" "$LEAST_REVISION" 0
    look "$number"
    [ "$(printf '%s\n' "$shown" | ask revisions)" -lt "$MAX_REVISIONS" ] || stop "naskah ${number} sudah diperbaiki dua kali"
    version="$(printf '%s\n' "$shown" | ask ready)"
    [ -n "$version" ] || stop "naskah ${number} belum punya versi yang siap"
    revise "$number" "$version" "$text"
    ;;
lanjut)
    project_of "$number" >/dev/null
    real_model
    look "$number"
    [ "$status" = FAILED ] || stop "versi terakhir naskah ${number} tidak gagal (${status})"
    may_start "$MOST_ON" "$LEAST_ON" "$cost"
    go_on "$number" "$version"
    ;;
selesaikan)
    again=selesaikan
    real_model
    finish 4 ""
    finish 3 "${scripts_dir}/perbaikan-3.txt"
    finish 1 ""
    echo "== Selesai. Salin semua teks di bawah ini ke percakapan"
    summary
    echo "Putar setiap berkas di ${state}, lalu tulis untuk tiap naskah: layak atau tidak, dengan alasan satu kalimat."
    ;;
lihat)
    shown="$(video show "$(project_of "$number")")" || stop "tidak bisa dibaca: ${shown}"
    printf '%s\n' "$shown" | ask report
    keep "$number" "$shown"
    ;;
hasil) summary ;;
esac

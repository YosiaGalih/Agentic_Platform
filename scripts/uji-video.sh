#!/bin/sh
# Uji mutu video berbayar (docs/phase-7/uji-mutu/PANDUAN.md): empat naskah dengan Claude, paling banyak US$15.
#
#   scripts/uji-video.sh buat 1                      membuat video dari naskah 1 (1 sampai 4), lalu mengikutinya
#   scripts/uji-video.sh lihat 1                     kemajuan, biaya, dan tempat berkas videonya
#   scripts/uji-video.sh perbaiki 1 "gelasnya lebih besar"   paling banyak dua kali per naskah
#   scripts/uji-video.sh lanjut 1                    meneruskan versi yang gagal; yang sudah selesai tidak dibayar lagi
#   scripts/uji-video.sh ulang 1                     mulai dari awal bila videonya gagal dan belum pernah jadi
#   scripts/uji-video.sh hasil                       ringkasan semua naskah, untuk disalin ke percakapan
#
# It starts one version at a time, and only while the money already spent plus one version's own limit stays
# within the limit of the whole test. It never sees the API key. Free rehearsal with the simulator:
# UJI_SIMULASI=1 scripts/uji-video.sh buat 1
set -eu
LC_ALL=C # a decimal point in every amount, whatever the language of the computer
export LC_ALL

LIMIT_TEST=15.00
LIMIT_VERSION=5.00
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
from decimal import Decimal as D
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
elif question == "room":  # may one more version start? a version that goes on brings what it cost already
    spent = sum((D(v["cost_usd"]) for v in versions), D(0)) - D(args[2])
    print("yes" if spent + D(args[1]) <= D(args[0]) else "no")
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
        echo "  Batas biaya hari ini habis. Teruskan besok: scripts/uji-video.sh lanjut $1"
        return 0
    fi
    echo "  Gagal. Salin semua teks ini ke percakapan sebelum mencoba lagi, karena mencoba lagi memakai uang."
    docker compose logs --no-log-prefix --tail 400 worker 2>/dev/null |
        grep -E 'video_step_given_up|video_step_failed|model_call_failed' | tail -n 4 || true
}

everything() {
    for number in 1 2 3 4; do
        [ -s "${state}/${number}" ] || continue
        for project in $(cat "${state}/${number}"); do video show "$project" </dev/null || return 1; done
    done
}

real_model() {
    provider="$(docker compose exec -T worker printenv AGENT_PROVIDER 2>/dev/null || true)"
    if [ "$simulated" = 1 ]; then
        [ "$provider" = scripted ] || stop "latihan hanya untuk simulasi: jalankan make up dulu"
    else
        [ "$provider" = anthropic ] || stop "worker belum memakai Claude: jalankan make anthropic-key, lalu make up-anthropic"
    fi
}

# $1: what the version that goes on has cost already
may_start() {
    all="$(everything)" || stop "keadaan video lain tidak bisa dibaca; coba lagi sebentar"
    [ "$(printf '%s\n' "$all" | ask running)" = 0 ] || stop "masih ada video yang sedang dibuat; tunggu sampai selesai"
    [ "$(printf '%s\n' "$all" | ask room "$LIMIT_TEST" "$LIMIT_VERSION" "$1")" = yes ] ||
        stop "sisa uang uji tidak cukup untuk satu versi lagi (batas US\$${LIMIT_TEST}). Jalankan: scripts/uji-video.sh hasil"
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
    [ "$4" != FAILED ] || failed "$1" "$6"
}

create() { # $1: the script
    case "$1" in
    1 | 2) purpose=stock format=landscape ;;
    3 | 4) purpose=social format=vertical ;;
    esac
    answer="$(video create --purpose "$purpose" --format "$format" --script-file - <"${scripts_dir}/naskah-$1.txt")" ||
        refused "$answer"
    printf '%s\n' "$answer" | ask field project >>"${state}/$1"
    follow "$1" "$(project_of "$1")"
}

action="${1:-}"
number="${2:-}"
case "$action" in
hasil) ;;
buat | lihat | perbaiki | lanjut | ulang)
    case "$number" in 1 | 2 | 3 | 4) ;; *) stop "sebut nomor naskah, 1 sampai 4" ;; esac
    ;;
*)
    sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac

case "$action" in
buat)
    [ ! -s "${state}/${number}" ] || stop "naskah ${number} sudah dibuat. Pakai: lihat, perbaiki, lanjut, atau ulang"
    real_model
    may_start 0
    create "$number"
    ;;
ulang)
    project="$(project_of "$number")"
    real_model
    shown="$(video show "$project")" || stop "tidak bisa dibaca: ${shown}"
    [ -z "$(printf '%s\n' "$shown" | ask ready)" ] || stop "naskah ${number} sudah punya video yang jadi. Pakai: perbaiki"
    # shellcheck disable=SC2046  # four words without spaces
    set -- $(printf '%s\n' "$shown" | ask newest)
    [ "$2" = FAILED ] || stop "video naskah ${number} tidak gagal (${2})"
    may_start 0
    create "$number"
    ;;
perbaiki)
    text="${3:-}"
    [ -n "$text" ] || stop "tulis perbaikannya di dalam tanda kutip"
    project="$(project_of "$number")"
    real_model
    may_start 0
    shown="$(video show "$project")" || stop "tidak bisa dibaca: ${shown}"
    [ "$(printf '%s\n' "$shown" | ask revisions)" -lt "$MAX_REVISIONS" ] || stop "naskah ${number} sudah diperbaiki dua kali"
    version="$(printf '%s\n' "$shown" | ask ready)"
    [ -n "$version" ] || stop "naskah ${number} belum punya versi yang siap"
    answer="$(video revise "$version" --text "$text")" || refused "$answer"
    follow "$number" "$project"
    ;;
lanjut)
    project="$(project_of "$number")"
    real_model
    shown="$(video show "$project")" || stop "tidak bisa dibaca: ${shown}"
    # shellcheck disable=SC2046  # four words without spaces
    set -- $(printf '%s\n' "$shown" | ask newest)
    [ "$2" = FAILED ] || stop "versi terakhir naskah ${number} tidak gagal (${2})"
    may_start "$3"
    answer="$(video retry "$1")" || refused "$answer"
    follow "$number" "$project"
    ;;
lihat)
    shown="$(video show "$(project_of "$number")")" || stop "tidak bisa dibaca: ${shown}"
    printf '%s\n' "$shown" | ask report
    keep "$number" "$shown"
    ;;
hasil)
    all="$(everything)" || stop "tidak bisa dibaca; coba lagi sebentar"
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
    ;;
esac

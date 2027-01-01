# shellcheck shell=sh
# Which stack the scripts of backup and restore work on: the local one, or the server package when KBT_STACK=server
# (scripts/server-backup.sh sets it). The caller sets $repo_root.
case "${KBT_STACK:-local}" in
    local)
        compose="docker compose --project-directory ${repo_root} -f ${repo_root}/docker-compose.yml"
        api_image="kbt-api:dev"
        out_dir="${repo_root}/backups"
        ;;
    server)
        compose="docker compose --project-directory ${repo_root} --env-file ${repo_root}/.secrets/server/settings.env"
        compose="${compose} -f ${repo_root}/docker-compose.production.yml"
        if [ -n "${KBT_COMPOSE_EXTRA:-}" ]; then
            # Only scripts/rehearse-server.sh: a trial without real addresses.
            compose="${compose} -f ${KBT_COMPOSE_EXTRA}"
        fi
        api_image="kbt-api:server"
        out_dir="${repo_root}/backups/server/kerja"
        ;;
    *)
        echo "KBT_STACK must be local or server" >&2
        exit 64
        ;;
esac
# shellcheck disable=SC2034  # used by the script that reads this file
readonly compose api_image out_dir

#!/bin/sh
# Backs up the LOCAL Compose object storage (VersityGW over a POSIX directory) into ./backups (git-ignored),
# or, with --drill, restores an archive into a throw-away Docker volume and checks it against the live data.
#
#   scripts/backup-storage.sh                     -> backups/kbt-storage-<UTC timestamp>.tar
#   scripts/backup-storage.sh --drill [ARCHIVE]   (default: the newest archive in ./backups)
#
# VersityGW keeps each object's ETag, checksums and content type, and each bucket's policy, in user.* extended
# attributes, so the archive is written and read with GNU tar --xattrs. Archived: buckets/ without the
# gateway's lock files (.vgwlocks) and unfinished uploads (.sgwtmp). Not archived: iam/, the storage accounts,
# which storage-init recreates from .secrets on every start.
#
# Take the database backup first (scripts/backup.sh), then this one. An object is stored before the row that
# names it, so an archive taken after the dump holds every object the dump names, except objects that
# retention deleted in between (docs/runbooks/BACKUP_RESTORE.md section 7).
#
# The archive holds client media and personal data, unencrypted: mode 0600, never commit or share it.
# The tools run in a throw-away container of the API image (GNU tar, Python): no network, read-only root,
# only the capabilities named below, the live volume mounted read-only.
set -eu

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
compose="docker compose --project-directory ${repo_root} -f ${repo_root}/docker-compose.yml"
out_dir="${repo_root}/backups"
image="kbt-api:dev"

container="$($compose ps -q storage)"
if [ -z "$container" ]; then
    echo "backup-storage: the storage service is not running (make up)" >&2
    exit 1
fi
# shellcheck disable=SC2016  # a Go template, not a shell expansion
volume="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/versitygw"}}{{.Name}}{{end}}{{end}}' "$container")"
if [ -z "$volume" ]; then
    echo "backup-storage: the storage container has no data volume at /var/lib/versitygw" >&2
    exit 1
fi

tool() {
    # tool CAPABILITY... -- DOCKER-RUN-ARGUMENTS: a throw-away container of the API image as root, without
    # network, with a read-only root and only the given capabilities. The gateway's files are private to its
    # own user (0600/0700), so even reading them needs CAP_DAC_READ_SEARCH.
    capabilities=""
    while [ "$1" != "--" ]; do
        capabilities="${capabilities} --cap-add $1"
        shift
    done
    shift
    # shellcheck disable=SC2086  # one --cap-add per capability
    docker run --rm --network none --read-only --user 0 --cap-drop ALL $capabilities \
        --security-opt no-new-privileges "$@"
}

umask 077
mkdir -p "$out_dir"

if [ "${1:-}" != "--drill" ]; then
    name="kbt-storage-$(date -u +%Y%m%dT%H%M%SZ).tar"
    partial="${out_dir}/${name}.partial"
    trap 'rm -f "$partial"' EXIT
    # The archive is streamed to this shell, so it belongs to whoever runs the script, with mode 0600.
    set +e
    tool DAC_READ_SEARCH -- --mount "type=volume,source=${volume},target=/data,readonly" --entrypoint tar "$image" \
        --create --file=- --xattrs --xattrs-include='user.*' --numeric-owner \
        --anchored --no-wildcards-match-slash --exclude=buckets/.vgwlocks --exclude='buckets/*/.sgwtmp' \
        --directory=/data buckets >"$partial"
    status=$?
    set -e
    # GNU tar exits 1 when a file changed or disappeared while it was read (a retention run deleting an
    # object, say): the archive is still complete for every other object.
    if [ "$status" -gt 1 ]; then
        echo "backup-storage: the archive could not be written (exit ${status})" >&2
        exit 1
    fi
    if [ "$status" -eq 1 ]; then
        echo "backup-storage: warning: objects changed or were deleted while they were archived" >&2
    fi
    mv "$partial" "${out_dir}/${name}"
    trap - EXIT
    bytes="$(wc -c <"${out_dir}/${name}" | tr -d ' ')"
    "${repo_root}/scripts/system-record.sh" BACKUP_STORAGE "$bytes"
    echo "storage backup written: ${out_dir}/${name} (${bytes} bytes)"
    exit 0
fi

archive="${2:-}"
if [ -z "$archive" ]; then
    # shellcheck disable=SC2012  # the names are our own timestamps
    archive="$(ls -1t "${out_dir}"/kbt-storage-*.tar 2>/dev/null | head -n 1 || true)"
fi
if [ -z "$archive" ] || [ ! -s "$archive" ]; then
    echo "backup-storage: no archive found; run scripts/backup-storage.sh first" >&2
    exit 1
fi
archive="$(cd "$(dirname "$archive")" && pwd)/$(basename "$archive")"
case "$archive" in
    *,*)
        echo "backup-storage: the archive path must not contain a comma" >&2
        exit 1
        ;;
esac

# The restore goes into a new Docker volume (never into the live one), which is removed afterwards.
drill_volume="kbt-storage-drill-$(date -u +%Y%m%dT%H%M%SZ)"
docker volume create --label kbt.purpose=storage-restore-drill "$drill_volume" >/dev/null
trap 'docker volume rm -f "$drill_volume" >/dev/null 2>&1 || true' EXIT

# Restoring owners, modes and extended attributes as the archive recorded them needs these capabilities.
tool DAC_OVERRIDE CHOWN FOWNER -- \
    --mount "type=volume,source=${drill_volume},target=/restore" \
    --mount "type=bind,source=${archive},target=/backup.tar,readonly" --entrypoint tar "$image" \
    --extract --file=/backup.tar --xattrs --xattrs-include='user.*' --numeric-owner --preserve-permissions \
    --directory=/restore

# Every restored object must carry its ETag. While the live copy still has the same ETag, its bytes,
# attributes, owner and mode must be identical; objects stored or deleted since the backup are only counted.
tool DAC_READ_SEARCH -- -i \
    --mount "type=volume,source=${volume},target=/data,readonly" \
    --mount "type=volume,source=${drill_volume},target=/restore,readonly" \
    --entrypoint python "$image" -I - /restore/buckets /data/buckets <<'PY'
import hashlib
import os
import sys

restored_root, live_root = sys.argv[1], sys.argv[2]
TRANSIENT = {'.vgwlocks', '.sgwtmp'}


def attributes(path):
    return {name: os.getxattr(path, name, follow_symlinks=False) for name in os.listxattr(path, follow_symlinks=False)}


def digest(path):
    sha = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            sha.update(block)
    return sha.digest()


def owner_and_mode(path):
    info = os.stat(path, follow_symlinks=False)
    return info.st_uid, info.st_gid, info.st_mode


def objects(root):
    found = set()
    for directory, subdirectories, files in os.walk(root):
        subdirectories[:] = [name for name in subdirectories if name not in TRANSIENT]
        found.update(os.path.relpath(os.path.join(directory, name), root) for name in files)
    return found


problems = []
restored, live = objects(restored_root), objects(live_root)
identical = changed = 0
for relative in sorted(restored):
    kept_path, live_path = os.path.join(restored_root, relative), os.path.join(live_root, relative)
    kept = attributes(kept_path)
    if not kept.get('user.etag'):
        problems.append(f'{relative}: restored without its ETag attribute')
    elif relative not in live or attributes(live_path).get('user.etag') != kept['user.etag']:
        changed += 1
    elif (attributes(live_path), digest(live_path), owner_and_mode(live_path)) != (kept, digest(kept_path), owner_and_mode(kept_path)):
        problems.append(f'{relative}: differs from the live object with the same ETag')
    else:
        identical += 1

buckets = sorted(name for name in os.listdir(restored_root) if name not in TRANSIENT)
for bucket in buckets:
    kept_path, live_path = os.path.join(restored_root, bucket), os.path.join(live_root, bucket)
    if not attributes(kept_path).get('user.policy'):
        problems.append(f'bucket {bucket}: restored without its policy attribute')
    elif os.path.isdir(live_path) and owner_and_mode(live_path) != owner_and_mode(kept_path):
        problems.append(f'bucket {bucket}: owner or mode differs from the live bucket')

print(f'buckets: {len(buckets)}; restored objects: {len(restored)}; identical to the live object: {identical}; '
      f'changed or deleted since the backup: {changed}; stored since the backup: {len(live - restored)}')
if problems:
    print(f'problems: {len(problems)} (at most 20 shown)')
for problem in problems[:20]:
    print(f'PROBLEM {problem}')
if not restored:
    print('PROBLEM the archive holds no objects, so nothing was verified')
sys.exit(1 if problems or not restored else 0)
PY
echo "storage restore drill passed: ${archive}"

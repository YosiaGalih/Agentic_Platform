"""The commands of the server package in a directory of a test, with a stand-in for Docker."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OFFICE, LOGIN, MAIL = "kantor.kopibukatutup.com", "masuk.kopibukatutup.com", "owner@kopibukatutup.com"

# A Docker that knows the volumes of $STATE/volumes, writes down what it was asked, and holds a backup whose
# password is $PASSWORD. $STOP_AT names a request at which everything dies, as when the server goes down.
DOCKER = r"""#!/bin/sh
said="$*"
echo "$said" >>"$STATE/log"
case "$said" in
  *"${STOP_AT:-nothing at all}"*)
    if [ ! -e "$STATE/stopped" ]; then
      : >"$STATE/stopped"
      if [ "${STOP_WITH:-KILL}" = KILL ]; then kill -KILL 0; fi
      kill -"$STOP_WITH" 0; sleep 5
    fi ;;
esac
case "$said" in
  *"${FAIL_AT:-nothing at all}"*) exit "${FAIL_WITH:-1}" ;;
esac
key() {  # the file with the password that restic was given
  printf '%s\n' "$said" | tr ' ' '\n' | sed -n 's#:/run/secrets/backup_password:ro$##p'
}
mount() {  # mount NAME-INSIDE: the directory outside
  printf '%s\n' "$said" | tr ' ' '\n' | sed -n "s#:$1\$##p"
}
case "$said" in  # a container that is given the input takes all of it, whether it wants it or not
  "run --rm -i "* | *" -T "*) cat >/dev/null ;;
esac
case "$said" in
  info*) exit "${DOCKER_INFO:-0}" ;;
  "volume inspect "*) [ -e "$STATE/volumes/$3" ] ;;
  "volume create "*) : >"$STATE/volumes/$3" ;;
  "volume rm "*) shift 2; for one in "$@"; do rm -f "$STATE/volumes/$one"; done ;;
  "ps "*) cat "$STATE/containers" 2>/dev/null || true ;;
  "rm "*) : >"$STATE/containers" ;;
  *" up -d "*postgres*) : >"$STATE/volumes/kbt-server_pgdata" ;;
  *" create --no-build storage"*) : >"$STATE/volumes/kbt-server_storagedata" ;;
  *"du -sk"*) echo "${NEEDED_KB:-1000}"; echo "${FREE_KB:-90000000}" ;;
  *pg_dump*) echo dump ;;
  *--schema-only*)
    cat >/dev/null
    echo 'REVOKE ALL ON DATABASE kbt FROM PUBLIC;'; echo 'GRANT CONNECT ON DATABASE kbt TO kbt_app;' ;;
  *--file=-*) cat >/dev/null; echo 0 ;;
  *"--entrypoint chown"*) ;;
  *restic/restic*)
    [ "$(cat "$(key)")" = "${PASSWORD:-}" ] || [ -z "${PASSWORD:-}" ] || exit 12
    case "$said" in
      *" init") : >"$STATE/home/backups/server/repo/config" ;;
      *" backup "*) cp "$STATE/home/backups/server/kerja/versi" "$STATE/versi" 2>/dev/null || true ;;
      *" dump "*/versi) cat "$STATE/versi" ;;
      *" dump "*) echo dump ;;
      *" snapshots "*) echo '[{"time":"2027-01-01T01:17:02.123456789Z","tags":["harian"]}]' ;;
      *":/data/secrets --target"*)
        cp -a "$STATE/secrets/." "$(mount /restore)/"; rm -f "$STATE/leftover" ;;
    esac ;;
esac
"""


@dataclass
class Server:
    """A checkout of the scripts, and the state of its Docker."""

    home: Path
    state: Path
    env: dict[str, str] = field(default_factory=dict)

    @property
    def secrets(self) -> Path:
        return self.home / ".secrets/server"

    @property
    def backups(self) -> Path:
        return self.home / "backups/server"

    def run(self, *args: str, given: str = "", **env: str) -> subprocess.CompletedProcess[str]:
        """One command of the operator, in a process group of its own.

        It hears when the connection is lost, also where these tests run under ``nohup``: a shell cannot
        listen for a signal that its parent ignores."""
        before = signal.signal(signal.SIGHUP, signal.SIG_DFL)
        try:
            return self._run(args, given, env)
        finally:
            signal.signal(signal.SIGHUP, before)

    def _run(
        self, args: tuple[str, ...], given: str, env: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - our own script, in a directory of this test
            [str(self.home / "scripts/server.sh"), *args],
            env={
                "PATH": f"{self.state}:{os.environ['PATH']}",
                "HOME": str(self.home),
                "STATE": str(self.state),
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_NOSYSTEM": "1",
                **self.env,
                **env,
            },
            input=given,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            start_new_session=True,
        )

    def asked(self, *words: str) -> list[str]:
        """What Docker was asked since the last ``forget``, of which every one of ``words`` is a part."""
        log = self.state / "log"
        lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        return [line for line in lines if all(word in line for word in words)]

    def forget(self) -> None:
        (self.state / "log").unlink(missing_ok=True)

    def volumes(self) -> set[str]:
        return {one.name for one in (self.state / "volumes").iterdir()}


def new_server(tmp_path: Path) -> Server:
    """An empty server: the scripts, and a Docker without anything in it."""
    home, state = tmp_path / "kantor", tmp_path / "docker"
    shutil.copytree(ROOT / "scripts", home / "scripts")
    (state / "volumes").mkdir(parents=True)
    docker = state / "docker"
    docker.write_text(DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    (state / "home").symlink_to(home)
    return Server(home=home, state=state)


KILLED = -signal.SIGKILL

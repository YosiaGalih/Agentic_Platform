"""``scripts/backup.sh`` with a stand-in for docker: what it writes, and what it leaves when a step fails."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
DOCKER = """#!/bin/sh
case "$*" in
  *pg_dump*) echo DUMP; exit "${DUMP_EXIT:-0}" ;;
esac
sql="$(cat)"
case "$sql" in
  *information_schema*) echo "${HAS_ERASURES:-1}" ;;
  *erased_at*) echo '{"kind": "CLIENT"}'; exit "${LIST_EXIT:-0}" ;;
esac
"""


def _backup(home: Path, **env: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    shutil.copytree(SCRIPTS, home / "scripts")
    docker = home / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    done = subprocess.run(  # noqa: S603 - our own script, in a directory of this test
        [str(home / "scripts" / "backup.sh")],
        env={"PATH": f"{docker.parent}:{os.environ['PATH']}", **env},
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    return done, sorted(".".join(path.name.split(".")[1:]) for path in (home / "backups").iterdir())


def test_a_backup_is_a_dump_and_the_list_of_who_was_erased(tmp_path: Path) -> None:
    done, files = _backup(tmp_path)
    assert (done.returncode, files) == (0, ["dump", "erased.jsonl"]), done.stderr


def test_a_database_from_before_erasures_is_backed_up_without_a_list(tmp_path: Path) -> None:
    """The first backup after an update is made before the migration runs."""
    done, files = _backup(tmp_path, HAS_ERASURES="0", LIST_EXIT="3")
    assert (done.returncode, files) == (0, ["dump"]), done.stderr
    assert "backup written" in done.stdout


@pytest.mark.parametrize(("failing", "left"), [("DUMP_EXIT", []), ("LIST_EXIT", ["dump"])])
def test_a_step_that_fails_is_a_failure_and_leaves_no_half_file(
    tmp_path: Path, failing: str, left: list[str]
) -> None:
    done, files = _backup(tmp_path, **{failing: "1"})
    assert done.returncode != 0
    assert files == left
    assert "backup written" not in done.stdout

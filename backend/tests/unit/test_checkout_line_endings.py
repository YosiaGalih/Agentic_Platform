"""Git for Windows writes CRLF by default, and a container script with CRLF does not start."""

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _git(*args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed arguments
        ["git", *args],  # noqa: S607
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def test_every_text_file_is_checked_out_with_lf() -> None:
    files = [line.split("\t", 1) for line in _git("ls-files", "--eol").splitlines()]
    text_files = [path for info, path in files if not info.startswith("i/-text")]
    assert "infra/redis/start.sh" in text_files

    attributes = _git("check-attr", "eol", "--", *text_files).splitlines()

    assert [line for line in attributes if not line.endswith(": eol: lf")] == []

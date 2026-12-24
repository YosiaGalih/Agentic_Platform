"""Files of a job directory as the sandbox sees them: nothing in the spool is trusted to be what it says.

Inputs must be regular files (not links) inside ``in/``. Outputs are written under fixed names into ``out/``
and reported only if they are regular files with a single link, created by this run (``fresh_output`` refuses
a name that already exists).
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from app.media_sandbox.protocol import JobLayout, OutputFile


class OutputInvalid(Exception):
    pass


def is_regular(path: Path) -> bool:
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def is_directory(path: Path) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def fresh_output(layout: JobLayout, name: str) -> Path:
    if not is_directory(layout.output_dir):
        raise OutputInvalid("out/ is not a directory")
    target = layout.output(name)
    if os.path.lexists(target):
        raise OutputInvalid(f"{name} already exists")
    return target


def written_output(target: Path) -> OutputFile:
    info = os.lstat(target)  # never follows a link
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size == 0:
        raise OutputInvalid(f"{target.name} is not a regular file of its own")
    return OutputFile(name=target.name, size=info.st_size)

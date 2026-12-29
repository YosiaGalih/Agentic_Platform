"""The tests draw with the same library file as the sandbox image: a copy of the installed one that
``docker/relink_skia.py`` has relinked, so that no graphics driver has to be installed."""

from __future__ import annotations

import atexit
import importlib.util
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from tests.support.scenes import relink_skia


def _relinked_copy() -> Path:
    spec = importlib.util.find_spec("skia")
    if spec is None or spec.origin is None:  # pragma: no cover - uv.lock installs it
        raise RuntimeError("skia-python is not installed: run uv sync")
    installed = Path(spec.origin)
    folder = Path(tempfile.mkdtemp(prefix="kbt-skia-"))
    shutil.copy2(installed, folder)
    libraries = installed.parent / "skia_python.libs"
    if libraries.is_dir():  # Linux wheels
        shutil.copytree(libraries, folder / libraries.name)
        relink_skia.relink_folder(folder)
    return folder


SKIA_FOLDER = _relinked_copy()
sys.path.insert(0, str(SKIA_FOLDER))
atexit.register(shutil.rmtree, SKIA_FOLDER, ignore_errors=True)


@pytest.fixture(scope="session")
def skia_folder() -> Path:
    return SKIA_FOLDER

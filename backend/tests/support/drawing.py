"""The tests draw with the same library file as the sandbox image: a copy of the installed one that
``docker/relink_skia.py`` has relinked, so that no graphics driver has to be installed.

``tests/conftest.py`` imports this before any test module, because the first import of ``skia`` decides which
file every test of the run gets. On a computer that has the drivers, a test that came first would pass anyway;
on one without them, such as the CI host, it cannot even be collected."""

from __future__ import annotations

import atexit
import importlib.util
import shutil
import sys
import tempfile
from pathlib import Path

from tests.support.scenes import relink_skia


def _relinked_copy() -> Path:
    if "skia" in sys.modules:
        raise RuntimeError("skia was imported before tests.support.drawing, from the wrong file")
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

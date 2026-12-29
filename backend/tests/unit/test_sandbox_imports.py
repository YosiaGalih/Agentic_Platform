"""The sandbox image holds the ``app.media_sandbox`` package, pydantic, the drawing library Skia and the
standard library, nothing else (backend/Dockerfile, target ``sandbox``). If the package imported any other
module, the sandbox would not start; this test fails first. Skia is native code that reads what a model wrote:
only the programs that draw load it, never the runner or a worker."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tests.unit.scene.conftest import SKIA_FOLDER

BACKEND = Path(__file__).resolve().parents[2]
# pydantic and the packages it needs, as the sandbox image installs them from uv.lock.
ALLOWED_THIRD_PARTY = frozenset(
    {"pydantic", "pydantic_core", "typing_extensions", "annotated_types", "typing_inspection"}
)

# The modules that only run in a drawing process of the sandbox.
DRAWING = frozenset(
    f"app.media_sandbox.scene.{name}" for name in ("draw", "gradient", "lettering", "measure", "program")
)

IMPORT_EVERY_MODULE = """
import importlib, json, pkgutil, sys
skip = set(sys.argv[1:])
before = set(sys.modules)
import app.media_sandbox
for module in pkgutil.walk_packages(app.media_sandbox.__path__, "app.media_sandbox."):
    if module.name not in skip:
        importlib.import_module(module.name)
print(json.dumps(sorted(set(sys.modules) - before)))
"""


def _allowed(name: str) -> bool:
    top_level = name.split(".")[0]
    if top_level == "app":
        return name == "app" or name == "app.media_sandbox" or name.startswith("app.media_sandbox.")
    # _sysconfigdata_<abi>_<platform> is the standard library's build configuration, named per platform.
    return (
        top_level in sys.stdlib_module_names
        or top_level.startswith("_sysconfigdata_")
        or top_level in ALLOWED_THIRD_PARTY
    )


def _imported(*skip: str) -> list[str]:
    # A fresh interpreter, so that modules the test session already imported do not hide an import.
    completed = subprocess.run(  # noqa: S603 - the test's own interpreter and a constant script
        [sys.executable, "-c", IMPORT_EVERY_MODULE, *skip],
        cwd=BACKEND,
        env={"PYTHONPATH": f"{SKIA_FOLDER}{os.pathsep}{BACKEND}"},
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    found: list[str] = json.loads(completed.stdout)
    return found


def test_the_sandbox_imports_only_the_standard_library_pydantic_and_itself() -> None:
    imported = _imported(*DRAWING)
    assert {
        "app.media_sandbox.runner",
        "app.media_sandbox.selfcheck",
        "app.media_sandbox.scene.model",
        "app.media_sandbox.scene.rules",
    } <= set(imported)
    assert [name for name in imported if not _allowed(name)] == []


def test_the_drawing_programs_import_skia_besides_and_not_numpy() -> None:
    imported = _imported()
    assert set(imported) >= DRAWING
    assert "skia" in imported
    assert [name for name in imported if not _allowed(name) and name.split(".")[0] != "skia"] == []


def test_the_application_package_itself_imports_nothing() -> None:
    # The image copies app/__init__.py next to the sandbox package: it must stay empty of imports.
    source = (BACKEND / "app" / "__init__.py").read_text()
    assert "import" not in source

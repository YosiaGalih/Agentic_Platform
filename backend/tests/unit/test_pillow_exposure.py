"""Guard for the one dependency-audit exception (ADR-018, decision of 2026-12-22).

``pip-audit`` ignores exactly GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940): Pillow's ``ImageMath`` integer
divide or modulo of ``INT32_MIN`` by ``-1``, reachable through a crafted mode-``I`` TIFF, crashes the
process. No Pillow release fixes it yet. Pillow is here only because reportlab imports ``PIL.Image``;
the application never gives it an image. These tests keep that true: if application code starts
importing Pillow, anything loads ``ImageMath`` or the TIFF plugin, or Pillow changes version, the
exception no longer holds and the build fails until the decision is revisited.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from tests.support.drawing import SKIA_FOLDER

BACKEND = Path(__file__).resolve().parents[2]
REPO = BACKEND.parent
IGNORED_ADVISORY = "GHSA-rr9w-vmjp-9cg9"
AFFECTED_PILLOW = "13.0.0"
VULNERABLE_MODULES = ("PIL.ImageMath", "PIL.TiffImagePlugin")

_LOAD_EVERYTHING = """
import importlib, json, pkgutil, sys
import app
for module in pkgutil.walk_packages(app.__path__, "app."):
    importlib.import_module(module.name)
from app.domains.clients.documents import render_invoice, render_quote, render_receipt
from tests.unit.test_client_documents import a_quote, a_receipt, an_invoice
render_quote(a_quote())
render_invoice(an_invoice())
render_receipt(a_receipt())
loaded = (name for name in sys.modules if name == "PIL" or name.startswith(("PIL.", "reportlab.")))
print(json.dumps(sorted(loaded)))
"""


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def test_no_application_module_imports_pillow() -> None:
    offenders = sorted(
        str(path.relative_to(BACKEND))
        for path in (BACKEND / "app").rglob("*.py")
        if any(name == "PIL" or name.startswith("PIL.") for name in _imports(path))
    )
    assert offenders == []


def test_rendering_every_document_never_loads_the_vulnerable_pillow_modules() -> None:
    result = subprocess.run(  # noqa: S603 - fixed argv: this interpreter and a constant script
        [sys.executable, "-c", _LOAD_EVERYTHING],
        cwd=BACKEND,
        # Every module includes the drawing program: it gets the library that needs no graphics driver.
        env={**os.environ, "PYTHONPATH": str(SKIA_FOLDER)},
        capture_output=True,
        text=True,
        timeout=180,
        check=True,
    )
    loaded = set(json.loads(result.stdout.strip().splitlines()[-1]))
    assert "reportlab.pdfgen.canvas" in loaded  # the documents were really drawn
    assert loaded.isdisjoint(VULNERABLE_MODULES), sorted(loaded & set(VULNERABLE_MODULES))


def test_the_audit_ignores_only_the_recorded_pillow_advisory() -> None:
    def ignored(text: str) -> set[str]:
        return set(re.findall(r"--ignore-vuln[ =](\S+)", text))

    makefile = ignored((REPO / "Makefile").read_text(encoding="utf-8"))
    ci = ignored((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    assert makefile == ci == {IGNORED_ADVISORY}
    adr = next((REPO / "adr").glob("ADR-018-*.md")).read_text(encoding="utf-8")
    assert IGNORED_ADVISORY in adr


def test_the_exception_expires_when_pillow_changes() -> None:
    """A Pillow bump (Dependabot opens one once a fix exists) must drop the ignore and this guard."""
    lock = (BACKEND / "uv.lock").read_text(encoding="utf-8")
    locked = re.search(r'^name = "pillow"\nversion = "([^"]+)"$', lock, re.MULTILINE)
    assert locked is not None
    assert locked.group(1) == AFFECTED_PILLOW, (
        f"Pillow is now {locked.group(1)}: remove --ignore-vuln {IGNORED_ADVISORY} from the Makefile and CI, "
        "this test file, and close the ADR-018 exception"
    )

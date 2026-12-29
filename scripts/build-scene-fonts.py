#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = ["fonttools==4.69.1", "brotli==1.2.1"]
# ///
"""Builds the fonts of the scene drawing program (docs/phase-7/DESIGN.md section 18, item 10) and the list of
characters all of them can draw: ``uv run scripts/build-scene-fonts.py``. The results are committed; run it
again only to change a font. Each package comes from the npm registry and must have the pinned SHA-512."""

from __future__ import annotations

import base64
import hashlib
import io
import tarfile
import unicodedata
import urllib.request
from pathlib import Path

from fontTools.ttLib import TTFont

SCENE = Path(__file__).resolve().parents[1] / "backend" / "app" / "media_sandbox" / "scene"
VERSION = "6.0.1"
# Package, the weights we draw with, and the integrity the registry publishes for this version.
PACKAGES = (
    (
        "bricolage-grotesque",
        (600, 800),
        "1TgYdnajtn9+3VNqgBfjPYEidg1ZZ0UK+uw1dO3ZqXp8OjJgv6v9s/qRafZItevbvZb+pt6025lAjUdBAho4Lg==",
    ),
    (
        "caveat",
        (700,),
        "0PrZRH4CLrUEo4xCzqQK8xIRxY+zl7ZrJiN4y117TvqEDR2ft2VmHoFgqaw0BoFvw/P8K0MeXi3gCcx9i2ubeA==",
    ),
    (
        "fraunces",
        (600, 900),
        "+ZRKLvssH9g28GOEVo3OQC+pk25I+ipSUQSAUivgw3D0Gml0uX1EKq7ZbhNj8ETBLhiJLwD0z1h5MZAc3JSVoA==",
    ),
    (
        "plus-jakarta-sans",
        (500, 700),
        "5WpvXffgxOGpCABCNPmfnyklT2OKEL2B96RSKI1KolorXLmHeWwh8xHvciPBLwvNY8LEjdHf1jq8sbGam3zCpQ==",
    ),
)


def download(package: str, integrity: str) -> tarfile.TarFile:
    url = f"https://registry.npmjs.org/@fontsource/{package}/-/{package}-{VERSION}.tgz"
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    if base64.b64encode(hashlib.sha512(data).digest()).decode() != integrity:
        raise SystemExit(f"{package}: the download is not the pinned package")
    return tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")


def member(archive: tarfile.TarFile, name: str) -> bytes:
    handle = archive.extractfile(f"package/{name}")
    if handle is None:
        raise SystemExit(f"{name} is not in the package")
    return handle.read()


def drawable(code_point: int) -> bool:
    """Letters, digits, signs one can see, and the ordinary space. Nothing invisible, nothing that reorders,
    and no combining mark: the program draws one character after the other and could not place it."""
    return code_point == 0x20 or unicodedata.category(chr(code_point))[0] not in "CMZ"


def ranges(code_points: list[int]) -> list[tuple[int, int]]:
    found: list[tuple[int, int]] = []
    for code_point in code_points:
        if found and found[-1][1] == code_point - 1:
            found[-1] = (found[-1][0], code_point)
        else:
            found.append((code_point, code_point))
    return found


def main() -> None:
    fonts = SCENE / "fonts"
    fonts.mkdir(parents=True, exist_ok=True)
    common: set[int] | None = None
    for package, weights, integrity in PACKAGES:
        archive = download(package, integrity)
        (fonts / f"OFL-{package}.txt").write_bytes(member(archive, "LICENSE"))
        for weight in weights:
            font = TTFont(io.BytesIO(member(archive, f"files/{package}-latin-{weight}-normal.woff2")))
            font.flavor = None
            font.recalcTimestamp = False
            font.save(fonts / f"{package}-{weight}.ttf")
            covered = set(font.getBestCmap())
            common = covered if common is None else common & covered
    lines = [
        f"    (0x{first:04X}, 0x{last:04X}),"
        for first, last in ranges(sorted(filter(drawable, common or ())))
    ]
    (SCENE / "glyphs.py").write_text(
        '"""The characters every scene font can draw, as inclusive ranges. Made by scripts/build-scene-fonts.py;\n'
        "the tests compare it with the fonts. A list of what is allowed: an invisible or reordering character\n"
        'is refused because it is not here."""\n\n'
        "from __future__ import annotations\n\n"
        "from typing import Final\n\n"
        "RANGES: Final[tuple[tuple[int, int], ...]] = (\n" + "\n".join(lines) + "\n)\n"
        "DRAWABLE: Final = frozenset(\n"
        "    chr(code_point) for first, last in RANGES for code_point in range(first, last + 1)\n"
        ")\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()

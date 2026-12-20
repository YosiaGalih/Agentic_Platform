"""The package an operator uploads to a marketplace by hand (docs/phase-3/DESIGN.md section 5.7).

The file is renamed to ``kbt_`` + the first 12 base32 characters of the item's id, lower case, + its own
extension: 20 characters of ``[a-z0-9_.]`` that meet Adobe Stock (at most 30) and Shutterstock
(``[A-Za-z0-9_]`` before the extension), and that carry nothing a person wrote.
"""

from __future__ import annotations

import base64
import uuid

PACKAGE_EXTENSIONS = frozenset({"mp4", "mov"})


def package_filename(item_id: uuid.UUID, extension: str) -> str:
    if extension not in PACKAGE_EXTENSIONS:
        raise ValueError("a stock package is an .mp4 or .mov file")
    return "kbt_" + base64.b32encode(item_id.bytes).decode("ascii")[:12].lower() + "." + extension

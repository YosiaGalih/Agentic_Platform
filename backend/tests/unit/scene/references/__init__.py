"""Two whole videos as scene data, and how their pictures looked when somebody last approved them."""

from __future__ import annotations

from pathlib import Path

from app.media_sandbox.scene.draw import Painter
from app.media_sandbox.scene.model import SceneDocument

import tests.unit.scene.conftest  # noqa: F401 - makes the drawing library importable outside pytest too

REFERENCES = Path(__file__).parent
NAMES = ("social", "stock")


def thumbnails(name: str) -> bytes:
    """One 32 x 32 picture of each scene, a little past its middle."""
    data = SceneDocument.model_validate_json((REFERENCES / f"{name}.json").read_bytes())
    painter = Painter(data)
    return b"".join(
        painter.still(index, round(item.seconds * 0.6, 2)).small(32, 32).pixels()
        for index, item in enumerate(data.scenes)
    )

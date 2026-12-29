"""Two whole videos as scene data, and how their pictures looked when somebody last approved them."""

from __future__ import annotations

from pathlib import Path

from app.media_sandbox.scene.model import SceneDocument

import tests.support.drawing  # noqa: F401 - the drawing library of the tests, outside pytest too

REFERENCES = Path(__file__).parent
NAMES = ("social", "stock")


def thumbnails(name: str) -> bytes:
    """One 32 x 32 picture of each scene, a little past its middle."""
    from app.media_sandbox.scene.draw import Painter  # after the import above has chosen the library

    data = SceneDocument.model_validate_json((REFERENCES / f"{name}.json").read_bytes())
    painter = Painter(data)
    return b"".join(
        painter.still(index, round(item.seconds * 0.6, 2)).small(32, 32).pixels()
        for index, item in enumerate(data.scenes)
    )

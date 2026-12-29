"""Store how the reference videos look now. Look at the pictures first."""

from tests.unit.scene.references import NAMES, REFERENCES, thumbnails

for name in NAMES:
    (REFERENCES / f"{name}.bgra").write_bytes(thumbnails(name))

"""The drawing library without its graphics drivers (backend/docker/relink_skia.py)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import skia

from tests.support.scenes import relink_skia

DRAW_AND_WRITE = """
import sys
sys.modules["numpy"] = None  # importing it now fails
import skia
surface = skia.Surface.MakeRaster(skia.ImageInfo.MakeN32Premul(64, 32))
canvas = surface.getCanvas()
canvas.clear(skia.ColorWHITE)
face = skia.FontMgr.New_Custom_Empty().makeFromData(skia.Data.MakeWithCopy(open(sys.argv[1], "rb").read()))
canvas.drawString("Kopi", 2, 24, skia.Font(face, 24), skia.Paint(AntiAlias=True))
data = surface.makeImageSnapshot().tobytes()
print(len(data), sum(1 for i in range(0, len(data), 4) if data[i] < 128) > 50)
"""


def test_every_test_draws_with_the_relinked_library(skia_folder: Path) -> None:
    assert Path(skia.__file__).parent == skia_folder


@pytest.mark.skipif(sys.platform != "linux", reason="only the Linux wheels need a driver")
def test_the_library_loads_without_a_graphics_driver_xml_or_numpy(skia_folder: Path) -> None:
    libraries = [*skia_folder.glob("skia.*.so"), *(skia_folder / "skia_python.libs").glob("libfontconfig*")]
    assert len(libraries) == 2
    for library in libraries:
        assert not relink_skia.needed(library) & relink_skia.UNUSED_LIBRARIES
    font = relink_skia.__file__.replace(
        "docker/relink_skia.py", "app/media_sandbox/scene/fonts/fraunces-900.ttf"
    )
    completed = subprocess.run(  # noqa: S603 - the test's own interpreter and a constant script
        [sys.executable, "-c", DRAW_AND_WRITE, font],
        env={"PYTHONPATH": str(skia_folder)},
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert completed.stdout.split() == ["8192", "True"]


@pytest.mark.skipif(sys.platform != "linux", reason="only the Linux wheels need a driver")
def test_relinking_twice_changes_nothing_the_second_time(tmp_path: Path, skia_folder: Path) -> None:
    library = next((skia_folder / "skia_python.libs").glob("libfontconfig*"))
    copy = tmp_path / library.name
    copy.write_bytes(library.read_bytes())
    assert relink_skia.relink(copy) == 0
    assert copy.read_bytes() == library.read_bytes()


def test_a_file_that_is_not_a_64_bit_library_is_refused(tmp_path: Path) -> None:
    other = tmp_path / "library.so"
    other.write_bytes(b"\x7fELF\x01\x01" + bytes(100))
    with pytest.raises(ValueError, match="64-bit"):
        relink_skia.relink(other)


def test_a_folder_without_the_library_is_refused(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        relink_skia.relink_folder(tmp_path)

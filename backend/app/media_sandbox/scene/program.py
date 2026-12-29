"""Draws a scene document as its own process, so that the sandbox runner can limit and stop it:

- ``program stills --scene FILE --out FILE``: one JPEG with three moments of each scene
- ``program video --profile NAME --scene FILE --out FILE``: the MP4, without sound
- ``program frames --scene FILE --part K --of N``: every N-th frame as raw pixels, on stdout

``video`` starts two ``frames`` processes and passes their pictures, in turn, to one FFmpeg process through a
pipe. No picture is ever written to a file. The last line on stdout is one JSON object: the report, or
``{"error": code}``. Errors never repeat the data: it comes from a model that read a user's script."""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import subprocess  # nosec B404 - argv lists of this program and the pinned FFmpeg, never a shell
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import BinaryIO, Final

import skia
from pydantic import ValidationError

from app.media_sandbox.commands import ffmpeg_prefix, file_url
from app.media_sandbox.protocol import (
    MAX_SCENE_DOCUMENT_BYTES,
    MAX_SCENE_FINDINGS,
    MAX_STILLS_BYTES,
    PROFILE_SIZES,
)
from app.media_sandbox.render import X264
from app.media_sandbox.scene import RENDERER, lettering
from app.media_sandbox.scene.draw import SIZES, Painter, Picture
from app.media_sandbox.scene.measure import Measured, measure
from app.media_sandbox.scene.model import SceneDocument, Text
from app.media_sandbox.scene.timeline import FRAMES_PER_SECOND, STILLS_PER_SCENE

SHEET_SIDE: Final = 2000  # pixels
DRAWERS: Final = 2  # the sandbox has two processors
_LABEL: Final = 30  # pixels above each picture
_LARGEST_CELL: Final = 640
_QUALITIES: Final = (88, 80, 70, 60, 50, 40)


class DataInvalid(Exception):
    """The scene file is too large, is no scene document, or breaks a rule."""


class DrawingFailed(Exception):
    """A process that draws or encodes stopped early."""


def load(path: Path) -> Painter:
    with path.open("rb") as file:
        content = file.read(MAX_SCENE_DOCUMENT_BYTES + 1)
    if len(content) > MAX_SCENE_DOCUMENT_BYTES:
        raise DataInvalid
    try:
        return Painter(SceneDocument.model_validate_json(content))
    except (ValidationError, ValueError):
        raise DataInvalid from None  # the message would repeat the data


# ---------------------------------------------------------------- stills
@dataclass(frozen=True, slots=True)
class SheetLayout:
    """Scenes side by side in ``columns``, each as three pictures of the size ``cell``."""

    columns: int
    rows: int
    cell: tuple[int, int]

    @property
    def width(self) -> int:
        return self.columns * STILLS_PER_SCENE * self.cell[0]

    @property
    def height(self) -> int:
        return self.rows * (self.cell[1] + _LABEL)


def sheet_layout(document: SceneDocument, scenes: int) -> SheetLayout:
    """The arrangement with the largest pictures."""
    width, height = SIZES[document.format]
    best: SheetLayout | None = None
    for columns in range(1, scenes + 1):
        rows = math.ceil(scenes / columns)
        scale = min(
            SHEET_SIDE / (columns * STILLS_PER_SCENE * width),
            (SHEET_SIDE / rows - _LABEL) / height,
            _LARGEST_CELL / max(width, height),
        )
        layout = SheetLayout(columns, rows, (int(width * scale), int(height * scale)))
        if best is None or layout.cell > best.cell:
            best = layout
    if best is None:
        raise DataInvalid
    return best


def _sheet(document: SceneDocument, measured: Sequence[Measured]) -> bytes:
    layout = sheet_layout(document, len(measured))
    surface = skia.Surface.MakeRaster(skia.ImageInfo.MakeN32Premul(layout.width, layout.height))
    canvas = surface.getCanvas()
    canvas.clear(skia.ColorBLACK)
    paint = skia.Paint(AntiAlias=True, Color4f=skia.Color4f(1, 1, 1, 1))
    width, height = layout.cell
    for index, scene in enumerate(measured):
        left = index % layout.columns * STILLS_PER_SCENE * width
        top = index // layout.columns * (height + _LABEL)
        for number, (t, picture) in enumerate(zip(scene.times, scene.pictures, strict=True)):
            x = left + number * width
            label = f"Adegan {index + 1} · {t:.1f} dtk".replace(".", ",")
            words = lettering.lay_out(
                Text(type="text", text=label, x=x + 6, y=top + 21, size=16, font="sans-bold", fill="#FFFFFF"),
                width,
            )
            canvas.drawString(label, x + 6, top + 21, words.font, paint)
            canvas.drawImage(picture.small(width - 4, height).image, x + 2, top + _LABEL)
    image = surface.makeImageSnapshot()
    encoded = b""
    for quality in _QUALITIES:
        encoded = bytes(image.encodeToData(skia.EncodedImageFormat.kJPEG, quality))
        if len(encoded) <= MAX_STILLS_BYTES:
            break
    return encoded


def stills(painter: Painter, out: Path) -> dict[str, object]:
    """Three moments of every scene on one sheet, and what was found while looking at them."""
    measured = [_smaller(measure(painter, index)) for index in range(len(painter.document.scenes))]
    with out.open("xb") as file:  # never over a file or through a link that is already there
        file.write(_sheet(painter.document, measured))
    return {
        **_report(painter),
        "scenes": [
            {
                "index": index,
                "frame_ms": scene.frame_ms,
                "findings": [asdict(finding) for finding in scene.findings[:MAX_SCENE_FINDINGS]],
            }
            for index, scene in enumerate(measured)
        ],
    }


def _smaller(measured: Measured) -> Measured:
    """Without the full pictures: those of twelve scenes would fill 300 MB."""
    width, height = measured.pictures[0].size
    scale = _LARGEST_CELL / max(width, height)
    pictures: tuple[Picture, ...] = tuple(
        picture.small(round(width * scale), round(height * scale)) for picture in measured.pictures
    )
    return Measured(measured.times, pictures, measured.frame_ms, measured.findings)


def _report(painter: Painter) -> dict[str, object]:
    return {
        "renderer": RENDERER,
        "frames": painter.frame_count,
        "seconds": round(painter.frame_count / FRAMES_PER_SECOND, 3),
    }


# ---------------------------------------------------------------- video
def frames(painter: Painter, part: int, of: int, out: BinaryIO) -> None:
    for index in range(part, painter.frame_count, of):
        out.write(painter.frame(index))
    out.flush()


def _drawer(scene: Path, part: int, of: int) -> list[str]:
    program = [sys.executable, "-m", "app.media_sandbox.scene.program"]
    return [*program, "frames", "--scene", str(scene), "--part", str(part), "--of", str(of)]


def encoder_argv(size: tuple[int, int], out: Path) -> list[str]:
    return [
        *ffmpeg_prefix(),
        "-protocol_whitelist", "pipe",
        "-f", "rawvideo",
        "-pixel_format", "bgra",
        "-video_size", f"{size[0]}x{size[1]}",
        "-framerate", str(FRAMES_PER_SECOND),
        "-i", "pipe:0",
        "-map", "0:v:0",
        "-an", "-sn", "-dn",
        # The pictures are full-range RGB; the colours of the file have to be those of HD video.
        "-vf", "scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,format=yuv420p",
        *X264,
        "-map_metadata", "-1",
        "-movflags", "+faststart",
        "-f", "mp4",
        "-n", file_url(out),
    ]  # fmt: skip


def video(painter: Painter, scene: Path, out: Path) -> dict[str, object]:
    size = painter.size[0] * painter.size[1] * 4
    processes: list[subprocess.Popen[bytes]] = []
    try:
        for part in range(DRAWERS):
            processes.append(
                subprocess.Popen(  # noqa: S603  # nosec B603 - this program again
                    _drawer(scene, part, DRAWERS), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE
                )
            )
        encoder = subprocess.Popen(  # noqa: S603  # nosec B603 - fixed arguments
            encoder_argv(painter.size, out), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL
        )
        processes.append(encoder)
        if encoder.stdin is None:  # pragma: no cover - PIPE always provides it
            raise DrawingFailed
        for index in range(painter.frame_count):
            source = processes[index % DRAWERS].stdout
            picture = source.read(size) if source is not None else b""
            if len(picture) != size:
                raise DrawingFailed
            encoder.stdin.write(picture)
        encoder.stdin.close()
        if any(process.wait() != 0 for process in processes):
            raise DrawingFailed
    except BrokenPipeError:
        raise DrawingFailed from None  # the encoder stopped; it has said why on stderr
    finally:
        for process in processes:
            process.kill()  # does nothing to one that has ended
            process.wait()
            for pipe in (process.stdin, process.stdout):
                if pipe is not None:
                    with contextlib.suppress(BrokenPipeError):
                        pipe.close()
    return _report(painter)


# ---------------------------------------------------------------- the command line
def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scene")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("stills", "video"):
        command = commands.add_parser(name)
        command.add_argument("--scene", type=Path, required=True)
        command.add_argument("--out", type=Path, required=True)
        if name == "video":
            command.add_argument("--profile", choices=sorted(PROFILE_SIZES), required=True)
    command = commands.add_parser("frames")
    command.add_argument("--scene", type=Path, required=True)
    command.add_argument("--part", type=int, required=True)
    command.add_argument("--of", type=int, required=True)
    options = parser.parse_args(arguments)
    try:
        painter = load(options.scene)
        if options.command == "frames":
            frames(painter, options.part, options.of, sys.stdout.buffer)
            return 0
        if options.command == "video" and painter.size != PROFILE_SIZES[options.profile]:
            raise DataInvalid
        report = (
            stills(painter, options.out)
            if options.command == "stills"
            else video(painter, options.scene, options.out)
        )
    except DataInvalid:
        report = {"error": "SCENE_DATA_INVALID"}
    except MemoryError:
        report = {"error": "SCENE_TOO_COMPLEX"}
    except BrokenPipeError:
        raise  # the reader of the frames has gone away
    except (DrawingFailed, OSError):
        report = {"error": "SCENE_FAILED"}
    print(json.dumps(report), flush=True)
    return 1 if "error" in report else 0


if __name__ == "__main__":
    # A drawing process whose reader has gone away ends quietly.
    try:
        code = main()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        code = 1
    sys.exit(code)

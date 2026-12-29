"""Texts: the bundled fonts, lines, and how a text appears. Fonts are read from the package and loaded from
memory; no font of the system is ever used."""

from __future__ import annotations

import functools
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import skia

from app.media_sandbox.scene.model import Text
from app.media_sandbox.scene.motion import ease

FACES: Final[Mapping[str, str]] = {
    "grotesk": "bricolage-grotesque-800",
    "grotesk-medium": "bricolage-grotesque-600",
    "sans": "plus-jakarta-sans-500",
    "sans-bold": "plus-jakarta-sans-700",
    "serif": "fraunces-600",
    "serif-black": "fraunces-900",
    "hand": "caveat-700",
}
_FOLDER: Final = Path(__file__).with_name("fonts")
_DEFAULT_WIDTH: Final = 0.86  # of the picture
_REVEAL_SECONDS: Final = 0.55
_TYPED_SECONDS: Final = 0.01
_STEP_SECONDS: Final[Mapping[str, float]] = {"letters": 0.03, "type": 0.045}
_WORD_STEP_SECONDS: Final = 0.09
# How far below its place a part starts, in font sizes.
_RISE: Final[Mapping[str, float]] = {"words": 1.35, "rise": 0.5, "letters": 0.35}
_FADED: Final = frozenset({"fade", "letters", "rise"})


@functools.cache
def _face(name: str) -> skia.Typeface:
    data = skia.Data.MakeWithCopy((_FOLDER / f"{FACES[name]}.ttf").read_bytes())
    face = skia.FontMgr.New_Custom_Empty().makeFromData(data)
    if face is None:  # pragma: no cover - the fonts are part of the package
        raise RuntimeError(f"the font {name} cannot be read")
    return face


def covered_characters(name: str) -> frozenset[str]:
    """The characters of the first planes that a font has a drawing for."""
    face = _face(name)
    return frozenset(chr(code) for code in range(0x20, 0x3000) if face.unicharToGlyph(code))


@dataclass(frozen=True, slots=True)
class Part:
    """A line, a word or a letter with its place in the finished text."""

    text: str
    x: float
    y: float
    width: float


@dataclass(frozen=True, slots=True)
class Lettering:
    font: skia.Font
    parts: tuple[Part, ...]
    box: tuple[float, float, float, float]  # left, top, right and bottom of the letters themselves


def _broken(text: str, font: skia.Font, width: float) -> Iterator[str]:
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split(" "):
            longer = f"{line} {word}".strip()
            if line and font.measureText(longer) > width:
                yield line
                line = word
            else:
                line = longer
        yield line


def lay_out(shape: Text, picture_width: float) -> Lettering:
    font = skia.Font(_face(shape.font), shape.size)
    font.setSubpixel(True)
    font.setEdging(skia.Font.Edging.kAntiAlias)
    font.setHinting(skia.FontHinting.kNone)
    lines = list(_broken(shape.text, font, shape.max_width or picture_width * _DEFAULT_WIDTH))
    parts: list[Part] = []
    around = skia.Rect.MakeEmpty()
    for index, line in enumerate(lines):
        ink = skia.Rect()
        width = font.measureText(line, skia.TextEncoding.kUTF8, ink)
        x = shape.x - {"left": 0.0, "center": width / 2, "right": width}[shape.align]
        y = shape.y + index * shape.size * shape.line_height
        around.join(ink.makeOffset(x, y))
        if shape.reveal == "none":
            pieces, gap = [line], 0.0
        elif shape.reveal in _STEP_SECONDS:
            pieces, gap = list(line), 0.0
        else:
            pieces, gap = line.split(" "), font.measureText(" ")
        for piece in pieces:
            advance = font.measureText(piece)
            parts.append(Part(piece, x, y, advance))
            x += advance + gap
    return Lettering(font, tuple(parts), (around.left(), around.top(), around.right(), around.bottom()))


def _progress(shape: Text, index: int, t: float) -> float:
    if shape.reveal == "none":
        return 1.0 if t >= shape.at else 0.0
    start = shape.at + index * _STEP_SECONDS.get(shape.reveal, _WORD_STEP_SECONDS)
    seconds = _TYPED_SECONDS if shape.reveal == "type" else _REVEAL_SECONDS
    return min(1.0, max(0.0, (t - start) / seconds))


def settled(shape: Text, lettering: Lettering, t: float) -> bool:
    """Whether the whole text has appeared."""
    return _progress(shape, len(lettering.parts) - 1, t) >= 1


def write(canvas: skia.Canvas, shape: Text, lettering: Lettering, t: float, paint: skia.Paint) -> None:
    """Draw what has appeared of the text at ``t``."""
    opacity = paint.getAlphaf()
    size = shape.size
    for index, part in enumerate(lettering.parts):
        progress = _progress(shape, index, t)
        if progress <= 0 or not part.text.strip():
            continue
        if progress >= 1:
            paint.setAlphaf(opacity)
            canvas.drawString(part.text, part.x, part.y, lettering.font, paint)
            continue
        arrived = ease("out", progress)
        paint.setAlphaf(opacity * arrived if shape.reveal in _FADED else opacity)
        canvas.save()
        if shape.reveal == "words":  # each word rises from behind its own line
            top, bottom = part.y - size * 1.02, part.y + size * 0.34
            canvas.clipRect(skia.Rect.MakeLTRB(part.x - 20, top, part.x + part.width + 20, bottom))
        elif shape.reveal == "pop":
            middle_x, middle_y = part.x + part.width / 2, part.y - size * 0.35
            grown = ease("back", progress)
            canvas.translate(middle_x, middle_y)
            canvas.scale(grown, grown)
            canvas.translate(-middle_x, -middle_y)
        lower = _RISE.get(shape.reveal, 0.0) * size * (1 - arrived)
        canvas.drawString(part.text, part.x, part.y + lower, lettering.font, paint)
        canvas.restore()

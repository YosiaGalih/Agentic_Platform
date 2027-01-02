"""Looks at the finished pictures of a scene (docs/phase-7/DESIGN.md section 6): can its texts be read, does
it show something, does something move, and is it quick enough to draw. ``rules.py`` looks at the data; this
module at what comes out of it. A finding never stops a video: it goes to the one repair a scene gets, and
what is left becomes a note."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Final

from app.media_sandbox.scene.draw import DrawnText, Painter, Picture, TooSlow
from app.media_sandbox.scene.timeline import FRAMES_PER_SECOND, still_times

type Box = tuple[float, float, float, float]

MIN_TEXT_SIZE: Final = 40.0
MIN_CONTRAST: Final = 4.5
MAX_SECONDS_PER_PICTURE: Final = 0.8
# A picture that takes longer is not finished: one such scene would use up the time of all twelve.
_GIVEN_UP_AFTER_SECONDS: Final = 3 * MAX_SECONDS_PER_PICTURE
# Where the buttons and captions of the apps do not cover a vertical video.
_VERTICAL_SAFE_AREA: Final[Box] = (90, 160, 990, 1640)
_EDGE: Final = 0.05  # of the other formats
_SLACK: Final = 12.0  # a slow camera pushes a text by a few pixels, which nobody sees

_LOOK_EVERY_SECONDS: Final = 0.2
_BEFORE_SECONDS: Final = 0.1
_AT_REST_PIXELS: Final = 6.0  # moved in that time
_READABLE_OPACITY: Final = 0.9
_VISIBLE_PIXELS: Final = 4.0  # thinner is folded or shrunk away
_CELLS: Final = (8, 4)
_BAD_CELLS: Final = 8  # more than a quarter of the 32
_COMPARED: Final = 96  # pixels a side of the small pictures that are compared
_SAME: Final = 8  # of 255: less is not visible


@dataclass(frozen=True, slots=True)
class Finding:
    code: str
    where: str  # the place in the scene data; empty for the whole scene
    detail: str


@dataclass(frozen=True, slots=True)
class Measured:
    times: tuple[float, ...]
    pictures: tuple[Picture, ...]
    frame_ms: int
    findings: tuple[Finding, ...]


def measure(painter: Painter, scene: int, *, clock: Callable[[], float] = time.process_time) -> Measured:
    """Draw the stills of a scene and look at them. ``clock`` is the processor time: another program that
    keeps the machine busy does not make a scene heavy."""
    entry = painter.timeline.entries[scene]
    times = still_times(entry)
    pictures: list[Picture] = []
    seconds = 0.0
    for t in times:
        started = clock()
        until = started + _GIVEN_UP_AFTER_SECONDS
        try:
            picture = painter.still(scene, t, out_of_time=lambda until=until: clock() >= until)  # type: ignore[misc]
        except TooSlow as slow:
            return _given_up(times, slow.picture, clock() - started)
        picture.pixels()
        seconds += clock() - started
        pictures.append(picture)
    average = seconds / len(times)
    findings = [
        *_places(painter, scene, entry.frames / FRAMES_PER_SECOND),
        *_contrast(painter, scene, times, pictures),
        *_life(painter, scene, pictures),
    ]
    if average > MAX_SECONDS_PER_PICTURE:
        findings.append(_too_heavy(f"{_ms(average)} ms"))
    findings.sort(key=lambda finding: finding.where)  # stable: the problems of one text stay together
    return Measured(times, tuple(pictures), _ms(average), tuple(findings))


def _given_up(times: tuple[float, ...], picture: Picture, seconds: float) -> Measured:
    """Of a scene that is far too heavy only that is said, with what was drawn until then."""
    finding = _too_heavy(f"more than {_ms(_GIVEN_UP_AFTER_SECONDS)} ms")
    return Measured(times, (picture,) * len(times), _ms(seconds), (finding,))


def _too_heavy(took: str) -> Finding:
    return Finding("SCENE_TOO_HEAVY", "", f"{took} per picture, at most {_ms(MAX_SECONDS_PER_PICTURE)}")


def _ms(seconds: float) -> int:
    return round(seconds * 1000)


# ---------------------------------------------------------------- texts
def _read(texts: Sequence[DrawnText], size: tuple[int, int]) -> Iterator[DrawnText]:
    """The texts somebody can be expected to read now. A sign that is part of a symbol belongs to the
    picture."""
    for text in texts:
        left, top, right, bottom = text.box
        in_picture = left < size[0] and right > 0 and top < size[1] and bottom > 0
        in_picture = in_picture and min(right - left, bottom - top) >= _VISIBLE_PIXELS
        if text.settled and text.opacity >= _READABLE_OPACITY and in_picture and not text.in_symbol:
            yield text


def _safe_area(painter: Painter) -> Box:
    width, height = painter.size
    left, top, right, bottom = width * _EDGE, height * _EDGE, width * (1 - _EDGE), height * (1 - _EDGE)
    if painter.document.format == "vertical":
        left, top, right, bottom = _VERTICAL_SAFE_AREA
    return left - _SLACK, top - _SLACK, right + _SLACK, bottom + _SLACK


def _places(painter: Painter, scene: int, seconds: float) -> Iterator[Finding]:
    """Texts that come to rest where they are cut off or covered, or that are too small."""
    left, top, right, bottom = _safe_area(painter)
    outside: set[str] = set()
    small: set[str] = set()
    for step in range(1, int(seconds / _LOOK_EVERY_SECONDS) + 1):
        t = round(step * _LOOK_EVERY_SECONDS, 2)
        before = {
            (text.where, index): text for index, text in enumerate(painter.texts(scene, t - _BEFORE_SECONDS))
        }
        now = painter.texts(scene, t)
        readable = {id(text) for text in _read(now, painter.size)}
        for index, text in enumerate(now):
            was = before[text.where, index]
            moved = max(abs(a - b) for a, b in zip(text.box, was.box, strict=True))
            if id(text) not in readable or moved >= _AT_REST_PIXELS:
                continue
            box = text.box
            if text.where not in outside and (
                box[0] < left or box[1] < top or box[2] > right or box[3] > bottom
            ):
                outside.add(text.where)
                place = ", ".join(str(round(side)) for side in box)
                yield Finding("TEXT_OUTSIDE_SAFE_AREA", text.where, f"at {t} s it covers {place}")
            if text.where not in small and text.size < MIN_TEXT_SIZE:
                small.add(text.where)
                yield Finding(
                    "TEXT_TOO_SMALL", text.where, f"{text.size} px high, at least {MIN_TEXT_SIZE:g}"
                )


def _luminance(colour: tuple[int, int, int]) -> float:
    red, green, blue = (
        channel / 255 / 12.92 if channel <= 10 else ((channel / 255 + 0.055) / 1.055) ** 2.4
        for channel in colour
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: tuple[int, int, int], second: tuple[int, int, int]) -> float:
    """The contrast of two colours as WCAG 2 counts it, from 1 to 21."""
    dark, light = sorted((_luminance(first), _luminance(second)))
    return (light + 0.05) / (dark + 0.05)


def _contrast(
    painter: Painter, scene: int, times: Sequence[float], pictures: Sequence[Picture]
) -> Iterator[Finding]:
    """Texts that blend into the picture behind them, or that something covers."""
    reported: set[str] = set()
    width, height = painter.size
    for t, picture in zip(times, pictures, strict=True):
        texts = [text for text in _read(painter.texts(scene, t), painter.size) if text.where not in reported]
        if not texts:
            continue
        behind = painter.still(scene, t, texts=False)
        for text in texts:
            left, top, right, bottom = text.box
            box = (max(left, 0.0), max(top, 0.0), min(right, float(width)), min(bottom, float(height)))
            cells = behind.small(*_CELLS, box)
            found = sorted(
                contrast(text.colour, cells.at(x, y)) for y in range(_CELLS[1]) for x in range(_CELLS[0])
            )
            if round(found[_BAD_CELLS], 1) < MIN_CONTRAST:
                detail = f"{found[_BAD_CELLS]:.1f} at {t:.1f} s, at least {MIN_CONTRAST}"
            elif _same(picture, behind, box):
                detail = f"covered at {t:.1f} s"
            else:
                continue
            reported.add(text.where)
            yield Finding("TEXT_LOW_CONTRAST", text.where, detail)


# ---------------------------------------------------------------- the whole scene
def _same(first: Picture, second: Picture, box: Box | None = None) -> bool:
    small = [picture.small(_COMPARED, _COMPARED, box).pixels() for picture in (first, second)]
    difference: int = max(abs(a - b) for a, b in zip(*small, strict=True))
    return difference <= _SAME


def _life(painter: Painter, scene: int, pictures: Sequence[Picture]) -> Iterator[Finding]:
    background = painter.still(scene, 0, layers=False)
    if all(_same(picture, background) for picture in pictures):
        yield Finding("SCENE_EMPTY", "", "only the background is visible")
    elif all(_same(pictures[0], picture) for picture in pictures[1:]):
        yield Finding("SCENE_STATIC", "", "the three stills are the same")

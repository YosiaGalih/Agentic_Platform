"""The characters every scene font can draw, as inclusive ranges. Made by scripts/build-scene-fonts.py;
the tests compare it with the fonts. A list of what is allowed: an invisible or reordering character
is refused because it is not here."""

from __future__ import annotations

from typing import Final

RANGES: Final[tuple[tuple[int, int], ...]] = (
    (0x0020, 0x007E),
    (0x00A1, 0x00A3),
    (0x00A5, 0x00AC),
    (0x00AE, 0x00FF),
    (0x0131, 0x0131),
    (0x0152, 0x0153),
    (0x02C6, 0x02C6),
    (0x02DA, 0x02DA),
    (0x02DC, 0x02DC),
    (0x2013, 0x2014),
    (0x2018, 0x201A),
    (0x201C, 0x201E),
    (0x2022, 0x2022),
    (0x2026, 0x2026),
    (0x2032, 0x2033),
    (0x2039, 0x203A),
    (0x2044, 0x2044),
    (0x20AC, 0x20AC),
    (0x2122, 0x2122),
    (0x2212, 0x2212),
)
DRAWABLE: Final = frozenset(
    chr(code_point) for first, last in RANGES for code_point in range(first, last + 1)
)

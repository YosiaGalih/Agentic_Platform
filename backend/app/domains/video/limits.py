"""The limits of automatic video that are not part of the scene data itself (docs/phase-7/DESIGN.md sections
5 and 6)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

MIN_SCRIPT: Final = 10
MAX_SCRIPT: Final = 6_000
MIN_INSTRUCTION: Final = 3
MAX_INSTRUCTION: Final = 2_000

MAX_TITLE: Final = 120
MAX_DESCRIPTION: Final = 1_000
MAX_CHANGE: Final = 1_000
MAX_OMITTED: Final = 500
MAX_NOTE: Final = 300
MAX_NOTES: Final = 40
MAX_RETURNED_ANSWER: Final = 65_536  # bytes of a refused answer that go back with its problems

LENGTH_TOLERANCE_PERCENT: Final = 10
MIN_COLOURS: Final = 4
MAX_COLOURS: Final = 14

# The longest answer per call; it is what a reservation is made for. The model thinks before it answers and
# that counts too, so a short answer needs room as well.
MAX_OUTPUT_TOKENS: Final[Mapping[str, int]] = {
    "PLAN": 16_000,
    "SYMBOLS": 40_000,
    "SCENE": 24_000,
    "REVIEW": 16_000,
    "REVISE": 16_000,
    "CAPTION": 8_000,
}

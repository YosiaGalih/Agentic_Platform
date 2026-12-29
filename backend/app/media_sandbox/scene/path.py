"""A strict reader of SVG path data (docs/phase-7/SCENE_FORMAT.md): a fixed grammar in, absolute commands out.

It knows the letters of the SVG path language and numbers, and refuses everything else. Relative commands, the
shorthand curves (``S``, ``T``) and lines (``H``, ``V``) become the absolute ``M L C Q A Z``, so the drawing
program and the morphs need to know only six commands. It is plain Python without native code."""

from __future__ import annotations

import math
import re
from typing import Final

MAX_PATH_CHARACTERS: Final = 4_000
MAX_COORDINATE: Final = 10_000.0

type Command = tuple[str, *tuple[float, ...]]

_PARAMETERS: Final = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
_NUMBER: Final = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?", re.ASCII)
_SPACE: Final = " \t\r\n"
_ARC_FLAGS: Final = (3, 4)


class PathError(ValueError):
    """The text is not a path this program draws. The message never repeats the text."""


class _Reader:
    def __init__(self, data: str) -> None:
        self.data = data
        self.position = 0

    def skip(self, *, comma: bool) -> bool:
        """Skip white space and, between numbers, at most one comma. True when a comma was read."""
        seen = False
        while self.position < len(self.data):
            character = self.data[self.position]
            if character == "," and comma and not seen:
                seen = True
            elif character not in _SPACE:
                break
            self.position += 1
        return seen

    def letter(self) -> str | None:
        if self.position < len(self.data) and self.data[self.position].upper() in _PARAMETERS:
            self.position += 1
            return self.data[self.position - 1]
        return None

    def number(self) -> float:
        match = _NUMBER.match(self.data, self.position)
        if match is None:
            raise PathError(f"a number is missing at character {self.position + 1} of the path")
        self.position = match.end()
        value = float(match[0])
        if not math.isfinite(value) or abs(value) > MAX_COORDINATE:
            raise PathError("a number of the path is outside -10000 to 10000")
        return value

    def flag(self) -> float:
        """The two flags of an arc are one digit each and need no separator after them."""
        if self.position < len(self.data) and self.data[self.position] in "01":
            self.position += 1
            return float(self.data[self.position - 1])
        raise PathError(f"an arc flag at character {self.position + 1} of the path is not 0 or 1")

    def parameters(self, kind: str) -> list[float]:
        values: list[float] = []
        for index in range(_PARAMETERS[kind]):
            self.skip(comma=index > 0)
            values.append(self.flag() if kind == "A" and index in _ARC_FLAGS else self.number())
        return values

    @property
    def finished(self) -> bool:
        return self.position >= len(self.data)


def _absolute(kind: str, values: list[float], x: float, y: float) -> list[float]:
    if kind == "H":
        return [values[0] + x]
    if kind == "V":
        return [values[0] + y]
    if kind == "A":
        return [*values[:5], values[5] + x, values[6] + y]
    return [value + (y if index % 2 else x) for index, value in enumerate(values)]


def parse_path(data: str) -> tuple[Command, ...]:
    """The path as absolute ``M L C Q A Z`` commands. ``PathError`` for anything outside the grammar."""
    if len(data) > MAX_PATH_CHARACTERS:
        raise PathError(f"a path has at most {MAX_PATH_CHARACTERS} characters")
    reader = _Reader(data)
    commands: list[Command] = []
    x = y = start_x = start_y = 0.0
    # The last control point of a cubic or quadratic curve, for the shorthand that mirrors it.
    cubic: tuple[float, float] | None = None
    quadratic: tuple[float, float] | None = None
    letter: str | None = None
    reader.skip(comma=False)
    while not reader.finished:
        found = reader.letter()
        if found is not None:
            letter = found
        elif letter is None or letter in "Zz":
            raise PathError(f"a command letter is missing at character {reader.position + 1} of the path")
        kind = letter.upper()
        if not commands and kind != "M":
            raise PathError("a path starts with M")
        values = reader.parameters(kind)
        if letter.islower():
            values = _absolute(kind, values, x, y)
        next_cubic: tuple[float, float] | None = None
        next_quadratic: tuple[float, float] | None = None
        match kind:
            case "M" | "L":
                x, y = values
                commands.append((kind, x, y))
                if kind == "M":
                    start_x, start_y = x, y
                    letter = "l" if letter == "m" else "L"  # further pairs after M are lines
            case "H":
                x = values[0]
                commands.append(("L", x, y))
            case "V":
                y = values[0]
                commands.append(("L", x, y))
            case "C" | "S":
                if kind == "S":
                    first = (2 * x - cubic[0], 2 * y - cubic[1]) if cubic else (x, y)
                    values = [*first, *values]
                commands.append(("C", *values))
                next_cubic = (values[2], values[3])
                x, y = values[4:]
            case "Q" | "T":
                if kind == "T":
                    middle = (2 * x - quadratic[0], 2 * y - quadratic[1]) if quadratic else (x, y)
                    values = [*middle, *values]
                commands.append(("Q", *values))
                next_quadratic = (values[0], values[1])
                x, y = values[2:]
            case "A":
                values[:2] = [abs(values[0]), abs(values[1])]
                commands.append(("A", *values))
                x, y = values[5:]
            case _:
                commands.append(("Z",))
                x, y = start_x, start_y
        cubic, quadratic = next_cubic, next_quadratic
        if any(abs(value) > MAX_COORDINATE for value in commands[-1][1:]):
            raise PathError("the path leaves -10000 to 10000")
        # Between two commands or two sets of numbers: a comma may separate numbers only.
        if reader.skip(comma=True) and (
            reader.finished or reader.data[reader.position].upper() in _PARAMETERS
        ):
            raise PathError("a comma of the path separates nothing")
    if not commands:
        raise PathError("the path is empty")
    return tuple(commands)


def same_commands(first: tuple[Command, ...], second: tuple[Command, ...]) -> bool:
    """Whether one outline can turn into the other: the same commands in the same order."""
    return [command[0] for command in first] == [command[0] for command in second]

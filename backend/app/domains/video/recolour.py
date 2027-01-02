"""The colours of a drawing, and the drawing with other colours. Works on the JSON of the scene data, where a
colour is a palette name or ``#RRGGBB``, with or without an opacity behind a slash."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final

_COLOURS: Final = frozenset({"fill", "paint", "color", "background"})


def plain(colour: str) -> str:
    """The colour without its opacity, in one spelling."""
    name = colour.split("/", 1)[0]
    return name.upper() if name.startswith("#") else name


def _mapped(value: Any, change: Callable[[str], str]) -> Any:
    if isinstance(value, list):
        return [_mapped(item, change) for item in value]
    if not isinstance(value, dict):
        return value
    made: dict[str, Any] = {}
    for key, item in value.items():
        if key in _COLOURS and isinstance(item, str):
            made[key] = change(item)
        elif key == "stops":
            made[key] = [[at, change(colour)] for at, colour in item]
        elif key == "tint":  # the keys say which colour of the symbol inside is meant
            made[key] = {name: change(colour) for name, colour in item.items()}
        else:
            made[key] = _mapped(item, change)
    return made


def colours_in(drawing: Any) -> tuple[str, ...]:
    found: set[str] = set()

    def note(colour: str) -> str:
        found.add(plain(colour))
        return colour

    _mapped(drawing, note)
    return tuple(sorted(found))


def recoloured(drawing: Any, swaps: Mapping[str, str]) -> Any:
    """Every colour is replaced at most once, whatever the order of ``swaps``; its opacity stays."""
    wanted = {plain(name): colour for name, colour in swaps.items()}

    def change(colour: str) -> str:
        new = wanted.get(plain(colour))
        if new is None:
            return colour
        _, slash, opacity = colour.partition("/")
        return f"{new}{slash}{opacity}"

    return _mapped(drawing, change)

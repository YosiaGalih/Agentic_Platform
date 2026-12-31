"""An AI writes no figure into a post (docs/phase-8/DESIGN.md section 6). The filter of the daily Kopi summary
is used again: digits of any script, numbers and percentages in words, amounts. Two things may stay: a price
of the price list (``publishing/prices.py``), and the name of a product that has a figure in it, "Kopi Botol
1L", also squeezed into a hashtag. A person may type any figure they like."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Final

from app.domains.kopi import placeholders
from app.domains.publishing.prices import without_prices

_LETTERS_OF_A_NAME: Final = 3  # a name of figures alone hides nothing


def _names_pattern(names: Collection[str]) -> re.Pattern[str] | None:
    ways = set()
    for name in names:
        if sum(char.isalpha() for char in name) >= _LETTERS_OF_A_NAME:
            ways |= {name.strip(), "".join(char for char in name if char.isalnum())}
    if not ways:
        return None
    longest_first = sorted(ways, key=len, reverse=True)
    return re.compile(
        r"(?<![^\W_])(?:" + "|".join(re.escape(way) for way in longest_first) + r")(?![^\W_])", re.IGNORECASE
    )


def says_a_figure(text: str, product_names: Collection[str]) -> bool:
    rest = without_prices(text)
    names = _names_pattern(product_names)
    return placeholders.says_a_figure(names.sub(" ", rest) if names is not None else rest)


def figures_in(fields: Mapping[str, str | Sequence[str] | None], product_names: Collection[str]) -> list[str]:
    """The fields that say a figure, in their order."""
    return [
        name
        for name, value in fields.items()
        if any(
            says_a_figure(text, product_names)
            for text in ([value] if isinstance(value, str) else value or [])
        )
    ]

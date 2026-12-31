"""Which of the shared drawings are asked for next, and how much room they have (docs/phase-7/DESIGN.md
section 5.1).

A long video has a dozen of them. The model thinks before it draws and both count towards the longest answer,
so one answer holds only a few: the step asks again until none is left, and what is drawn is kept."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from app.domains.video.content import read_symbols
from app.domains.video.plan import VideoPlan
from app.media_sandbox.scene.model import Symbol, SymbolSet, canonical_json
from app.media_sandbox.scene.rules import MAX_SYMBOLS_BYTES

PER_ANSWER: Final = 4
_ALL: Final = 45_000  # characters a video's drawings are told to stay within, below MAX_SYMBOLS_BYTES
_MOST: Final = 20_000  # characters one answer is told to stay within
_LEAST: Final = 1_500  # kept free for every drawing that is still to come


@dataclass(frozen=True, slots=True)
class Batch:
    """``characters``: the room the model is told; ``most``: the bytes the drawings may really have. ``last``:
    nothing is left to draw after these."""

    names: tuple[str, ...]
    characters: int
    most: int
    last: bool


def size_of(symbols: Mapping[str, Symbol]) -> int:
    return len(canonical_json(SymbolSet(symbols=dict(symbols))))


def next_batch(plan: VideoPlan, symbols: str | None) -> Batch:
    """``symbols``: what is drawn so far. Left are the drawings that are missing and those with a change."""
    drawn = {} if symbols is None else read_symbols(symbols)
    left = [symbol.id for symbol in plan.symbols if symbol.id not in drawn or symbol.change]
    names, later = tuple(left[:PER_ANSWER]), left[PER_ANSWER:]
    kept = size_of({name: symbol for name, symbol in drawn.items() if name not in names})
    coming = sum(name not in drawn for name in later)
    share = (_ALL - kept) * len(names) // max(len(names) + coming, 1)
    return Batch(
        names=names,
        characters=max(min(share, _MOST), _LEAST * len(names)),
        most=MAX_SYMBOLS_BYTES - kept - _LEAST * coming,
        last=not later,
    )

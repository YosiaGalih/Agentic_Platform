"""A revision as a list of fixed actions (docs/phase-7/DESIGN.md section 5.3). A model turns the words of a
person into these actions; this module says what is wrong with them and carries them out. Scenes are named by
their number in the version the revision starts from, and a scene no action names stays exactly as it is."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

from app.domains.video.content import VersionContent, read_scene, read_symbols
from app.domains.video.plan import (
    Change,
    Description,
    SceneBrief,
    Seconds,
    VideoPlan,
    plan_problems,
)
from app.domains.video.recolour import colours_in, plain, recoloured
from app.media_sandbox.scene.model import Hex, Name, Purpose, SymbolSet, canonical_json
from app.media_sandbox.scene.rules import Problem, symbol_problems, symbols_shown

_HEX: Final = re.compile(r"^#[0-9A-Fa-f]{6}$")
_MANY: Final = 60
Number = Annotated[int, Field(ge=0, le=1_000)]
ColourText = Annotated[str, StringConstraints(max_length=60)]


class SceneAction(StrEnum):
    KEPT = "TETAP"
    CHANGED = "UBAH"
    ADDED = "TAMBAH"


class _Data(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class ChangeScene(_Data):
    action: Literal["UBAH"]
    scene: Number
    description: Description
    change: Change
    uses: Annotated[tuple[Name, ...], Field(max_length=_MANY)] = ()


class AddScene(_Data):
    action: Literal["TAMBAH"]
    after: Number  # 0 puts it first
    description: Description
    seconds: Seconds
    uses: Annotated[tuple[Name, ...], Field(max_length=_MANY)] = ()


class RemoveScene(_Data):
    action: Literal["HAPUS"]
    scene: Number


class MoveScene(_Data):
    action: Literal["PINDAH"]
    scene: Number
    after: Number


class ChangeLength(_Data):
    action: Literal["UBAH_DURASI"]
    scene: Number
    seconds: Seconds


class ChangeColour(_Data):
    """A colour of the palette, everywhere; a new name adds a colour."""

    action: Literal["UBAH_WARNA"]
    name: Name
    color: Hex


class Swap(_Data):
    from_: ColourText = Field(alias="from")
    to: ColourText


class ChangeSymbol(_Data):
    """Other colours for one symbol, or (``change``) the symbol drawn again under the same name."""

    action: Literal["UBAH_SIMBOL"]
    symbol: Name
    recolor: Annotated[tuple[Swap, ...], Field(max_length=_MANY)] = ()
    change: Change | None = None


Action = Annotated[
    ChangeScene | AddScene | RemoveScene | MoveScene | ChangeLength | ChangeColour | ChangeSymbol,
    Field(discriminator="action"),
]


class Actions(_Data):
    actions: Annotated[tuple[Action, ...], Field(max_length=_MANY)]


_ACTIONS: Final[TypeAdapter[Actions]] = TypeAdapter(Actions)


def parse_actions(text: str) -> tuple[Action, ...]:
    """Raises ``ValidationError``."""
    return _ACTIONS.validate_json(text).actions


@dataclass(frozen=True, slots=True)
class RevisedScene:
    action: SceneAction
    source: int | None  # its number in the version the revision starts from
    data: str | None  # None: still to be written


@dataclass(frozen=True, slots=True)
class Revision:
    plan: VideoPlan
    symbols: str
    scenes: tuple[RevisedScene, ...]
    rewrite: tuple[int, ...]  # numbers of the new version, from 1
    redraw: tuple[str, ...]
    review: tuple[int, ...]


def symbol_colours(content: VersionContent) -> dict[str, tuple[str, ...]]:
    """The colours each symbol is drawn with, so that a revision can name them."""
    symbols: dict[str, Any] = json.loads(content.symbols)["symbols"]
    return {name: colours_in(symbol) for name, symbol in symbols.items()}


# ---------------------------------------------------------------- what is wrong
def action_problems(base: VersionContent, actions: Sequence[Action], *, purpose: Purpose) -> list[Problem]:
    """Everything that keeps the actions from being carried out; then what is wrong with the result."""
    if not actions:
        return [Problem("NO_ACTION", "actions", "no action follows from what was asked")]
    found: list[Problem] = []

    def add(index: int, code: str, detail: str) -> None:
        found.append(Problem(code, f"actions[{index}]", detail))

    count = len(base.plan.scenes)
    symbols = {symbol.id for symbol in base.plan.symbols}
    colours = symbol_colours(base)
    palette = set(base.plan.palette) | {item.name for item in actions if isinstance(item, ChangeColour)}
    seen: Counter[tuple[str, int]] = Counter()
    gone = {item.scene for item in actions if isinstance(item, RemoveScene)}

    for index, item in enumerate(actions):
        if isinstance(item, ChangeScene | RemoveScene | MoveScene | ChangeLength):
            if not 1 <= item.scene <= count:
                add(index, "SCENE_UNKNOWN", f"there is no scene {item.scene}, the video has {count}")
                continue
            seen[(item.action, item.scene)] += 1
            if seen[(item.action, item.scene)] > 1 or (
                item.scene in gone and not isinstance(item, RemoveScene)
            ):
                add(index, "SCENE_TWICE", f"scene {item.scene} is named by actions that exclude each other")
                continue
        if isinstance(item, AddScene | MoveScene) and (
            item.after > count or (isinstance(item, MoveScene) and item.after == item.scene)
        ):
            add(index, "SCENE_UNKNOWN", f"a scene cannot be put after {item.after}")
        if isinstance(item, ChangeSymbol):
            if item.symbol not in symbols:
                add(index, "SYMBOL_UNKNOWN", f"there is no symbol {item.symbol}")
                continue
            if not item.recolor and not item.change:
                add(index, "NO_CHANGE", f"nothing about {item.symbol} changes")
            used = colours.get(item.symbol, ())
            for swap in item.recolor:
                if plain(swap.from_) not in used:
                    add(index, "COLOUR_UNKNOWN", f"{item.symbol} is not drawn with one of the named colours")
                elif swap.to not in palette and not _HEX.match(swap.to):
                    add(index, "COLOUR_UNKNOWN", "a new colour is a palette name or #RRGGBB")
    if found:
        return found
    revision = apply(base, actions)
    return plan_problems(revision.plan, seconds=None) + symbol_problems(
        read_symbols(revision.symbols), palette=revision.plan.palette, purpose=purpose
    )


# ---------------------------------------------------------------- carrying it out
@dataclass(frozen=True, slots=True)
class _Place:
    brief: SceneBrief
    action: SceneAction
    source: int | None
    data: str | None


def _ordered(base: VersionContent, actions: Sequence[Action]) -> list[_Place]:
    places = [
        _Place(brief.model_copy(update={"change": None}), SceneAction.KEPT, number, data)
        for number, (brief, data) in enumerate(zip(base.plan.scenes, base.scenes, strict=True), start=1)
    ]

    put: set[int] = set()  # scenes that were moved

    def spot(number: int) -> int:
        """Behind scene ``number`` and what was put there before."""
        at = 0
        if number:
            at = next(i for i, place in enumerate(places) if place.source == number) + 1
        while at < len(places) and (places[at].source is None or places[at].source in put):
            at += 1
        return at

    for item in actions:
        if isinstance(item, MoveScene):
            moved = places.pop(next(i for i, place in enumerate(places) if place.source == item.scene))
            places.insert(spot(item.after), moved)
            put.add(item.scene)
        elif isinstance(item, AddScene):
            brief = SceneBrief(description=item.description, seconds=item.seconds, uses=item.uses)
            places.insert(spot(item.after), _Place(brief, SceneAction.ADDED, None, None))
        elif isinstance(item, ChangeScene | ChangeLength):
            at = next(i for i, place in enumerate(places) if place.source == item.scene)
            if isinstance(item, ChangeLength):
                changed = places[at].brief.model_copy(update={"seconds": item.seconds})
                places[at] = replace(places[at], brief=changed)
            else:
                changed = places[at].brief.model_copy(
                    update={
                        "description": item.description,
                        "uses": item.uses,
                        "change": item.change or None,
                    }
                )
                places[at] = replace(places[at], brief=changed, action=SceneAction.CHANGED, data=None)
    gone = {item.scene for item in actions if isinstance(item, RemoveScene)}
    return [place for place in places if place.source is None or place.source not in gone]


def apply(base: VersionContent, actions: Sequence[Action]) -> Revision:
    """The new version. ``actions`` have no problems of their own (``action_problems``)."""
    places = _ordered(base, actions)
    palette = dict(base.plan.palette)
    changes: dict[str, str] = {}
    drawings: dict[str, Any] = json.loads(base.symbols)["symbols"]
    for item in actions:
        if isinstance(item, ChangeColour):
            palette[item.name] = item.color
        elif isinstance(item, ChangeSymbol):
            swaps = {swap.from_: swap.to for swap in item.recolor}
            drawings[item.symbol] = recoloured(drawings[item.symbol], swaps)
            if item.change:
                changes[item.symbol] = item.change
    plan = VideoPlan(
        title=base.plan.title,
        palette=palette,
        symbols=tuple(
            symbol.model_copy(update={"change": changes.get(symbol.id)}) for symbol in base.plan.symbols
        ),
        scenes=tuple(place.brief for place in places),
        omitted=base.plan.omitted,
    )
    symbols = canonical_json(SymbolSet.model_validate_json(json.dumps({"symbols": drawings}))).decode()
    known = read_symbols(symbols)
    redraw = tuple(symbol.id for symbol in plan.symbols if symbol.id in changes)
    rewrite = tuple(number for number, place in enumerate(places, start=1) if place.data is None)
    touched = tuple(
        number
        for number, place in enumerate(places, start=1)
        if place.data is None or symbols_shown(read_scene(place.data), known) & set(redraw)
    )
    return Revision(
        plan=plan,
        symbols=symbols,
        scenes=tuple(RevisedScene(place.action, place.source, place.data) for place in places),
        rewrite=rewrite,
        redraw=redraw,
        review=touched,
    )

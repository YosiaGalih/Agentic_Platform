"""The plan of a video: its title, colours, shared drawings and scenes, as a model divides the script
(docs/phase-7/DESIGN.md section 5.2). The shape is checked by Pydantic; ``plan_problems`` checks what the
script and the limits ask, and lists everything that is wrong, because a plan gets one correction."""

from __future__ import annotations

import unicodedata
from typing import Annotated, Final

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.domains.stock.text import without_invisible
from app.domains.video import limits
from app.media_sandbox.scene.model import (
    MAX_SCENE_SECONDS,
    MAX_SCENES,
    MAX_SYMBOLS,
    MAX_VIDEO_SECONDS,
    MIN_SCENE_SECONDS,
    MIN_VIDEO_SECONDS,
    Hex,
    Name,
)
from app.media_sandbox.scene.rules import Problem

_MANY: Final = 100  # a list a model writes; the real limits are named by plan_problems


def shown_text(value: str, longest: int) -> str:
    """A text of a model as one line for people: nothing invisible, and cut at a word when it is too long."""
    text = without_invisible(" ".join(unicodedata.normalize("NFC", value).split()))
    text = " ".join(text.split())
    if len(text) <= longest:
        return text
    kept = text[: longest - 1]
    if text[longest - 1] != " " and " " in kept:
        kept = kept.rsplit(" ", 1)[0]
    return kept.rstrip() + "…"


def _title(value: str) -> str:
    return shown_text(value, limits.MAX_TITLE)


def _description(value: str) -> str:
    return shown_text(value, limits.MAX_DESCRIPTION)


def _change(value: str) -> str:
    return shown_text(value, limits.MAX_CHANGE)


def _omitted(value: str) -> str | None:
    return shown_text(value, limits.MAX_OMITTED) or None


Seconds = Annotated[float, Field(ge=0, le=10_000, allow_inf_nan=False), AfterValidator(lambda x: round(x, 1))]
Description = Annotated[str, AfterValidator(_description)]
Change = Annotated[str, AfterValidator(_change)]


class _Data(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SymbolBrief(_Data):
    """A drawing that scenes share. ``change``: what a revision asks of it, while that revision is made."""

    id: Name
    description: Description
    change: Change | None = None


class SceneBrief(_Data):
    description: Description
    seconds: Seconds
    uses: Annotated[tuple[Name, ...], Field(max_length=_MANY)] = ()
    change: Change | None = None


class VideoPlan(_Data):
    title: Annotated[str, AfterValidator(_title)]
    palette: Annotated[dict[Name, Hex], Field(max_length=_MANY)]
    symbols: Annotated[tuple[SymbolBrief, ...], Field(max_length=_MANY)] = ()
    scenes: Annotated[tuple[SceneBrief, ...], Field(max_length=_MANY)]
    omitted: Annotated[str, AfterValidator(_omitted)] | None = None  # what of the script did not fit

    @property
    def seconds(self) -> float:
        return round(sum(scene.seconds for scene in self.scenes), 1)


def plan_problems(plan: VideoPlan, *, seconds: int | None) -> list[Problem]:
    """``seconds``: the length a person asked for; None leaves it to the plan (and after a revision)."""
    found: list[Problem] = []

    def add(code: str, where: str, detail: str) -> None:
        found.append(Problem(code, where, detail))

    if not plan.title:
        add("TITLE_EMPTY", "title", "the video needs a title")
    if not limits.MIN_COLOURS <= len(plan.palette) <= limits.MAX_COLOURS:
        add("PALETTE_SIZE", "palette", f"a palette has {limits.MIN_COLOURS} to {limits.MAX_COLOURS} colours")
    names = [symbol.id for symbol in plan.symbols]
    if len(names) > MAX_SYMBOLS:
        add("SYMBOL_COUNT", "symbols", f"{len(names)} symbols, at most {MAX_SYMBOLS}")
    for name in dict.fromkeys(name for name in names if names.count(name) > 1):
        add("SYMBOL_TWICE", "symbols", f"{name} is listed more than once")
    if not 1 <= len(plan.scenes) <= MAX_SCENES:
        add("SCENE_COUNT", "scenes", f"{len(plan.scenes)} scenes, a video has 1 to {MAX_SCENES}")
        return found
    for number, scene in enumerate(plan.scenes, start=1):
        where = f"scenes[{number}]"
        if not scene.description:
            add("SCENE_EMPTY", where, "every scene is described in a sentence")
        if not MIN_SCENE_SECONDS <= scene.seconds <= MAX_SCENE_SECONDS:
            add(
                "SCENE_SECONDS",
                where,
                f"{scene.seconds:g} seconds, a scene lasts {MIN_SCENE_SECONDS:g} to {MAX_SCENE_SECONDS:g}",
            )
        for name in dict.fromkeys(name for name in scene.uses if name not in names):
            add("SYMBOL_UNKNOWN", where, f"{name} is not in the list of symbols")
    shortest, longest = MIN_VIDEO_SECONDS, MAX_VIDEO_SECONDS
    if seconds is not None:
        shortest = max(shortest, round(seconds * (100 - limits.LENGTH_TOLERANCE_PERCENT) / 100, 1))
        longest = min(longest, round(seconds * (100 + limits.LENGTH_TOLERANCE_PERCENT) / 100, 1))
    if not shortest <= plan.seconds <= longest:
        asked = f"; {seconds} were asked for" if seconds is not None else ""
        add(
            "TOTAL_SECONDS",
            "scenes",
            f"{plan.seconds:g} seconds together, allowed are {shortest:g} to {longest:g}{asked}",
        )
    return found

"""Reads what a model answered. Every answer is untrusted text: it is parsed into fixed types, checked against
the limits and the names of its video, and kept only in its canonical form."""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.domains.publishing import text as post
from app.domains.stock.text import TextRejected
from app.domains.video import limits
from app.domains.video.actions import Revision, action_problems, apply, parse_actions
from app.domains.video.content import VersionContent, read_scene, read_symbols
from app.domains.video.director.base import DirectorError, DirectorReply
from app.domains.video.drawings import Batch, size_of
from app.domains.video.plan import Description, Seconds, VideoPlan, plan_problems, shown_text
from app.media_sandbox.scene.model import Hex, Name, Purpose, SceneData, SymbolSet, canonical_json
from app.media_sandbox.scene.rules import Problem, problems_of, scene_problems, symbol_problems

ANSWER_CUT: Final = "ANSWER_CUT"
_MANY: Final = 200
# A script can ask for them; a draft never sends people anywhere.
_LEADS_AWAY: Final = re.compile(
    r"://|\bwww\.|@\w|\w\.(?:com|id|net|org|co|me|ly|link|shop|store|io)\b|\d(?:[ .-]?\d){8,}", re.IGNORECASE
)
_CUT: Final = frozenset({"max_tokens", "model_context_window_exceeded"})


class AnswerInvalid(Exception):
    """The answer cannot be used; ``problems`` go back to the model once."""

    def __init__(self, problems: Sequence[Problem]) -> None:
        self.problems = tuple(problems)
        super().__init__(", ".join(dict.fromkeys(problem.code for problem in problems)))


class AnswerRefused(Exception):
    """The model declined. Asking the same again would be declined again."""


@dataclass(frozen=True, slots=True)
class Note:
    scene: int
    note: str


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Colour(_Wire):
    name: Name
    color: Hex


class _Symbol(_Wire):
    id: Name
    description: Description


class _Scene(_Wire):
    description: Description
    seconds: Seconds
    uses: Annotated[tuple[Name, ...], Field(max_length=_MANY)] = ()


class _Plan(_Wire):
    title: str
    palette: Annotated[tuple[_Colour, ...], Field(max_length=_MANY)]
    symbols: Annotated[tuple[_Symbol, ...], Field(max_length=_MANY)]
    scenes: Annotated[tuple[_Scene, ...], Field(max_length=_MANY)]
    omitted: str | None


class _Caption(_Wire):
    caption: str
    hashtags: Annotated[tuple[str, ...], Field(max_length=_MANY)]


@dataclass(frozen=True, slots=True)
class CaptionDraft:
    caption: str
    hashtags: tuple[str, ...]


class _Note(_Wire):
    scene: int
    note: str


class _Notes(_Wire):
    notes: Annotated[tuple[_Note, ...], Field(max_length=_MANY)]


def _object(reply: DirectorReply) -> str:
    """The JSON object in the answer, without a fence or words around it."""
    if reply.stop_reason is None:
        raise DirectorError("stream_cut", transient=True, request_id=reply.request_id)
    if reply.stop_reason == "refusal":
        raise AnswerRefused
    if reply.stop_reason in _CUT:
        detail = (
            "thinking and answer together were too long, so the end is missing: think briefly, write less"
        )
        raise AnswerInvalid([Problem(ANSWER_CUT, "", detail)])
    start, end = reply.text.find("{"), reply.text.rfind("}")
    return reply.text[start : end + 1] if 0 <= start < end else ""


def _invalid(error: ValidationError) -> AnswerInvalid:
    if any(item["type"] == "json_invalid" for item in error.errors(include_input=False)):
        return AnswerInvalid([Problem("NOT_JSON", "", "the answer is not one JSON object")])
    return AnswerInvalid(problems_of(error))


def _read[T: BaseModel](model: type[T], reply: DirectorReply) -> T:
    text = _object(reply)
    try:
        return model.model_validate_json(text)
    except ValidationError as error:
        raise _invalid(error) from None  # the error holds the answer


def _require(problems: Sequence[Problem]) -> None:
    if problems:
        raise AnswerInvalid(problems)


def plan(reply: DirectorReply, *, seconds: int | None) -> VideoPlan:
    wire = _read(_Plan, reply)
    made = VideoPlan.model_validate(
        {**wire.model_dump(), "palette": {colour.name: colour.color for colour in wire.palette}}
    )
    _require(plan_problems(made, seconds=seconds))
    return made


def _drawn(reply: DirectorReply, batch: Batch) -> dict[str, Any]:
    made, wanted = _read(SymbolSet, reply).symbols, batch.names
    size = size_of(made)
    _require(
        [
            *(
                Problem("SYMBOL_MISSING", "symbols", f"{name} is not drawn")
                for name in wanted
                if name not in made
            ),
            *(
                Problem("SYMBOL_UNKNOWN", f"symbols.{name}", "only the listed symbols are drawn")
                for name in made
                if name not in wanted
            ),
            *([Problem("TOO_LARGE", "symbols", f"{size} bytes, at most {batch.most}")] * (size > batch.most)),
        ]
    )
    return dict(made)


def symbols(reply: DirectorReply, base: VersionContent, batch: Batch, *, purpose: Purpose) -> str:
    """The symbols of ``base`` with those of ``batch`` added or drawn again. The scenes of ``base`` stay as
    they are, so they must still be right."""
    made = {**read_symbols(base.symbols), **_drawn(reply, batch)}
    palette = base.plan.palette
    found = symbol_problems(made, palette=palette, purpose=purpose)
    if not found:
        for data in base.scenes:
            found += scene_problems(read_scene(data), palette=palette, symbols=made, purpose=purpose)
    _require(found)
    return canonical_json(SymbolSet(symbols=made)).decode()


def scene(reply: DirectorReply, content: VersionContent, *, purpose: Purpose) -> str:
    made = _read(SceneData, reply)
    _require(
        scene_problems(
            made, palette=content.plan.palette, symbols=read_symbols(content.symbols), purpose=purpose
        )
    )
    return canonical_json(made).decode()


def notes(reply: DirectorReply, numbers: Collection[int]) -> tuple[Note, ...]:
    """What is wrong in the pictures, for the scenes that were asked about."""
    found = [
        Note(item.scene, note)
        for item in _read(_Notes, reply).notes
        if item.scene in numbers and (note := shown_text(item.note, limits.MAX_NOTE))
    ]
    return tuple(sorted(found, key=lambda item: item.scene)[: limits.MAX_NOTES])


def revision(reply: DirectorReply, base: VersionContent, *, purpose: Purpose) -> Revision:
    text = _object(reply)
    try:
        actions = parse_actions(text)
    except ValidationError as error:
        raise _invalid(error) from None
    _require(action_problems(base, actions, purpose=purpose))
    return apply(base, actions)


def caption(reply: DirectorReply) -> CaptionDraft:
    """By the rules for what a person writes, and without links and names."""
    wire = _read(_Caption, reply)
    try:
        words = post.clean_caption(wire.caption)
        hashtags = tuple(post.clean_hashtags(wire.hashtags[: post.HASHTAGS_MAX]))
        post.check_length(words, hashtags)
    except TextRejected as refused:
        raise AnswerInvalid([Problem(refused.code, "caption", "the text cannot be published")]) from None
    if _LEADS_AWAY.search(words):
        raise AnswerInvalid(
            [Problem("LEADS_AWAY", "caption", "no links, telephone numbers or names of accounts")]
        )
    return CaptionDraft(words, hashtags)

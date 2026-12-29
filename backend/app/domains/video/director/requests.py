"""What is asked of the model, per call. The system prompt is the same for every video; whatever a person or a
model wrote travels in the user message, as JSON."""

from __future__ import annotations

import json
from collections.abc import Collection, Iterator, Mapping
from dataclasses import asdict, dataclass
from functools import cache
from pathlib import Path
from typing import Any, Final

from app.domains.video import limits
from app.domains.video.actions import symbol_colours
from app.domains.video.content import VersionContent
from app.domains.video.director.base import Call, DirectorRequest
from app.domains.video.director.schemas import PLAN_SCHEMA, REVIEW_SCHEMA, REVISION_SCHEMA
from app.domains.video.plan import VideoPlan
from app.media_sandbox.scene.model import SIZES, Format, Purpose
from app.media_sandbox.scene.rules import Problem

PROMPT_VERSION: Final = "director.v1"
_PROMPT: Final = Path(__file__).parent / "prompts" / "director_v1.md"
_SECTION: Final = "<!-- section: "
_SECTIONS: Final[Mapping[Call, tuple[str, ...]]] = {
    Call.PLAN: ("common", "plan"),
    Call.SYMBOLS: ("common", "format", "symbols"),
    Call.SCENE: ("common", "format", "scene"),
    Call.REVIEW: ("common", "review"),
    Call.REVISE: ("common", "revise"),
}
_SCHEMAS: Final[Mapping[Call, Mapping[str, Any]]] = {
    Call.PLAN: PLAN_SCHEMA,
    Call.REVIEW: REVIEW_SCHEMA,
    Call.REVISE: REVISION_SCHEMA,
}


@dataclass(frozen=True)
class Ask:
    model: str
    effort: str
    timeout_seconds: float


@dataclass(frozen=True)
class Brief:
    """What a person asked for. ``seconds``: None leaves the length to the plan."""

    script: str
    purpose: Purpose
    format: Format
    seconds: int | None


@dataclass(frozen=True)
class SceneTask:
    """``current``: the scene as it is, when it is changed or corrected; ``notes``: what was seen in its
    pictures."""

    number: int
    current: str | None = None
    change: str | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Correction:
    """Why the last answer to this question was refused. ``answer``: that answer, when it helps to see it."""

    problems: tuple[Problem, ...]
    answer: str | None = None


def _sections(text: str) -> Iterator[tuple[str, str]]:
    for part in text.split(_SECTION)[1:]:
        name, _, body = part.partition(" -->")
        yield name, body.strip()


@cache
def system_prompt(call: Call) -> str:
    sections = dict(_sections(_PROMPT.read_text(encoding="utf-8")))
    return "\n\n".join(sections[name] for name in _SECTIONS[call])


def _request(
    ask: Ask,
    call: Call,
    task: Mapping[str, Any],
    *,
    correction: Correction | None,
    shared: Mapping[str, Any] | None = None,
    image: bytes | None = None,
) -> DirectorRequest:
    if correction is not None:
        task = {**task, "problems_of_your_last_answer": [asdict(problem) for problem in correction.problems]}
        if correction.answer is not None:
            task["your_last_answer"] = correction.answer
    return DirectorRequest(
        call=call,
        model=ask.model,
        effort=ask.effort,
        timeout_seconds=ask.timeout_seconds,
        max_tokens=limits.MAX_OUTPUT_TOKENS[call],
        system=system_prompt(call),
        task=task,
        shared=shared,
        schema=_SCHEMAS.get(call),
        image=image,
    )


def _frame(brief: Brief) -> dict[str, Any]:
    width, height = SIZES[brief.format]
    return {"purpose": brief.purpose, "canvas": {"width": width, "height": height}}


def _scenes(plan: VideoPlan) -> list[dict[str, Any]]:
    return [
        {"scene": number, "seconds": scene.seconds, "description": scene.description, "uses": scene.uses}
        for number, scene in enumerate(plan.scenes, start=1)
    ]


def plan(ask: Ask, brief: Brief, *, correction: Correction | None = None) -> DirectorRequest:
    task = {**_frame(brief), "seconds": brief.seconds, "script": brief.script}
    return _request(ask, Call.PLAN, task, correction=correction)


def symbols(
    ask: Ask,
    brief: Brief,
    plan: VideoPlan,
    *,
    current: str | None = None,
    only: Collection[str] | None = None,
    correction: Correction | None = None,
) -> DirectorRequest:
    """All symbols of the plan, or ``only`` some of them again, which are ``current`` now."""
    task: dict[str, Any] = {
        **_frame(brief),
        "palette": plan.palette,
        "scenes": _scenes(plan),
        "draw": [
            symbol.model_dump(exclude_none=True)
            for symbol in plan.symbols
            if only is None or symbol.id in only
        ],
    }
    if current is not None:
        task["current"] = json.loads(current)["symbols"]
    return _request(ask, Call.SYMBOLS, task, correction=correction)


def scene(
    ask: Ask,
    brief: Brief,
    content: VersionContent,
    task: SceneTask,
    *,
    correction: Correction | None = None,
) -> DirectorRequest:
    shared = {
        **_frame(brief),
        "title": content.plan.title,
        "palette": content.plan.palette,
        "symbols": json.loads(content.symbols)["symbols"],
        "scenes": _scenes(content.plan),
    }
    own: dict[str, Any] = dict(_scenes(content.plan)[task.number - 1])
    if task.current is not None:
        own["current"] = json.loads(task.current)
    if task.change is not None:
        own["change"] = task.change
    if task.notes:
        own["notes"] = task.notes
    return _request(ask, Call.SCENE, own, shared=shared, correction=correction)


def review(
    ask: Ask, brief: Brief, plan: VideoPlan, numbers: Collection[int], image: bytes
) -> DirectorRequest:
    task = {
        **_frame(brief),
        "scenes": _scenes(plan),
        "look_at": sorted(numbers),
        "symbols": [{"id": symbol.id, "description": symbol.description} for symbol in plan.symbols],
    }
    return _request(ask, Call.REVIEW, task, correction=None, image=image)


def revise(
    ask: Ask,
    brief: Brief,
    base: VersionContent,
    instruction: str,
    *,
    number: int | None = None,
    correction: Correction | None = None,
) -> DirectorRequest:
    """``number``: the scene a person pointed at."""
    colours = symbol_colours(base)
    task: dict[str, Any] = {
        **_frame(brief),
        "title": base.plan.title,
        "palette": base.plan.palette,
        "symbols": [
            {"id": symbol.id, "description": symbol.description, "colours": colours.get(symbol.id, ())}
            for symbol in base.plan.symbols
        ],
        "scenes": _scenes(base.plan),
        "request": instruction,
    }
    if number is not None:
        task["about_scene"] = number
    return _request(ask, Call.REVISE, task, correction=correction)

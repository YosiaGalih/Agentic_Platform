"""What is asked of the model, per call. The system prompt is the same for every video; whatever a person or a
model wrote travels in the user message, as JSON."""

from __future__ import annotations

import json
from collections.abc import Collection, Iterator, Mapping
from dataclasses import asdict, dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any, Final

from app.domains.video import limits
from app.domains.video.actions import symbol_colours
from app.domains.video.content import VersionContent
from app.domains.video.director.answers import ANSWER_CUT
from app.domains.video.director.base import Call, DirectorRequest
from app.domains.video.director.schemas import CAPTION_SCHEMA, PLAN_SCHEMA, REVIEW_SCHEMA, REVISION_SCHEMA
from app.domains.video.drawings import Batch
from app.domains.video.plan import VideoPlan
from app.media_sandbox.scene.model import SIZES, Format, Purpose
from app.media_sandbox.scene.rules import Problem

PROMPT_VERSION: Final = "director.v2"
_PROMPT: Final = Path(__file__).parent / "prompts" / "director_v2.md"
_SECTION: Final = "<!-- section: "
_SECTIONS: Final[Mapping[Call, tuple[str, ...]]] = {
    Call.PLAN: ("common", "plan"),
    Call.SYMBOLS: ("common", "format", "symbols"),
    Call.SCENE: ("common", "format", "scene"),
    Call.REVIEW: ("common", "review"),
    Call.REVISE: ("common", "revise"),
    Call.CAPTION: ("common", "caption"),
}
_SCHEMAS: Final[Mapping[Call, Mapping[str, Any]]] = {
    Call.PLAN: PLAN_SCHEMA,
    Call.REVIEW: REVIEW_SCHEMA,
    Call.REVISE: REVISION_SCHEMA,
    Call.CAPTION: CAPTION_SCHEMA,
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
    effort = ask.effort
    if correction is not None:
        if any(problem.code == ANSWER_CUT for problem in correction.problems):
            effort = "low"  # the thinking counts towards the length, and the same way it is cut again
        task = {**task, "problems_of_your_last_answer": [asdict(problem) for problem in correction.problems]}
        if correction.answer is not None:
            task["your_last_answer"] = correction.answer
    return DirectorRequest(
        call=call,
        model=ask.model,
        effort=effort,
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
    batch: Batch,
    *,
    drawn: str | None = None,
    correction: Correction | None = None,
) -> DirectorRequest:
    """The next symbols of the plan. ``drawn``: those that are finished; one of ``batch`` that is among them
    is drawn again."""
    task: dict[str, Any] = {
        **_frame(brief),
        "palette": plan.palette,
        "scenes": _scenes(plan),
        "draw": [symbol.model_dump(exclude_none=True) for symbol in plan.symbols if symbol.id in batch.names],
        "room": batch.characters,
    }
    if drawn is not None:
        task["drawn"] = json.loads(drawn)["symbols"]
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


def caption(ask: Ask, brief: Brief, plan: VideoPlan, *, platform: str) -> DirectorRequest:
    """The words beside a finished video. A small task: it never thinks long."""
    task = {
        "platform": platform,
        "title": plan.title,
        "script": brief.script,
        "scenes": [scene.description for scene in plan.scenes],
    }
    return _request(replace(ask, effort="low"), Call.CAPTION, task, correction=None)

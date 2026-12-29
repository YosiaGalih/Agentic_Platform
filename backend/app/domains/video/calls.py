"""What each AI step asks, and what its answer changes (docs/phase-7/DESIGN.md sections 5.1, 5.3 and 5.5).

``question`` reads what a step needs and says how its answer is read; ``keep`` stores the answer and moves the
version on. Both run in a transaction of ``steps``, which holds the locks; the call itself is made between
them."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from functools import partial
from typing import Any, Final, cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.video.actions import Revision, SceneAction
from app.domains.video.content import VersionContent, fingerprint_of
from app.domains.video.director import answers, requests
from app.domains.video.director.answers import Note
from app.domains.video.director.base import Call, DirectorReply, DirectorRequest
from app.domains.video.director.requests import Ask, Brief, SceneTask
from app.domains.video.plan import VideoPlan
from app.domains.video.status import StepStatus, VersionStatus
from app.domains.video.versions import move, new_step
from app.infrastructure.models import VideoProject, VideoScene, VideoStep, VideoStills, VideoVersion
from app.media_sandbox.scene.model import Format, Purpose, SymbolSet, canonical_json
from app.media_sandbox.scene.rules import Problem

NO_SYMBOLS: Final = canonical_json(SymbolSet(symbols={})).decode()

type Answer = VideoPlan | Revision | str | tuple[Note, ...]


@dataclass(frozen=True)
class Question:
    request: DirectorRequest
    read: Callable[[DirectorReply], Answer]


class Incomplete(Exception):
    """A row lacks what its state promises. Only a bug or a hand in the database gets here."""


def _there[T](value: T | None) -> T:
    if value is None:
        raise Incomplete
    return value


# ---------------------------------------------------------------- reading
def brief_of(project: VideoProject) -> Brief:
    return Brief(
        script=project.script,
        purpose=cast(Purpose, project.purpose.lower()),
        format=cast(Format, project.format),
        seconds=project.requested_seconds,
    )


async def _scenes(session: AsyncSession, version_id: uuid.UUID) -> list[VideoScene]:
    return list(
        (
            await session.execute(
                select(VideoScene).where(VideoScene.version_id == version_id).order_by(VideoScene.position)
            )
        ).scalars()
    )


async def _base(session: AsyncSession, version: VideoVersion) -> VideoVersion:
    return _there(await session.get(VideoVersion, _there(version.base_version_id)))


async def content_of(session: AsyncSession, version: VideoVersion) -> VersionContent:
    """A version whose scenes are all written."""
    return VersionContent(
        plan=VideoPlan.model_validate(_there(version.plan)),
        symbols=_there(version.symbols),
        scenes=tuple(_there(scene.data) for scene in await _scenes(session, version.id)),
    )


def _finding_note(finding: dict[str, Any]) -> str:
    return f"{finding['code']} at {finding['where']}: {finding['detail']}"


async def _findings(session: AsyncSession, version: VideoVersion) -> dict[int, list[str]]:
    """What the program found in the last pictures, per scene the review is about."""
    stills = await session.get(VideoStills, version.id)
    found: dict[int, list[str]] = {}
    for finding in stills.findings if stills is not None else ():
        if finding["scene"] in version.review_positions:
            found.setdefault(finding["scene"], []).append(_finding_note(finding))
    return found


async def _scene_question(
    session: AsyncSession, version: VideoVersion, step: VideoStep, ask: Ask, brief: Brief
) -> Question:
    plan = VideoPlan.model_validate(_there(version.plan))
    number = _there(step.position)
    scene = await _scene(session, version, number)
    current, change, notes = scene.data, None, ()
    if step.round > 1:
        seen = [note["note"] for note in version.review_notes or () if note["scene"] == number]
        notes = (*seen, *(await _findings(session, version)).get(number, ()))
    elif scene.action == SceneAction.CHANGED:
        source = await _scene(session, await _base(session, version), _there(scene.source_position))
        current, change = _there(source.data), plan.scenes[number - 1].change
    content = VersionContent(plan=plan, symbols=_there(version.symbols), scenes=())
    task = SceneTask(number=number, current=current, change=change, notes=notes)
    return Question(
        requests.scene(ask, brief, content, task, problems=_problems(step)),
        partial(answers.scene, content=content, purpose=brief.purpose),
    )


async def _scene(session: AsyncSession, version: VideoVersion, position: int) -> VideoScene:
    return (
        await session.execute(
            select(VideoScene).where(VideoScene.version_id == version.id, VideoScene.position == position)
        )
    ).scalar_one()


async def _symbols_question(
    session: AsyncSession, version: VideoVersion, step: VideoStep, ask: Ask, brief: Brief
) -> Question:
    plan, problems = VideoPlan.model_validate(_there(version.plan)), _problems(step)
    if version.symbols is None:
        return Question(
            requests.symbols(ask, brief, plan, problems=problems),
            partial(answers.symbols, plan=plan, purpose=brief.purpose),
        )
    again = tuple(symbol.id for symbol in plan.symbols if symbol.change)
    written = tuple(scene.data for scene in await _scenes(session, version.id) if scene.data is not None)
    now = VersionContent(plan=plan, symbols=version.symbols, scenes=written)
    return Question(
        requests.symbols(ask, brief, plan, current=version.symbols, only=again, problems=problems),
        partial(answers.redrawn_symbols, base=now, only=again, purpose=brief.purpose),
    )


def _problems(step: VideoStep) -> tuple[Problem, ...]:
    return tuple(Problem(**problem) for problem in step.feedback or ())


async def question(
    session: AsyncSession, project: VideoProject, version: VideoVersion, step: VideoStep, ask: Ask
) -> Question:
    brief = brief_of(project)
    match Call(step.kind):
        case Call.PLAN:
            return Question(
                requests.plan(ask, brief, problems=_problems(step)),
                partial(answers.plan, seconds=brief.seconds),
            )
        case Call.REVISE:
            base = await content_of(session, await _base(session, version))
            return Question(
                requests.revise(
                    ask,
                    brief,
                    base,
                    _there(version.instruction),
                    number=version.instruction_position,
                    problems=_problems(step),
                ),
                partial(answers.revision, base=base, purpose=brief.purpose),
            )
        case Call.SYMBOLS:
            return await _symbols_question(session, version, step, ask, brief)
        case Call.SCENE:
            return await _scene_question(session, version, step, ask, brief)
        case Call.REVIEW:
            stills = _there(await session.get(VideoStills, version.id))
            numbers = version.review_positions
            return Question(
                requests.review(
                    ask, brief, VideoPlan.model_validate(_there(version.plan)), numbers, stills.image
                ),
                partial(answers.notes, numbers=numbers),
            )


# ---------------------------------------------------------------- keeping
async def keep(
    session: AsyncSession,
    project: VideoProject,
    version: VideoVersion,
    step: VideoStep,
    answer: Answer,
    now: datetime,
) -> None:
    """``step`` is already done; the version goes on to whatever is left to do."""
    match answer:
        case VideoPlan():
            await _keep_plan(session, project, version, answer, now)
        case Revision():
            await _keep_revision(session, version, answer, now)
        case str() if step.kind == Call.SYMBOLS:
            version.symbols = answer
            await _write(session, version, now)
        case str():
            await _keep_scene(session, version, step, answer, now)
        case tuple():
            await _keep_review(session, version, answer, now)


async def go_on_without(session: AsyncSession, version: VideoVersion, step: VideoStep, now: datetime) -> None:
    """The review and its rewrites only make a video better: without them it goes on as it is."""
    if step.kind == Call.REVIEW:
        await _keep_review(session, version, (), now)
    else:
        await _drawn_when_written(session, version, now)


async def _keep_plan(
    session: AsyncSession, project: VideoProject, version: VideoVersion, plan: VideoPlan, now: datetime
) -> None:
    if project.title is None:
        project.title = plan.title
    _add_scenes(session, version, plan, [(SceneAction.ADDED, None, None)] * len(plan.scenes), now)
    await session.flush()  # scenes are added while the version is being planned
    version.plan = plan.model_dump(mode="json", exclude_none=True)
    version.review_positions = list(range(1, len(plan.scenes) + 1))
    if plan.symbols:
        await _design(session, version, now)
    else:
        version.symbols = NO_SYMBOLS
        await _write(session, version, now)


async def _keep_revision(
    session: AsyncSession, version: VideoVersion, revision: Revision, now: datetime
) -> None:
    _add_scenes(
        session,
        version,
        revision.plan,
        [(scene.action, scene.source, scene.data) for scene in revision.scenes],
        now,
    )
    await session.flush()
    version.plan = revision.plan.model_dump(mode="json", exclude_none=True)
    version.symbols = revision.symbols
    version.review_positions = list(revision.review)
    if revision.redraw:
        await _design(session, version, now)
    else:
        await _write(session, version, now)


def _add_scenes(
    session: AsyncSession,
    version: VideoVersion,
    plan: VideoPlan,
    origins: Iterable[tuple[SceneAction, int | None, str | None]],
    now: datetime,
) -> None:
    for number, (scene, (action, source, data)) in enumerate(zip(plan.scenes, origins, strict=True), start=1):
        session.add(
            VideoScene(
                id=uuid.uuid4(),
                business_unit_id=version.business_unit_id,
                version_id=version.id,
                position=number,
                description=scene.description,
                seconds=Decimal(str(scene.seconds)),
                action=action.value,
                source_position=source,
                data=data,
                data_sha256=None if data is None else fingerprint_of(data),
                created_at=now,
                updated_at=now,
            )
        )


async def _design(session: AsyncSession, version: VideoVersion, now: datetime) -> None:
    await move(session, version, VersionStatus.DESIGNING, now)
    session.add(new_step(version, Call.SYMBOLS.value, now))


async def _write(session: AsyncSession, version: VideoVersion, now: datetime) -> None:
    """The scenes that have no data yet; none are left when only colours, lengths or the order changed."""
    empty = [scene.position for scene in await _scenes(session, version.id) if scene.data is None]
    if not empty:
        await move(session, version, VersionStatus.STILLS, now)
        return
    await move(session, version, VersionStatus.WRITING, now)
    session.add_all(new_step(version, Call.SCENE.value, now, position=number) for number in empty)


async def _keep_scene(
    session: AsyncSession, version: VideoVersion, step: VideoStep, data: str, now: datetime
) -> None:
    scene = await _scene(session, version, _there(step.position))
    scene.data = data
    scene.data_sha256 = fingerprint_of(data)
    scene.updated_at = now
    await session.flush()
    if step.round > 1:  # what was seen is dealt with
        version.review_notes = [
            {**note, "rewritten": note["rewritten"] or note["scene"] == step.position}
            for note in version.review_notes or ()
        ]
    await _drawn_when_written(session, version, now)


async def _drawn_when_written(session: AsyncSession, version: VideoVersion, now: datetime) -> None:
    left = await session.scalar(
        select(func.count())
        .select_from(VideoStep)
        .where(
            VideoStep.version_id == version.id,
            VideoStep.kind == Call.SCENE.value,
            VideoStep.round == version.round,
            VideoStep.status != StepStatus.DONE.value,
        )
    )
    if not left:
        await move(session, version, VersionStatus.STILLS, now)


async def _keep_review(
    session: AsyncSession, version: VideoVersion, notes: tuple[Note, ...], now: datetime
) -> None:
    version.review_notes = [{"scene": note.scene, "note": note.note, "rewritten": False} for note in notes]
    flagged = sorted({note.scene for note in notes} | set(await _findings(session, version)))
    if not flagged:
        await move(session, version, VersionStatus.DRAWING, now)
        return
    version.round = 2
    await move(session, version, VersionStatus.WRITING, now)
    session.add_all(
        new_step(version, Call.SCENE.value, now, position=number, round_=version.round) for number in flagged
    )

"""The AI steps of videos, one at a time (docs/phase-7/DESIGN.md sections 5.1 and 6).

* A transaction takes a step: the kill switch is off, the version still runs, whoever asked may still make
  videos, the engine is the one the version began with, and the worst case of the call is reserved.
* The call is made outside any transaction.
* A second transaction books what it cost, stores the answer and queues what follows, or notes what was wrong.

A worker that dies leaves a lease that runs out: its reservation is booked in full and the step is taken
again. An answer that cannot be used is corrected once. The step of the shared drawings asks for a few at a
time and stays the same step until all are drawn. A step that is given up stops the version, which can
go on from there; the version waits for the other steps that are running, because their answers are paid for.
The review and its rewrites never stop a version."""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import ColumnElement, and_, exists, or_, select
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.backoff import backoff_seconds
from app.core.breaker import CircuitBreaker
from app.core.logging import get_logger
from app.domains.agents.budget import BudgetExceeded, Reservation, close_failed_call, settle
from app.domains.agents.guards import all_paused, current_actor
from app.domains.agents.pricing import cost_of, price_for, worst_case_cost_for
from app.domains.agents.runtime import WorkerContext
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.policy import Permission
from app.domains.video import calls
from app.domains.video.budget import BudgetBusy, call_lease, reserve_video, settle_abandoned_videos
from app.domains.video.calls import Answer, Question
from app.domains.video.director.answers import ANSWER_CUT, AnswerInvalid, AnswerRefused
from app.domains.video.director.base import ANSWER_TIMEOUT, Call, DirectorError, DirectorReply
from app.domains.video.director.factory import engine_for
from app.domains.video.director.requests import PROMPT_VERSION
from app.domains.video.limits import MAX_RETURNED_ANSWER
from app.domains.video.status import RUNNING, Failure, StepStatus, VersionStatus
from app.domains.video.units import lock_version, stock_unit_ids
from app.domains.video.versions import fail, move
from app.infrastructure.db import RlsContext
from app.infrastructure.models import VideoProject, VideoStep, VideoVersion
from app.media_sandbox.scene.rules import Problem

log = get_logger("kbt.video.steps")

MAX_ATTEMPTS: Final = 3  # of a call that brought no answer
BUSY_WAIT: Final = timedelta(seconds=15)
VERSION_CLOSED: Final = "VERSION_CLOSED"
_RUNNING_VALUES: Final = tuple(sorted(RUNNING))
_BROKEN: Final = "worker_error"
_AWAY: Final = (OperationalError, InterfaceError, OSError, TimeoutError)  # the database is not there
_INVALID: Final = {Call.PLAN: Failure.PLAN_INVALID, Call.REVISE: Failure.REVISION_INVALID}
_OVER_BUDGET: Final = {
    "video": Failure.VIDEO_BUDGET_EXCEEDED,
    "video_daily": Failure.VIDEO_DAILY_BUDGET_EXCEEDED,
}


@dataclass(frozen=True)
class Work:
    """A step this worker holds, with its question and the money reserved for it."""

    project_id: uuid.UUID
    version_id: uuid.UUID
    step_id: uuid.UUID
    lease: uuid.UUID
    question: Question
    reservation: Reservation


@dataclass(frozen=True)
class Wrong:
    """An answer that cannot be used, and why. ``answer``: its text, when the correction should see it."""

    problems: tuple[Problem, ...]
    answer: str | None


@dataclass(frozen=True)
class _Rows:
    project: VideoProject
    version: VideoVersion
    step: VideoStep


class VideoSteps:
    def __init__(self, ctx: WorkerContext) -> None:
        self._ctx = ctx
        self._ask = engine_for(ctx.director.name, ctx.settings)
        self._lease = call_lease(ctx.settings)
        self._breaker = CircuitBreaker(name="video")
        self._units: frozenset[uuid.UUID] = frozenset()  # their codes never change

    async def run_once(self) -> bool:
        """Take one step that is ready and see it through. False when there is none."""
        if not self._breaker.allow(time.monotonic()) or not await self._know_units():
            return False
        found, work = await self._take()
        if work is not None:
            await self._see_through(work)
        return found

    async def _know_units(self) -> bool:
        if not self._units:
            async with self._ctx.database.session() as session:
                self._units = await stock_unit_ids(session)
        return bool(self._units)

    def _session(self) -> AbstractAsyncContextManager[AsyncSession]:
        return self._ctx.database.session(RlsContext(user_id=None, business_unit_ids=self._units))

    # ------------------------------------------------------------------ taking a step
    async def _take(self) -> tuple[bool, Work | None]:
        """Whether there was a step to look at, and the step when it is to be asked now."""
        now = self._ctx.clock.now()
        async with self._session() as session:
            if await all_paused(session):
                return False, None
            found = await _next(session, now)
            if found is None:
                return False, None
            rows = await _taken(session, found, now)
            if rows is None:  # another worker was faster; the next turn finds another step
                return True, None
            uow = UnitOfWork(session, self._ctx.audit)
            work = await self._prepare(uow, rows, now)
            await _stop_if_over(uow, rows, now)
            await uow.commit()
            return True, work

    async def _prepare(self, uow: UnitOfWork, rows: _Rows, now: datetime) -> Work | None:
        session, version, step = uow.session, rows.version, rows.step
        if step.status == StepStatus.RUNNING:  # its worker is gone
            await settle_abandoned_videos(
                session, older_than=now - self._lease, now=now, version_id=version.id
            )
            log.warning("video_step_abandoned", version_id=str(version.id), kind=step.kind)
            if step.attempts >= MAX_ATTEMPTS:
                await _give_up(session, rows, Failure.WORKER_ERROR, now)
                return None
            _release(step, now)
            if await _has(session, version, StepStatus.FAILED):
                return None
        refused = await self._refusal(session, version)
        if refused is not None:
            _close(step, StepStatus.FAILED, refused, now)
            return None
        try:
            question = await calls.question(session, rows.project, version, step, self._ask)
        except SQLAlchemyError:
            raise
        except Exception as exc:  # noqa: BLE001 - what is stored makes no sense: it must not hold up the rest
            log.error("video_step_unreadable", version_id=str(version.id), error=type(exc).__name__)
            await _give_up(session, rows, Failure.WORKER_ERROR, now)
            return None
        try:
            reservation = await self._reserve(session, version, question, now)
        except BudgetBusy:
            step.run_after, step.updated_at = now + BUSY_WAIT, now
            return None
        except BudgetExceeded as exc:
            await _give_up(session, rows, _OVER_BUDGET[exc.scope], now)
            return None
        await self._begin(session, version, now)
        step.status = StepStatus.RUNNING.value
        step.attempts += 1
        step.locked_by = self._ctx.worker_id[:100]
        step.locked_until = now + self._lease
        step.lease_token = lease = uuid.uuid4()
        step.updated_at = now
        return Work(rows.project.id, version.id, step.id, lease, question, reservation)

    async def _refusal(self, session: AsyncSession, version: VideoVersion) -> Failure | None:
        # The API asked for MFA where a role needs it when the version was requested.
        actor = await current_actor(session, version.requested_by, mfa=True)
        if actor is None or not actor.can_in_business_unit(
            Permission.STOCK_VIDEOS_GENERATE, version.business_unit_id
        ):
            return Failure.REQUESTER_NOT_AUTHORIZED
        begun_with = version.provider
        if begun_with is None and version.base_version_id is not None:
            begun_with = await session.scalar(
                select(VideoVersion.provider).where(VideoVersion.id == version.base_version_id)
            )
        if begun_with not in (None, self._ctx.director.name):
            return Failure.ENGINE_CHANGED
        return None

    async def _reserve(
        self, session: AsyncSession, version: VideoVersion, question: Question, now: datetime
    ) -> Reservation:
        settings, request = self._ctx.settings, question.request
        return await reserve_video(
            session,
            version_id=version.id,
            business_unit_id=version.business_unit_id,
            requested_by=version.requested_by,
            call=request.call.value,
            model_id=request.model,
            amount=worst_case_cost_for(
                request.model,
                input_bytes=request.input_bytes,
                max_output_tokens=request.max_tokens,
                images=int(request.image is not None),
            ),
            now=now,
            version_budget=settings.video_version_budget_usd,
            daily_budget=settings.video_daily_budget_usd,
            offset_minutes=settings.agent_budget_utc_offset_minutes,
        )

    async def _begin(self, session: AsyncSession, version: VideoVersion, now: datetime) -> None:
        version.provider = self._ctx.director.name
        version.model_id = self._ask.model
        version.effort = self._ask.effort
        version.prompt_version = PROMPT_VERSION
        if version.status == VersionStatus.QUEUED:
            await move(session, version, VersionStatus.PLANNING, now)

    # ------------------------------------------------------------------ the call and what came of it
    async def _see_through(self, work: Work) -> None:
        try:
            reply = await self._ctx.director.ask(work.question.request)
            result = _read(work.question, reply)
        except DirectorError as exc:
            await self._unanswered(work, exc)
        except Exception as exc:  # noqa: BLE001 - its text may hold the question: only its type is logged
            log.error("video_step_failed", kind=work.question.request.call.value, error=type(exc).__name__)
            await self._unanswered(work, DirectorError(_BROKEN, transient=True))
        else:
            self._breaker.success()
            try:
                await self._answered(work, reply, result)
            except Exception as exc:  # noqa: BLE001 - as above
                log.error(
                    "video_answer_lost", kind=work.question.request.call.value, error=type(exc).__name__
                )
                await self._unanswered(work, DirectorError(_BROKEN, transient=isinstance(exc, _AWAY)))

    async def _answered(self, work: Work, reply: DirectorReply, result: Answer | Wrong | Failure) -> None:
        now = self._ctx.clock.now()
        async with self._session() as session:
            uow = UnitOfWork(session, self._ctx.audit)
            rows = await _held(session, work)
            await settle(
                session,
                work.reservation,
                cost=cost_of(reply.usage, price_for(reply.model_id)),
                usage=reply.usage,
                model_id=reply.model_id,
                request_id=reply.request_id,
                stop_reason=reply.stop_reason,
                outcome=_outcome(result),
                now=now,
            )
            if rows is not None and not _closed(rows, now):
                await _conclude(session, rows, work.question, result, now)
                await _stop_if_over(uow, rows, now)
            await uow.commit()

    async def _unanswered(self, work: Work, error: DirectorError) -> None:
        now = self._ctx.clock.now()
        if error.transient:
            self._breaker.failure(time.monotonic())
        async with self._session() as session:
            uow = UnitOfWork(session, self._ctx.audit)
            rows = await _held(session, work)
            await close_failed_call(
                session,
                work.reservation,
                billable=error.billable,
                request_id=error.request_id,
                outcome=error.code,
                now=now,
            )
            if rows is not None and not _closed(rows, now):
                step = rows.step
                if error.transient and step.attempts < MAX_ATTEMPTS:
                    _release(step, now)
                    step.run_after = now + timedelta(seconds=backoff_seconds(step.attempts))
                elif error.code == _BROKEN:
                    await _give_up(session, rows, Failure.WORKER_ERROR, now)
                else:
                    slow = error.transient or error.code == ANSWER_TIMEOUT
                    code = Failure.MODEL_UNAVAILABLE if slow else Failure.MODEL_ERROR
                    await _give_up(session, rows, code, now)
                await _stop_if_over(uow, rows, now)
            await uow.commit()


def _read(question: Question, reply: DirectorReply) -> Answer | Wrong | Failure:
    try:
        return question.read(reply)
    except AnswerInvalid as exc:
        return Wrong(tuple(exc.problems), _worth_showing(reply, exc.problems))
    except AnswerRefused:
        return Failure.MODEL_REFUSED


def _worth_showing(reply: DirectorReply, problems: Sequence[Problem]) -> str | None:
    """The refused answer, for the correction. One that was cut or is far too long would only be repeated."""
    text = reply.text.replace("\x00", "")
    if (
        not text
        or len(text.encode()) > MAX_RETURNED_ANSWER
        or any(one.code == ANSWER_CUT for one in problems)
    ):
        return None
    return text


def _outcome(result: Answer | Wrong | Failure) -> str:
    if isinstance(result, Failure):
        return "refused"
    return "invalid" if isinstance(result, Wrong) else "ok"


def _ready(now: datetime) -> ColumnElement[bool]:
    """A step that waits, unless its version is stopping; or one whose worker is gone."""
    sibling = aliased(VideoStep)
    stopping = exists().where(
        sibling.version_id == VideoStep.version_id, sibling.status == StepStatus.FAILED.value
    )
    return or_(
        and_(VideoStep.status == StepStatus.PENDING.value, VideoStep.run_after <= now, ~stopping),
        and_(VideoStep.status == StepStatus.RUNNING.value, VideoStep.locked_until < now),
    )


async def _next(session: AsyncSession, now: datetime) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID] | None:
    """The project, version and step that wait longest. Nothing is locked yet."""
    row = (
        await session.execute(
            select(VideoVersion.project_id, VideoVersion.id, VideoStep.id)
            .join(VideoVersion, VideoVersion.id == VideoStep.version_id)
            .where(VideoVersion.status.in_(_RUNNING_VALUES), _ready(now))
            .order_by(VideoStep.run_after, VideoStep.created_at, VideoStep.position)
            .limit(1)
        )
    ).one_or_none()
    return None if row is None else (row[0], row[1], row[2])


async def _taken(
    session: AsyncSession, found: tuple[uuid.UUID, uuid.UUID, uuid.UUID], now: datetime
) -> _Rows | None:
    """The rows, locked, if the step is still ready. One version's locks are held at a time, never two."""
    project_id, version_id, step_id = found
    project, version = await lock_version(session, project_id, version_id)
    step = await _locked(session, step_id, _ready(now))
    return None if step is None or version.status not in RUNNING else _Rows(project, version, step)


async def _locked(
    session: AsyncSession, step_id: uuid.UUID, *conditions: ColumnElement[bool]
) -> VideoStep | None:
    statement = select(VideoStep).where(VideoStep.id == step_id, *conditions)
    return (
        await session.execute(statement.with_for_update().execution_options(populate_existing=True))
    ).scalar_one_or_none()


async def _held(session: AsyncSession, work: Work) -> _Rows | None:
    """The rows of the step while this worker still holds it."""
    project, version = await lock_version(session, work.project_id, work.version_id)
    step = await _locked(session, work.step_id, VideoStep.lease_token == work.lease)
    return None if step is None else _Rows(project, version, step)


# ---------------------------------------------------------------------- what becomes of a step
def _closed(rows: _Rows, now: datetime) -> bool:
    """The version was cancelled during the call: its answer is not kept."""
    if rows.version.status in RUNNING:
        return False
    _close(rows.step, StepStatus.FAILED, VERSION_CLOSED, now)
    return True


async def _conclude(
    session: AsyncSession, rows: _Rows, question: Question, result: Answer | Wrong | Failure, now: datetime
) -> None:
    step = rows.step
    if isinstance(result, Failure):
        await _give_up(session, rows, result, now)
    elif not isinstance(result, Wrong):
        if question.last:
            _close(step, StepStatus.DONE, None, now)
        else:
            _again(step, now, None)
        await session.flush()
        await calls.keep(session, rows.project, rows.version, step, result, now)
    elif step.kind == Call.REVIEW or step.feedback is not None:
        code = _INVALID.get(Call(step.kind), Failure.SCENE_INVALID)
        await _give_up(session, rows, code, now, problems=result.problems)
    else:
        _again(step, now, result)


def _again(step: VideoStep, now: datetime, wrong: Wrong | None) -> None:
    """The step asks once more: for a correction, or for what is left."""
    _release(step, now)
    step.feedback = None if wrong is None else [asdict(problem) for problem in wrong.problems]
    step.refused_answer = None if wrong is None else wrong.answer
    step.attempts = 0


async def _give_up(
    session: AsyncSession, rows: _Rows, code: Failure, now: datetime, *, problems: Sequence[Problem] = ()
) -> None:
    """Nothing more will come of this step."""
    step = rows.step
    log.info(
        "video_step_given_up",
        version_id=str(rows.version.id),
        kind=step.kind,
        code=code.value,
        problems=list(dict.fromkeys(problem.code for problem in problems)),  # never their texts
    )
    if step.kind == Call.REVIEW or step.round > 1:
        _close(step, StepStatus.DONE, code.value, now)
        await session.flush()
        await calls.go_on_without(session, rows.version, step, now)
    else:
        _close(step, StepStatus.FAILED, code.value, now)


def _release(step: VideoStep, now: datetime) -> None:
    step.status = StepStatus.PENDING.value
    step.run_after = step.updated_at = now
    step.locked_by = step.locked_until = step.lease_token = None


def _close(step: VideoStep, status: StepStatus, code: str | None, now: datetime) -> None:
    _release(step, now)
    step.status = status.value
    step.error_code = code
    step.finished_at = now


async def _has(session: AsyncSession, version: VideoVersion, status: StepStatus) -> bool:
    return bool(
        await session.scalar(
            select(exists().where(VideoStep.version_id == version.id, VideoStep.status == status.value))
        )
    )


async def _stop_if_over(uow: UnitOfWork, rows: _Rows, now: datetime) -> None:
    """A version with a step that was given up fails as soon as no other of its steps is running."""
    session, version = uow.session, rows.version
    await session.flush()
    if version.status not in RUNNING or await _has(session, version, StepStatus.RUNNING):
        return
    code = await session.scalar(
        select(VideoStep.error_code)
        .where(VideoStep.version_id == version.id, VideoStep.status == StepStatus.FAILED.value)
        .order_by(VideoStep.finished_at)
        .limit(1)
    )
    if code is not None:
        await fail(uow, rows.project, version, Failure(code), now)

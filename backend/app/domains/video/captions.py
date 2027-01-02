"""Drafts of the words beside a finished video (docs/phase-7/DESIGN.md section 5.8).

A person asks, the agent worker makes one small call, and the draft is text on a screen: a person changes it
and asks for approval themself (``app.domains.publishing``). The call is booked on the version it is about,
inside its limit and that of the day. It is a queue of its own, because a finished version takes no steps.

An answer that cannot be used is not corrected: the person can ask again or write the text. A call that
brought no answer is tried again a few times."""

from __future__ import annotations

import time
import uuid
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from pydantic import ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.backoff import backoff_seconds
from app.core.breaker import CircuitBreaker
from app.core.clock import Clock
from app.core.config import BaseAppSettings
from app.core.errors import Conflict
from app.core.logging import get_logger
from app.core.ratelimit import RateLimiter
from app.domains.agents.budget import BudgetExceeded, Reservation, close_failed_call, settle
from app.domains.agents.guards import all_paused, current_actor
from app.domains.agents.pricing import cost_of, price_for
from app.domains.agents.runtime import WorkerContext
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.publishing.platforms import PLATFORMS, SocialPlatform
from app.domains.stock.units import visible_stock_row
from app.domains.video.budget import BudgetBusy, call_lease, reserve_request, settle_abandoned_videos
from app.domains.video.calls import brief_of
from app.domains.video.content import there
from app.domains.video.director import answers, requests
from app.domains.video.director.answers import AnswerInvalid, AnswerRefused, CaptionDraft
from app.domains.video.director.base import (
    ANSWER_TIMEOUT,
    DirectorError,
    DirectorReply,
    DirectorRequest,
)
from app.domains.video.director.factory import engine_for
from app.domains.video.guards import require_ai_on, require_same_engine, take_turn
from app.domains.video.plan import VideoPlan
from app.domains.video.status import Failure, StepStatus, VersionStatus
from app.domains.video.steps import BUSY_WAIT, MAX_ATTEMPTS, OVER_BUDGET
from app.domains.video.units import changeable_version, stock_unit_ids
from app.domains.video.versions import video_event
from app.infrastructure.db import RlsContext
from app.infrastructure.models import VideoCaption, VideoProject, VideoVersion

log = get_logger("kbt.video.captions")

CAPTION_INVALID: Final = "CAPTION_INVALID"
_OPEN: Final = (StepStatus.PENDING.value, StepStatus.RUNNING.value)
_BROKEN: Final = "worker_error"

CAPTION_FAILURE_TEXT: Final[Mapping[str, str]] = {
    CAPTION_INVALID: "Teks dari AI tidak bisa dipakai. Coba sekali lagi, atau tulis sendiri.",
    Failure.MODEL_REFUSED: "AI menolak menulis teks untuk video ini. Tulis sendiri.",
    Failure.MODEL_ERROR: "Layanan AI menolak permintaan ini karena masalah teknis. Tulis sendiri dulu.",
    Failure.MODEL_UNAVAILABLE: "Layanan AI sedang tidak bisa dihubungi. Coba lagi nanti, atau tulis sendiri.",
    Failure.VIDEO_BUDGET_EXCEEDED: "Batas biaya untuk versi video ini sudah tercapai. Tulis teksnya sendiri.",
    Failure.VIDEO_DAILY_BUDGET_EXCEEDED: "Batas biaya video untuk hari ini tercapai. Coba lagi besok, atau "
    "tulis sendiri.",
    Failure.REQUESTER_NOT_AUTHORIZED: "Orang yang meminta teks ini tidak lagi berwenang memakai AI video.",
    Failure.ENGINE_CHANGED: "Mesin AI sudah diganti sejak video ini dibuat. Tulis teksnya sendiri.",
    Failure.WORKER_ERROR: "Ada masalah di aplikasi saat menulis teks ini. Coba lagi.",
}


@dataclass(frozen=True)
class CaptionView:
    id: uuid.UUID
    version_id: uuid.UUID
    platform: str
    status: str
    caption: str | None
    hashtags: tuple[str, ...]
    error_code: str | None
    created_at: datetime

    @property
    def error(self) -> str | None:
        return None if self.error_code is None else CAPTION_FAILURE_TEXT.get(self.error_code)


def _view(row: VideoCaption) -> CaptionView:
    return CaptionView(
        id=row.id,
        version_id=row.version_id,
        platform=row.platform_key,
        status=row.status,
        caption=row.caption,
        hashtags=tuple(row.hashtags or ()),
        error_code=row.error_code,
        created_at=row.created_at,
    )


async def _latest(session: AsyncSession, version_id: uuid.UUID) -> VideoCaption | None:
    return (
        await session.execute(
            select(VideoCaption)
            .where(VideoCaption.version_id == version_id)
            .order_by(VideoCaption.created_at.desc(), VideoCaption.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


# ---------------------------------------------------------------------- asking
class CaptionService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, settings: BaseAppSettings, limiter: RateLimiter
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._settings = settings
        self._limiter = limiter

    async def request(
        self, uow: UnitOfWork, principal: Principal, version_id: uuid.UUID, platform: SocialPlatform
    ) -> CaptionView:
        """A new draft; the one that is being written, when that is the same request."""
        session = uow.session
        # The lock of the version lets the requests for it happen one at a time.
        project, version = await changeable_version(
            session, principal, version_id, authorizer=self._authorizer, action="stock.video.caption"
        )
        if version.status != VersionStatus.READY:
            raise Conflict("This version has no video yet.", code="VERSION_NOT_READY")
        await require_ai_on(session, self._settings)
        newest = await _latest(session, version.id)
        if newest is not None and newest.status in _OPEN:
            if newest.platform_key == platform.value:
                return _view(newest)
            raise Conflict("Another draft for this video is being written.", code="CAPTION_IN_PROGRESS")
        now = self._clock.now()
        await require_same_engine(session, version, now)
        await take_turn(
            self._limiter,
            principal,
            "video_captions",
            limit=self._settings.video_versions_per_user_per_hour,
        )
        row = VideoCaption(
            id=uuid.uuid4(),
            business_unit_id=version.business_unit_id,
            version_id=version.id,
            platform_key=platform.value,
            requested_by=principal.user_id,
            status=StepStatus.PENDING.value,
            attempts=0,
            run_after=now,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        await session.flush()
        uow.record(
            video_event(
                project,
                version,
                "stock.video.caption_requested",
                principal=principal,
                metadata={"caption_id": str(row.id), "platform": platform.value},
            )
        )
        return _view(row)

    async def latest(
        self, uow: UnitOfWork, principal: Principal, version_id: uuid.UUID
    ) -> CaptionView | None:
        version = await visible_stock_row(
            uow.session,
            principal,
            VideoVersion,
            version_id,
            read=Permission.STOCK_READ,
            authorizer=self._authorizer,
            action="stock.video.caption_read",
        )
        newest = await _latest(uow.session, version.id)
        return None if newest is None else _view(newest)


# ---------------------------------------------------------------------- writing
@dataclass(frozen=True)
class _Work:
    caption_id: uuid.UUID
    lease: uuid.UUID
    request: DirectorRequest
    reservation: Reservation


class CaptionWriter:
    """The queue of the agent worker (``app.domains.video.lane``)."""

    def __init__(self, ctx: WorkerContext) -> None:
        self._ctx = ctx
        self._ask = engine_for(ctx.director.name, ctx.settings)
        self._lease = call_lease(ctx.settings)
        self._breaker = CircuitBreaker(name="video_captions")
        self._units: frozenset[uuid.UUID] = frozenset()

    async def run_once(self) -> bool:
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

    async def _take(self) -> tuple[bool, _Work | None]:
        now = self._ctx.clock.now()
        async with self._session() as session:
            if await all_paused(session):
                return False, None
            row = await _next(session, now)
            if row is None:
                return False, None
            work = await self._prepare(session, row, now)
            await session.commit()
            return True, work

    async def _prepare(self, session: AsyncSession, row: VideoCaption, now: datetime) -> _Work | None:
        if row.status == StepStatus.RUNNING:  # its worker is gone
            await settle_abandoned_videos(
                session, older_than=now - self._lease, now=now, version_id=row.version_id
            )
            log.warning("video_caption_abandoned", version_id=str(row.version_id))
            if row.attempts >= MAX_ATTEMPTS:
                _fail(row, Failure.WORKER_ERROR, now)
                return None
            _release(row, now)
        version = there(await session.get(VideoVersion, row.version_id))
        # The API asked for MFA where a role needs it when the draft was requested.
        actor = await current_actor(session, row.requested_by, mfa=True)
        if actor is None or not actor.can_in_business_unit(
            Permission.STOCK_VIDEOS_GENERATE, row.business_unit_id
        ):
            _fail(row, Failure.REQUESTER_NOT_AUTHORIZED, now)
            return None
        if version.provider != self._ctx.director.name:
            _fail(row, Failure.ENGINE_CHANGED, now)
            return None
        project = there(await session.get(VideoProject, version.project_id))
        try:
            plan = VideoPlan.model_validate(version.plan)
        except ValidationError:  # what is stored makes no sense any more: it must not hold up the rest
            log.error("video_caption_unreadable", version_id=str(row.version_id))
            _fail(row, Failure.WORKER_ERROR, now)
            return None
        request = requests.caption(
            self._ask,
            brief_of(project),
            plan,
            platform=PLATFORMS[SocialPlatform(row.platform_key)].name,
        )
        try:
            reservation = await reserve_request(
                session, self._ctx.settings, version, request, requested_by=row.requested_by, now=now
            )
        except BudgetBusy:
            row.run_after, row.updated_at = now + BUSY_WAIT, now
            return None
        except BudgetExceeded as exc:
            _fail(row, OVER_BUDGET[exc.scope], now)
            return None
        row.status = StepStatus.RUNNING.value
        row.attempts += 1
        row.locked_by = self._ctx.worker_id[:100]
        row.locked_until = now + self._lease
        row.lease_token = lease = uuid.uuid4()
        row.updated_at = now
        return _Work(row.id, lease, request, reservation)

    async def _see_through(self, work: _Work) -> None:
        try:
            reply = await self._ctx.director.ask(work.request)
            result = _read(reply)
        except DirectorError as exc:
            await self._unanswered(work, exc)
        except Exception as exc:  # noqa: BLE001 - its text may hold the question: only its type is logged
            log.error("video_caption_failed", error=type(exc).__name__)
            await self._unanswered(work, DirectorError(_BROKEN, transient=True))
        else:
            self._breaker.success()
            await self._answered(work, reply, result)

    async def _answered(self, work: _Work, reply: DirectorReply, result: CaptionDraft | str) -> None:
        now = self._ctx.clock.now()
        async with self._session() as session:
            row = await _held(session, work)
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
            if row is not None:
                if isinstance(result, CaptionDraft):
                    _release(row, now, StepStatus.DONE)
                    row.caption, row.hashtags = result.caption, list(result.hashtags)
                    row.finished_at = now
                else:
                    _fail(row, result, now)
            await session.commit()

    async def _unanswered(self, work: _Work, error: DirectorError) -> None:
        now = self._ctx.clock.now()
        if error.transient:
            self._breaker.failure(time.monotonic())
        async with self._session() as session:
            row = await _held(session, work)
            await close_failed_call(
                session,
                work.reservation,
                billable=error.billable,
                request_id=error.request_id,
                outcome=error.code,
                now=now,
            )
            if row is not None:
                if error.transient and row.attempts < MAX_ATTEMPTS:
                    _release(row, now)
                    row.run_after = now + timedelta(seconds=backoff_seconds(row.attempts))
                elif error.code == _BROKEN:
                    _fail(row, Failure.WORKER_ERROR, now)
                else:
                    slow = error.transient or error.code == ANSWER_TIMEOUT
                    _fail(row, Failure.MODEL_UNAVAILABLE if slow else Failure.MODEL_ERROR, now)
            await session.commit()


def _read(reply: DirectorReply) -> CaptionDraft | str:
    """The draft, or why there is none."""
    try:
        return answers.caption(reply)
    except AnswerInvalid as exc:
        log.info("video_caption_invalid", codes=sorted({problem.code for problem in exc.problems}))
        return CAPTION_INVALID
    except AnswerRefused:
        return Failure.MODEL_REFUSED


def _outcome(result: CaptionDraft | str) -> str:
    if isinstance(result, CaptionDraft):
        return "ok"
    return "refused" if result == Failure.MODEL_REFUSED else "invalid"


async def _next(session: AsyncSession, now: datetime) -> VideoCaption | None:
    """The draft that waits longest, locked: one that waits, or one whose worker is gone."""
    return (
        await session.execute(
            select(VideoCaption)
            .where(
                or_(
                    and_(VideoCaption.status == StepStatus.PENDING.value, VideoCaption.run_after <= now),
                    and_(VideoCaption.status == StepStatus.RUNNING.value, VideoCaption.locked_until < now),
                )
            )
            .order_by(VideoCaption.run_after, VideoCaption.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
    ).scalar_one_or_none()


async def _held(session: AsyncSession, work: _Work) -> VideoCaption | None:
    """The row while this worker still holds it."""
    return (
        await session.execute(
            select(VideoCaption)
            .where(VideoCaption.id == work.caption_id, VideoCaption.lease_token == work.lease)
            .with_for_update()
        )
    ).scalar_one_or_none()


def _release(row: VideoCaption, now: datetime, status: StepStatus = StepStatus.PENDING) -> None:
    row.status = status.value
    row.locked_by = row.locked_until = row.lease_token = None
    row.updated_at = now


def _fail(row: VideoCaption, code: str, now: datetime) -> None:
    _release(row, now, StepStatus.FAILED)
    row.error_code = str(code)
    row.finished_at = now

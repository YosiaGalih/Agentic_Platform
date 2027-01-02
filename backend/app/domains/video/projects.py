"""What people ask of automatic video (docs/phase-7/DESIGN.md sections 5 to 9): a new video, a revision,
stopping and trying again, drawing a removed file again, and what they may see. The work itself is done by
the workers (``steps`` and the media worker). Making a video final is ``finals``.

* Making needs ``stock.videos.generate`` and reading ``stock.read``, both in the Stock Video unit.
* A request carries an idempotency key: repeating it returns the version it already started.
* One version of a video is made at a time, and a person starts a limited number an hour.
* The audit log holds ids, numbers and fingerprints, never the script or what should change."""

from __future__ import annotations

import builtins
import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from decimal import Decimal
from hashlib import sha256
from typing import Any, Final

from sqlalchemy import func, select, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.config import BaseAppSettings
from app.core.errors import (
    Conflict,
    FieldError,
    NotFound,
    StepUpRequired,
    ValidationFailed,
)
from app.core.pagination import decode_cursor, encode_cursor
from app.core.ratelimit import RateLimiter
from app.domains.agents.engine import current_engine
from app.domains.assets.media_urls import MediaUrlService
from app.domains.assets.uploads import IDEMPOTENCY_KEY
from app.domains.assets.views import SignedUrl
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.stock.text import TextRejected, clean_note
from app.domains.stock.units import require_stock_unit, visible_stock_row
from app.domains.video import estimate as costs
from app.domains.video import limits
from app.domains.video.budget import day_cost, version_cost
from app.domains.video.director.base import Call
from app.domains.video.director.factory import engine_for
from app.domains.video.estimate import Basis, CostEstimate
from app.domains.video.guards import require_ai_on, require_same_engine, take_turn
from app.domains.video.status import RUNNING, ProjectStatus, StepStatus, VersionStatus
from app.domains.video.units import changeable_project, changeable_version, visible_project
from app.domains.video.versions import move, new_step, require_free, touch, video_event
from app.domains.video.views import (
    SpendingLimits,
    VideoDetail,
    VideoPage,
    may_be_revised,
    video_detail,
    video_items,
)
from app.infrastructure.models import (
    VideoProject,
    VideoScene,
    VideoStep,
    VideoVersion,
    VideoVersionLimit,
)
from app.media_sandbox.scene.model import MAX_VIDEO_SECONDS, MIN_VIDEO_SECONDS

MAX_PAGE_SIZE: Final = 100
CENT: Final = Decimal("0.01")
FORMATS: Final[Mapping[str, tuple[str, ...]]] = {
    "SOCIAL": ("vertical", "square", "landscape"),
    "STOCK": ("landscape", "vertical"),  # marketplaces do not sell square clips
}


def _fingerprint(**fields: Any) -> str:
    return sha256(json.dumps(fields, default=str, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class NewVideo:
    business_unit_id: uuid.UUID
    script: str
    purpose: str
    format: str
    seconds: int | None  # None: as long as the script needs

    def fingerprint(self) -> str:
        return _fingerprint(**asdict(self))


@dataclass(frozen=True)
class NewRevision:
    base_version_id: uuid.UUID
    text: str
    scene: int | None  # None: the text says what it is about

    def fingerprint(self, project_id: uuid.UUID) -> str:
        return _fingerprint(project_id=project_id, **asdict(self))


@dataclass(frozen=True)
class VideoStarted:
    project_id: uuid.UUID
    version_id: uuid.UUID
    replayed: bool


def _clean_text(field: str, value: str, *, shortest: int, longest: int) -> str:
    """As it was written, without what nobody can see."""
    try:
        text = clean_note(value, max_length=longest) or ""
        if len(text) < shortest:
            raise TextRejected("TOO_SHORT")
    except TextRejected as exc:
        raise _refused(field, exc.code) from exc
    return text


def _usd(amount: Decimal) -> str:
    return str(amount.quantize(CENT))


def _refused(field: str, code: str) -> ValidationFailed:
    return ValidationFailed(field_errors=[FieldError(field=field, code=code)])


def _check_new(new: NewVideo) -> str:
    """The script as it is stored."""
    script = _clean_text("script", new.script, shortest=limits.MIN_SCRIPT, longest=limits.MAX_SCRIPT)
    if new.purpose not in FORMATS:
        raise _refused("purpose", "UNKNOWN_PURPOSE")
    if new.format not in FORMATS[new.purpose]:
        raise _refused("format", "FORMAT_NOT_FOR_PURPOSE")
    if new.seconds is not None and not MIN_VIDEO_SECONDS <= new.seconds <= MAX_VIDEO_SECONDS:
        raise _refused("seconds", "OUT_OF_RANGE")
    return script


class VideoService:
    def __init__(
        self,
        *,
        authorizer: Authorizer,
        clock: Clock,
        settings: BaseAppSettings,
        limiter: RateLimiter,
        media_urls: MediaUrlService,
        has_fresh_mfa: Callable[[Principal], bool],
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._settings = settings
        self._limiter = limiter
        self._media_urls = media_urls
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ asking for a video
    async def create(
        self,
        uow: UnitOfWork,
        principal: Principal,
        new: NewVideo,
        key: str,
        *,
        limit: Decimal | None = None,
    ) -> VideoStarted:
        """``limit``: what this version may cost when that should be less than the setting."""
        session = uow.session
        await self._authorizer.units_for(
            principal, Permission.STOCK_VIDEOS_GENERATE, new.business_unit_id, action="stock.video.create"
        )
        _check_key(key)
        script = _check_new(new)
        fingerprint = new.fingerprint()
        replay = await self._replay(session, principal, key, fingerprint)
        if replay is not None:
            return replay
        await require_stock_unit(session, new.business_unit_id)
        await self._check_limit(principal, new.business_unit_id, limit, action="stock.video.create")
        await self._may_start(session, principal)
        now = self._clock.now()
        project = VideoProject(
            id=uuid.uuid4(),
            business_unit_id=new.business_unit_id,
            title=None,
            script=script,
            purpose=new.purpose,
            format=new.format,
            requested_seconds=new.seconds,
            status=ProjectStatus.WORKING.value,
            created_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
        )
        version = self._new_version(project, principal, 1, key, fingerprint)
        return await self._start(
            uow,
            principal,
            project,
            version,
            Call.PLAN,
            limit=limit,
            action="stock.video.requested",
            metadata={
                "purpose": new.purpose,
                "format": new.format,
                "seconds": new.seconds,
                "script_sha256": sha256(script.encode()).hexdigest(),
            },
        )

    async def revise(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        new: NewRevision,
        key: str,
        *,
        limit: Decimal | None = None,
    ) -> VideoStarted:
        session = uow.session
        project = await changeable_project(
            session, principal, project_id, authorizer=self._authorizer, action="stock.video.revise"
        )
        _check_key(key)
        text = _clean_text("text", new.text, shortest=limits.MIN_INSTRUCTION, longest=limits.MAX_INSTRUCTION)
        fingerprint = new.fingerprint(project.id)
        replay = await self._replay(session, principal, key, fingerprint)
        if replay is not None:
            return replay
        base = await session.get(VideoVersion, new.base_version_id)
        if base is None or base.project_id != project.id:
            raise NotFound()
        if not may_be_revised(base):
            raise Conflict("Only a finished version can be revised.", code="VERSION_NOT_READY")
        await require_free(session, project)
        scenes = await session.scalar(
            select(func.count()).select_from(VideoScene).where(VideoScene.version_id == base.id)
        )
        if new.scene is not None and not 1 <= new.scene <= (scenes or 0):
            raise _refused("scene", "NOT_A_SCENE")
        await require_same_engine(session, base, self._clock.now())
        await self._check_limit(principal, project.business_unit_id, limit, action="stock.video.revise")
        await self._may_start(session, principal)
        latest = await session.scalar(
            select(func.max(VideoVersion.number)).where(VideoVersion.project_id == project.id)
        )
        version = self._new_version(project, principal, (latest or 0) + 1, key, fingerprint)
        version.base_version_id = base.id
        version.instruction = text
        version.instruction_position = new.scene
        return await self._start(
            uow,
            principal,
            project,
            version,
            Call.REVISE,
            limit=limit,
            action="stock.video.revised",
            metadata={
                "base_version": base.number,
                "scene": new.scene,
                "instruction_sha256": sha256(text.encode()).hexdigest(),
            },
        )

    def _new_version(
        self, project: VideoProject, principal: Principal, number: int, key: str, fingerprint: str
    ) -> VideoVersion:
        """The agent worker names the engine when it takes the first step."""
        now = self._clock.now()
        return VideoVersion(
            id=uuid.uuid4(),
            business_unit_id=project.business_unit_id,
            project_id=project.id,
            number=number,
            status=VersionStatus.QUEUED.value,
            round=1,
            review_positions=[],
            requested_by=principal.user_id,
            idempotency_key=key,
            request_fingerprint=fingerprint,
            created_at=now,
            updated_at=now,
            version=1,
        )

    async def _start(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project: VideoProject,
        version: VideoVersion,
        first: Call,
        *,
        limit: Decimal | None,
        action: str,
        metadata: Mapping[str, Any],
    ) -> VideoStarted:
        session, now = uow.session, self._clock.now()
        try:
            async with uow.savepoint():
                session.add(project)
                await session.flush()
                session.add(version)
                await session.flush()
                session.add(new_step(version, first.value, now))
                if limit is not None:
                    session.add(self._new_limit(version, principal, limit))
                if project.status != ProjectStatus.WORKING:
                    touch(project, ProjectStatus.WORKING, now)
                await session.flush()
        except IntegrityError:
            replay = await self._replay(
                session, principal, version.idempotency_key, version.request_fingerprint
            )
            if replay is None:
                raise
            return replay
        if limit is not None:
            metadata = {**metadata, "limit_usd": _usd(limit)}
        uow.record(video_event(project, version, action, principal=principal, metadata=metadata))
        return VideoStarted(project.id, version.id, replayed=False)

    def _new_limit(self, version: VideoVersion, principal: Principal, limit: Decimal) -> VideoVersionLimit:
        return VideoVersionLimit(
            id=uuid.uuid4(),
            business_unit_id=version.business_unit_id,
            version_id=version.id,
            limit_usd=limit,
            set_by=principal.user_id,
            created_at=self._clock.now(),
        )

    async def _check_limit(
        self, principal: Principal, unit_id: uuid.UUID, limit: Decimal | None, *, action: str
    ) -> None:
        """Up to the setting a limit is for whoever makes the video to say; more than that is the Owner's
        word, with a second factor of these minutes, and never more than all videos of a day may cost."""
        if limit is None:
            return
        if not limit.is_finite() or limit <= 0 or limit != limit.quantize(CENT):
            raise _refused("limit_usd", "OUT_OF_RANGE")
        if limit > self._settings.video_version_budget_usd:
            await self._authorizer.units_for(
                principal, Permission.STOCK_VIDEOS_RAISE_LIMIT, unit_id, action=f"{action}_above_limit"
            )
            if not self._has_fresh_mfa(principal):
                raise StepUpRequired()
        if limit > self._settings.video_daily_budget_usd:
            raise _refused("limit_usd", "ABOVE_DAILY_LIMIT")

    async def _replay(
        self, session: AsyncSession, principal: Principal, key: str, fingerprint: str
    ) -> VideoStarted | None:
        row = (
            await session.execute(
                select(VideoVersion.project_id, VideoVersion.id, VideoVersion.request_fingerprint).where(
                    VideoVersion.requested_by == principal.user_id, VideoVersion.idempotency_key == key
                )
            )
        ).one_or_none()
        if row is None:
            return None
        if row.request_fingerprint != fingerprint:
            raise Conflict(
                "This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED"
            )
        return VideoStarted(row.project_id, row.id, replayed=True)

    async def _may_start(self, session: AsyncSession, principal: Principal) -> None:
        await require_ai_on(session, self._settings)
        await self._take_turn(principal)

    async def _take_turn(self, principal: Principal) -> None:
        """One of the versions a person may have made an hour."""
        await take_turn(
            self._limiter,
            principal,
            "video_versions",
            limit=self._settings.video_versions_per_user_per_hour,
        )

    # ------------------------------------------------------------------ stopping and trying again
    async def cancel(self, uow: UnitOfWork, principal: Principal, version_id: uuid.UUID) -> uuid.UUID:
        """Always possible, also while the AI is paused. A call that is running is paid but not used. A
        version whose file was being drawn again is finished, as before."""
        project, version = await changeable_version(
            uow.session, principal, version_id, authorizer=self._authorizer, action="stock.video.cancel"
        )
        if version.status not in RUNNING:
            raise Conflict("This version is not being made any more.", code="VERSION_FINISHED")
        stage, now = version.status, self._clock.now()
        if version.files_removed_at is None:
            version.cancelled_by = principal.user_id
            await move(uow.session, version, VersionStatus.CANCELLED, now)
        else:
            await move(uow.session, version, VersionStatus.READY, now)
        touch(project, ProjectStatus.REVIEW, now)
        uow.record(
            video_event(
                project, version, "stock.video.cancelled", principal=principal, metadata={"stage": stage}
            )
        )
        return project.id

    async def retry(
        self,
        uow: UnitOfWork,
        principal: Principal,
        version_id: uuid.UUID,
        *,
        limit: Decimal | None = None,
    ) -> uuid.UUID:
        """Go on with the steps that are not done; what is done is not paid again. ``limit``: what the
        version may cost altogether from now on; None keeps what holds."""
        session, now = uow.session, self._clock.now()
        project, version = await changeable_version(
            session, principal, version_id, authorizer=self._authorizer, action="stock.video.retry"
        )
        if version.status != VersionStatus.FAILED or version.resume_status is None:
            raise Conflict("Only a version that stopped can go on.", code="VERSION_NOT_FAILED")
        await self._check_limit(principal, project.business_unit_id, limit, action="stock.video.retry")
        if limit is not None and limit <= await version_cost(session, version.id):
            raise _refused("limit_usd", "ALREADY_SPENT")
        await require_free(session, project)
        if version.resume_status != VersionStatus.DRAWING:  # else nothing is left to ask the AI
            await require_same_engine(session, version, self._clock.now())
            await require_ai_on(session, self._settings)
        stage, failure = version.resume_status, version.failure_code
        await session.execute(
            update(VideoStep)
            .where(VideoStep.version_id == version.id, VideoStep.status == StepStatus.FAILED.value)
            .values(
                status=StepStatus.PENDING.value,
                attempts=0,
                feedback=None,
                refused_answer=None,
                error_code=None,
                run_after=now,
                finished_at=None,
                updated_at=now,
            )
        )
        metadata: dict[str, Any] = {"stage": stage, "after": failure}
        if limit is not None:
            session.add(self._new_limit(version, principal, limit))
            await session.flush()  # before the version goes on
            metadata["limit_usd"] = _usd(limit)
        version.resume_status = version.failure_code = None
        await move(session, version, VersionStatus(stage), now)
        touch(project, ProjectStatus.WORKING, now)
        uow.record(
            video_event(
                project,
                version,
                "stock.video.retried",
                principal=principal,
                metadata=metadata,
            )
        )
        return project.id

    async def redraw(self, uow: UnitOfWork, principal: Principal, version_id: uuid.UUID) -> uuid.UUID:
        """Make the file of a finished version again after retention removed it: its scenes are still there,
        so the AI has nothing to do and nothing is paid."""
        session, now = uow.session, self._clock.now()
        project, version = await changeable_version(
            session, principal, version_id, authorizer=self._authorizer, action="stock.video.redraw"
        )
        if version.status != VersionStatus.READY:
            raise Conflict("Only a finished version can be drawn again.", code="VERSION_NOT_READY")
        if version.files_removed_at is None:
            raise Conflict("The file of this version is still there.", code="VERSION_HAS_FILE")
        await require_free(session, project)
        await self._take_turn(principal)
        await move(session, version, VersionStatus.DRAWING, now)
        touch(project, ProjectStatus.WORKING, now)
        uow.record(video_event(project, version, "stock.video.redraw_requested", principal=principal))
        return project.id

    # ------------------------------------------------------------------ reading
    async def get(self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID) -> VideoDetail:
        project = await visible_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action="stock.video.get"
        )
        settings = self._settings
        return await video_detail(
            uow.session,
            project,
            SpendingLimits(settings.video_version_budget_usd, settings.video_daily_budget_usd),
        )

    async def watch_url(self, uow: UnitOfWork, principal: Principal, version_id: uuid.UUID) -> SignedUrl:
        """Where the video of a version can be watched for a few minutes."""
        session, action = uow.session, "stock.video.watch"
        version = await visible_stock_row(
            session,
            principal,
            VideoVersion,
            version_id,
            read=Permission.STOCK_READ,
            authorizer=self._authorizer,
            action=action,
        )
        if version.storage_key is None:
            if version.files_removed_at is not None:
                raise Conflict("The file of this version was removed.", code="VERSION_FILE_REMOVED")
            raise Conflict("This version has no video yet.", code="VERSION_NOT_READY")
        project = await visible_project(
            session, principal, version.project_id, authorizer=self._authorizer, action=action
        )
        url = await self._media_urls.made_video_url(principal, key=version.storage_key)
        uow.record(video_event(project, version, "stock.video.watch_url_issued", principal=principal))
        return url

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: str | None,
        limit: int,
        cursor: str | None,
    ) -> VideoPage:
        """The newest first."""
        units = await self._authorizer.units_for(
            principal, Permission.STOCK_READ, business_unit_id, action="stock.video.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(VideoProject).where(VideoProject.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(VideoProject.status == status)
        if cursor:
            statement = statement.where(
                tuple_(VideoProject.created_at, VideoProject.id) < tuple_(*decode_cursor(cursor))
            )
        statement = statement.order_by(VideoProject.created_at.desc(), VideoProject.id.desc())
        projects = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = projects[:limit]
        next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(projects) > limit else None
        return VideoPage(items=await video_items(uow.session, page), next_cursor=next_cursor)

    async def estimate(
        self,
        uow: UnitOfWork,
        principal: Principal,
        business_unit_id: uuid.UUID,
        *,
        seconds: int | None,
        base: uuid.UUID | None,
    ) -> CostEstimate:
        """For a new video of ``seconds``, or for a revision of ``base``."""
        session, settings, now = uow.session, self._settings, self._clock.now()
        await self._authorizer.units_for(
            principal, Permission.STOCK_VIDEOS_GENERATE, business_unit_id, action="stock.video.estimate"
        )
        if seconds is not None and not MIN_VIDEO_SECONDS <= seconds <= MAX_VIDEO_SECONDS:
            raise _refused("seconds", "OUT_OF_RANGE")
        engine = await current_engine(session, now)
        # Without a worker to ask, the price is that of the real one: it never promises too little.
        model_id = engine_for("anthropic" if engine is None else engine.provider, settings).model
        low = high = Decimal(0)
        basis = Basis.SIMULATED
        if engine is not None and engine.simulated:
            pass
        elif base is None:
            low, high, basis = await costs.cost_of_new(session, model_id, seconds)
        else:
            low, high, basis = await costs.cost_of_revision(session, model_id)
        return CostEstimate(
            low_usd=low,
            high_usd=high,
            basis=basis,
            version_limit_usd=settings.video_version_budget_usd,
            daily_limit_usd=settings.video_daily_budget_usd,
            spent_today_usd=await day_cost(
                session, now=now, offset_minutes=settings.agent_budget_utc_offset_minutes
            ),
        )


def _check_key(key: str) -> None:
    if not IDEMPOTENCY_KEY.match(key):
        raise _refused("Idempotency-Key", "invalid")

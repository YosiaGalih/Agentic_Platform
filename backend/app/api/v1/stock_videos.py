"""Automatic video: a script becomes a video, one sentence becomes its next version (docs/phase-7/DESIGN.md
section 11). Reading needs ``stock.read``, everything that costs or changes something
``stock.videos.generate``, both in the Stock Video unit."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query, Response

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.assets import signed_url_out
from app.api.v1.schemas import SignedUrlOut, UserRef
from app.api.v1.stock_video_schemas import (
    ProjectStatusName,
    VideoCreate,
    VideoEstimateOut,
    VideoEstimateRequest,
    VideoItemOut,
    VideoLatestOut,
    VideoNoteOut,
    VideoOut,
    VideoPageOut,
    VideoRevise,
    VideoSceneOut,
    VideoVersionOut,
)
from app.domains.video.projects import NewRevision, NewVideo
from app.domains.video.views import VersionView, VideoDetail, VideoItem

router = APIRouter(prefix="/stock", tags=["stock"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]


def _version(version: VersionView) -> VideoVersionOut:
    return VideoVersionOut(
        id=version.id,
        number=version.number,
        base_number=version.base_number,
        instruction=version.instruction,
        instruction_scene=version.instruction_position,
        status=version.status,
        failure_code=version.failure_code,
        failure_message=version.failure_text,
        can_cancel=version.can_cancel,
        can_retry=version.can_retry,
        can_revise=version.can_revise,
        simulated=version.simulated,
        scenes=[
            VideoSceneOut(
                position=scene.position,
                state=scene.state.value,
                description=scene.description,
                seconds=float(scene.seconds),
                action=scene.action,
                source_position=scene.source_position,
            )
            for scene in version.scenes
        ],
        notes=[VideoNoteOut(scene=note.scene, note=note.note, code=note.code) for note in version.notes],
        review=version.review.value,
        omitted=version.omitted,
        cost_usd=version.cost_usd,
        duration_seconds=None if version.duration_seconds is None else float(version.duration_seconds),
        size_bytes=version.size_bytes,
        requested_by=UserRef(id=version.requested_by_id, display_name=version.requested_by_name),
        created_at=version.created_at,
        finished_at=version.finished_at,
    )


def video_out(detail: VideoDetail) -> VideoOut:
    return VideoOut(
        id=detail.id,
        business_unit_id=detail.business_unit_id,
        title=detail.title,
        script=detail.script,
        purpose=detail.purpose,
        format=detail.format,
        seconds=detail.seconds,
        status=detail.status,
        ai_paused=detail.ai_paused,
        created_by=UserRef(id=detail.created_by_id, display_name=detail.created_by_name),
        created_at=detail.created_at,
        updated_at=detail.updated_at,
        versions=[_version(version) for version in detail.versions],
    )


def _item(item: VideoItem) -> VideoItemOut:
    return VideoItemOut(
        id=item.id,
        business_unit_id=item.business_unit_id,
        title=item.title,
        purpose=item.purpose,
        format=item.format,
        status=item.status,
        created_by=UserRef(id=item.created_by_id, display_name=item.created_by_name),
        created_at=item.created_at,
        updated_at=item.updated_at,
        latest=VideoLatestOut(
            id=item.latest.id,
            number=item.latest.number,
            status=item.latest.status,
            failure_code=item.latest.failure_code,
        ),
    )


# ---------------------------------------------------------------------- videos
@router.get("/videos", response_model=VideoPageOut)
async def list_videos(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: ProjectStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> VideoPageOut:
    """The most recently changed first. A script is only in the detail of its video."""
    page = await services.videos.list(
        uow, principal, business_unit_id=business_unit_id, status=status, limit=limit, cursor=cursor
    )
    return VideoPageOut(items=[_item(item) for item in page.items], next_cursor=page.next_cursor)


@router.post("/videos", status_code=201, response_model=VideoOut)
async def create_video(
    body: VideoCreate,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> VideoOut:
    """Start a video; the workers make it. A retry with the same ``Idempotency-Key`` returns the same video
    (header ``Idempotent-Replayed: true``). 409: ``AGENTS_PAUSED``, ``IDEMPOTENCY_KEY_REUSED``,
    ``NOT_A_STOCK_UNIT``; 429 when a person starts too many an hour."""
    started = await services.videos.create(
        uow,
        principal,
        NewVideo(
            business_unit_id=body.business_unit_id,
            script=body.script,
            purpose=body.purpose,
            format=body.format,
            seconds=body.seconds,
        ),
        idempotency_key,
    )
    detail = await services.videos.get(uow, principal, started.project_id)
    await uow.commit()
    if started.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return video_out(detail)


@router.post("/videos/estimate", response_model=VideoEstimateOut)
async def estimate_video(
    body: VideoEstimateRequest, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> VideoEstimateOut:
    """What a new video, or a revision of ``base_version_id``, will probably cost, and what is left today."""
    cost = await services.videos.estimate(
        uow, principal, body.business_unit_id, seconds=body.seconds, base=body.base_version_id
    )
    return VideoEstimateOut(
        low_usd=cost.low_usd,
        high_usd=cost.high_usd,
        basis=cost.basis.value,
        version_limit_usd=cost.version_limit_usd,
        daily_limit_usd=cost.daily_limit_usd,
        spent_today_usd=cost.spent_today_usd,
    )


@router.get("/videos/{video_id}", response_model=VideoOut)
async def get_video(
    video_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> VideoOut:
    """A video with all its versions, how far the running one is and what each one cost."""
    return video_out(await services.videos.get(uow, principal, video_id))


@router.post("/videos/{video_id}/versions", status_code=201, response_model=VideoOut)
async def revise_video(
    video_id: uuid.UUID,
    body: VideoRevise,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> VideoOut:
    """Make the next version from one that is finished; scenes the text does not touch are copied. 409:
    ``VERSION_IN_PROGRESS``, ``VERSION_NOT_READY``, ``ENGINE_CHANGED``, ``AGENTS_PAUSED``,
    ``IDEMPOTENCY_KEY_REUSED``."""
    started = await services.videos.revise(
        uow,
        principal,
        video_id,
        NewRevision(base_version_id=body.base_version_id, text=body.text, scene=body.scene),
        idempotency_key,
    )
    detail = await services.videos.get(uow, principal, started.project_id)
    await uow.commit()
    if started.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return video_out(detail)


# ---------------------------------------------------------------------- versions
@router.post("/video-versions/{version_id}/cancel", response_model=VideoOut)
async def cancel_version(
    version_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> VideoOut:
    """Stop making a version; what it already cost stays spent. 409 ``VERSION_FINISHED``."""
    project_id = await services.videos.cancel(uow, principal, version_id)
    detail = await services.videos.get(uow, principal, project_id)
    await uow.commit()
    return video_out(detail)


@router.post("/video-versions/{version_id}/retry", response_model=VideoOut)
async def retry_version(
    version_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> VideoOut:
    """Go on where a version stopped: what is finished is not made and not paid again. 409:
    ``VERSION_NOT_FAILED``, ``VERSION_IN_PROGRESS``, ``ENGINE_CHANGED``, ``AGENTS_PAUSED``."""
    project_id = await services.videos.retry(uow, principal, version_id)
    detail = await services.videos.get(uow, principal, project_id)
    await uow.commit()
    return video_out(detail)


@router.get("/video-versions/{version_id}/media-url", response_model=SignedUrlOut)
async def version_media_url(
    version_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> SignedUrlOut:
    """A signed URL to watch a version in the page (5 minutes). 409 ``VERSION_NOT_READY``."""
    signed = await services.videos.watch_url(uow, principal, version_id)
    await uow.commit()
    return signed_url_out(signed)

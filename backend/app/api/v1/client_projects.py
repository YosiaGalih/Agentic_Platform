"""Client projects (docs/phase-4/DESIGN.md sections 5.5, 5.6, 9 and 11).

The board lists every project newest first with its derived stage; the frontend groups the cards by stage.
Reading needs ``clients.summary.read``: contacts, money and linked tasks are null or empty without
``clients.read``, ``clients.invoices.read`` and ``tasks.read``. Every command answers the whole project."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated, cast

from fastapi import APIRouter, Query, status

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.assets import signed_url_out
from app.api.v1.client_quotes import IdempotencyKey
from app.api.v1.client_schemas import (
    ClientRef,
    MilestoneCreate,
    MilestoneOut,
    MilestoneUpdate,
    OverrideGrant,
    OverrideKindName,
    OverrideListOut,
    OverrideOut,
    PreviewListOut,
    PreviewOut,
    PreviewRetry,
    PreviewStatusName,
    ProjectCancel,
    ProjectCardOut,
    ProjectClientOut,
    ProjectLifecycleName,
    ProjectMoneyOut,
    ProjectOut,
    ProjectPageOut,
    ProjectVideoOut,
    RevisionUsageOut,
    StudioProjectLink,
    StudioProjectRefOut,
    TaskRefOut,
    VersionedCommand,
    VideoRename,
)
from app.api.v1.schemas import SignedUrlOut, UserRef
from app.domains.clients.gates import OverrideKind
from app.domains.clients.overrides import OverrideView
from app.domains.clients.previews import PreviewView
from app.domains.clients.pricing import rupiah_text
from app.domains.clients.project_service import MilestoneChange, ProjectView, VideoView
from app.domains.clients.projects import ProjectLifecycle

router = APIRouter(prefix="/client-projects", tags=["clients"])


def _money(value: Decimal | None) -> str | None:
    return None if value is None else rupiah_text(value)


def _video(video: VideoView) -> ProjectVideoOut:
    return ProjectVideoOut(
        id=video.id,
        sequence=video.sequence,
        code=video.code,
        title=video.title,
        stage=video.stage.value,
        studio_project=(
            None
            if video.studio is None
            else StudioProjectRefOut(id=video.studio.id, status=video.studio.status)
        ),
        revisions=RevisionUsageOut(
            allowance=video.revisions.allowance, used=video.revisions.used, internal=video.revisions.internal
        ),
        version=video.version,
    )


def card_out(view: ProjectView) -> ProjectCardOut:
    return ProjectCardOut(
        id=view.id,
        business_unit_id=view.business_unit_id,
        code=view.code,
        title=view.title,
        client=ClientRef(id=view.client.id, display_name=view.client.display_name),
        delivery_due=view.delivery_due,
        overdue=view.overdue,
        lifecycle=cast(ProjectLifecycleName, view.lifecycle),
        stage=view.stage.value,
        dp_paid=view.dp_paid,
        outstanding=_money(view.outstanding),
        videos=[_video(video) for video in view.videos],
        video_stages=view.video_stages,
        milestones_overdue=view.milestones_overdue,
        created_at=view.created_at,
        updated_at=view.updated_at,
        version=view.version,
    )


def project_out(view: ProjectView) -> ProjectOut:
    contract_total = _money(view.contract_total)
    return ProjectOut(
        id=view.id,
        business_unit_id=view.business_unit_id,
        code=view.code,
        title=view.title,
        client=ProjectClientOut(
            id=view.client.id,
            display_name=view.client.display_name,
            contact_name=view.client.contact_name,
            phone=view.client.phone,
            email=view.client.email,
        ),
        delivery_due=view.delivery_due,
        overdue=view.overdue,
        lifecycle=cast(ProjectLifecycleName, view.lifecycle),
        stage=view.stage.value,
        contract_total=contract_total,
        money=ProjectMoneyOut(
            contract_total=contract_total,
            outstanding=_money(view.outstanding),
            dp_paid=view.dp_paid,
            all_paid=view.all_paid,
        ),
        videos=[_video(video) for video in view.videos],
        video_stages=view.video_stages,
        milestones=[
            MilestoneOut(
                id=m.id,
                title=m.title,
                due_on=m.due_on,
                done_at=m.done_at,
                overdue=m.overdue,
                version=m.version,
            )
            for m in view.milestones
        ],
        milestones_overdue=view.milestones_overdue,
        tasks=[TaskRefOut(id=t.id, title=t.title, status=t.status) for t in view.tasks],
        completed_at=view.completed_at,
        completed_by=(
            None
            if view.completed_by is None
            else UserRef(id=view.completed_by, display_name=view.completed_by_name or "")
        ),
        cancelled_at=view.cancelled_at,
        created_at=view.created_at,
        updated_at=view.updated_at,
        version=view.version,
    )


@router.get("", response_model=ProjectPageOut)
async def list_projects(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    client_id: uuid.UUID | None = None,
    lifecycle: ProjectLifecycleName | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> ProjectPageOut:
    page = await services.client_projects.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        client_id=client_id,
        lifecycle=None if lifecycle is None else ProjectLifecycle(lifecycle),
        limit=limit,
        cursor=cursor,
    )
    return ProjectPageOut(items=[card_out(view) for view in page.items], next_cursor=page.next_cursor)


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(
    project_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ProjectOut:
    return project_out(await services.client_projects.get(uow, principal, project_id))


@router.patch("/{project_id}/videos/{video_id}", response_model=ProjectOut)
async def rename_video(
    project_id: uuid.UUID,
    video_id: uuid.UUID,
    body: VideoRename,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> ProjectOut:
    view = await services.client_projects.rename_video(
        uow, principal, project_id, video_id, title=body.title, expected_version=body.expected_version
    )
    await uow.commit()
    return project_out(view)


@router.post("/{project_id}/milestones", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def add_milestone(
    project_id: uuid.UUID, body: MilestoneCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ProjectOut:
    view = await services.client_projects.add_milestone(
        uow, principal, project_id, title=body.title, due_on=body.due_on
    )
    await uow.commit()
    return project_out(view)


@router.patch("/{project_id}/milestones/{milestone_id}", response_model=ProjectOut)
async def update_milestone(
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    body: MilestoneUpdate,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> ProjectOut:
    view = await services.client_projects.update_milestone(
        uow,
        principal,
        project_id,
        milestone_id,
        MilestoneChange(title=body.title, due_on=body.due_on, done=body.done),
        expected_version=body.expected_version,
    )
    await uow.commit()
    return project_out(view)


@router.post("/{project_id}/complete", response_model=ProjectOut)
async def complete_project(
    project_id: uuid.UUID, body: VersionedCommand, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ProjectOut:
    view = await services.client_projects.complete(
        uow, principal, project_id, expected_version=body.expected_version
    )
    await uow.commit()
    return project_out(view)


@router.post("/{project_id}/cancel", response_model=ProjectOut)
async def cancel_project(
    project_id: uuid.UUID,
    body: ProjectCancel,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> ProjectOut:
    """The Owner with a recent step-up (401 ``STEP_UP_REQUIRED``); refused while a payment waits for
    verification (409 ``PAYMENT_PENDING``). Unpaid invoices become ``VOID``, partly paid ones ``CLOSED``; the
    delivery links of its videos are revoked; the down payment stays with the business and refunds go through
    ``/client-refunds``. A retry with the same key returns the cancelled project."""
    view = await services.client_cancellation.cancel(
        uow, principal, project_id, reason=body.reason, idempotency_key=idempotency_key
    )
    await uow.commit()
    return project_out(view)


@router.post("/{project_id}/tasks/{task_id}", response_model=ProjectOut)
async def link_task(
    project_id: uuid.UUID, task_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ProjectOut:
    view = await services.client_projects.link_task(uow, principal, project_id, task_id)
    await uow.commit()
    return project_out(view)


@router.delete("/{project_id}/tasks/{task_id}", response_model=ProjectOut)
async def unlink_task(
    project_id: uuid.UUID, task_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ProjectOut:
    view = await services.client_projects.unlink_task(uow, principal, project_id, task_id)
    await uow.commit()
    return project_out(view)


@router.post(
    "/{project_id}/videos/{video_id}/studio-project",
    response_model=ProjectOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_studio_project(
    project_id: uuid.UUID, video_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ProjectOut:
    """Start the video's production with a new studio project (title of the video, DRAFT brief from the
    quote). Needs ``creative.edit``, an ``OPEN`` project and a verified down payment (409 ``DP_NOT_PAID``) or
    an Owner override; a linked video is 409 ``ALREADY_LINKED``."""
    view = await services.client_videos.create_studio_project(uow, principal, project_id, video_id)
    await uow.commit()
    return project_out(view)


@router.post("/{project_id}/videos/{video_id}/link-studio-project", response_model=ProjectOut)
async def link_studio_project(
    project_id: uuid.UUID,
    video_id: uuid.UUID,
    body: StudioProjectLink,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> ProjectOut:
    """Link an existing studio project of the unit to the video, under the same gate as a new one."""
    view = await services.client_videos.link_studio_project(
        uow, principal, project_id, video_id, body.creative_project_id
    )
    await uow.commit()
    return project_out(view)


def override_out(view: OverrideView) -> OverrideOut:
    return OverrideOut(
        id=view.id,
        client_project_id=view.client_project_id,
        video_id=view.video_id,
        kind=cast(OverrideKindName, view.kind),
        reason=view.reason,
        granted_by=UserRef(id=view.granted_by_id, display_name=view.granted_by_name),
        granted_at=view.granted_at,
        consumed_at=view.consumed_at,
    )


@router.get("/{project_id}/overrides", response_model=OverrideListOut)
async def list_overrides(
    project_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> OverrideListOut:
    """The project's Owner overrides, newest first, used up or not."""
    overrides = await services.client_overrides.list(uow, principal, project_id)
    return OverrideListOut(items=[override_out(view) for view in overrides])


@router.post("/{project_id}/overrides", response_model=OverrideOut, status_code=status.HTTP_201_CREATED)
async def grant_override(
    project_id: uuid.UUID,
    body: OverrideGrant,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> OverrideOut:
    """An Owner override of one gate for one video of an ``OPEN`` project (``clients.overrides.grant`` and a
    step-up). A retry with the same ``Idempotency-Key`` returns the same override."""
    view = await services.client_overrides.grant(
        uow,
        principal,
        project_id,
        kind=OverrideKind(body.kind),
        video_id=body.video_id,
        reason=body.reason,
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return override_out(view)


# ---------------------------------------------------------------------- previews
def preview_out(view: PreviewView) -> PreviewOut:
    return PreviewOut(
        id=view.id,
        video_id=view.video_id,
        asset_version_id=view.asset_version_id,
        version_number=view.version_number,
        status=cast(PreviewStatusName, view.status),
        error_code=view.error_code,
        size_bytes=view.size_bytes,
        requested_by=(
            None
            if view.requested_by_id is None
            else UserRef(id=view.requested_by_id, display_name=view.requested_by_name or "")
        ),
        created_at=view.created_at,
        updated_at=view.updated_at,
    )


@router.get("/{project_id}/videos/{video_id}/previews", response_model=PreviewListOut)
async def list_previews(
    project_id: uuid.UUID, video_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PreviewListOut:
    """The video's watermarked previews, newest first (``clients.summary.read``)."""
    previews = await services.client_previews.list(uow, principal, project_id, video_id)
    return PreviewListOut(items=[preview_out(view) for view in previews])


@router.post(
    "/{project_id}/videos/{video_id}/previews/retry",
    response_model=PreviewOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_preview(
    project_id: uuid.UUID,
    video_id: uuid.UUID,
    body: PreviewRetry,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> PreviewOut:
    """Ask again for the preview of a rendered version of the linked studio project (``creative.edit``); the
    media worker makes it. A version whose preview is QUEUED or READY is 409 ``PREVIEW_EXISTS``."""
    view = await services.client_previews.retry(uow, principal, project_id, video_id, body.asset_version_id)
    await uow.commit()
    return preview_out(view)


@router.post(
    "/{project_id}/videos/{video_id}/previews/{preview_id}/download-url", response_model=SignedUrlOut
)
async def preview_download_url(
    project_id: uuid.UUID,
    video_id: uuid.UUID,
    preview_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> SignedUrlOut:
    """A 5-minute URL that saves a READY preview as ``<video code>-PREVIEW-v<n>.mp4``
    (``clients.previews.download``; no payment needed). Audited; counts against the hourly URL quota."""
    signed = await services.client_previews.download_url(uow, principal, project_id, video_id, preview_id)
    await uow.commit()
    return signed_url_out(signed)

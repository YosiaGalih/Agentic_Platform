"""The gates between client money and studio work (docs/phase-4/DESIGN.md sections 5.5, 5.6, 5.9 and 5.10).

* Production: a studio project is linked to a client video only while the client project is ``OPEN`` and its
  down payment is verified (or 0 %); an unused ``START_PRODUCTION_BEFORE_DP`` override of the video opens it
  once (``require_production``).
* Revisions: a ``REQUEST_CHANGES`` decision or a reopening of a linked studio project says whether the client
  asked for it (``client_requested``). Client rounds beyond the video's allowance are refused 409
  ``REVISION_ALLOWANCE_EXCEEDED`` unless an unused ``REVISION_BEYOND_ALLOWANCE`` override covers the round
  (``check_revision``). An unlinked studio project stores no label: its rounds never count.
* Final file (``require_final_file``): a delivery link of a studio project in the Client Services unit needs a
  link to a client video (409 ``CLIENT_PROJECT_REQUIRED``) and everything paid (409 ``PAYMENT_REQUIRED``); so
  does a full-resolution download of a linked one. A cancelled client project gives neither, to anyone (409
  ``PROJECT_NOT_OPEN``). The global Owner may download before payment; an unused ``DELIVER_BEFORE_PAYMENT``
  override opens one link (used up) and downloads (not used up). Every full-resolution download before
  payment is audited ``client.full_resolution.downloaded``. A ``COMPLETED`` project passes like an ``OPEN``
  one: completing it needs everything paid, and a client who lost the file can be sent a new link.
* Redeem (``redeem_refusals``): the public redeem checks the final-file gate again, except for links of
  unlinked studio projects (made before Phase 4) and links made with an override; a cancelled project
  refuses every link.

An override row is locked (``FOR UPDATE``) before it is used up, so two requests never use one override.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, FieldError, ValidationFailed
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.money import money_state, money_states
from app.domains.clients.projects import PROJECT_RESOURCE_TYPE, ProjectLifecycle
from app.domains.clients.units import CLIENT_UNIT_CODE
from app.domains.clients.videos import revision_usage
from app.domains.identity.policy import RoleCode
from app.domains.identity.principal import Principal
from app.infrastructure.models import (
    BusinessUnit,
    ClientOverride,
    ClientProject,
    ClientProjectVideo,
    CreativeProject,
    DeliveryLink,
)


class OverrideKind(StrEnum):
    START_PRODUCTION_BEFORE_DP = "START_PRODUCTION_BEFORE_DP"
    REVISION_BEYOND_ALLOWANCE = "REVISION_BEYOND_ALLOWANCE"
    DELIVER_BEFORE_PAYMENT = "DELIVER_BEFORE_PAYMENT"


class FinalFilePurpose(StrEnum):
    LINK = "LINK"
    DOWNLOAD = "DOWNLOAD"


@dataclass(frozen=True, slots=True)
class LinkedVideo:
    video: ClientProjectVideo
    project: ClientProject


@dataclass(frozen=True, slots=True)
class RevisionRound:
    """What a revision round stores (``client_requested``) and the override it used, if any."""

    client_requested: bool | None
    override: ClientOverride | None


def project_not_open() -> Conflict:
    return Conflict("The client project is closed.", code="PROJECT_NOT_OPEN")


def payment_required() -> Conflict:
    return Conflict(
        "The client project is not fully paid: the final file waits for every invoice.",
        code="PAYMENT_REQUIRED",
    )


async def video_for_studio_project(
    session: AsyncSession, creative_project_id: uuid.UUID
) -> LinkedVideo | None:
    """The client video a studio project is linked to, with its client project."""
    row = (
        await session.execute(
            select(ClientProjectVideo, ClientProject)
            .join(ClientProject, ClientProject.id == ClientProjectVideo.client_project_id)
            .where(ClientProjectVideo.creative_project_id == creative_project_id)
        )
    ).one_or_none()
    return None if row is None else LinkedVideo(video=row[0], project=row[1])


async def open_override(
    session: AsyncSession, video_id: uuid.UUID, kind: OverrideKind, *, lock: bool = True
) -> ClientOverride | None:
    """The oldest unused override of ``kind`` for the video, locked unless ``lock`` is false."""
    statement = (
        select(ClientOverride)
        .where(
            ClientOverride.client_video_id == video_id,
            ClientOverride.kind == kind.value,
            ClientOverride.consumed_at.is_(None),
        )
        .order_by(ClientOverride.granted_at, ClientOverride.id)
        .limit(1)
    )
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return (await session.execute(statement)).scalar_one_or_none()


async def require_production(
    session: AsyncSession, video: ClientProjectVideo, project: ClientProject, *, now: datetime
) -> ClientOverride | None:
    """Refuse to start the video's production until the down payment is verified; an unused
    ``START_PRODUCTION_BEFORE_DP`` override is used up instead and returned."""
    if project.lifecycle != ProjectLifecycle.OPEN.value:
        raise project_not_open()
    if (await money_state(session, project.id)).dp_paid:
        return None
    override = await open_override(session, video.id, OverrideKind.START_PRODUCTION_BEFORE_DP)
    if override is None:
        raise Conflict(
            "The down payment is not verified yet: production starts once it is paid.", code="DP_NOT_PAID"
        )
    override.consumed_at = now
    return override


async def check_revision(
    session: AsyncSession, creative_project: CreativeProject, *, client_requested: bool | None, now: datetime
) -> RevisionRound:
    """Check a new revision round (``REQUEST_CHANGES`` or a reopening) of the studio project against its
    client video's allowance. Call it with the studio project locked."""
    linked = await video_for_studio_project(session, creative_project.id)
    if linked is None:
        return RevisionRound(client_requested=None, override=None)
    if client_requested is None:
        raise ValidationFailed(field_errors=[FieldError(field="client_requested", code="required")])
    if not client_requested:
        return RevisionRound(client_requested=False, override=None)
    usage = await revision_usage(session, linked.video.id)
    if usage.used + 1 <= usage.allowance:
        return RevisionRound(client_requested=True, override=None)
    override = await open_override(session, linked.video.id, OverrideKind.REVISION_BEYOND_ALLOWANCE)
    if override is None:
        raise Conflict(
            f"The client has used {usage.used} of {usage.allowance} revision rounds of this video. "
            "An additional quote adds rounds.",
            code="REVISION_ALLOWANCE_EXCEEDED",
        )
    override.consumed_at = now
    return RevisionRound(client_requested=True, override=override)


async def require_final_file(
    uow: UnitOfWork,
    principal: Principal,
    creative_project: CreativeProject,
    *,
    purpose: FinalFilePurpose,
    now: datetime,
) -> ClientOverride | None:
    """Refuse a delivery link (``LINK``) or a full-resolution download (``DOWNLOAD``) of the studio
    project's output until its client project is paid. Returns the ``DELIVER_BEFORE_PAYMENT`` override a
    link uses up."""
    session = uow.session
    unit_code = await session.scalar(
        select(BusinessUnit.code).where(BusinessUnit.id == creative_project.business_unit_id)
    )
    if unit_code != CLIENT_UNIT_CODE:
        return None
    linked = await video_for_studio_project(session, creative_project.id)
    if linked is None:
        if purpose is FinalFilePurpose.LINK:
            raise Conflict(
                "A studio project of the Client Services unit is delivered through its client video: link it "
                "to one first.",
                code="CLIENT_PROJECT_REQUIRED",
            )
        return None
    if linked.project.lifecycle == ProjectLifecycle.CANCELLED.value:
        raise project_not_open()
    if (await money_state(session, linked.project.id)).all_paid:
        return None
    is_owner = principal.holds_global_role(RoleCode.OWNER)
    if purpose is FinalFilePurpose.DOWNLOAD:
        override = (
            None
            if is_owner
            else await open_override(
                session, linked.video.id, OverrideKind.DELIVER_BEFORE_PAYMENT, lock=False
            )
        )
        if not is_owner and override is None:
            raise payment_required()
        uow.record(_downloaded(principal, linked, creative_project, override))
        return None
    override = await open_override(session, linked.video.id, OverrideKind.DELIVER_BEFORE_PAYMENT)
    if override is None:
        raise payment_required()
    override.consumed_at = now
    return override


async def redeem_refusals(session: AsyncSession, links: Sequence[DeliveryLink]) -> set[uuid.UUID]:
    """The links among ``links`` whose redeem the final-file gate refuses now. Two queries for any number."""
    if not links:
        return set()
    rows = (
        await session.execute(
            select(ClientProjectVideo.creative_project_id, ClientProject.id, ClientProject.lifecycle)
            .join(ClientProject, ClientProject.id == ClientProjectVideo.client_project_id)
            .where(ClientProjectVideo.creative_project_id.in_({link.project_id for link in links}))
        )
    ).all()
    clients = {studio_id: (project_id, lifecycle) for studio_id, project_id, lifecycle in rows}
    money = await money_states(session, {project_id for project_id, _ in clients.values()})
    refused: set[uuid.UUID] = set()
    for link in links:
        client = clients.get(link.project_id)
        if client is None:
            continue  # an unlinked studio project's links keep working
        project_id, lifecycle = client
        if lifecycle == ProjectLifecycle.CANCELLED.value:
            refused.add(link.id)
        elif link.client_override_id is not None:
            continue
        else:
            state = money.get(project_id)
            if state is None or not state.all_paid:
                refused.add(link.id)
    return refused


def _downloaded(
    principal: Principal,
    linked: LinkedVideo,
    creative_project: CreativeProject,
    override: ClientOverride | None,
) -> AuditEvent:
    return AuditEvent(
        action="client.full_resolution.downloaded",
        resource_type=PROJECT_RESOURCE_TYPE,
        resource_id=str(linked.project.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=linked.project.business_unit_id,
        metadata={
            "video_id": str(linked.video.id),
            "creative_project_id": str(creative_project.id),
            "override_id": None if override is None else str(override.id),
        },
    )


__all__ = [
    "FinalFilePurpose",
    "LinkedVideo",
    "OverrideKind",
    "RevisionRound",
    "check_revision",
    "open_override",
    "payment_required",
    "project_not_open",
    "redeem_refusals",
    "require_final_file",
    "require_production",
    "video_for_studio_project",
]

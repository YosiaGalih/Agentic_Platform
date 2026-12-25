"""The gates between client money and studio work (docs/phase-4/DESIGN.md sections 5.5, 5.6, 5.9 and 5.10).

* Production: a studio project is linked to a client video only while the client project is ``OPEN`` and its
  down payment is verified (or 0 %); an unused ``START_PRODUCTION_BEFORE_DP`` override of the video opens it
  once (``require_production``).
* Revisions: a ``REQUEST_CHANGES`` decision or a reopening of a linked studio project says whether the client
  asked for it (``client_requested``). Client rounds beyond the video's allowance are refused 409
  ``REVISION_ALLOWANCE_EXCEEDED`` unless an unused ``REVISION_BEYOND_ALLOWANCE`` override covers the round
  (``check_revision``). An unlinked studio project stores no label: its rounds never count.
* Final file (``require_final_file``): a delivery link or a full-resolution download of a studio project in
  the Client Services unit needs a link to a client video (409 ``CLIENT_PROJECT_REQUIRED``) and everything
  paid (409 ``PAYMENT_REQUIRED``). A cancelled client project gives neither, to anyone (409
  ``PROJECT_NOT_OPEN``). The global Owner may download before payment (or without a client video); an unused
  ``DELIVER_BEFORE_PAYMENT`` override opens one link (used up) and downloads (not used up). Every
  full-resolution download before payment is audited ``client.full_resolution.downloaded``. A ``COMPLETED``
  project passes like an ``OPEN`` one: completing it needs everything paid, and a client who lost the file
  can be sent a new link.
* Redeem (``redeem_refusals``): the public redeem checks the final-file gate again, except for links of
  unlinked studio projects (made before Phase 4) and links made with an override; a cancelled project
  refuses every link (``PROJECT_CANCELLED``, which the link list shows staff apart from ``PAYMENT_REQUIRED``).
* A cancelled project takes no client-requested revision round (409 ``PROJECT_NOT_OPEN``); internal rounds
  are still recorded.

An override row is locked (``FOR UPDATE``) before it is used up, so two requests never use one override.
Every refused gate is audited ``client.gate.denied`` in its own transaction, because the refused request
rolls back (DESIGN section 13); a missing ``client_requested`` label is a validation error, not a refusal.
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


class Gate(StrEnum):
    PRODUCTION = "PRODUCTION"
    REVISION = "REVISION"
    FINAL_FILE = "FINAL_FILE"


class RedeemRefusal(StrEnum):
    """Why the final-file gate refuses a link's redeem (``redeem_refusals``); delivery/links.py shows staff
    the same value as the link's ``LinkBlock``."""

    PAYMENT_REQUIRED = "PAYMENT_REQUIRED"
    PROJECT_CANCELLED = "PROJECT_CANCELLED"


GATE_DENIED_ACTION = "client.gate.denied"
_STUDIO_RESOURCE_TYPE = "creative_project"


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


async def _refused(
    uow: UnitOfWork,
    principal: Principal,
    error: Conflict,
    *,
    gate: Gate,
    business_unit_id: uuid.UUID,
    project: ClientProject | None,
    video: ClientProjectVideo | None,
    creative_project: CreativeProject | None,
    purpose: FinalFilePurpose | None = None,
) -> Conflict:
    """Audit a refused gate in its own transaction and return ``error`` for the caller to raise. The event
    names the client project (or the studio project when there is none) and holds ids only."""
    await uow.record_independent(
        AuditEvent(
            action=GATE_DENIED_ACTION,
            resource_type=PROJECT_RESOURCE_TYPE if project is not None else _STUDIO_RESOURCE_TYPE,
            resource_id=str(project.id if project is not None else _require(creative_project).id),
            outcome=Outcome.DENIED,
            actor_type=ActorType.USER,
            actor_user_id=principal.user_id,
            actor_session_id=principal.session.id,
            business_unit_id=business_unit_id,
            reason_code=error.code,
            metadata={
                "gate": gate.value,
                "purpose": None if purpose is None else purpose.value,
                "video_id": None if video is None else str(video.id),
                "creative_project_id": None if creative_project is None else str(creative_project.id),
            },
        )
    )
    return error


def _require(creative_project: CreativeProject | None) -> CreativeProject:
    if creative_project is None:  # pragma: no cover - every caller names one of the two projects
        raise RuntimeError("a refused gate names a client project or a studio project")
    return creative_project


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
    uow: UnitOfWork,
    principal: Principal,
    video: ClientProjectVideo,
    project: ClientProject,
    *,
    now: datetime,
) -> ClientOverride | None:
    """Refuse to start the video's production until the down payment is verified; an unused
    ``START_PRODUCTION_BEFORE_DP`` override is used up instead and returned."""
    session = uow.session

    async def refused(error: Conflict) -> Conflict:
        return await _refused(
            uow,
            principal,
            error,
            gate=Gate.PRODUCTION,
            business_unit_id=project.business_unit_id,
            project=project,
            video=video,
            creative_project=None,
        )

    if project.lifecycle != ProjectLifecycle.OPEN.value:
        raise await refused(project_not_open())
    if (await money_state(session, project.id)).dp_paid:
        return None
    override = await open_override(session, video.id, OverrideKind.START_PRODUCTION_BEFORE_DP)
    if override is None:
        raise await refused(
            Conflict(
                "The down payment is not verified yet: production starts once it is paid.", code="DP_NOT_PAID"
            )
        )
    override.consumed_at = now
    return override


async def check_revision(
    uow: UnitOfWork,
    principal: Principal,
    creative_project: CreativeProject,
    *,
    client_requested: bool | None,
    now: datetime,
) -> RevisionRound:
    """Check a new revision round (``REQUEST_CHANGES`` or a reopening) of the studio project against its
    client video's allowance. Call it with the studio project locked."""
    session = uow.session
    linked = await video_for_studio_project(session, creative_project.id)
    if linked is None:
        return RevisionRound(client_requested=None, override=None)
    if client_requested is None:
        raise ValidationFailed(field_errors=[FieldError(field="client_requested", code="required")])
    if not client_requested:
        return RevisionRound(client_requested=False, override=None)
    if linked.project.lifecycle == ProjectLifecycle.CANCELLED.value:
        # The client cancelled: no round is theirs any more (an internal round is still recorded above).
        raise await _refused(
            uow,
            principal,
            project_not_open(),
            gate=Gate.REVISION,
            business_unit_id=linked.project.business_unit_id,
            project=linked.project,
            video=linked.video,
            creative_project=creative_project,
        )
    usage = await revision_usage(session, linked.video.id)
    if usage.used + 1 <= usage.allowance:
        return RevisionRound(client_requested=True, override=None)
    override = await open_override(session, linked.video.id, OverrideKind.REVISION_BEYOND_ALLOWANCE)
    if override is None:
        raise await _refused(
            uow,
            principal,
            Conflict(
                f"The client has used {usage.used} of {usage.allowance} revision rounds of this video. "
                "An additional quote adds rounds.",
                code="REVISION_ALLOWANCE_EXCEEDED",
            ),
            gate=Gate.REVISION,
            business_unit_id=linked.project.business_unit_id,
            project=linked.project,
            video=linked.video,
            creative_project=creative_project,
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
    is_owner = principal.holds_global_role(RoleCode.OWNER)

    async def refused(error: Conflict) -> Conflict:
        return await _refused(
            uow,
            principal,
            error,
            gate=Gate.FINAL_FILE,
            business_unit_id=creative_project.business_unit_id,
            project=None if linked is None else linked.project,
            video=None if linked is None else linked.video,
            creative_project=creative_project,
            purpose=purpose,
        )

    if linked is None:
        # Its output is a client's final file as well (DESIGN section 18 #17-18): only the Owner downloads it.
        if purpose is FinalFilePurpose.DOWNLOAD and is_owner:
            uow.record(_downloaded(principal, None, creative_project, None))
            return None
        raise await refused(
            Conflict(
                "A studio project of the Client Services unit is delivered through its client video: link it "
                "to one first.",
                code="CLIENT_PROJECT_REQUIRED",
            )
        )
    if linked.project.lifecycle == ProjectLifecycle.CANCELLED.value:
        raise await refused(project_not_open())
    if (await money_state(session, linked.project.id)).all_paid:
        return None
    if purpose is FinalFilePurpose.DOWNLOAD:
        override = (
            None
            if is_owner
            else await open_override(
                session, linked.video.id, OverrideKind.DELIVER_BEFORE_PAYMENT, lock=False
            )
        )
        if not is_owner and override is None:
            raise await refused(payment_required())
        uow.record(_downloaded(principal, linked, creative_project, override))
        return None
    override = await open_override(session, linked.video.id, OverrideKind.DELIVER_BEFORE_PAYMENT)
    if override is None:
        raise await refused(payment_required())
    override.consumed_at = now
    return override


async def redeem_refusals(
    session: AsyncSession, links: Sequence[DeliveryLink]
) -> dict[uuid.UUID, RedeemRefusal]:
    """The links among ``links`` whose redeem the final-file gate refuses now, and why. Two queries for any
    number."""
    if not links:
        return {}
    rows = (
        await session.execute(
            select(ClientProjectVideo.creative_project_id, ClientProject.id, ClientProject.lifecycle)
            .join(ClientProject, ClientProject.id == ClientProjectVideo.client_project_id)
            .where(ClientProjectVideo.creative_project_id.in_({link.project_id for link in links}))
        )
    ).all()
    clients = {studio_id: (project_id, lifecycle) for studio_id, project_id, lifecycle in rows}
    money = await money_states(session, {project_id for project_id, _ in clients.values()})
    refused: dict[uuid.UUID, RedeemRefusal] = {}
    for link in links:
        client = clients.get(link.project_id)
        if client is None:
            continue  # an unlinked studio project's links keep working
        project_id, lifecycle = client
        if lifecycle == ProjectLifecycle.CANCELLED.value:
            refused[link.id] = RedeemRefusal.PROJECT_CANCELLED
        elif link.client_override_id is not None:
            continue
        else:
            state = money.get(project_id)
            if state is None or not state.all_paid:
                refused[link.id] = RedeemRefusal.PAYMENT_REQUIRED
    return refused


def _downloaded(
    principal: Principal,
    linked: LinkedVideo | None,
    creative_project: CreativeProject,
    override: ClientOverride | None,
) -> AuditEvent:
    """The Owner's (or an override holder's) full-resolution download before payment; it names the studio
    project when no client video is linked."""
    return AuditEvent(
        action="client.full_resolution.downloaded",
        resource_type=_STUDIO_RESOURCE_TYPE if linked is None else PROJECT_RESOURCE_TYPE,
        resource_id=str(creative_project.id if linked is None else linked.project.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=creative_project.business_unit_id,
        metadata={
            "video_id": None if linked is None else str(linked.video.id),
            "creative_project_id": str(creative_project.id),
            "override_id": None if override is None else str(override.id),
        },
    )


__all__ = [
    "GATE_DENIED_ACTION",
    "FinalFilePurpose",
    "Gate",
    "LinkedVideo",
    "OverrideKind",
    "RedeemRefusal",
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

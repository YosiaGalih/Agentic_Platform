"""Delivery links of a creative project (docs/phase-2/DESIGN.md section 5.4).

A link stays in the database once made; whether it can still be redeemed follows from its row and the time.
``active_link`` is that rule, written once, and ``link_state`` names it for one link: Task 12 counts the
links approving a version would revoke, and Tasks 14 and 15 revoke them, cap them at 10 per project, list
them and redeem them with the same rule.

A link is delivered only while every input of its version has rights ``CONFIRMED`` (``input_rights``): checked
when the link is made and again at every redeem. An input whose asset cannot be read counts as unconfirmed,
and so does a version without inputs (fail closed).

An ACTIVE link can still be refused by what the redeem checks beyond the link (``LinkBlock``, in the redeem's
order): staff see it in the list (``blocked_links``), so they do not hand out a link no client can use.

Approving a version revokes the project's active links to every other version (``SUPERSEDED``), in the
approval's transaction and after its lock of the project row (lock order: the project, then its links), one
``delivery.link.revoked`` event per link. Metadata names the reason and ids, never the link's secret.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.gates import redeem_refusals
from app.domains.identity.principal import Principal
from app.infrastructure.models import Asset, AssetVersion, CreativeProject, DeliveryLink, VersionInput

MAX_ACTIVE_LINKS = 10  # per project
DEFAULT_EXPIRES_IN_HOURS = 72
MAX_EXPIRES_IN_HOURS = 720  # 30 days; the table's CHECK holds the same bound
DEFAULT_MAX_DOWNLOADS = 5
MAX_DOWNLOADS = 20  # the table's CHECK holds the same bound
LABEL_MAX_LENGTH = 80
MAX_FAILED_ATTEMPTS = 10  # wrong secrets before a link locks for good
CONFIRMED = "CONFIRMED"


class RevokeReason(StrEnum):
    MANUAL = "MANUAL"  # someone holding deliveries.manage revoked it (Task 15)
    SUPERSEDED = "SUPERSEDED"  # another version of the project was approved
    PROJECT_CANCELLED = (
        "PROJECT_CANCELLED"  # its client project was cancelled (Phase 4, clients/cancellation.py)
    )


class LinkState(StrEnum):
    """Why a link can or cannot be redeemed, the first that applies in this order."""

    REVOKED = "REVOKED"
    LOCKED = "LOCKED"  # too many wrong secrets
    USED_UP = "USED_UP"
    EXPIRED = "EXPIRED"
    ACTIVE = "ACTIVE"


class LinkBlock(StrEnum):
    """What refuses an ACTIVE link's redeem beyond the link, the first that applies in the redeem's order."""

    VERSION_NOT_APPROVED = "VERSION_NOT_APPROVED"  # the project approves another version, or none
    FILE_NOT_READY = "FILE_NOT_READY"  # the version has no clean file
    RIGHTS_NOT_CONFIRMED = "RIGHTS_NOT_CONFIRMED"  # an input's rights are not CONFIRMED now
    PAYMENT_REQUIRED = "PAYMENT_REQUIRED"  # its client project is not paid (Phase 4, clients/gates.py)
    PROJECT_CANCELLED = "PROJECT_CANCELLED"  # its client project was cancelled (Phase 4, clients/gates.py)


READY_SCAN_STATUS = "CLEAN"


@dataclass(frozen=True, slots=True)
class InputRights:
    confirmed: int
    total: int

    @property
    def all_confirmed(self) -> bool:
        return self.total > 0 and self.confirmed == self.total


def active_link(now: datetime) -> ColumnElement[bool]:
    """A link that can still be redeemed at ``now``: not revoked, not locked, not expired, downloads left."""
    return and_(
        DeliveryLink.revoked_at.is_(None),
        DeliveryLink.locked_at.is_(None),
        DeliveryLink.expires_at > now,
        DeliveryLink.download_count < DeliveryLink.max_downloads,
    )


def link_state(link: DeliveryLink, now: datetime) -> LinkState:
    """``active_link`` for one link, naming what stops it."""
    if link.revoked_at is not None:
        return LinkState.REVOKED
    if link.locked_at is not None:
        return LinkState.LOCKED
    if link.download_count >= link.max_downloads:
        return LinkState.USED_UP
    if link.expires_at <= now:
        return LinkState.EXPIRED
    return LinkState.ACTIVE


async def input_rights(session: AsyncSession, version_id: uuid.UUID) -> InputRights:
    """How many of the version's inputs have rights ``CONFIRMED`` now, of how many. Every input recorded for
    the version counts; one whose asset this session cannot read is not confirmed."""
    return (await versions_input_rights(session, [version_id]))[version_id]


async def versions_input_rights(
    session: AsyncSession, version_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, InputRights]:
    """``input_rights`` of each version, in one query; a version without inputs has none confirmed of 0."""
    rows = await session.execute(
        select(
            VersionInput.output_version_id,
            func.count(VersionInput.input_version_id),
            func.count(Asset.id).filter(Asset.rights_status == CONFIRMED),
        )
        .select_from(VersionInput)
        .outerjoin(Asset, Asset.id == VersionInput.input_asset_id)
        .where(VersionInput.output_version_id.in_(set(version_ids)))
        .group_by(VersionInput.output_version_id)
    )
    found = {
        version_id: InputRights(confirmed=int(confirmed), total=int(total))
        for version_id, total, confirmed in rows
    }
    return {
        version_id: found.get(version_id, InputRights(confirmed=0, total=0)) for version_id in version_ids
    }


async def blocked_links(
    session: AsyncSession, links: Sequence[DeliveryLink], now: datetime
) -> dict[uuid.UUID, LinkBlock]:
    """What refuses each ACTIVE link's redeem beyond the link (``LinkBlock``), as the redeem checks it now; a
    link left out has nothing in its way, or is not active (its state says why). Five queries for any
    number of links."""
    active = [link for link in links if link_state(link, now) is LinkState.ACTIVE]
    if not active:
        return {}
    approved = dict(
        (
            await session.execute(
                select(CreativeProject.id, CreativeProject.approved_version_id).where(
                    CreativeProject.id.in_({link.project_id for link in active})
                )
            )
        ).all()
    )
    version_ids = {link.version_id for link in active}
    ready = {
        version_id
        for version_id, scan_status, storage_key in await session.execute(
            select(AssetVersion.id, AssetVersion.scan_status, AssetVersion.storage_key).where(
                AssetVersion.id.in_(version_ids)
            )
        )
        if scan_status == READY_SCAN_STATUS and storage_key is not None
    }
    rights = await versions_input_rights(session, version_ids)
    refusals = await redeem_refusals(session, active)
    blocked: dict[uuid.UUID, LinkBlock] = {}
    for link in active:
        if approved.get(link.project_id) != link.version_id:
            blocked[link.id] = LinkBlock.VERSION_NOT_APPROVED
        elif link.version_id not in ready:
            blocked[link.id] = LinkBlock.FILE_NOT_READY
        elif not rights[link.version_id].all_confirmed:
            blocked[link.id] = LinkBlock.RIGHTS_NOT_CONFIRMED
        elif link.id in refusals:
            blocked[link.id] = LinkBlock(refusals[link.id].value)
    return blocked


async def links_to_supersede(
    session: AsyncSession, project_id: uuid.UUID, version_id: uuid.UUID, now: datetime
) -> int:
    """How many of the project's active links lead to another version than ``version_id``: the links that
    approving ``version_id`` revokes (``SUPERSEDED``), as the approval dialog announces them."""
    count = await session.scalar(
        select(func.count())
        .select_from(DeliveryLink)
        .where(DeliveryLink.project_id == project_id, DeliveryLink.version_id != version_id, active_link(now))
    )
    return int(count or 0)


async def revoke_superseded(
    uow: UnitOfWork,
    principal: Principal,
    project_id: uuid.UUID,
    approved_version_id: uuid.UUID,
    now: datetime,
) -> int:
    """Revoke the project's links that are active at ``now`` and lead to another version than
    ``approved_version_id``; returns how many. The caller holds the project row's lock. ``FOR UPDATE`` waits
    for a redeem of one of these links to finish and then reads the link again, so a link used up meanwhile
    is no longer active and is left as it is."""
    links = (
        (
            await uow.session.execute(
                select(DeliveryLink)
                .where(
                    DeliveryLink.project_id == project_id,
                    DeliveryLink.version_id != approved_version_id,
                    active_link(now),
                )
                .order_by(DeliveryLink.created_at, DeliveryLink.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    for link in links:
        link.revoked_at = now
        link.revoked_by = principal.user_id
        link.revoke_reason = RevokeReason.SUPERSEDED.value
        link.version += 1
        uow.record(
            link_event(
                principal,
                link,
                "delivery.link.revoked",
                {
                    "reason": RevokeReason.SUPERSEDED.value,
                    "project_id": str(link.project_id),
                    "version_id": str(link.version_id),
                    "approved_version_id": str(approved_version_id),
                },
            )
        )
    if links:
        await uow.session.flush()
    return len(links)


def link_event(principal: Principal, link: DeliveryLink, action: str, metadata: dict[str, Any]) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type="delivery_link",
        resource_id=str(link.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=link.business_unit_id,
        metadata=metadata,
    )


__all__ = [
    "DEFAULT_EXPIRES_IN_HOURS",
    "DEFAULT_MAX_DOWNLOADS",
    "LABEL_MAX_LENGTH",
    "MAX_ACTIVE_LINKS",
    "MAX_DOWNLOADS",
    "MAX_EXPIRES_IN_HOURS",
    "MAX_FAILED_ATTEMPTS",
    "InputRights",
    "LinkState",
    "RevokeReason",
    "active_link",
    "input_rights",
    "link_event",
    "link_state",
    "links_to_supersede",
    "revoke_superseded",
]

"""Delivery links of a creative project (docs/phase-2/DESIGN.md section 5.4).

A link stays in the database once made; whether it can still be redeemed follows from its row and the time.
``active_link`` is that rule, written once: Task 12 counts the links approving a version would revoke, and
Tasks 14 and 15 revoke them, cap them at 10 per project and redeem them with the same predicate.

Approving a version revokes the project's active links to every other version (``SUPERSEDED``), in the
approval's transaction and after its lock of the project row (lock order: the project, then its links), one
``delivery.link.revoked`` event per link. Metadata names the reason and ids, never the link's secret.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.principal import Principal
from app.infrastructure.models import DeliveryLink


class RevokeReason(StrEnum):
    MANUAL = "MANUAL"  # someone holding deliveries.manage revoked it (Task 15)
    SUPERSEDED = "SUPERSEDED"  # another version of the project was approved


def active_link(now: datetime) -> ColumnElement[bool]:
    """A link that can still be redeemed at ``now``: not revoked, not locked, not expired, downloads left."""
    return and_(
        DeliveryLink.revoked_at.is_(None),
        DeliveryLink.locked_at.is_(None),
        DeliveryLink.expires_at > now,
        DeliveryLink.download_count < DeliveryLink.max_downloads,
    )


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


__all__ = ["RevokeReason", "active_link", "link_event", "links_to_supersede", "revoke_superseded"]

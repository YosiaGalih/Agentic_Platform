"""In-app notifications (approval requests and decisions, finished runs, processed uploads, finished renders).

Rows are visible only to their recipient within the recipient's business units (RLS). Link paths are
internal routes built here, never taken from model output.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import NotFound
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.principal import Principal
from app.infrastructure.models import Notification

LINK_PATH = re.compile(r"\A/[A-Za-z0-9_-][A-Za-z0-9/_-]*\Z")
MAX_PAGE_SIZE = 100


class NotificationKind(StrEnum):
    APPROVAL_REQUESTED = "APPROVAL_REQUESTED"
    APPROVAL_DECIDED = "APPROVAL_DECIDED"
    RUN_COMPLETED = "RUN_COMPLETED"
    RUN_FAILED = "RUN_FAILED"
    # Phase 2: the media worker tells the uploader how the upload ended (docs/phase-2/DESIGN.md s5.1).
    ASSET_READY = "ASSET_READY"
    ASSET_REJECTED = "ASSET_REJECTED"
    ASSET_QUARANTINED = "ASSET_QUARANTINED"
    # The media worker tells whoever requested a render how it ended (docs/phase-2/DESIGN.md s5.2).
    RENDER_SUCCEEDED = "RENDER_SUCCEEDED"
    RENDER_FAILED = "RENDER_FAILED"
    # The scheduler tells people what an automation did or why it stopped (docs/phase-6/DESIGN.md s5.4).
    AUTOMATION_RESULT = "AUTOMATION_RESULT"
    AUTOMATION_SUSPENDED = "AUTOMATION_SUSPENDED"
    INSIGHTS_DAILY = "INSIGHTS_DAILY"
    BUDGET_WARNING = "BUDGET_WARNING"
    # The workers tell whoever asked for a video how it ended (docs/phase-7/DESIGN.md s5).
    VIDEO_READY = "VIDEO_READY"
    VIDEO_FAILED = "VIDEO_FAILED"
    # Who may approve is asked, who asked is answered (docs/phase-7/DESIGN.md s5.8).
    PUBLICATION_UPDATE = "PUBLICATION_UPDATE"
    # The same for a document of the Knowledge Base (docs/phase-9/DESIGN.md s6).
    KNOWLEDGE_UPDATE = "KNOWLEDGE_UPDATE"
    # The scheduler warns the Owner about the system itself (docs/phase-10/DESIGN.md s5).
    SYSTEM_HEALTH = "SYSTEM_HEALTH"


def run_link(run_id: uuid.UUID) -> str:
    return f"/agents/runs/{run_id}"


def asset_link(asset_id: uuid.UUID) -> str:
    return f"/assets/{asset_id}"


def approval_link(approval_id: uuid.UUID) -> str:
    return f"/approvals/{approval_id}"


def project_link(project_id: uuid.UUID) -> str:
    return f"/studio/{project_id}"


def _clip(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


async def notify(
    session: AsyncSession,
    *,
    business_unit_id: uuid.UUID,
    recipients: Iterable[uuid.UUID],
    kind: NotificationKind,
    title: str,
    body: str | None,
    link_path: str,
    now: datetime,
    run_id: uuid.UUID | None = None,
    approval_id: uuid.UUID | None = None,
) -> int:
    if not LINK_PATH.match(link_path):
        raise ValueError("notification link must be an internal path")
    rows = [
        {
            "id": uuid.uuid4(),
            "business_unit_id": business_unit_id,
            "recipient_user_id": recipient,
            "kind": kind.value,
            "title": _clip(title, 200),
            "body": _clip(body, 500) if body else None,
            "link_path": link_path,
            "run_id": run_id,
            "approval_id": approval_id,
            "created_at": now,
            "read_at": None,
        }
        for recipient in sorted(set(recipients), key=str)
    ]
    if rows:
        # No RETURNING: the inserting worker or decider is usually not the recipient (SELECT policy).
        await session.execute(insert(Notification), rows)
    return len(rows)


# ---------------------------------------------------------------------- API
@dataclass(frozen=True)
class NotificationView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    kind: str
    title: str
    body: str | None
    link_path: str
    run_id: uuid.UUID | None
    approval_id: uuid.UUID | None
    created_at: datetime
    read_at: datetime | None


@dataclass(frozen=True)
class NotificationPage:
    items: list[NotificationView]
    next_cursor: str | None
    unread_count: int


def _view(row: Notification) -> NotificationView:
    return NotificationView(
        id=row.id,
        business_unit_id=row.business_unit_id,
        kind=row.kind,
        title=row.title,
        body=row.body,
        link_path=row.link_path,
        run_id=row.run_id,
        approval_id=row.approval_id,
        created_at=row.created_at,
        read_at=row.read_at,
    )


class NotificationService:
    """Every query is filtered on the caller as recipient, in addition to the RLS policies."""

    def __init__(self, *, clock: Clock) -> None:
        self._clock = clock

    async def unread_count(self, uow: UnitOfWork, principal: Principal) -> int:
        value = (
            await uow.session.execute(
                select(func.count())
                .select_from(Notification)
                .where(Notification.recipient_user_id == principal.user_id, Notification.read_at.is_(None))
            )
        ).scalar_one()
        return int(value)

    async def list(
        self, uow: UnitOfWork, principal: Principal, *, unread_only: bool, limit: int, cursor: str | None
    ) -> NotificationPage:
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        stmt = select(Notification).where(Notification.recipient_user_id == principal.user_id)
        if unread_only:
            stmt = stmt.where(Notification.read_at.is_(None))
        if cursor:
            created_at, notification_id = decode_cursor(cursor)
            stmt = stmt.where(
                (Notification.created_at < created_at)
                | ((Notification.created_at == created_at) & (Notification.id < notification_id))
            )
        stmt = stmt.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit + 1)
        rows = (await uow.session.execute(stmt)).scalars().all()
        items = [_view(row) for row in rows[:limit]]
        next_cursor = (
            encode_cursor(items[-1].created_at, items[-1].id) if len(rows) > limit and items else None
        )
        return NotificationPage(
            items=items, next_cursor=next_cursor, unread_count=await self.unread_count(uow, principal)
        )

    async def mark_read(
        self, uow: UnitOfWork, principal: Principal, notification_id: uuid.UUID
    ) -> NotificationView:
        row = (
            await uow.session.execute(
                select(Notification).where(
                    Notification.id == notification_id, Notification.recipient_user_id == principal.user_id
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFound()
        if row.read_at is None:
            row.read_at = self._clock.now()
            await uow.session.flush()
        return _view(row)

    async def mark_all_read(self, uow: UnitOfWork, principal: Principal) -> int:
        result = await uow.session.execute(
            update(Notification)
            .where(Notification.recipient_user_id == principal.user_id, Notification.read_at.is_(None))
            .values(read_at=self._clock.now())
            .execution_options(synchronize_session=False)
        )
        return int(getattr(result, "rowcount", 0) or 0)

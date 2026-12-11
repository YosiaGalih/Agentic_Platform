"""The caller's own in-app notifications (approval requests, decisions, finished runs)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import MarkedCount, NotificationOut, NotificationPageOut, NotificationSummaryOut
from app.domains.agents.notifications import NotificationView

router = APIRouter(prefix="/notifications", tags=["notifications"])


def _out(view: NotificationView) -> NotificationOut:
    return NotificationOut(**vars(view))


@router.get("", response_model=NotificationPageOut)
async def list_notifications(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    unread_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> NotificationPageOut:
    page = await services.notifications.list(
        uow, principal, unread_only=unread_only, limit=limit, cursor=cursor
    )
    return NotificationPageOut(
        items=[_out(n) for n in page.items], next_cursor=page.next_cursor, unread_count=page.unread_count
    )


@router.get("/summary", response_model=NotificationSummaryOut)
async def summary(principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> NotificationSummaryOut:
    return NotificationSummaryOut(
        unread_count=await services.notifications.unread_count(uow, principal),
        pending_approvals=await services.approvals.pending_decidable_count(uow, principal),
    )


@router.post("/read-all", response_model=MarkedCount)
async def mark_all_read(principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> MarkedCount:
    marked = await services.notifications.mark_all_read(uow, principal)
    await uow.commit()
    return MarkedCount(marked=marked)


@router.post("/{notification_id}/read", response_model=NotificationOut)
async def mark_read(
    notification_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> NotificationOut:
    view = await services.notifications.mark_read(uow, principal, notification_id)
    await uow.commit()
    return _out(view)

"""Delivery links of a creative project's approved version (docs/phase-2/DESIGN.md section 5.4): made, listed
and revoked by staff, and redeemed by whoever holds one (the only public route here)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.creative_projects import project_out
from app.api.v1.schemas import (
    DeliveryCreatedOut,
    DeliveryIn,
    DeliveryLinkOut,
    DeliveryLinkPageOut,
    RedeemIn,
    RedeemOut,
    UserRef,
)
from app.domains.delivery.service import LinkView

router = APIRouter(tags=["deliveries"])

PROJECT_DELIVERIES = "/creative-projects/{project_id}/deliveries"


def link_out(link: LinkView) -> DeliveryLinkOut:
    return DeliveryLinkOut(
        id=link.id,
        project_id=link.project_id,
        version_id=link.version_id,
        version_number=link.version_number,
        label=link.label,
        state=link.state,  # a LinkState value
        blocked_reason=link.blocked_reason,  # a LinkBlock value
        expires_at=link.expires_at,
        max_downloads=link.max_downloads,
        download_count=link.download_count,
        failed_attempts=link.failed_attempts,
        locked_at=link.locked_at,
        revoked_at=link.revoked_at,
        revoke_reason=link.revoke_reason,  # a RevokeReason value (database CHECK)
        revoked_by=(
            UserRef(id=link.revoked_by_id, display_name=link.revoked_by_name or "")
            if link.revoked_by_id is not None
            else None
        ),
        last_redeemed_at=link.last_redeemed_at,
        created_by=UserRef(id=link.created_by_id, display_name=link.created_by_name),
        created_at=link.created_at,
    )


@router.post(PROJECT_DELIVERIES, status_code=201, response_model=DeliveryCreatedOut)
async def create_delivery(
    project_id: uuid.UUID,
    body: DeliveryIn,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> DeliveryCreatedOut:
    """Make a link to the approved version (``deliveries.manage`` and a fresh MFA step-up). The response holds
    the link's URL with its secret, this once; only the secret's hash is kept."""
    created = await services.deliveries.create(
        uow,
        principal,
        project_id,
        expires_in_hours=body.expires_in_hours,
        max_downloads=body.max_downloads,
        label=body.label,
    )
    await uow.commit()
    return DeliveryCreatedOut(
        link=link_out(created.link), url=created.url, project=project_out(created.project)
    )


@router.get(PROJECT_DELIVERIES, response_model=DeliveryLinkPageOut)
async def list_deliveries(
    project_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> DeliveryLinkPageOut:
    """The project's delivery links, newest first, without their secrets (``creative.read``)."""
    page = await services.deliveries.list(uow, principal, project_id, limit=limit, cursor=cursor)
    return DeliveryLinkPageOut(items=[link_out(link) for link in page.items], next_cursor=page.next_cursor)


@router.delete(PROJECT_DELIVERIES + "/{link_id}", response_model=DeliveryLinkOut)
async def revoke_delivery(
    project_id: uuid.UUID,
    link_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> DeliveryLinkOut:
    """Revoke a link at once and for good (``deliveries.manage``; no step-up). Revoking it again changes
    nothing."""
    link = await services.deliveries.revoke(uow, principal, project_id, link_id)
    await uow.commit()
    return link_out(link)


@router.post("/deliveries/{link_id}/redeem", response_model=RedeemOut)
async def redeem_delivery(
    link_id: uuid.UUID, body: RedeemIn, request: Request, services: ServicesDep
) -> RedeemOut:
    """Public (no session): the page ``/d/<id>`` trades the link's secret for a signed URL that saves the
    approved version. The link, the version and the rights of its inputs are checked again now. Every
    refusal is the same 404 ``DELIVERY_UNAVAILABLE``. Limits per address and per link answer 429, and 503
    without Redis."""
    redeemed = await services.delivery_redeem.redeem(
        link_id, body.secret, client_ip=request.client.host if request.client else None
    )
    return RedeemOut(
        url=redeemed.url.url,
        filename=redeemed.filename,
        expires_at=redeemed.url.expires_at,
        expires_in_seconds=redeemed.url.expires_in_seconds,
    )

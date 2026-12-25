"""Marketplaces of a Stock Video unit: which ones it offers clips to (docs/phase-3/DESIGN.md sections 6, 9
and 11)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import UserRef
from app.api.v1.stock_schemas import PlatformKeyName, StockPlatformListOut, StockPlatformOut, StockPlatformSet
from app.domains.stock.platforms import PlatformView
from app.domains.stock.rules.base import PlatformKey

router = APIRouter(prefix="/stock/platforms", tags=["stock"])


def platform_out(view: PlatformView) -> StockPlatformOut:
    return StockPlatformOut(
        platform_key=view.key.value,
        enabled=view.enabled,
        enableable=view.enableable,
        rule_set_version=view.rule_set_version,
        verified_at=view.verified_at,
        stale=view.stale,
        updated_by=(
            None
            if view.updated_by_id is None
            else UserRef(id=view.updated_by_id, display_name=view.updated_by_name or "")
        ),
        updated_at=view.updated_at,
    )


@router.get("", response_model=StockPlatformListOut)
async def list_platforms(
    business_unit_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockPlatformListOut:
    views = await services.stock_platforms.list(uow, principal, business_unit_id)
    return StockPlatformListOut(items=[platform_out(view) for view in views])


@router.put("/{platform_key}", response_model=StockPlatformOut)
async def set_platform(
    platform_key: PlatformKeyName,
    body: StockPlatformSet,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> StockPlatformOut:
    """Enable or disable a marketplace for the unit (Owner, Administrator).

    409: ``PLATFORM_RULES_UNVERIFIED``, ``NOT_A_STOCK_UNIT``."""
    view = await services.stock_platforms.set_enabled(
        uow, principal, body.business_unit_id, PlatformKey(platform_key), enabled=body.enabled
    )
    await uow.commit()
    return platform_out(view)

"""The health of the system itself (docs/phase-10/DESIGN.md section 5), for the Owner and the
Administrator (``system.health.read`` over the whole company). It names no host, path, person or job: what
stands here is what to look at and what to do."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import ServicesDep, UowDep, require_global
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.system.checks import CheckKey, Group, Level

router = APIRouter(prefix="/system", tags=["system"])

ReaderDep = Annotated[Principal, Depends(require_global(Permission.SYSTEM_HEALTH_READ))]


class SystemCheckOut(BaseModel):
    key: CheckKey
    group: Group
    title: str
    level: Level
    summary: str
    action: str | None = Field(description="What to do about it. Null when nothing needs to be done.")
    follows: bool = Field(description="Only in trouble because of another one; not counted by itself.")


class SystemHealthOut(BaseModel):
    checked_at: datetime
    level: Level = Field(description="The worst of the checks. What is not installed is no trouble.")
    checks: list[SystemCheckOut]


@router.get("/health", response_model=SystemHealthOut)
async def system_health(principal: ReaderDep, services: ServicesDep, uow: UowDep) -> SystemHealthOut:
    return SystemHealthOut.model_validate(await services.system_health.now(uow), from_attributes=True)

"""The services of others and how this office works with them (docs/phase-9/DESIGN.md section 7).

For those who look after the office as a whole (``agent_usage.read`` over every unit). It says which are
connected, simulated, done by hand or unknown, and never an address, an account or a key: there is nothing
here to connect with."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import ServicesDep, UowDep, require_global
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.integrations.registry import IntegrationKey, State

router = APIRouter(tags=["integrations"])

ReaderDep = Annotated[Principal, Depends(require_global(Permission.AGENT_USAGE_READ))]


class IntegrationOut(BaseModel):
    key: IntegrationKey
    state: State = Field(description="MANUAL: people do it and record it; nothing leaves the application.")
    model_id: str | None = Field(description="The model that answers, when the AI is connected.")
    last_answer_at: datetime | None = Field(description="When the connected AI last answered a call.")


class IntegrationList(BaseModel):
    items: list[IntegrationOut]


@router.get("/integrations", response_model=IntegrationList)
async def list_integrations(principal: ReaderDep, services: ServicesDep, uow: UowDep) -> IntegrationList:
    return IntegrationList.model_validate(
        {"items": await services.integrations.all(uow)}, from_attributes=True
    )

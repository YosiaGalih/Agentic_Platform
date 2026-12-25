"""Drafts the agent wrote for a client (docs/phase-4/DESIGN.md section 10).

An intake draft or a message draft is text for a person to check, fill and send by hand: nothing here sends
anything. ``fill`` puts in the placeholders the caller may see (amounts come from the backend's own records,
never from the model) and leaves the rest as they are."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import RequestModel
from app.domains.clients.drafts import Subject

router = APIRouter(prefix="/client-drafts", tags=["clients"])


class ClientDraftOut(BaseModel):
    id: uuid.UUID
    kind: str = Field(description="INTAKE or MESSAGE.")
    message_kind: str | None = Field(description="For a MESSAGE: QUOTE_COVER, INVOICE_REMINDER, ...")
    content: dict[str, Any] = Field(description="Untrusted model text: render as text, never as HTML.")
    created_by_run_id: uuid.UUID
    created_at: datetime


class ClientDraftListOut(BaseModel):
    items: list[ClientDraftOut]


class FillIn(RequestModel):
    quote_id: uuid.UUID | None = Field(default=None, description="A quote of the draft's client.")
    invoice_id: uuid.UUID | None = Field(default=None, description="An invoice of the draft's project.")
    video_id: uuid.UUID | None = Field(default=None, description="A video of the draft's project.")


class FilledOut(BaseModel):
    text: str
    filled: list[str]
    unfilled: list[str]


@router.get("", response_model=ClientDraftListOut)
async def list_client_drafts(
    task_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ClientDraftListOut:
    """The task's drafts, newest first (at most 50)."""
    drafts = await services.client_drafts.list(uow, principal, task_id)
    return ClientDraftListOut(
        items=[
            ClientDraftOut(
                id=d.id,
                kind=d.kind,
                message_kind=d.message_kind,
                content=d.content,
                created_by_run_id=d.created_by_run_id,
                created_at=d.created_at,
            )
            for d in drafts
        ]
    )


@router.post("/{draft_id}/fill", response_model=FilledOut)
async def fill_client_draft(
    draft_id: uuid.UUID, body: FillIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> FilledOut:
    """At most one subject. Reads only: nothing is stored or sent."""
    filled = await services.client_drafts.fill(
        uow,
        principal,
        draft_id,
        Subject(quote_id=body.quote_id, invoice_id=body.invoice_id, video_id=body.video_id),
    )
    return FilledOut(text=filled.text, filled=filled.filled, unfilled=filled.unfilled)

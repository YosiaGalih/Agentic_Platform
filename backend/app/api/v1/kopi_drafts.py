"""Drafts the agent wrote for KOPI BUKA TUTUP (docs/phase-5/DESIGN.md section 10).

An HPP preview request names a product, its options, cost changes in percent and a new price; ``fill``
computes it from today's averages, prices and fees for a reader with ``kopi.costs.read``. A daily summary is
text whose figures are placeholders; ``fill`` puts in the day's report for a reader with
``kopi.reports.read``. Nothing here prices, costs, orders or stores anything."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import RequestModel
from app.domains.kopi.drafts import FilledDraft

router = APIRouter(prefix="/kopi-drafts", tags=["kopi"])


class KopiDraftOut(BaseModel):
    id: uuid.UUID
    kind: str = Field(description="HPP_PREVIEW or DAILY_SUMMARY.")
    business_date: date = Field(description="The day a summary is about; the drafting day of a preview.")
    content: dict[str, Any] = Field(description="Untrusted model output: render as text, never as HTML.")
    created_by_run_id: uuid.UUID
    created_at: datetime


class KopiDraftListOut(BaseModel):
    items: list[KopiDraftOut]


class KopiFillIn(RequestModel):
    pass


class KopiPreviewProductOut(BaseModel):
    code: str
    name: str
    kind: str = Field(description="RACIK or STOK.")


class KopiPreviewOptionOut(BaseModel):
    code: str
    name: str
    group: str


class KopiPreviewCostChangeOut(BaseModel):
    item_code: str
    item_name: str
    percent: int


class KopiPreviewChannelOut(BaseModel):
    code: str
    name: str
    fee_percent: str | None = Field(description="Today's fee, 2 decimals; null when the channel has none.")
    price_now: str | None = Field(description="Today's price with the chosen add-ons; null when unpriced.")
    price_new: str | None = Field(description="The new base price with the same add-ons, or null.")
    margin_now: str | None = Field(description="Price after the fee, less today's HPP.")
    margin_new: str | None = Field(description="New (or today's) price after the fee, less the what-if HPP.")


class KopiPreviewOut(BaseModel):
    product: KopiPreviewProductOut
    options: list[KopiPreviewOptionOut]
    cost_changes: list[KopiPreviewCostChangeOut]
    new_price: str | None
    current_hpp: str = Field(description="One unit at today's average costs, 4 decimals.")
    what_if_hpp: str = Field(description="One unit with the cost changes, 4 decimals.")
    channels: list[KopiPreviewChannelOut]
    computed_at: datetime


class KopiSummaryOut(BaseModel):
    text: str
    filled: list[str]
    unfilled: list[str]


class KopiFilledOut(BaseModel):
    kind: str
    preview: KopiPreviewOut | None
    summary: KopiSummaryOut | None


def _filled(draft: FilledDraft) -> KopiFilledOut:
    preview = draft.preview
    summary = draft.summary
    return KopiFilledOut(
        kind=draft.kind,
        preview=None
        if preview is None
        else KopiPreviewOut(
            product=KopiPreviewProductOut(
                code=preview.product_code, name=preview.product_name, kind=preview.product_kind
            ),
            options=[KopiPreviewOptionOut(code=o.code, name=o.name, group=o.group) for o in preview.options],
            cost_changes=[
                KopiPreviewCostChangeOut(item_code=c.item_code, item_name=c.item_name, percent=c.percent)
                for c in preview.cost_changes
            ],
            new_price=preview.new_price,
            current_hpp=preview.current_hpp,
            what_if_hpp=preview.what_if_hpp,
            channels=[
                KopiPreviewChannelOut(
                    code=c.code,
                    name=c.name,
                    fee_percent=c.fee_percent,
                    price_now=c.price_now,
                    price_new=c.price_new,
                    margin_now=c.margin_now,
                    margin_new=c.margin_new,
                )
                for c in preview.channels
            ],
            computed_at=preview.computed_at,
        ),
        summary=None
        if summary is None
        else KopiSummaryOut(text=summary.text, filled=summary.filled, unfilled=summary.unfilled),
    )


@router.get("", response_model=KopiDraftListOut)
async def list_kopi_drafts(
    task_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KopiDraftListOut:
    """The task's drafts the caller can fill, newest first (at most 50)."""
    drafts = await services.kopi_drafts.list(uow, principal, task_id)
    return KopiDraftListOut(
        items=[
            KopiDraftOut(
                id=d.id,
                kind=d.kind,
                business_date=d.business_date,
                content=d.content,
                created_by_run_id=d.created_by_run_id,
                created_at=d.created_at,
            )
            for d in drafts
        ]
    )


@router.post("/{draft_id}/fill", response_model=KopiFilledOut)
async def fill_kopi_draft(
    draft_id: uuid.UUID, body: KopiFillIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KopiFilledOut:
    """A preview from today's figures, or a summary from its day's report. Reads only: nothing is stored.
    409 ``DRAFT_STALE`` when the menu no longer has the preview's product, options or items."""
    return _filled(await services.kopi_drafts.fill(uow, principal, draft_id))

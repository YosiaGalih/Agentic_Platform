"""Campaigns of KOPI BUKA TUTUP and what they cost (docs/phase-8/DESIGN.md sections 4 and 9). A campaign is
seen with ``marketing.read`` or ``marketing.costs.read``; what the reader may not know is null, never zero.
Sales stand beside the costs and do not prove that the campaign brought them."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Response
from pydantic import BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.kopi_schemas import Money, PositiveMoney
from app.api.v1.marketing_posts import NumbersOut, PostRowOut, row_out
from app.api.v1.publications import user_ref
from app.api.v1.schemas import RequestModel, UserRef
from app.domains.clients.pricing import rupiah_text
from app.domains.finance.ledger import ExpenseStatus
from app.domains.finance.limits import NOTE_MAX
from app.domains.finance.views import ExpenseView
from app.domains.marketing.campaigns import (
    GOAL_MAX,
    NAME_MAX,
    CampaignDetail,
    CampaignRow,
    Phase,
)
from app.domains.marketing.costs import CostInput, CostKind

router = APIRouter(prefix="/marketing", tags=["marketing"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]
Version = Annotated[int, Field(ge=1, description="The campaign as the person read it.")]
Name = Annotated[str, Field(min_length=1, max_length=2 * NAME_MAX)]
Goal = Annotated[str, Field(min_length=1, max_length=2 * GOAL_MAX)]


# ---------------------------------------------------------------------- requests
class CampaignCreate(RequestModel):
    business_unit_id: uuid.UUID
    name: Name
    goal: Goal = Field(description="One sentence.")
    starts_on: date
    ends_on: date = Field(description="Included; at most a year after the first day.")
    promo_id: uuid.UUID | None = Field(default=None, description="A promo of a sales channel it goes with.")
    planned_cost: Money | None = None


class CampaignUpdate(RequestModel):
    """Only the fields that are sent change."""

    expected_version: Version
    name: Name | None = None
    goal: Goal | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    promo_id: uuid.UUID | None = None
    planned_cost: Money | None = None


class CampaignMove(RequestModel):
    expected_version: Version


class CostCreate(RequestModel):
    kind: CostKind
    spent_on: date = Field(description="The day in WIB it was paid; not after today.")
    amount: PositiveMoney
    note: Annotated[str, Field(max_length=2 * NOTE_MAX)] | None = None


class CostReverse(RequestModel):
    reason: Annotated[str, Field(min_length=1, max_length=1_000)]


# ---------------------------------------------------------------------- answers
class CampaignRowOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    name: str
    goal: str
    starts_on: date
    ends_on: date
    phase: Phase = Field(description="By today's date in WIB.")
    archived: bool
    post_count: int | None = Field(description="Null for who does not read marketing.")
    planned_cost: str | None = Field(
        description="Rupiah; null when none was planned, or it may not be known."
    )
    spent: str | None = Field(description="Rupiah; null for who may not know what campaigns cost.")
    waiting: str | None = Field(
        description="Rupiah above the limit that wait for the Owner, not in ``spent``; null like it."
    )
    version: int


class CampaignPageOut(BaseModel):
    items: list[CampaignRowOut]
    truncated: bool


class PromoOut(BaseModel):
    id: uuid.UUID
    channel_name: str
    promo_percent: int
    starts_on: date
    ends_on: date
    ended: bool


class CampaignPostOut(PostRowOut):
    numbers: NumbersOut | None = Field(description="Its newest reading.")


class PostsCountedOut(BaseModel):
    views: int
    likes: int
    comments: int
    shares: int
    clicks: int


class CampaignNumbersOut(NumbersOut):
    posts_online: int = Field(description="That went online, also those taken down since.")
    posts_with_numbers: int = Field(description="With at least one number.")
    posts_counted: PostsCountedOut = Field(description="How many posts each sum is of.")


class SalesOut(BaseModel):
    """What the Kopi report says about these days. No proof that the campaign brought it."""

    start: date = Field(serialization_alias="from")
    end: date = Field(serialization_alias="to", description="Not after today.")
    order_count: int
    net: str = Field(description="Rupiah.")


class CampaignOut(CampaignRowOut):
    promo: PromoOut | None
    posts: list[CampaignPostOut] | None = Field(description="Null for who does not read marketing.")
    posts_truncated: bool = Field(description="There are more posts; the sums count them all.")
    numbers: CampaignNumbersOut | None
    sales: SalesOut | None = Field(description="Null before the first day and for who reads no sales report.")
    created_by: UserRef
    updated_by: UserRef
    created_at: datetime
    updated_at: datetime


class ReversalOut(BaseModel):
    by: UserRef
    at: datetime
    reason: str


class CostOut(BaseModel):
    id: uuid.UUID
    campaign_id: uuid.UUID
    kind: Literal["IKLAN", "JASA", "BAHAN", "LAIN_LAIN"]
    spent_on: date
    amount: str = Field(description="Rupiah.")
    status: ExpenseStatus = Field(
        description="Only what is BOOKED counts; WAITING needs the Owner's decision."
    )
    approval_required: bool
    note: str | None
    recorded_by: UserRef
    recorded_at: datetime
    reversal: ReversalOut | None = Field(description="It was taken back and does not count.")


class CostListOut(BaseModel):
    items: list[CostOut]
    truncated: bool
    spent: str = Field(description="Rupiah, without what was taken back.")
    waiting: str = Field(description="Rupiah that wait for a decision, not in ``spent``.")
    planned_cost: str | None


def _rupiah(amount: Decimal | None) -> str | None:
    return None if amount is None else rupiah_text(amount)


def _row(row: CampaignRow) -> dict[str, Any]:
    campaign = row.campaign
    same = ("id", "business_unit_id", "name", "goal", "starts_on", "ends_on", "version")
    return {name: getattr(campaign, name) for name in same} | {
        "phase": row.phase,
        "archived": campaign.archived_at is not None,
        "post_count": row.post_count,
        "planned_cost": _rupiah(row.planned_cost),
        "spent": _rupiah(row.spent),
        "waiting": _rupiah(row.waiting),
    }


def _campaign(detail: CampaignDetail) -> CampaignOut:
    campaign, promo, totals, sales = detail.row.campaign, detail.promo, detail.totals, detail.sales
    return CampaignOut.model_validate(
        _row(detail.row)
        | {
            "promo": None if promo is None else PromoOut.model_validate(vars(promo)),
            "posts": None
            if detail.posts is None
            else [
                CampaignPostOut.model_validate(
                    row_out(post.row).model_dump()
                    | {"numbers": None if post.numbers is None else dict(post.numbers)}
                )
                for post in detail.posts
            ],
            "numbers": None
            if totals is None
            else CampaignNumbersOut.model_validate(
                {
                    **totals.numbers,
                    "posts_online": totals.posts_online,
                    "posts_with_numbers": totals.posts_with_numbers,
                    "posts_counted": totals.counted,
                }
            ),
            "posts_truncated": detail.posts_truncated,
            "sales": None
            if sales is None
            else SalesOut(
                start=sales.start, end=sales.end, order_count=sales.order_count, net=rupiah_text(sales.net)
            ),
            "created_by": user_ref(detail.created_by),
            "updated_by": user_ref(detail.updated_by),
            "created_at": campaign.created_at,
            "updated_at": campaign.updated_at,
        }
    )


def _cost(view: ExpenseView) -> CostOut:
    expense, back = view.expense, view.reversal
    same = ("id", "campaign_id", "kind", "spent_on", "status", "approval_required", "note", "recorded_at")
    return CostOut.model_validate(
        {name: getattr(expense, name) for name in same}
        | {
            "amount": rupiah_text(expense.amount),
            "recorded_by": user_ref(view.recorded_by),
            "reversal": None
            if back is None
            else ReversalOut(by=user_ref(back.by), at=back.at, reason=back.reason),
        }
    )


def _fields(body: CampaignCreate | CampaignUpdate, names: set[str]) -> dict[str, Any]:
    fields = {name: getattr(body, name) for name in names}
    if fields.get("planned_cost") is not None:
        fields["planned_cost"] = Decimal(fields["planned_cost"])
    return fields


# ---------------------------------------------------------------------- campaigns
@router.get("/campaigns", response_model=CampaignPageOut)
async def list_campaigns(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    archived: bool = False,
) -> CampaignPageOut:
    """The last to start first, at most 100."""
    page = await services.campaigns.list(uow, principal, business_unit_id=business_unit_id, archived=archived)
    return CampaignPageOut(
        items=[CampaignRowOut.model_validate(_row(row)) for row in page.items], truncated=page.truncated
    )


@router.post("/campaigns", response_model=CampaignOut, status_code=201)
async def create_campaign(
    body: CampaignCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> CampaignOut:
    names = set(CampaignCreate.model_fields) - {"business_unit_id"}
    detail = await services.campaigns.create(uow, principal, body.business_unit_id, _fields(body, names))
    await uow.commit()
    return _campaign(detail)


@router.get("/campaigns/{campaign_id}", response_model=CampaignOut)
async def get_campaign(
    campaign_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> CampaignOut:
    return _campaign(await services.campaigns.get(uow, principal, campaign_id))


@router.patch("/campaigns/{campaign_id}", response_model=CampaignOut)
async def update_campaign(
    campaign_id: uuid.UUID,
    body: CampaignUpdate,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> CampaignOut:
    """409 ``VERSION_CONFLICT``, ``CAMPAIGN_ARCHIVED``."""
    detail = await services.campaigns.update(
        uow,
        principal,
        campaign_id,
        expected_version=body.expected_version,
        changes=_fields(body, body.model_fields_set - {"expected_version"}),
    )
    await uow.commit()
    return _campaign(detail)


@router.post("/campaigns/{campaign_id}/archive", response_model=CampaignOut)
async def archive_campaign(
    campaign_id: uuid.UUID, body: CampaignMove, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> CampaignOut:
    """Put away, never deleted. Its posts and costs stay."""
    detail = await services.campaigns.archive(
        uow, principal, campaign_id, expected_version=body.expected_version
    )
    await uow.commit()
    return _campaign(detail)


@router.post("/campaigns/{campaign_id}/restore", response_model=CampaignOut)
async def restore_campaign(
    campaign_id: uuid.UUID, body: CampaignMove, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> CampaignOut:
    detail = await services.campaigns.restore(
        uow, principal, campaign_id, expected_version=body.expected_version
    )
    await uow.commit()
    return _campaign(detail)


# ---------------------------------------------------------------------- costs
@router.get("/campaigns/{campaign_id}/costs", response_model=CostListOut)
async def list_costs(
    campaign_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> CostListOut:
    """The last day first. What was taken back is in the list and not in the sum."""
    found = await services.campaign_costs.list(uow, principal, campaign_id)
    return CostListOut(
        items=[_cost(view) for view in found.items],
        truncated=found.truncated,
        spent=rupiah_text(found.spent),
        waiting=rupiah_text(found.waiting),
        planned_cost=_rupiah(found.planned_cost),
    )


@router.post("/campaigns/{campaign_id}/costs", response_model=CostOut, status_code=201)
async def record_cost(
    campaign_id: uuid.UUID,
    body: CostCreate,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> CostOut:
    """Says what was paid; the application pays nothing. Above Rp 2,000,000, in one piece or several, it waits
    for the Owner. 409 ``MONTH_LOCKED`` for a day in a locked month."""
    view = await services.campaign_costs.record(
        uow,
        principal,
        campaign_id,
        CostInput(body.kind, body.spent_on, Decimal(body.amount), body.note),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    if view.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return _cost(view)


@router.post("/costs/{cost_id}/withdraw", response_model=CostOut)
async def withdraw_cost(
    cost_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> CostOut:
    """Whoever wrote it, while it waits. 409 ``INVALID_EXPENSE_TRANSITION`` afterwards."""
    view = await services.campaign_costs.withdraw(uow, principal, cost_id)
    await uow.commit()
    return _cost(view)


@router.post("/costs/{cost_id}/reverse", response_model=CostOut)
async def reverse_cost(
    cost_id: uuid.UUID,
    body: CostReverse,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> CostOut:
    """Take a wrong cost back, once. It stays in the list with the reason. 409 ``COST_ALREADY_REVERSED``.
    What the Owner had to approve needs ``finance.expenses.approve`` and step-up."""
    view = await services.campaign_costs.reverse(
        uow, principal, cost_id, reason=body.reason, idempotency_key=idempotency_key
    )
    await uow.commit()
    if view.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return _cost(view)

"""How a cost is shown: who wrote it, its campaign, what happened to it, its proofs, and whether it was taken
back."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.assets.views import user_names
from app.domains.publishing.views import Person
from app.infrastructure.models import Campaign, ClientDocumentFile, Expense, ExpenseEvent, ExpenseFile


@dataclass(frozen=True)
class CampaignName:
    id: uuid.UUID
    name: str


@dataclass(frozen=True)
class Reversal:
    by: Person
    at: datetime
    reason: str
    spent_on: date
    paid_on: date | None


@dataclass(frozen=True)
class EventView:
    kind: str
    by: Person
    at: datetime
    note: str | None
    own_request: bool | None


@dataclass(frozen=True)
class ProofRow:
    id: uuid.UUID
    mime_type: str
    size_bytes: int
    scan_status: str
    added_by: Person
    added_at: datetime


@dataclass(frozen=True)
class ExpenseView:
    expense: Expense
    recorded_by: Person
    campaign: CampaignName | None
    reversal: Reversal | None
    events: Sequence[EventView]
    proofs: Sequence[ProofRow]
    replayed: bool = False


async def expense_views(
    session: AsyncSession, expenses: Sequence[Expense], *, replayed: bool = False
) -> list[ExpenseView]:
    ids = [expense.id for expense in expenses]
    backs = {
        back.reverses_id: back
        for back in await session.scalars(select(Expense).where(Expense.reverses_id.in_(ids)))
    }
    events: dict[uuid.UUID, list[ExpenseEvent]] = defaultdict(list)
    for event in await session.scalars(
        select(ExpenseEvent)
        .where(ExpenseEvent.expense_id.in_(ids))
        .order_by(ExpenseEvent.created_at, ExpenseEvent.id)
    ):
        events[event.expense_id].append(event)
    proofs: dict[uuid.UUID, list[tuple[ExpenseFile, ClientDocumentFile]]] = defaultdict(list)
    for link, file in await session.execute(
        select(ExpenseFile, ClientDocumentFile)
        .join(ClientDocumentFile, ClientDocumentFile.id == ExpenseFile.file_id)
        .where(ExpenseFile.expense_id.in_(ids))
        .order_by(ExpenseFile.added_at, ExpenseFile.file_id)
        .execution_options(populate_existing=True)
    ):
        proofs[link.expense_id].append((link, file))
    campaigns = {
        id_: CampaignName(id_, name)
        for id_, name in await session.execute(
            select(Campaign.id, Campaign.name).where(
                Campaign.id.in_({expense.campaign_id for expense in expenses if expense.campaign_id})
            )
        )
    }
    names = await user_names(
        session,
        {row.recorded_by for row in [*expenses, *backs.values()]}
        | {event.actor_id for rows in events.values() for event in rows}
        | {link.added_by for rows in proofs.values() for link, _ in rows},
    )

    def person(user_id: uuid.UUID) -> Person:
        return Person(user_id, names.get(user_id, ""))

    def reversal(back: Expense | None) -> Reversal | None:
        if back is None:
            return None
        return Reversal(
            person(back.recorded_by), back.recorded_at, back.note or "", back.spent_on, back.paid_on
        )

    return [
        ExpenseView(
            expense=expense,
            recorded_by=person(expense.recorded_by),
            campaign=None if expense.campaign_id is None else campaigns.get(expense.campaign_id),
            reversal=reversal(backs.get(expense.id)),
            events=[
                EventView(event.kind, person(event.actor_id), event.created_at, event.note, event.own_request)
                for event in events[expense.id]
            ],
            proofs=[
                ProofRow(
                    file.id,
                    file.mime_type,
                    file.size_bytes,
                    file.scan_status,
                    person(link.added_by),
                    link.added_at,
                )
                for link, file in proofs[expense.id]
            ],
            replayed=replayed,
        )
        for expense in expenses
    ]

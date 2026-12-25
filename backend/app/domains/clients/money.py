"""The money state of a client project (docs/phase-4/DESIGN.md sections 5.5, 5.7 and 5.9).

One SQL statement, never a model and never Python arithmetic over fetched rows: an invoice is paid by the
sum of its ``VERIFIED`` payments (cash received plus PPh 23 the client withheld); payments waiting for
verification, rejected or reversed count for nothing. Only ``ISSUED`` invoices are owed: a ``VOID`` invoice
was replaced and a ``CLOSED`` one belongs to a cancelled project.

* ``dp_paid``: the accepted base version asks no down payment, or its DP invoice is paid.
* ``all_paid`` (the final-file gate of section 5.9): every issued invoice is paid; the FINAL invoice is issued
  unless the final amount is 0; every accepted additional quote has a paid invoice; and ``dp_paid`` (a project
  that started production under an Owner override and never got its DP invoice is not paid by its FINAL one).
* ``outstanding``: what the issued invoices still ask for; an accepted quote that is not invoiced yet is not
  in it.

RLS decides what the caller may see: a project of another unit reads as missing (``NotFound``).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound

_MONEY_STATES = text(
    """
    WITH invoices AS (
        SELECT i.client_project_id, i.kind, i.quote_id, i.amount,
               COALESCE((SELECT sum(p.cash_amount + p.withholding_amount) FROM app.client_payments p
                         WHERE p.invoice_id = i.id AND p.status = 'VERIFIED'), 0) AS paid
        FROM app.client_invoices i
        WHERE i.client_project_id = ANY(:project_ids) AND i.state = 'ISSUED'
    )
    SELECT
        p.id,
        v.dp_amount = 0 OR EXISTS (
            SELECT 1 FROM invoices x WHERE x.client_project_id = p.id AND x.kind = 'DP' AND x.paid >= x.amount
        ) AS dp_paid,
        NOT EXISTS (
            SELECT 1 FROM invoices x WHERE x.client_project_id = p.id AND x.paid < x.amount
        ) AS invoices_paid,
        v.final_amount = 0 OR EXISTS (
            SELECT 1 FROM invoices x WHERE x.client_project_id = p.id AND x.kind = 'FINAL'
        ) AS final_issued,
        NOT EXISTS (
            SELECT 1 FROM app.client_quotes q
            WHERE q.client_project_id = p.id AND q.kind = 'ADDITIONAL' AND q.status = 'ACCEPTED'
              AND NOT EXISTS (SELECT 1 FROM invoices x WHERE x.quote_id = q.id AND x.paid >= x.amount)
        ) AS additional_paid,
        COALESCE((
            SELECT sum(greatest(x.amount - x.paid, 0)) FROM invoices x WHERE x.client_project_id = p.id
        ), 0) AS outstanding
    FROM app.client_projects p
    JOIN app.client_quotes b ON b.id = p.base_quote_id
    JOIN app.client_quote_versions v ON v.id = b.current_version_id
    WHERE p.id = ANY(:project_ids)
    """
).bindparams(bindparam("project_ids", type_=ARRAY(UUID(as_uuid=True))))


@dataclass(frozen=True, slots=True)
class MoneyState:
    dp_paid: bool
    all_paid: bool
    outstanding: Decimal


async def money_states(
    session: AsyncSession, client_project_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, MoneyState]:
    """The money state of every visible project among ``client_project_ids``, in one statement."""
    if not client_project_ids:
        return {}
    rows = await session.execute(_MONEY_STATES, {"project_ids": list(client_project_ids)})
    states: dict[uuid.UUID, MoneyState] = {}
    for row in rows:
        dp_paid = bool(row.dp_paid)
        states[row.id] = MoneyState(
            dp_paid=dp_paid,
            all_paid=dp_paid and bool(row.invoices_paid and row.final_issued and row.additional_paid),
            outstanding=Decimal(row.outstanding),
        )
    return states


async def money_state(session: AsyncSession, client_project_id: uuid.UUID) -> MoneyState:
    state = (await money_states(session, [client_project_id])).get(client_project_id)
    if state is None:
        raise NotFound()
    return state

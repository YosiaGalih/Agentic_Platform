"""Client services: overdue invoices, unanswered quotes, late milestones, missing tax slips and payments that
wait for their check. ``today`` is the Jakarta date. Of a client only the display name is read.
"""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.clients.numbering import JAKARTA
from app.domains.insights.rules import InvoiceFact, MilestoneFact, PendingPaymentFact, QuoteFact, SlipFact

# Outstanding as the receivables report has it: only VERIFIED payments count, withheld tax included.
_OVERDUE_INVOICES = text(
    """
    SELECT * FROM (
        SELECT i.id, i.number, i.client_project_id, i.due_on, c.display_name,
               i.amount - coalesce((
                   SELECT sum(p.cash_amount + p.withholding_amount) FROM app.client_payments p
                   WHERE p.invoice_id = i.id AND p.status = 'VERIFIED'
               ), 0) AS outstanding
        FROM app.client_invoices i
        JOIN app.client_projects pr ON pr.id = i.client_project_id
        JOIN app.clients c ON c.id = pr.client_id
        WHERE i.business_unit_id = :unit AND i.state = 'ISSUED' AND i.due_on < :today
    ) issued
    WHERE outstanding > 0
    ORDER BY due_on, number
    """
)

_SENT_QUOTES = text(
    """
    SELECT q.id, q.number, c.display_name, v.total, v.valid_until
    FROM app.client_quotes q
    JOIN app.client_quote_versions v ON v.id = q.current_version_id
    JOIN app.clients c ON c.id = q.client_id
    WHERE q.business_unit_id = :unit AND q.status = 'SENT'
    ORDER BY v.valid_until, q.number
    """
)

_LATE_MILESTONES = text(
    """
    SELECT m.id, m.title, m.client_project_id, p.code, m.due_on
    FROM app.client_project_milestones m
    JOIN app.client_projects p ON p.id = m.client_project_id
    WHERE m.business_unit_id = :unit AND m.done_at IS NULL AND p.lifecycle = 'OPEN' AND m.due_on < :today
    ORDER BY m.due_on, m.id
    """
)

_PAYMENTS = """
    SELECT p.id, i.number, c.display_name, p.cash_amount, p.withholding_amount, p.received_on, p.recorded_at
    FROM app.client_payments p
    JOIN app.client_invoices i ON i.id = p.invoice_id
    JOIN app.client_projects pr ON pr.id = i.client_project_id
    JOIN app.clients c ON c.id = pr.client_id
    WHERE p.business_unit_id = :unit AND
"""
_WITHOUT_SLIP = text(
    _PAYMENTS
    + " p.status = 'VERIFIED' AND p.withholding_amount > 0 AND p.withholding_ref IS NULL"
    + " ORDER BY p.received_on, p.id"
)
_UNVERIFIED = text(_PAYMENTS + " p.status = 'PENDING_VERIFICATION' ORDER BY p.recorded_at, p.id")


async def overdue_invoices(session: AsyncSession, unit: uuid.UUID, today: date) -> list[InvoiceFact]:
    return [
        InvoiceFact(
            business_unit_id=unit,
            invoice_id=row.id,
            number=row.number,
            client_name=row.display_name,
            client_project_id=row.client_project_id,
            outstanding=row.outstanding,
            due_on=row.due_on,
            today=today,
        )
        for row in await session.execute(_OVERDUE_INVOICES, {"unit": unit, "today": today})
    ]


async def sent_quotes(session: AsyncSession, unit: uuid.UUID, today: date) -> list[QuoteFact]:
    return [
        QuoteFact(
            business_unit_id=unit,
            quote_id=row.id,
            number=row.number,
            client_name=row.display_name,
            total=row.total,
            valid_until=row.valid_until,
            today=today,
        )
        for row in await session.execute(_SENT_QUOTES, {"unit": unit})
    ]


async def late_milestones(session: AsyncSession, unit: uuid.UUID, today: date) -> list[MilestoneFact]:
    return [
        MilestoneFact(
            business_unit_id=unit,
            milestone_id=row.id,
            title=row.title,
            client_project_id=row.client_project_id,
            project_code=row.code,
            due_on=row.due_on,
            today=today,
        )
        for row in await session.execute(_LATE_MILESTONES, {"unit": unit, "today": today})
    ]


async def payments_without_slip(session: AsyncSession, unit: uuid.UUID, today: date) -> list[SlipFact]:
    return [
        SlipFact(
            business_unit_id=unit,
            payment_id=row.id,
            invoice_number=row.number,
            client_name=row.display_name,
            withheld=row.withholding_amount,
            received_on=row.received_on,
            today=today,
        )
        for row in await session.execute(_WITHOUT_SLIP, {"unit": unit})
    ]


async def unverified_payments(
    session: AsyncSession, unit: uuid.UUID, today: date
) -> list[PendingPaymentFact]:
    return [
        PendingPaymentFact(
            business_unit_id=unit,
            payment_id=row.id,
            invoice_number=row.number,
            client_name=row.display_name,
            amount=row.cash_amount + row.withholding_amount,
            recorded_on=row.recorded_at.astimezone(JAKARTA).date(),
            today=today,
        )
        for row in await session.execute(_UNVERIFIED, {"unit": unit})
    ]

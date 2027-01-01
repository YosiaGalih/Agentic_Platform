"""The two kinds of people the office keeps contacts of: customers of the coffee shop and clients of the video
services. What is found here is shown to the Owner only (``privacy.manage``, checked by the service).

* ``open_work``: what has to be finished before a person can be erased. An order on its way or an unpaid
  invoice needs to know whose it is.
* ``remains``: what an erasure leaves behind, counted, so that nobody is told more than is true. Bookkeeping
  is kept because the law asks for it; a title somebody typed may still hold a name."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.agents.states import ACTIVE_RUN_STATUSES
from app.domains.kopi.customers import customer_debts
from app.infrastructure.models import Client, ClientTaskLink, KopiCustomer, Task

FOUND_MAX: Final = 20  # of each kind
PLACES_MAX: Final = 50  # of each kind
IDLE_MAX: Final = 100
_PHONE_DIGITS_MIN: Final = 4


class PersonKind(StrEnum):
    KOPI_CUSTOMER = "KOPI_CUSTOMER"
    CLIENT = "CLIENT"


@dataclass(frozen=True)
class PersonView:
    kind: PersonKind
    id: uuid.UUID
    business_unit_id: uuid.UUID
    name: str
    contact_name: str | None
    phone: str | None
    email: str | None
    archived: bool
    erased: bool


@dataclass(frozen=True)
class Counted:
    code: str
    count: int


@dataclass(frozen=True)
class Place:
    """A task where somebody may have typed the name of an erased client: the page to look at."""

    kind: str  # TASK
    id: uuid.UUID
    title: str


type PersonRow = KopiCustomer | Client


def kind_of(row: PersonRow) -> PersonKind:
    return PersonKind.CLIENT if isinstance(row, Client) else PersonKind.KOPI_CUSTOMER


def person_view(row: PersonRow) -> PersonView:
    client = row if isinstance(row, Client) else None
    return PersonView(
        kind=kind_of(row),
        id=row.id,
        business_unit_id=row.business_unit_id,
        name=row.display_name if isinstance(row, Client) else row.name,
        contact_name=None if client is None else client.contact_name,
        phone=row.phone,
        email=None if client is None else client.email,
        archived=row.status == "ARCHIVED",
        erased=row.erased_at is not None,
    )


async def load_person(
    session: AsyncSession, kind: PersonKind, person_id: uuid.UUID, *, for_update: bool = False
) -> PersonRow | None:
    """``for_update`` takes the whole row: nobody starts an order or an invoice for them meanwhile."""
    model: Any = Client if kind is PersonKind.CLIENT else KopiCustomer
    statement = select(model).where(model.id == person_id)
    if for_update:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    row: PersonRow | None = (await session.execute(statement)).scalar_one_or_none()
    return row


def _like(words: str) -> str:
    escaped = words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def phone_digits(words: str) -> str | None:
    """The digits a telephone number is compared by: ``+62 812-3456``, ``0812 3456`` and ``8123456`` are the
    same. None when the words are no number."""
    if re.search(r"[^\d\s()+.-]", words):
        return None
    digits = re.sub(r"\D", "", words)
    digits = digits.removeprefix("62") if digits.startswith("62") else digits.lstrip("0")
    return digits if len(digits) >= _PHONE_DIGITS_MIN else None


async def find_people(session: AsyncSession, words: str) -> list[PersonView]:
    """People whose name holds the words or whose number holds the digits; nobody who was erased."""
    found: list[PersonView] = []
    digits = phone_digits(words)
    for model, names in (
        (KopiCustomer, (KopiCustomer.name,)),
        (Client, (Client.display_name, Client.contact_name, Client.email)),
    ):
        table: Any = model
        matches = [column.ilike(_like(words), escape="\\") for column in names]
        if digits is not None:
            matches.append(func.regexp_replace(table.phone, r"\D", "", "g").like(f"%{digits}%"))
        rows = await session.scalars(
            select(table)
            .where(table.erased_at.is_(None), or_(*matches))
            .order_by(names[0], table.id)
            .limit(FOUND_MAX)
        )
        found += [person_view(row) for row in rows]
    return found


_IDLE = text(
    """
    SELECT c.id, last.day AS last_order_on
    FROM app.kopi_customers c
    LEFT JOIN LATERAL (
        SELECT max(o.business_date) AS day, max(o.created_at) AS at FROM app.kopi_orders o
        WHERE o.customer_id = c.id
    ) last ON true
    WHERE c.erased_at IS NULL AND coalesce(last.at, c.created_at) < :before
      AND NOT EXISTS (
          SELECT 1 FROM app.privacy_requests r
          WHERE r.kopi_customer_id = c.id AND r.kind = 'HAPUS' AND r.status = 'OPEN'
      )
    ORDER BY coalesce(last.at, c.created_at), c.id
    LIMIT :limit
    """
)


@dataclass(frozen=True)
class IdleCustomer:
    person: PersonView
    last_order_on: date | None


async def idle_customers(session: AsyncSession, before: datetime) -> list[IdleCustomer]:
    """Customers of the coffee shop without an order since ``before``, the longest first; one who never
    ordered counts from the day they were written down."""
    found = (await session.execute(_IDLE, {"before": before, "limit": IDLE_MAX})).all()
    ids = [row.id for row in found]
    customers = await session.scalars(select(KopiCustomer).where(KopiCustomer.id.in_(ids)))
    views = {row.id: person_view(row) for row in customers}
    return [IdleCustomer(views[row.id], row.last_order_on) for row in found if row.id in views]


_KOPI_OPEN = text(
    """
    SELECT
        (SELECT count(*) FROM app.kopi_orders o WHERE o.customer_id = :person
            AND o.status IN ('DRAFT', 'MENUNGGU_DISKON', 'DIKONFIRMASI')) AS "ORDERS",
        (SELECT count(*) FROM app.kopi_refunds r JOIN app.kopi_orders o ON o.id = r.order_id
            WHERE o.customer_id = :person AND r.status IN ('REQUESTED', 'APPROVED')) AS "REFUNDS"
    """
)
_CLIENT_OPEN = text(
    """
    WITH projects AS (SELECT p.id, p.lifecycle FROM app.client_projects p WHERE p.client_id = :person),
    invoices AS (
        SELECT i.id, i.state, i.amount, COALESCE((
            SELECT sum(p.cash_amount + p.withholding_amount) FROM app.client_payments p
            WHERE p.invoice_id = i.id AND p.status = 'VERIFIED'), 0) AS paid
        FROM app.client_invoices i WHERE i.client_project_id IN (SELECT id FROM projects)
    )
    SELECT
        (SELECT count(*) FROM app.client_quotes q WHERE q.client_id = :person
            AND q.status IN ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'SENT')) AS "QUOTES",
        (SELECT count(*) FROM projects WHERE lifecycle = 'OPEN') AS "PROJECTS",
        (SELECT count(*) FROM invoices WHERE state = 'ISSUED' AND paid < amount) AS "INVOICES",
        (SELECT count(*) FROM app.client_payments p WHERE p.invoice_id IN (SELECT id FROM invoices)
            AND p.status = 'PENDING_VERIFICATION') AS "PAYMENTS",
        (SELECT count(*) FROM app.client_refunds r WHERE r.client_project_id IN (SELECT id FROM projects)
            AND r.status IN ('REQUESTED', 'APPROVED')) AS "REFUNDS",
        (SELECT count(*) FROM app.agent_runs r WHERE r.status = ANY (:active)
            AND r.id IN (SELECT app.client_run_ids(:person))) AS "AGENT_RUNS"
    """
)
# NOTES: reasons, notes and references somebody typed beside the money. No screen empties them, so the page
# says how many there are.
_KOPI_REMAINS = text(
    """
    WITH orders AS (SELECT o.id, o.cancel_reason FROM app.kopi_orders o WHERE o.customer_id = :person),
    refunds AS (SELECT r.* FROM app.kopi_refunds r WHERE r.order_id IN (SELECT id FROM orders)),
    notes AS (
        SELECT cancel_reason AS words FROM orders
        UNION ALL SELECT t.reason FROM app.kopi_order_transitions t
            WHERE t.order_id IN (SELECT id FROM orders)
        UNION ALL SELECT a.reason FROM app.kopi_discount_approvals a
            WHERE a.order_id IN (SELECT id FROM orders)
        UNION ALL SELECT concat(p.reference, p.reverse_reason) FROM app.kopi_payments p
            WHERE p.order_id IN (SELECT id FROM orders)
        UNION ALL SELECT concat(reason, reference, decision_reason, cancel_reason) FROM refunds
        UNION ALL SELECT t.reason FROM app.kopi_refund_transitions t
            WHERE t.refund_id IN (SELECT id FROM refunds)
    )
    SELECT (SELECT count(*) FROM orders) AS "ORDERS",
        (SELECT count(DISTINCT words) FROM notes WHERE words <> '') AS "NOTES"
    """
)
_CLIENT_REMAINS = text(
    """
    WITH projects AS (SELECT p.id FROM app.client_projects p WHERE p.client_id = :person),
    invoices AS (
        SELECT i.id FROM app.client_invoices i WHERE i.client_project_id IN (SELECT id FROM projects)
    ),
    payments AS (SELECT p.* FROM app.client_payments p WHERE p.invoice_id IN (SELECT id FROM invoices)),
    refunds AS (SELECT r.* FROM app.client_refunds r WHERE r.client_project_id IN (SELECT id FROM projects)),
    quotes AS (SELECT q.id FROM app.client_quotes q WHERE q.client_id = :person),
    notes AS (
        SELECT t.note AS words FROM app.client_quote_transitions t WHERE t.quote_id IN (SELECT id FROM quotes)
        UNION ALL SELECT p.cancel_reason FROM app.client_projects p WHERE p.client_id = :person
        UNION ALL SELECT i.void_reason FROM app.client_invoices i WHERE i.id IN (SELECT id FROM invoices)
        UNION ALL SELECT concat(note, withholding_ref, bank_reference, reject_reason, reverse_reason)
            FROM payments
        UNION ALL SELECT t.note FROM app.client_payment_transitions t
            WHERE t.payment_id IN (SELECT id FROM payments)
        UNION ALL SELECT concat(reason, bank_reference, reject_reason, cancel_reason) FROM refunds
        UNION ALL SELECT t.note FROM app.client_refund_transitions t
            WHERE t.refund_id IN (SELECT id FROM refunds)
        UNION ALL SELECT o.reason FROM app.client_overrides o
            WHERE o.client_project_id IN (SELECT id FROM projects)
    )
    SELECT
        (SELECT count(*) FROM app.client_quote_versions v
            WHERE v.quote_id IN (SELECT id FROM quotes) AND v.pdf_file_id IS NOT NULL)
        + (SELECT count(*) FROM invoices)
        + (SELECT count(*) FROM app.client_receipts r WHERE r.payment_id IN (SELECT id FROM payments))
            AS "DOCUMENTS",
        (SELECT count(payment_proof_file_id) + count(withholding_proof_file_id) FROM payments)
        + (SELECT count(*) FROM app.client_quote_transitions t
            WHERE t.quote_id IN (SELECT id FROM quotes) AND t.proof_file_id IS NOT NULL) AS "PROOFS",
        (SELECT count(*) FROM app.client_quote_versions v
            WHERE v.quote_id IN (SELECT id FROM quotes) AND v.pdf_file_id IS NULL) AS "QUOTES",
        (SELECT count(DISTINCT words) FROM notes WHERE words <> '') AS "NOTES",
        (SELECT count(*) FROM projects) AS "PROJECTS",
        (SELECT count(*) FROM app.client_project_videos v
            WHERE v.client_project_id IN (SELECT id FROM projects) AND v.creative_project_id IS NOT NULL
        ) AS "STUDIO",
        (SELECT count(*) FROM app.client_task_links l WHERE l.client_id = :person) AS "TASKS"
    """
)


async def _counted(session: AsyncSession, statement: Any, parameters: dict[str, Any]) -> list[Counted]:
    row = (await session.execute(statement, parameters)).mappings().one()
    return [Counted(code=str(code), count=int(count)) for code, count in row.items() if count]


async def open_work(session: AsyncSession, row: PersonRow) -> Sequence[Counted]:
    if isinstance(row, Client):
        active = sorted(status.value for status in ACTIVE_RUN_STATUSES)
        return await _counted(session, _CLIENT_OPEN, {"person": row.id, "active": active})
    found = await _counted(session, _KOPI_OPEN, {"person": row.id})
    debt = (await customer_debts(session, [row.id])).get(row.id)
    return [*found, *([] if debt is None else [Counted("DEBT", debt.orders)])]


async def remains(session: AsyncSession, row: PersonRow) -> Sequence[Counted]:
    statement = _CLIENT_REMAINS if isinstance(row, Client) else _KOPI_REMAINS
    return await _counted(session, statement, {"person": row.id})


async def places(session: AsyncSession, row: PersonRow) -> Sequence[Place]:
    """The tasks of a client, whose title and description people typed and can change."""
    if not isinstance(row, Client):
        return ()
    tasks = await session.execute(
        select(Task.id, Task.title)
        .join(ClientTaskLink, ClientTaskLink.task_id == Task.id)
        .where(ClientTaskLink.client_id == row.id)
        .order_by(Task.created_at.desc(), Task.id)
        .limit(PLACES_MAX)
    )
    return [Place("TASK", task.id, task.title) for task in tasks]

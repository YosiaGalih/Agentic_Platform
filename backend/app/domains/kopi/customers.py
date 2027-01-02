"""Customers of a Kopi unit (docs/phase-5/DESIGN.md sections 5.3, 7 and 9).

* Recording and archiving a customer needs ``kopi.orders.manage``; listing needs ``kopi.orders.read`` in
  the customer's unit. The phone number is optional and shown only to ``kopi.customers.read``: anyone else
  gets ``None`` in its place. Creating one outside the ``KOPI_RETAIL`` unit is a 409 ``NOT_A_KOPI_UNIT``.
* The name follows the Kopi text rules and the phone number the Phase 4 client rule (``invalid_phone``);
  both are refused, never rewritten. Neither reaches the audit log, which names the customer by id only.
* A customer *owes* what was handed over and not paid: the open rest of their finished counter orders
  (``SELESAI`` on a ``LANGSUNG`` channel), worked out in SQL from the payments that stand. An order in the
  making is no debt, and a marketplace pays for its own orders.
* A name or number can be corrected while the customer is active; the number only by who may see it. The audit
  log says which of them changed, never what it was.
* Archiving is idempotent: an archived customer stays archived and nothing new is recorded. A customer is
  never deleted (orders name it); the Owner can erase one (``domains/privacy``).
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, PermissionDenied, ValidationFailed
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.text import clean_phone
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.catalog import RecordStatus
from app.domains.kopi.channels import ChannelKind
from app.domains.kopi.money import PAYABLE, order_money
from app.domains.kopi.order_status import OrderStatus
from app.domains.kopi.records import event, version_conflict
from app.domains.kopi.text import clean_name
from app.domains.kopi.units import changeable, require_kopi_unit, visible
from app.infrastructure.models import KopiChannel, KopiCustomer, KopiOrder

SEARCH_MAX = 100
ORDERS_SHOWN = 50
UNPAID_SHOWN = 200

_OWED = text(
    """
    WITH handed_over AS (
        SELECT o.id, o.customer_id, o.total FROM app.kopi_orders o
        JOIN app.kopi_channels c ON c.id = o.channel_id
        WHERE o.customer_id = ANY(:customer_ids) AND o.status = 'SELESAI' AND c.kind = 'LANGSUNG'
    ), received AS (
        SELECT p.order_id, sum(p.amount) AS amount FROM app.kopi_payments p
        JOIN handed_over ON handed_over.id = p.order_id
        WHERE p.status = 'TERCATAT'
        GROUP BY p.order_id
    )
    SELECT h.customer_id, count(*) AS orders, sum(h.total - coalesce(received.amount, 0)) AS owed
    FROM handed_over h LEFT JOIN received ON received.order_id = h.id
    WHERE coalesce(received.amount, 0) < h.total
    GROUP BY h.customer_id
    """
).bindparams(bindparam("customer_ids", type_=ARRAY(UUID(as_uuid=True))))

# The same debt for the whole unit, also of guests nobody wrote down.
_UNPAID = text(
    """
    SELECT o.id, o.number, o.business_date, k.name AS customer_name, o.total,
           o.total - coalesce(received.amount, 0) AS owed,
           count(*) OVER () AS orders, sum(o.total - coalesce(received.amount, 0)) OVER () AS amount
    FROM app.kopi_orders o
    JOIN app.kopi_channels c ON c.id = o.channel_id
    LEFT JOIN app.kopi_customers k ON k.id = o.customer_id
    LEFT JOIN LATERAL (
        SELECT sum(p.amount) AS amount FROM app.kopi_payments p
        WHERE p.order_id = o.id AND p.status = 'TERCATAT'
    ) received ON true
    WHERE o.business_unit_id = :unit AND o.status = 'SELESAI' AND c.kind = 'LANGSUNG'
      AND coalesce(received.amount, 0) < o.total
    ORDER BY o.business_date, o.number, o.id
    LIMIT :limit
    """
)


@dataclass(frozen=True)
class CustomerInput:
    business_unit_id: uuid.UUID
    name: str
    phone: str | None = None


@dataclass(frozen=True)
class CustomerView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    name: str
    phone: str | None  # None unless the reader holds kopi.customers.read
    status: str
    erased: bool
    created_at: datetime
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class CustomerDebt:
    """What a customer still owes, over how many orders."""

    owed: Decimal = Decimal("0.00")
    orders: int = 0


@dataclass(frozen=True)
class UnpaidOrder:
    """An order that was handed over and is not paid in full."""

    order_id: uuid.UUID
    number: str | None
    business_date: date
    customer_name: str | None
    total: Decimal
    owed: Decimal


@dataclass(frozen=True)
class Unpaid:
    amount: Decimal
    orders: int
    rows: list[UnpaidOrder]  # the oldest first, at most UNPAID_SHOWN


@dataclass(frozen=True)
class CustomerRow:
    customer: CustomerView
    debt: CustomerDebt


@dataclass(frozen=True)
class CustomerOrder:
    id: uuid.UUID
    number: str | None
    business_date: date
    status: str
    channel_name: str
    total: Decimal | None
    remaining: Decimal | None  # None for a marketplace order and one that is not to be paid
    payment_status: str
    created_at: datetime


@dataclass(frozen=True)
class CustomerDetail:
    customer: CustomerView
    debt: CustomerDebt
    orders: tuple[CustomerOrder, ...]  # newest first
    more_orders: bool


async def customer_debts(
    session: AsyncSession, customer_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, CustomerDebt]:
    if not customer_ids:
        return {}
    rows = await session.execute(_OWED, {"customer_ids": list(customer_ids)})
    return {row.customer_id: CustomerDebt(owed=Decimal(row.owed), orders=int(row.orders)) for row in rows}


async def unpaid_orders(session: AsyncSession, unit: uuid.UUID) -> Unpaid:
    """What the unit's guests owe today; the caller has checked who asks."""
    rows = (await session.execute(_UNPAID, {"unit": unit, "limit": UNPAID_SHOWN})).all()
    return Unpaid(
        amount=Decimal(rows[0].amount if rows else 0),
        orders=int(rows[0].orders) if rows else 0,
        rows=[
            UnpaidOrder(
                order_id=row.id,
                number=row.number,
                business_date=row.business_date,
                customer_name=row.customer_name,
                total=Decimal(row.total),
                owed=Decimal(row.owed),
            )
            for row in rows
        ],
    )


def customer_view(customer: KopiCustomer, *, show_phone: bool) -> CustomerView:
    return CustomerView(
        id=customer.id,
        business_unit_id=customer.business_unit_id,
        name=customer.name,
        phone=customer.phone if show_phone else None,
        status=customer.status,
        erased=customer.erased_at is not None,
        created_at=customer.created_at,
        updated_at=customer.updated_at,
        version=customer.version,
    )


def _like(text: str) -> str:
    """``text`` as a literal ILIKE pattern: the escape character and wildcards are searched as themselves."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class CustomerService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def create(self, uow: UnitOfWork, principal: Principal, new: CustomerInput) -> CustomerView:
        await self._authorizer.units_for(
            principal, Permission.KOPI_ORDERS_MANAGE, new.business_unit_id, action="kopi.customer.create"
        )
        await require_kopi_unit(uow.session, new.business_unit_id)
        name = clean_name(new.name)
        phone = None if new.phone is None else clean_phone(new.phone)
        now = self._clock.now()
        customer = KopiCustomer(
            id=uuid.uuid4(),
            business_unit_id=new.business_unit_id,
            name=name,
            phone=phone,
            status=RecordStatus.ACTIVE.value,
            created_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
        )
        uow.session.add(customer)
        await uow.session.flush()
        uow.record(
            event(
                principal,
                action="kopi.customer.created",
                resource_type="kopi_customer",
                resource_id=customer.id,
                business_unit_id=customer.business_unit_id,
            )
        )
        return customer_view(customer, show_phone=self._shows_phone(principal, customer.business_unit_id))

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        q: str | None = None,
        status: str | None = None,
        owing: bool = False,
    ) -> builtins.list[CustomerRow]:
        units = await self._authorizer.units_for(
            principal, Permission.KOPI_ORDERS_READ, business_unit_id, action="kopi.customer.list"
        )
        statement = select(KopiCustomer).where(KopiCustomer.business_unit_id.in_(units))
        search = (q or "").strip()
        if len(search) > SEARCH_MAX:
            raise ValidationFailed(field_errors=[FieldError(field="q", code="too_long")])
        if search:
            statement = statement.where(KopiCustomer.name.ilike(_like(search), escape="\\"))
        if status is not None:
            statement = statement.where(KopiCustomer.status == status)
        statement = statement.order_by(KopiCustomer.name, KopiCustomer.id)
        customers = (await uow.session.execute(statement)).scalars().all()
        debts = await customer_debts(uow.session, [customer.id for customer in customers])
        return [
            CustomerRow(
                customer=customer_view(
                    customer, show_phone=self._shows_phone(principal, customer.business_unit_id)
                ),
                debt=debts.get(customer.id, CustomerDebt()),
            )
            for customer in customers
            if not owing or customer.id in debts
        ]

    async def get(self, uow: UnitOfWork, principal: Principal, customer_id: uuid.UUID) -> CustomerDetail:
        """A customer with their latest orders and what they still owe."""
        session = uow.session
        customer = await visible(
            session,
            principal,
            KopiCustomer,
            customer_id,
            Permission.KOPI_ORDERS_READ,
            authorizer=self._authorizer,
            action="kopi.customer.read",
        )
        rows = (
            await session.execute(
                select(KopiOrder, KopiChannel.name, KopiChannel.kind)
                .join(KopiChannel, KopiChannel.id == KopiOrder.channel_id)
                .where(KopiOrder.customer_id == customer.id)
                .order_by(KopiOrder.created_at.desc(), KopiOrder.id)
                .limit(ORDERS_SHOWN + 1)
            )
        ).all()
        shown = rows[:ORDERS_SHOWN]
        money = await order_money(session, [order.id for order, _, _ in shown])
        debts = await customer_debts(session, [customer.id])
        return CustomerDetail(
            customer=customer_view(
                customer, show_phone=self._shows_phone(principal, customer.business_unit_id)
            ),
            debt=debts.get(customer.id, CustomerDebt()),
            orders=tuple(
                CustomerOrder(
                    id=order.id,
                    number=order.number,
                    business_date=order.business_date,
                    status=order.status,
                    channel_name=channel_name,
                    total=order.total,
                    remaining=(
                        money[order.id].remaining
                        if kind == ChannelKind.LANGSUNG and OrderStatus(order.status) in PAYABLE
                        else None
                    ),
                    payment_status=money[order.id].status.value,
                    created_at=order.created_at,
                )
                for order, channel_name, kind in shown
            ),
            more_orders=len(rows) > ORDERS_SHOWN,
        )

    async def update(
        self,
        uow: UnitOfWork,
        principal: Principal,
        customer_id: uuid.UUID,
        *,
        expected_version: int,
        changes: Mapping[str, str | None],
    ) -> CustomerView:
        """Correct the name or the number (only what the request sent). Who may not see the number may not
        replace it either: they would overwrite something they never saw."""
        if not changes or set(changes) - {"name", "phone"}:
            raise ValidationFailed(field_errors=[FieldError(field="body", code="no_changes")])
        customer = await changeable(
            uow.session,
            principal,
            KopiCustomer,
            customer_id,
            Permission.KOPI_ORDERS_MANAGE,
            read=Permission.KOPI_ORDERS_READ,
            resource_type="kopi_customer",
            authorizer=self._authorizer,
            action="kopi.customer.update",
        )
        if "phone" in changes and not self._shows_phone(principal, customer.business_unit_id):
            raise await self._authorizer.deny(
                principal,
                action="kopi.customer.update",
                reason="permission_denied",
                error=PermissionDenied(),
                permission=Permission.KOPI_CUSTOMERS_READ,
                business_unit_id=customer.business_unit_id,
                resource_type="kopi_customer",
                resource_id=str(customer.id),
            )
        if customer.version != expected_version:
            raise version_conflict()
        if customer.erased_at is not None:
            raise Conflict("What was erased does not change.", code="PERSON_ERASED")
        name, phone = customer.name, customer.phone
        if "name" in changes:
            if changes["name"] is None:
                raise ValidationFailed(field_errors=[FieldError(field="name", code="null_not_allowed")])
            name = clean_name(changes["name"])
        if "phone" in changes:
            phone = None if changes["phone"] is None else clean_phone(changes["phone"])
        changed = [
            field
            for field, before, after in (("name", customer.name, name), ("phone", customer.phone, phone))
            if before != after
        ]
        if changed:
            customer.name, customer.phone = name, phone
            customer.updated_at = self._clock.now()
            customer.version += 1
            await uow.session.flush()
            uow.record(
                event(
                    principal,
                    action="kopi.customer.updated",
                    resource_type="kopi_customer",
                    resource_id=customer.id,
                    business_unit_id=customer.business_unit_id,
                    metadata={"changed": changed, "version": customer.version},
                )
            )
        return customer_view(customer, show_phone=self._shows_phone(principal, customer.business_unit_id))

    async def archive(self, uow: UnitOfWork, principal: Principal, customer_id: uuid.UUID) -> CustomerView:
        customer = await changeable(
            uow.session,
            principal,
            KopiCustomer,
            customer_id,
            Permission.KOPI_ORDERS_MANAGE,
            read=Permission.KOPI_ORDERS_READ,
            resource_type="kopi_customer",
            authorizer=self._authorizer,
            action="kopi.customer.archive",
        )
        if customer.status != RecordStatus.ARCHIVED.value:
            now = self._clock.now()
            customer.status = RecordStatus.ARCHIVED.value
            customer.archived_by = principal.user_id
            customer.archived_at = now
            customer.updated_at = now
            customer.version += 1
            await uow.session.flush()
            uow.record(
                event(
                    principal,
                    action="kopi.customer.archived",
                    resource_type="kopi_customer",
                    resource_id=customer.id,
                    business_unit_id=customer.business_unit_id,
                )
            )
        return customer_view(customer, show_phone=self._shows_phone(principal, customer.business_unit_id))

    @staticmethod
    def _shows_phone(principal: Principal, business_unit_id: uuid.UUID) -> bool:
        return principal.can_in_business_unit(Permission.KOPI_CUSTOMERS_READ, business_unit_id)

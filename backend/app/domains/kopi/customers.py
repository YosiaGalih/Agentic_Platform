"""Customers of a Kopi unit (docs/phase-5/DESIGN.md sections 5.3, 7 and 9).

* Recording and archiving a customer needs ``kopi.orders.manage``; listing needs ``kopi.orders.read`` in
  the customer's unit. The phone number is optional and shown only to ``kopi.customers.read``: anyone else
  gets ``None`` in its place. Creating one outside the ``KOPI_RETAIL`` unit is a 409 ``NOT_A_KOPI_UNIT``.
* The name follows the Kopi text rules and the phone number the Phase 4 client rule (``invalid_phone``);
  both are refused, never rewritten. Neither reaches the audit log, which names the customer by id only.
* Archiving is idempotent: an archived customer stays archived and nothing new is recorded. A customer is
  never deleted (orders name it).
"""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select

from app.core.clock import Clock
from app.core.errors import FieldError, ValidationFailed
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.text import clean_phone
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.catalog import RecordStatus
from app.domains.kopi.records import event
from app.domains.kopi.text import clean_name
from app.domains.kopi.units import changeable, require_kopi_unit
from app.infrastructure.models import KopiCustomer

SEARCH_MAX = 100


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
    created_at: datetime
    updated_at: datetime
    version: int


def customer_view(customer: KopiCustomer, *, show_phone: bool) -> CustomerView:
    return CustomerView(
        id=customer.id,
        business_unit_id=customer.business_unit_id,
        name=customer.name,
        phone=customer.phone if show_phone else None,
        status=customer.status,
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
    ) -> builtins.list[CustomerView]:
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
        return [
            customer_view(customer, show_phone=self._shows_phone(principal, customer.business_unit_id))
            for customer in customers
        ]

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

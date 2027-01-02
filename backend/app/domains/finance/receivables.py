"""What is still owed to the company today: invoices of clients and orders of the shop that were handed over
on "bayar nanti" (docs/phase-9/DESIGN.md section 5). The sums are for everybody who reads finance; who owes
them only for who may read that in the unit's own pages (plan, decision 12). A marketplace pays with its
payouts and is not in it."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.business_units.service import BusinessUnitView
from app.domains.clients.reports import ReceivableRow, receivable_rows
from app.domains.clients.units import CLIENT_UNIT_CODE
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.customers import UnpaidOrder, unpaid_orders
from app.domains.kopi.units import KOPI_UNIT_CODE


@dataclass(frozen=True)
class ClientsOwe:
    unit: BusinessUnitView
    totals: dict[str, str]  # for each age, and "ALL"
    rows: list[ReceivableRow] | None


@dataclass(frozen=True)
class GuestsOwe:
    unit: BusinessUnitView
    amount: Decimal
    orders: int
    rows: list[UnpaidOrder] | None  # the oldest first
    truncated: bool


@dataclass(frozen=True)
class Receivables:
    as_of: date
    clients: ClientsOwe | None
    kopi: GuestsOwe | None

    @property
    def amount(self) -> Decimal:
        clients = Decimal(0) if self.clients is None else Decimal(self.clients.totals["ALL"])
        return clients + (Decimal(0) if self.kopi is None else self.kopi.amount)


async def receivables(
    session: AsyncSession,
    principal: Principal,
    units: Mapping[uuid.UUID, BusinessUnitView],
    today: date,
) -> Receivables:
    clients, kopi = None, None
    for unit in units.values():
        if unit.code == CLIENT_UNIT_CODE:
            owed = await receivable_rows(session, unit.id, today)
            named = principal.can_in_business_unit(Permission.CLIENTS_REPORTS_READ, unit.id)
            clients = ClientsOwe(unit=unit, totals=owed.totals, rows=owed.rows if named else None)
        elif unit.code == KOPI_UNIT_CODE:
            unpaid = await unpaid_orders(session, unit.id)
            named = principal.can_in_business_unit(Permission.KOPI_ORDERS_READ, unit.id)
            kopi = GuestsOwe(
                unit=unit,
                amount=unpaid.amount,
                orders=unpaid.orders,
                rows=unpaid.rows if named else None,
                truncated=named and unpaid.orders > len(unpaid.rows),
            )
    return Receivables(as_of=today, clients=clients, kopi=kopi)

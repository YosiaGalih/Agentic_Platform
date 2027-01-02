"""KOPI BUKA TUTUP customers (docs/phase-5/DESIGN.md sections 5.3 and 7).

Listing and reading need ``kopi.orders.read``, recording or archiving a customer ``kopi.orders.manage`` in its
unit; the phone number is returned only with ``kopi.customers.read`` (``null`` otherwise), and only who sees
it may change it. Archiving an archived customer returns it unchanged.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.kopi_schemas import (
    CustomerCreate,
    CustomerDetailOut,
    CustomerListOut,
    CustomerOrderOut,
    CustomerOut,
    CustomerRowOut,
    CustomerUpdate,
    StatusName,
)
from app.domains.kopi.customers import CustomerDebt, CustomerInput, CustomerView

router = APIRouter(prefix="/kopi", tags=["kopi"])


def customer_out(customer: CustomerView) -> CustomerOut:
    return CustomerOut(
        id=customer.id,
        business_unit_id=customer.business_unit_id,
        name=customer.name,
        phone=customer.phone,
        status=customer.status,
        erased=customer.erased,
        created_at=customer.created_at,
        updated_at=customer.updated_at,
        version=customer.version,
    )


def _row_out(customer: CustomerView, debt: CustomerDebt) -> CustomerRowOut:
    return CustomerRowOut(
        **customer_out(customer).model_dump(), owed=str(debt.owed), unpaid_orders=debt.orders
    )


@router.get("/customers", response_model=CustomerListOut)
async def list_customers(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    q: Annotated[
        str | None, Query(max_length=100, description="Part of the name, searched literally.")
    ] = None,
    status: StatusName | None = None,
    owing: Annotated[bool, Query(description="Only those with an unpaid finished order.")] = False,
) -> CustomerListOut:
    """Customers by name, with what each still owes."""
    rows = await services.kopi_customers.list(
        uow, principal, business_unit_id=business_unit_id, q=q, status=status, owing=owing
    )
    return CustomerListOut(items=[_row_out(row.customer, row.debt) for row in rows])


@router.get("/customers/{customer_id}", response_model=CustomerDetailOut)
async def get_customer(
    customer_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> CustomerDetailOut:
    """A customer with their latest orders and what they still owe."""
    detail = await services.kopi_customers.get(uow, principal, customer_id)
    return CustomerDetailOut(
        **_row_out(detail.customer, detail.debt).model_dump(),
        orders=[
            CustomerOrderOut(
                id=order.id,
                number=order.number,
                business_date=order.business_date,
                status=order.status,
                channel_name=order.channel_name,
                total=None if order.total is None else str(order.total),
                remaining=None if order.remaining is None else str(order.remaining),
                payment_status=order.payment_status,
                created_at=order.created_at,
            )
            for order in detail.orders
        ],
        more_orders=detail.more_orders,
    )


@router.post("/customers", status_code=201, response_model=CustomerOut)
async def create_customer(
    body: CustomerCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> CustomerOut:
    customer = await services.kopi_customers.create(
        uow,
        principal,
        CustomerInput(business_unit_id=body.business_unit_id, name=body.name, phone=body.phone),
    )
    await uow.commit()
    return customer_out(customer)


@router.patch("/customers/{customer_id}", response_model=CustomerOut)
async def update_customer(
    customer_id: uuid.UUID,
    body: CustomerUpdate,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> CustomerOut:
    """Correct the name or the telephone number with ``kopi.orders.manage``; the number also needs
    ``kopi.customers.read``. Also of somebody who was archived; not of an erased one
    (409 ``PERSON_ERASED``)."""
    customer = await services.kopi_customers.update(
        uow,
        principal,
        customer_id,
        expected_version=body.expected_version,
        changes=body.model_dump(exclude_unset=True, exclude={"expected_version"}),
    )
    await uow.commit()
    return customer_out(customer)


@router.post("/customers/{customer_id}/archive", response_model=CustomerOut)
async def archive_customer(
    customer_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> CustomerOut:
    """Archive a customer; an archived customer is returned unchanged."""
    customer = await services.kopi_customers.archive(uow, principal, customer_id)
    await uow.commit()
    return customer_out(customer)

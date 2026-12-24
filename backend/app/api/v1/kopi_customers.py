"""KOPI BUKA TUTUP customers (docs/phase-5/DESIGN.md sections 5.3 and 7).

Listing needs ``kopi.orders.read`` and recording or archiving a customer ``kopi.orders.manage`` in its unit;
the phone number is returned only with ``kopi.customers.read`` (``null`` otherwise). Archiving an archived
customer returns it unchanged.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.kopi_schemas import CustomerCreate, CustomerListOut, CustomerOut, StatusName
from app.domains.kopi.customers import CustomerInput, CustomerView

router = APIRouter(prefix="/kopi", tags=["kopi"])


def customer_out(customer: CustomerView) -> CustomerOut:
    return CustomerOut(
        id=customer.id,
        business_unit_id=customer.business_unit_id,
        name=customer.name,
        phone=customer.phone,
        status=customer.status,
        created_at=customer.created_at,
        updated_at=customer.updated_at,
        version=customer.version,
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
) -> CustomerListOut:
    """Customers by name."""
    customers = await services.kopi_customers.list(
        uow, principal, business_unit_id=business_unit_id, q=q, status=status
    )
    return CustomerListOut(items=[customer_out(customer) for customer in customers])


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


@router.post("/customers/{customer_id}/archive", response_model=CustomerOut)
async def archive_customer(
    customer_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> CustomerOut:
    """Archive a customer; an archived customer is returned unchanged."""
    customer = await services.kopi_customers.archive(uow, principal, customer_id)
    await uow.commit()
    return customer_out(customer)

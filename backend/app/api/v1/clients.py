"""Clients of the Client Services unit (docs/phase-4/DESIGN.md sections 5.1, 9 and 11)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.client_schemas import (
    ClientCreate,
    ClientDetailsOut,
    ClientOut,
    ClientPageOut,
    ClientStatusName,
    ClientUpdate,
    VersionedCommand,
)
from app.api.v1.schemas import UserRef
from app.domains.clients.clients import ClientIn, ClientView

router = APIRouter(prefix="/clients", tags=["clients"])


def client_out(client: ClientView) -> ClientOut:
    details = client.details
    return ClientOut(
        id=client.id,
        business_unit_id=client.business_unit_id,
        display_name=client.display_name,
        status=client.status,
        erased=client.erased,
        details=(
            None
            if details is None
            else ClientDetailsOut(
                contact_name=details.contact_name,
                phone=details.phone,
                email=details.email,
                billing_address=details.billing_address,
                npwp=details.npwp,
                note=details.note,
            )
        ),
        created_by=UserRef(id=client.created_by_id, display_name=client.created_by_name),
        created_at=client.created_at,
        updated_at=client.updated_at,
        archived_at=client.archived_at,
        version=client.version,
    )


@router.get("", response_model=ClientPageOut)
async def list_clients(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: ClientStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> ClientPageOut:
    """Newest first. ``clients.summary.read`` is enough; ``details`` is null without ``clients.read``."""
    page = await services.clients.list(
        uow, principal, business_unit_id=business_unit_id, status=status, limit=limit, cursor=cursor
    )
    return ClientPageOut(items=[client_out(client) for client in page.items], next_cursor=page.next_cursor)


@router.post("", status_code=201, response_model=ClientOut)
async def create_client(
    body: ClientCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ClientOut:
    """409 ``NOT_A_CLIENT_UNIT`` outside the Client Services unit."""
    client = await services.clients.create(
        uow,
        principal,
        ClientIn(
            business_unit_id=body.business_unit_id,
            display_name=body.display_name,
            contact_name=body.contact_name,
            phone=body.phone,
            email=body.email,
            billing_address=body.billing_address,
            npwp=body.npwp,
            note=body.note,
        ),
    )
    await uow.commit()
    return client_out(client)


@router.get("/{client_id}", response_model=ClientOut)
async def get_client(
    client_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ClientOut:
    return client_out(await services.clients.get(uow, principal, client_id))


@router.patch("/{client_id}", response_model=ClientOut)
async def update_client(
    client_id: uuid.UUID, body: ClientUpdate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ClientOut:
    """409 ``VERSION_CONFLICT`` when ``expected_version`` is stale."""
    fields = body.model_fields_set - {"expected_version"}
    client = await services.clients.update(
        uow,
        principal,
        client_id,
        expected_version=body.expected_version,
        changes={name: getattr(body, name) for name in fields},
    )
    await uow.commit()
    return client_out(client)


@router.post("/{client_id}/archive", response_model=ClientOut)
async def archive_client(
    client_id: uuid.UUID, body: VersionedCommand, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ClientOut:
    """An archived client stays archived; archiving again changes nothing."""
    client = await services.clients.archive(uow, principal, client_id, expected_version=body.expected_version)
    await uow.commit()
    return client_out(client)

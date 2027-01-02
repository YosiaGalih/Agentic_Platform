"""Clients of the Client Services unit (docs/phase-4/DESIGN.md sections 5.1, 9 and 13).

* ``clients.edit`` creates, edits and archives; ``clients.read`` reads a client with its details (contact,
  phone, e-mail, billing address, NPWP, note); ``clients.summary.read`` lists names only (Administrator,
  Viewer/Auditor). Everything in the record's unit (``clients/units.py``).
* Text is checked by ``clients/text.py`` and refused, not rewritten (an empty optional field becomes null).
  Edits and archiving carry ``expected_version`` (409 ``VERSION_CONFLICT`` when stale).
* Contacts are personal data: never logged and never audited. ``client.updated`` names the changed columns.
* A client is archived, never deleted; archiving twice changes and records nothing.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, ValidationFailed
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.text import ClientFields, clean_client_fields
from app.domains.clients.units import changeable, require_client_unit, visible
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import Client

MAX_PAGE_SIZE = 100
RESOURCE_TYPE = "client"
DETAIL_FIELDS = ("contact_name", "phone", "email", "billing_address", "npwp", "note")
EDITABLE_FIELDS = frozenset({"display_name", *DETAIL_FIELDS})


class ClientStatus(StrEnum):
    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"


@dataclass(frozen=True)
class ClientIn:
    business_unit_id: uuid.UUID
    display_name: str
    contact_name: str | None = None
    phone: str | None = None
    email: str | None = None
    billing_address: str | None = None
    npwp: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class ClientDetails:
    contact_name: str | None
    phone: str | None
    email: str | None
    billing_address: str | None
    npwp: str | None
    note: str | None


@dataclass(frozen=True)
class ClientView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    display_name: str
    status: str
    erased: bool
    details: ClientDetails | None  # None unless the reader holds clients.read in the client's unit
    created_by_id: uuid.UUID
    created_by_name: str
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    version: int


@dataclass(frozen=True)
class ClientPage:
    items: list[ClientView]
    next_cursor: str | None


async def client_views(
    session: AsyncSession, principal: Principal, clients: Sequence[Client]
) -> list[ClientView]:
    names = await user_names(session, {client.created_by for client in clients})
    return [
        ClientView(
            id=client.id,
            business_unit_id=client.business_unit_id,
            display_name=client.display_name,
            status=client.status,
            erased=client.erased_at is not None,
            details=(
                ClientDetails(**{name: getattr(client, name) for name in DETAIL_FIELDS})
                if principal.can_in_business_unit(Permission.CLIENTS_READ, client.business_unit_id)
                else None
            ),
            created_by_id=client.created_by,
            created_by_name=names.get(client.created_by, ""),
            created_at=client.created_at,
            updated_at=client.updated_at,
            archived_at=client.archived_at,
            version=client.version,
        )
        for client in clients
    ]


def _event(principal: Principal, client: Client, action: str, metadata: dict[str, Any]) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(client.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=client.business_unit_id,
        metadata=metadata,
    )


def _version_conflict() -> Conflict:
    return Conflict("The client was changed by someone else. Reload and try again.", code="VERSION_CONFLICT")


class ClientService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def create(self, uow: UnitOfWork, principal: Principal, new: ClientIn) -> ClientView:
        await self._authorizer.units_for(
            principal, Permission.CLIENTS_EDIT, new.business_unit_id, action="client.create"
        )
        await require_client_unit(uow.session, new.business_unit_id)
        fields = clean_client_fields(
            display_name=new.display_name,
            contact_name=new.contact_name,
            phone=new.phone,
            email=new.email,
            billing_address=new.billing_address,
            npwp=new.npwp,
            note=new.note,
        )
        now = self._clock.now()
        client = Client(
            id=uuid.uuid4(),
            business_unit_id=new.business_unit_id,
            display_name=fields.display_name,
            **{name: getattr(fields, name) for name in DETAIL_FIELDS},
            status=ClientStatus.ACTIVE.value,
            created_by=principal.user_id,
            archived_by=None,
            archived_at=None,
            created_at=now,
            updated_at=now,
            version=1,
        )
        uow.session.add(client)
        await uow.session.flush()
        uow.record(_event(principal, client, "client.created", {}))
        return (await client_views(uow.session, principal, [client]))[0]

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: str | None,
        limit: int,
        cursor: str | None,
    ) -> ClientPage:
        """Newest first (``created_at``, then id). Readers without ``clients.read`` get names only."""
        units = await self._authorizer.units_for(
            principal, Permission.CLIENTS_SUMMARY_READ, business_unit_id, action="client.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(Client).where(Client.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(Client.status == status)
        if cursor:
            created_at, client_id = decode_cursor(cursor)
            statement = statement.where(tuple_(Client.created_at, Client.id) < tuple_(created_at, client_id))
        statement = statement.order_by(Client.created_at.desc(), Client.id.desc())
        clients = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = clients[:limit]
        next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(clients) > limit else None
        return ClientPage(items=await client_views(uow.session, principal, page), next_cursor=next_cursor)

    async def get(self, uow: UnitOfWork, principal: Principal, client_id: uuid.UUID) -> ClientView:
        client = await visible(
            uow.session,
            principal,
            Client,
            client_id,
            Permission.CLIENTS_READ,
            authorizer=self._authorizer,
            action="client.get",
        )
        return (await client_views(uow.session, principal, [client]))[0]

    async def update(
        self,
        uow: UnitOfWork,
        principal: Principal,
        client_id: uuid.UUID,
        *,
        expected_version: int,
        changes: Mapping[str, Any],
    ) -> ClientView:
        """Change the fields in ``changes`` (only those the request sent). ``display_name`` cannot be null."""
        unknown = set(changes) - EDITABLE_FIELDS
        if unknown or not changes:
            raise ValidationFailed(
                field_errors=[FieldError(field=f, code="not_editable") for f in sorted(unknown)]
                or [FieldError(field="body", code="no_changes")]
            )
        if "display_name" in changes and changes["display_name"] is None:
            raise ValidationFailed(field_errors=[FieldError(field="display_name", code="null_not_allowed")])
        client = await self._changeable(uow.session, principal, client_id, action="client.update")
        if client.version != expected_version:
            raise _version_conflict()
        if client.erased_at is not None:
            raise Conflict("What was erased does not change.", code="PERSON_ERASED")
        current = {name: getattr(client, name) for name in EDITABLE_FIELDS}
        cleaned: ClientFields = clean_client_fields(**{**current, **changes})
        changed = sorted(name for name in changes if getattr(cleaned, name) != current[name])
        if changed:
            for name in changed:
                setattr(client, name, getattr(cleaned, name))
            client.version += 1
            client.updated_at = self._clock.now()
            await uow.session.flush()
            uow.record(
                _event(principal, client, "client.updated", {"changed": changed, "version": client.version})
            )
        return (await client_views(uow.session, principal, [client]))[0]

    async def archive(
        self, uow: UnitOfWork, principal: Principal, client_id: uuid.UUID, *, expected_version: int
    ) -> ClientView:
        client = await self._changeable(uow.session, principal, client_id, action="client.archive")
        if client.version != expected_version:
            raise _version_conflict()
        if client.status != ClientStatus.ARCHIVED:
            now = self._clock.now()
            client.status = ClientStatus.ARCHIVED.value
            client.archived_by = principal.user_id
            client.archived_at = now
            client.updated_at = now
            client.version += 1
            await uow.session.flush()
            uow.record(_event(principal, client, "client.archived", {"version": client.version}))
        return (await client_views(uow.session, principal, [client]))[0]

    async def _changeable(
        self, session: AsyncSession, principal: Principal, client_id: uuid.UUID, *, action: str
    ) -> Client:
        return await changeable(
            session,
            principal,
            Client,
            client_id,
            Permission.CLIENTS_EDIT,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )

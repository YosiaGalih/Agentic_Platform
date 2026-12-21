"""Versioned document profiles of the Client Services unit (docs/phase-4/DESIGN.md sections 5.3, 5.7 and 7):
the business name, address, contacts and the bank account printed on quotes and invoices.

* The Owner (``clients.rate_card.manage``) makes a draft and activates it with a step-up; activation retires
  the active version (one ``ACTIVE`` per unit). A version never changes: a correction is a new draft, so a
  bank account cannot be swapped under a document that already printed it.
* ``clients.read`` reads every version (Sales/CS and Finance see the account a document will print).
* The bank account is digits only (6-20) and is never logged or audited; ``client.document_profile.activated``
  holds the version number and the retired version's id.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, StepUpRequired
from app.core.pagination import decode_number_cursor, encode_number_cursor
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.settings import (
    SettingsStatus,
    lock_unit_settings,
    locked_error,
    next_version_number,
    retire_active,
)
from app.domains.clients.text import clean_profile_fields
from app.domains.clients.units import changeable, require_client_unit
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import ClientDocumentProfile

MAX_PAGE_SIZE = 50
RESOURCE_TYPE = "client_document_profile"


@dataclass(frozen=True)
class ProfileIn:
    business_name: str
    address: str
    bank_name: str
    bank_account_number: str
    bank_account_holder: str
    phone: str | None = None
    email: str | None = None
    npwp: str | None = None


@dataclass(frozen=True)
class ProfileView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    version_number: int
    status: str
    business_name: str
    address: str
    phone: str | None
    email: str | None
    npwp: str | None
    bank_name: str
    bank_account_number: str
    bank_account_holder: str
    created_by_id: uuid.UUID
    created_by_name: str
    activated_by_id: uuid.UUID | None
    activated_by_name: str | None
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime
    version: int


@dataclass(frozen=True)
class ProfilePage:
    items: list[ProfileView]
    next_cursor: str | None


async def profile_views(
    session: AsyncSession, profiles: Sequence[ClientDocumentProfile]
) -> list[ProfileView]:
    people = {p.created_by for p in profiles} | {p.activated_by for p in profiles if p.activated_by}
    names = await user_names(session, people)
    return [
        ProfileView(
            id=p.id,
            business_unit_id=p.business_unit_id,
            version_number=p.version_number,
            status=p.status,
            business_name=p.business_name,
            address=p.address,
            phone=p.phone,
            email=p.email,
            npwp=p.npwp,
            bank_name=p.bank_name,
            bank_account_number=p.bank_account_number,
            bank_account_holder=p.bank_account_holder,
            created_by_id=p.created_by,
            created_by_name=names.get(p.created_by, ""),
            activated_by_id=p.activated_by,
            activated_by_name=None if p.activated_by is None else names.get(p.activated_by, ""),
            activated_at=p.activated_at,
            retired_at=p.retired_at,
            created_at=p.created_at,
            version=p.version,
        )
        for p in profiles
    ]


async def active_profile(session: AsyncSession, business_unit_id: uuid.UUID) -> ClientDocumentProfile | None:
    """The unit's active version, unchecked: for services that already authorised their caller."""
    statement = select(ClientDocumentProfile).where(
        ClientDocumentProfile.business_unit_id == business_unit_id,
        ClientDocumentProfile.status == SettingsStatus.ACTIVE.value,
    )
    return (await session.execute(statement)).scalar_one_or_none()


def _event(
    principal: Principal, profile: ClientDocumentProfile, action: str, metadata: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(profile.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=profile.business_unit_id,
        metadata=metadata,
    )


class ProfileService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: str | None,
        limit: int,
        cursor: str | None,
    ) -> ProfilePage:
        """Newest version first, per unit."""
        units = await self._authorizer.units_for(
            principal, Permission.CLIENTS_READ, business_unit_id, action="client.document_profile.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(ClientDocumentProfile).where(ClientDocumentProfile.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(ClientDocumentProfile.status == status)
        if cursor:
            statement = statement.where(ClientDocumentProfile.version_number < decode_number_cursor(cursor))
        statement = statement.order_by(ClientDocumentProfile.version_number.desc(), ClientDocumentProfile.id)
        profiles = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = profiles[:limit]
        next_cursor = encode_number_cursor(page[-1].version_number) if len(profiles) > limit else None
        return ProfilePage(items=await profile_views(uow.session, page), next_cursor=next_cursor)

    async def create_draft(
        self, uow: UnitOfWork, principal: Principal, business_unit_id: uuid.UUID, content: ProfileIn
    ) -> ProfileView:
        await self._authorizer.units_for(
            principal,
            Permission.CLIENTS_RATE_CARD_MANAGE,
            business_unit_id,
            action="client.document_profile.create",
        )
        await require_client_unit(uow.session, business_unit_id)
        fields = clean_profile_fields(
            business_name=content.business_name,
            address=content.address,
            phone=content.phone,
            email=content.email,
            npwp=content.npwp,
            bank_name=content.bank_name,
            bank_account_number=content.bank_account_number,
            bank_account_holder=content.bank_account_holder,
        )
        session = uow.session
        await lock_unit_settings(session, RESOURCE_TYPE, business_unit_id)
        now = self._clock.now()
        profile = ClientDocumentProfile(
            id=uuid.uuid4(),
            business_unit_id=business_unit_id,
            version_number=await next_version_number(session, ClientDocumentProfile, business_unit_id),
            status=SettingsStatus.DRAFT.value,
            business_name=fields.business_name,
            address=fields.address,
            phone=fields.phone,
            email=fields.email,
            npwp=fields.npwp,
            bank_name=fields.bank_name,
            bank_account_number=fields.bank_account_number,
            bank_account_holder=fields.bank_account_holder,
            created_by=principal.user_id,
            activated_by=None,
            activated_at=None,
            step_up_at=None,
            retired_at=None,
            created_at=now,
            updated_at=now,
            version=1,
        )
        session.add(profile)
        await session.flush()
        return (await profile_views(session, [profile]))[0]

    async def activate(
        self, uow: UnitOfWork, principal: Principal, profile_id: uuid.UUID, *, expected_version: int
    ) -> ProfileView:
        """Permission (403) → step-up (401) → version and status (409)."""
        session = uow.session
        profile = await changeable(
            session,
            principal,
            ClientDocumentProfile,
            profile_id,
            Permission.CLIENTS_RATE_CARD_MANAGE,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action="client.document_profile.activate",
        )
        if not self._has_fresh_mfa(principal):
            raise StepUpRequired()
        if profile.version != expected_version:
            raise Conflict(
                "The document profile was changed by someone else. Reload and try again.",
                code="VERSION_CONFLICT",
            )
        if profile.status != SettingsStatus.DRAFT:
            raise locked_error()
        await lock_unit_settings(session, RESOURCE_TYPE, profile.business_unit_id)
        now = self._clock.now()
        retired = await retire_active(session, ClientDocumentProfile, profile.business_unit_id, now)
        profile.status = SettingsStatus.ACTIVE.value
        profile.activated_by = principal.user_id
        profile.activated_at = now
        profile.step_up_at = principal.session.auth_time
        profile.updated_at = now
        profile.version += 1
        await session.flush()
        uow.record(
            _event(
                principal,
                profile,
                "client.document_profile.activated",
                {
                    "version_number": profile.version_number,
                    "retired_id": None if retired is None else str(retired),
                    "step_up": True,
                },
            )
        )
        return (await profile_views(session, [profile]))[0]

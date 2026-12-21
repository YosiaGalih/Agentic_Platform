"""Versioned rate cards of the Client Services unit (docs/phase-4/DESIGN.md section 5.2).

* The Owner (``clients.rate_card.manage``) drafts a version, replaces a draft whole, and activates it with a
  step-up; activation retires the unit's active version in the same transaction (one ``ACTIVE`` per unit).
  An active or retired version never changes (409 ``RATE_CARD_LOCKED``; the database guards hold it too).
* ``clients.read`` reads every version (Sales/CS and Finance quote and invoice from it).
* A package (``PER_PACKAGE``) makes one video per unit: base duration and revision allowance required. An
  add-on is priced ``PER_ITEM``, ``PER_REVISION`` or ``PER_10_SECONDS``; one that ``creates_video`` is
  ``PER_ITEM`` and has its own allowance (default 1). Codes are unique per version; a version holds 1-50
  items, one package at least. Prices are whole rupiah, 1 to 1,000,000,000.
* Audit: ``client.rate_card.published`` when a draft is made, ``client.rate_card.activated`` on activation. A
  draft edit has no effect until activation and is not audited.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, StepUpRequired, ValidationFailed
from app.core.pagination import decode_number_cursor, encode_number_cursor
from app.core.text import TextRejected
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.pricing import MAX_UNIT_PRICE, MIN_UNIT_PRICE
from app.domains.clients.settings import (
    SettingsStatus,
    lock_unit_settings,
    locked_error,
    next_version_number,
    retire_active,
)
from app.domains.clients.text import clean_item_description, clean_item_name
from app.domains.clients.units import changeable, require_client_unit, visible
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import ClientRateCard, ClientRateCardItem

MAX_PAGE_SIZE = 50
MAX_ITEMS = 50
RESOURCE_TYPE = "client_rate_card"
DEFAULT_ADDON_ALLOWANCE = 1


class ItemKind(StrEnum):
    PACKAGE = "PACKAGE"
    ADDON = "ADDON"


class LineUnit(StrEnum):
    PER_PACKAGE = "PER_PACKAGE"
    PER_ITEM = "PER_ITEM"
    PER_REVISION = "PER_REVISION"
    PER_10_SECONDS = "PER_10_SECONDS"


@dataclass(frozen=True)
class RateCardItemIn:
    code: str
    kind: str
    name: str
    unit_price: Decimal
    unit: str
    description: str | None = None
    base_duration_s: int | None = None
    revision_allowance: int | None = None
    creates_video: bool | None = None


@dataclass(frozen=True)
class RateCardIn:
    items: Sequence[RateCardItemIn]
    max_discount_percent: int = 20
    default_dp_percent: int = 50


@dataclass(frozen=True)
class RateCardItemView:
    id: uuid.UUID
    position: int
    code: str
    kind: str
    name: str
    description: str | None
    unit_price: Decimal
    currency_code: str
    unit: str
    base_duration_s: int | None
    revision_allowance: int | None
    creates_video: bool


@dataclass(frozen=True)
class RateCardView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    version_number: int
    status: str
    max_discount_percent: int
    default_dp_percent: int
    items: tuple[RateCardItemView, ...]
    created_by_id: uuid.UUID
    created_by_name: str
    activated_by_id: uuid.UUID | None
    activated_by_name: str | None
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class RateCardPage:
    items: list[RateCardView]
    next_cursor: str | None


@dataclass(frozen=True)
class _CleanItem:
    code: str
    kind: str
    name: str
    description: str | None
    unit_price: Decimal
    unit: str
    base_duration_s: int | None
    revision_allowance: int | None
    creates_video: bool


# ---------------------------------------------------------------------- the rules of an item
def _clean_items(items: Sequence[RateCardItemIn]) -> list[_CleanItem]:
    """Every item checked against the rules of its kind, or one ``ValidationFailed`` naming each bad field."""
    errors: list[FieldError] = []
    cleaned: list[_CleanItem] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        prefix = f"items.{index}."

        def refuse(field: str, code: str, *, prefix: str = prefix) -> None:
            errors.append(FieldError(field=prefix + field, code=code))

        if not MIN_UNIT_PRICE <= item.unit_price <= MAX_UNIT_PRICE:
            refuse("unit_price", "price_out_of_range")
        if item.code in seen:
            refuse("code", "duplicate")
        seen.add(item.code)
        name = _text(item.name, clean_item_name, refuse, "name")
        description = (
            None
            if item.description is None
            else _text(item.description, clean_item_description, refuse, "description")
        )
        creates_video = item.creates_video
        allowance = item.revision_allowance
        if item.kind == ItemKind.PACKAGE:
            if item.base_duration_s is None:
                refuse("base_duration_s", "required")
            if allowance is None:
                refuse("revision_allowance", "required")
            if item.unit != LineUnit.PER_PACKAGE:
                refuse("unit", "invalid_for_kind")
            if creates_video is False:
                refuse("creates_video", "invalid_for_kind")
            creates_video = True
        else:
            if item.base_duration_s is not None:
                refuse("base_duration_s", "not_allowed")
            creates_video = bool(creates_video)
            if item.unit == LineUnit.PER_PACKAGE or (creates_video and item.unit != LineUnit.PER_ITEM):
                refuse("unit", "invalid_for_kind")
            if creates_video:
                allowance = DEFAULT_ADDON_ALLOWANCE if allowance is None else allowance
            elif allowance is not None:
                refuse("revision_allowance", "not_allowed")
        cleaned.append(
            _CleanItem(
                code=item.code,
                kind=item.kind,
                name=name or "",
                description=description,
                unit_price=item.unit_price,
                unit=item.unit,
                base_duration_s=item.base_duration_s,
                revision_allowance=allowance,
                creates_video=creates_video,
            )
        )
    if not errors and not any(item.kind == ItemKind.PACKAGE for item in cleaned):
        errors.append(FieldError(field="items", code="no_package"))
    if errors:
        raise ValidationFailed(field_errors=errors)
    return cleaned


def _text(
    value: str, clean: Callable[[str], str | None], refuse: Callable[[str, str], None], field: str
) -> str | None:
    try:
        return clean(value)
    except TextRejected as rejected:
        refuse(field, rejected.code)
        return None


# ---------------------------------------------------------------------- views
async def rate_card_views(session: AsyncSession, cards: Sequence[ClientRateCard]) -> list[RateCardView]:
    if not cards:
        return []
    items: dict[uuid.UUID, list[ClientRateCardItem]] = {card.id: [] for card in cards}
    rows = await session.execute(
        select(ClientRateCardItem)
        .where(ClientRateCardItem.rate_card_id.in_(items))
        .order_by(ClientRateCardItem.rate_card_id, ClientRateCardItem.position)
    )
    for item in rows.scalars():
        items[item.rate_card_id].append(item)
    people = {card.created_by for card in cards} | {card.activated_by for card in cards if card.activated_by}
    names = await user_names(session, people)
    return [
        RateCardView(
            id=card.id,
            business_unit_id=card.business_unit_id,
            version_number=card.version_number,
            status=card.status,
            max_discount_percent=card.max_discount_percent,
            default_dp_percent=card.default_dp_percent,
            items=tuple(
                RateCardItemView(
                    id=item.id,
                    position=item.position,
                    code=item.code,
                    kind=item.kind,
                    name=item.name,
                    description=item.description,
                    unit_price=item.unit_price,
                    currency_code=item.currency_code,
                    unit=item.unit,
                    base_duration_s=item.base_duration_s,
                    revision_allowance=item.revision_allowance,
                    creates_video=item.creates_video,
                )
                for item in items[card.id]
            ),
            created_by_id=card.created_by,
            created_by_name=names.get(card.created_by, ""),
            activated_by_id=card.activated_by,
            activated_by_name=None if card.activated_by is None else names.get(card.activated_by, ""),
            activated_at=card.activated_at,
            retired_at=card.retired_at,
            created_at=card.created_at,
            updated_at=card.updated_at,
            version=card.version,
        )
        for card in cards
    ]


async def active_rate_card(session: AsyncSession, business_unit_id: uuid.UUID) -> ClientRateCard | None:
    """The unit's active version, unchecked: for services that already authorised their caller."""
    statement = select(ClientRateCard).where(
        ClientRateCard.business_unit_id == business_unit_id,
        ClientRateCard.status == SettingsStatus.ACTIVE.value,
    )
    return (await session.execute(statement)).scalar_one_or_none()


def _event(principal: Principal, card: ClientRateCard, action: str, metadata: dict[str, Any]) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(card.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=card.business_unit_id,
        metadata=metadata,
    )


def _version_conflict() -> Conflict:
    return Conflict(
        "The rate card was changed by someone else. Reload and try again.", code="VERSION_CONFLICT"
    )


class RateCardService:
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
    ) -> RateCardPage:
        """Newest version first, per unit."""
        units = await self._authorizer.units_for(
            principal, Permission.CLIENTS_READ, business_unit_id, action="client.rate_card.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(ClientRateCard).where(ClientRateCard.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(ClientRateCard.status == status)
        if cursor:
            statement = statement.where(ClientRateCard.version_number < decode_number_cursor(cursor))
        statement = statement.order_by(ClientRateCard.version_number.desc(), ClientRateCard.id)
        cards = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = cards[:limit]
        # Version numbers repeat across units; a cursor only pages a single unit's list exactly.
        next_cursor = encode_number_cursor(page[-1].version_number) if len(cards) > limit else None
        return RateCardPage(items=await rate_card_views(uow.session, page), next_cursor=next_cursor)

    async def get(self, uow: UnitOfWork, principal: Principal, card_id: uuid.UUID) -> RateCardView:
        card = await visible(
            uow.session,
            principal,
            ClientRateCard,
            card_id,
            Permission.CLIENTS_READ,
            authorizer=self._authorizer,
            action="client.rate_card.get",
        )
        return (await rate_card_views(uow.session, [card]))[0]

    async def create_draft(
        self, uow: UnitOfWork, principal: Principal, business_unit_id: uuid.UUID, content: RateCardIn
    ) -> RateCardView:
        await self._authorizer.units_for(
            principal, Permission.CLIENTS_RATE_CARD_MANAGE, business_unit_id, action="client.rate_card.create"
        )
        await require_client_unit(uow.session, business_unit_id)
        items = _clean_items(content.items)
        session = uow.session
        await lock_unit_settings(session, RESOURCE_TYPE, business_unit_id)
        now = self._clock.now()
        card = ClientRateCard(
            id=uuid.uuid4(),
            business_unit_id=business_unit_id,
            version_number=await next_version_number(session, ClientRateCard, business_unit_id),
            status=SettingsStatus.DRAFT.value,
            max_discount_percent=content.max_discount_percent,
            default_dp_percent=content.default_dp_percent,
            created_by=principal.user_id,
            activated_by=None,
            activated_at=None,
            step_up_at=None,
            retired_at=None,
            created_at=now,
            updated_at=now,
            version=1,
        )
        session.add(card)
        await session.flush()
        await self._insert_items(session, card, items)
        uow.record(
            _event(
                principal,
                card,
                "client.rate_card.published",
                {"version_number": card.version_number, "items": len(items)},
            )
        )
        return (await rate_card_views(session, [card]))[0]

    async def update_draft(
        self,
        uow: UnitOfWork,
        principal: Principal,
        card_id: uuid.UUID,
        *,
        expected_version: int,
        content: RateCardIn,
    ) -> RateCardView:
        """Replace a draft's limits and items whole."""
        card = await self._changeable(uow.session, principal, card_id, action="client.rate_card.update")
        if card.version != expected_version:
            raise _version_conflict()
        if card.status != SettingsStatus.DRAFT:
            raise locked_error()
        items = _clean_items(content.items)
        session = uow.session
        await session.execute(delete(ClientRateCardItem).where(ClientRateCardItem.rate_card_id == card.id))
        await self._insert_items(session, card, items)
        card.max_discount_percent = content.max_discount_percent
        card.default_dp_percent = content.default_dp_percent
        card.version += 1
        card.updated_at = self._clock.now()
        await session.flush()
        return (await rate_card_views(session, [card]))[0]

    async def activate(
        self, uow: UnitOfWork, principal: Principal, card_id: uuid.UUID, *, expected_version: int
    ) -> RateCardView:
        """Permission (403) → step-up (401) → version and status (409)."""
        session = uow.session
        card = await self._changeable(session, principal, card_id, action="client.rate_card.activate")
        if not self._has_fresh_mfa(principal):
            raise StepUpRequired()
        if card.version != expected_version:
            raise _version_conflict()
        if card.status != SettingsStatus.DRAFT:
            raise locked_error()
        await lock_unit_settings(session, RESOURCE_TYPE, card.business_unit_id)
        now = self._clock.now()
        retired = await retire_active(session, ClientRateCard, card.business_unit_id, now)
        card.status = SettingsStatus.ACTIVE.value
        card.activated_by = principal.user_id
        card.activated_at = now
        card.step_up_at = principal.session.auth_time
        card.updated_at = now
        card.version += 1
        await session.flush()
        uow.record(
            _event(
                principal,
                card,
                "client.rate_card.activated",
                {
                    "version_number": card.version_number,
                    "retired_id": None if retired is None else str(retired),
                    "step_up": True,
                },
            )
        )
        return (await rate_card_views(session, [card]))[0]

    # ------------------------------------------------------------------ helpers
    async def _insert_items(
        self, session: AsyncSession, card: ClientRateCard, items: Sequence[_CleanItem]
    ) -> None:
        now = self._clock.now()
        session.add_all(
            ClientRateCardItem(
                id=uuid.uuid4(),
                business_unit_id=card.business_unit_id,
                rate_card_id=card.id,
                position=position,
                code=item.code,
                kind=item.kind,
                name=item.name,
                description=item.description,
                unit_price=item.unit_price,
                currency_code="IDR",
                unit=item.unit,
                base_duration_s=item.base_duration_s,
                revision_allowance=item.revision_allowance,
                creates_video=item.creates_video,
                created_at=now,
            )
            for position, item in enumerate(items, start=1)
        )
        await session.flush()

    async def _changeable(
        self, session: AsyncSession, principal: Principal, card_id: uuid.UUID, *, action: str
    ) -> ClientRateCard:
        return await changeable(
            session,
            principal,
            ClientRateCard,
            card_id,
            Permission.CLIENTS_RATE_CARD_MANAGE,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )

"""Sales channels with their versioned platform fee and promos, and the unit's versioned discount policy
(docs/phase-5/DESIGN.md sections 5.5, 5.6 and 9).

* A channel is ``LANGSUNG`` (the counter) or ``MARKETPLACE`` (delivery apps). It starts with fee version 1 at
  0 %; a fee is published as a new version (0-50 %) and a ``LANGSUNG`` channel takes none (400
  ``FEE_NOT_ALLOWED``). Published versions never change.
* A promo is a percentage (1-90) of a channel's prices for a period of at most 92 days that starts no earlier
  than the current business day; two ``ACTIVE`` promos of a channel never overlap (409 ``PROMO_OVERLAP``).
  Publishing and ending one need a step-up (401 ``STEP_UP_REQUIRED``); a promo ends once.
* The discount policy is the highest manual discount (0-100 %) a cashier gives without another person's
  approval; a unit that never published one has 10.
Fees and promos change on the channel's lock, so versions and overlap checks never race.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, StepUpRequired, ValidationFailed
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.catalog import RecordStatus
from app.domains.kopi.records import add_unique, code_taken, event, version_conflict
from app.domains.kopi.text import clean_code, clean_name
from app.domains.kopi.units import changeable, require_kopi_unit, visible
from app.infrastructure.models import KopiChannel, KopiChannelFee, KopiChannelPromo, KopiDiscountPolicy

DEFAULT_DISCOUNT_PERCENT = 10
MAX_FEE_PERCENT = Decimal(50)
MAX_PROMO_DAYS = 92
CHANNEL_FIELDS = frozenset({"name", "status"})
_FEE_PLACES = Decimal("0.01")


class ChannelKind(StrEnum):
    LANGSUNG = "LANGSUNG"
    MARKETPLACE = "MARKETPLACE"


class PromoStatus(StrEnum):
    ACTIVE = "ACTIVE"
    ENDED = "ENDED"


class FeeNotAllowed(ValidationFailed):
    code, message = "FEE_NOT_ALLOWED", "A direct channel takes no platform fee."


@dataclass(frozen=True)
class ChannelView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    name: str
    kind: str
    status: str
    fee_percent: Decimal
    fee_version: int
    created_at: datetime
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class FeeView:
    id: uuid.UUID
    channel_id: uuid.UUID
    version_number: int
    fee_percent: Decimal
    created_at: datetime


@dataclass(frozen=True)
class PromoView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    channel_id: uuid.UUID
    promo_percent: int
    starts_on: date
    ends_on: date
    status: str
    created_at: datetime
    ended_at: datetime | None


@dataclass(frozen=True)
class PolicyView:
    business_unit_id: uuid.UUID
    max_manual_percent: int
    version_number: int | None  # None: the default, never published
    created_at: datetime | None


def _refuse(field: str, code: str) -> ValidationFailed:
    return ValidationFailed(field_errors=[FieldError(field=field, code=code)])


def promo_view(promo: KopiChannelPromo) -> PromoView:
    return PromoView(
        id=promo.id,
        business_unit_id=promo.business_unit_id,
        channel_id=promo.channel_id,
        promo_percent=promo.promo_percent,
        starts_on=promo.starts_on,
        ends_on=promo.ends_on,
        status=promo.status,
        created_at=promo.created_at,
        ended_at=promo.ended_at,
    )


async def current_fees(
    session: AsyncSession, channel_ids: builtins.list[uuid.UUID]
) -> dict[uuid.UUID, KopiChannelFee]:
    """Each channel's newest fee version."""
    if not channel_ids:
        return {}
    rows = (
        await session.execute(
            select(KopiChannelFee)
            .where(KopiChannelFee.channel_id.in_(channel_ids))
            .ext(distinct_on(KopiChannelFee.channel_id))
            .order_by(KopiChannelFee.channel_id, KopiChannelFee.version_number.desc())
        )
    ).scalars()
    return {fee.channel_id: fee for fee in rows}


async def active_promo(session: AsyncSession, channel_id: uuid.UUID, on: date) -> KopiChannelPromo | None:
    """The channel's ACTIVE promo whose period holds the business date ``on``, if any."""
    return (
        await session.execute(
            select(KopiChannelPromo).where(
                KopiChannelPromo.channel_id == channel_id,
                KopiChannelPromo.status == PromoStatus.ACTIVE.value,
                KopiChannelPromo.starts_on <= on,
                KopiChannelPromo.ends_on >= on,
            )
        )
    ).scalar_one_or_none()


async def current_policy(session: AsyncSession, business_unit_id: uuid.UUID) -> int:
    """The unit's highest manual discount without approval; 10 when it never published a policy."""
    value = (
        await session.execute(
            select(KopiDiscountPolicy.max_manual_percent)
            .where(KopiDiscountPolicy.business_unit_id == business_unit_id)
            .order_by(KopiDiscountPolicy.version_number.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return DEFAULT_DISCOUNT_PERCENT if value is None else int(value)


class ChannelService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ channels
    async def create_channel(
        self,
        uow: UnitOfWork,
        principal: Principal,
        business_unit_id: uuid.UUID,
        *,
        code: str,
        name: str,
        kind: str,
    ) -> ChannelView:
        await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_MANAGE, business_unit_id, action="kopi.channel.create"
        )
        await require_kopi_unit(uow.session, business_unit_id)
        clean = clean_code(code, field="code")
        if kind not in set(ChannelKind):
            raise _refuse("kind", "invalid_choice")
        now = self._clock.now()
        channel = KopiChannel(
            id=uuid.uuid4(),
            business_unit_id=business_unit_id,
            code=clean,
            name=clean_name(name),
            kind=kind,
            status=RecordStatus.ACTIVE.value,
            created_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
        )
        await add_unique(uow.session, channel, constraint="uq_kopi_channels_code", error=code_taken())
        fee = KopiChannelFee(
            id=uuid.uuid4(),
            business_unit_id=business_unit_id,
            channel_id=channel.id,
            version_number=1,
            fee_percent=Decimal("0.00"),
            created_by=principal.user_id,
            created_at=now,
        )
        uow.session.add(fee)
        await uow.session.flush()
        uow.record(
            event(
                principal,
                action="kopi.channel.created",
                resource_type="kopi_channel",
                resource_id=channel.id,
                business_unit_id=business_unit_id,
                metadata={"code": clean, "kind": kind},
            )
        )
        return self._view(channel, fee)

    async def update_channel(
        self,
        uow: UnitOfWork,
        principal: Principal,
        channel_id: uuid.UUID,
        *,
        expected_version: int,
        changes: Mapping[str, Any],
    ) -> ChannelView:
        unknown = set(changes) - CHANNEL_FIELDS
        if unknown or not changes:
            raise ValidationFailed(
                field_errors=[FieldError(field=f, code="not_editable") for f in sorted(unknown)]
                or [FieldError(field="body", code="no_changes")]
            )
        channel = await self._changeable(uow.session, principal, channel_id, action="kopi.channel.update")
        if channel.version != expected_version:
            raise version_conflict()
        updated: dict[str, Any] = {}
        if "name" in changes:
            if changes["name"] is None:
                raise _refuse("name", "null_not_allowed")
            updated["name"] = clean_name(changes["name"])
        if "status" in changes:
            if changes["status"] not in set(RecordStatus):
                raise _refuse("status", "invalid_choice")
            updated["status"] = changes["status"]
        changed = sorted(name for name, value in updated.items() if getattr(channel, name) != value)
        if changed:
            for name in changed:
                setattr(channel, name, updated[name])
            channel.version += 1
            channel.updated_at = self._clock.now()
            await uow.session.flush()
            uow.record(
                event(
                    principal,
                    action="kopi.channel.updated",
                    resource_type="kopi_channel",
                    resource_id=channel.id,
                    business_unit_id=channel.business_unit_id,
                    metadata={"changed": changed, "version": channel.version},
                )
            )
        fee = (await current_fees(uow.session, [channel.id]))[channel.id]
        return self._view(channel, fee)

    async def list_channels(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: str | None = None,
    ) -> builtins.list[ChannelView]:
        units = await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_READ, business_unit_id, action="kopi.channel.list"
        )
        statement = select(KopiChannel).where(KopiChannel.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(KopiChannel.status == status)
        channels = builtins.list(
            (await uow.session.execute(statement.order_by(KopiChannel.code, KopiChannel.id))).scalars()
        )
        fees = await current_fees(uow.session, [channel.id for channel in channels])
        return [self._view(channel, fees[channel.id]) for channel in channels]

    async def publish_fee(
        self, uow: UnitOfWork, principal: Principal, channel_id: uuid.UUID, *, fee_percent: Decimal
    ) -> FeeView:
        channel = await self._changeable(
            uow.session, principal, channel_id, action="kopi.channel_fee.publish"
        )
        if (
            not fee_percent.is_finite()
            or fee_percent != fee_percent.quantize(_FEE_PLACES)
            or not Decimal(0) <= fee_percent <= MAX_FEE_PERCENT
        ):
            raise _refuse("fee_percent", "out_of_range")
        if channel.kind == ChannelKind.LANGSUNG and fee_percent != 0:
            raise FeeNotAllowed(field_errors=[FieldError(field="fee_percent", code="not_allowed")])
        highest = (
            await uow.session.execute(
                select(func.max(KopiChannelFee.version_number)).where(KopiChannelFee.channel_id == channel.id)
            )
        ).scalar_one()
        fee = KopiChannelFee(
            id=uuid.uuid4(),
            business_unit_id=channel.business_unit_id,
            channel_id=channel.id,
            version_number=int(highest or 0) + 1,
            fee_percent=fee_percent.quantize(_FEE_PLACES),
            created_by=principal.user_id,
            created_at=self._clock.now(),
        )
        uow.session.add(fee)
        await uow.session.flush()
        uow.record(
            event(
                principal,
                action="kopi.channel_fee.published",
                resource_type="kopi_channel",
                resource_id=channel.id,
                business_unit_id=channel.business_unit_id,
                metadata={"version_number": fee.version_number, "fee_percent": f"{fee.fee_percent:f}"},
            )
        )
        return FeeView(
            id=fee.id,
            channel_id=channel.id,
            version_number=fee.version_number,
            fee_percent=fee.fee_percent,
            created_at=fee.created_at,
        )

    # ------------------------------------------------------------------ promos
    async def publish_promo(
        self,
        uow: UnitOfWork,
        principal: Principal,
        channel_id: uuid.UUID,
        *,
        promo_percent: int,
        starts_on: date,
        ends_on: date,
    ) -> PromoView:
        """Permission (403) → step-up (401) → the period and overlap rules."""
        session = uow.session
        channel = await self._changeable(session, principal, channel_id, action="kopi.channel_promo.publish")
        if not self._has_fresh_mfa(principal):
            raise StepUpRequired()
        if isinstance(promo_percent, bool) or not 1 <= promo_percent <= 90:
            raise _refuse("promo_percent", "out_of_range")
        today = await current_business_date(session, channel.business_unit_id, self._clock)
        if starts_on < today:
            raise _refuse("starts_on", "before_business_date")
        if ends_on < starts_on:
            raise _refuse("ends_on", "before_start")
        if (ends_on - starts_on).days > MAX_PROMO_DAYS:
            raise _refuse("ends_on", "period_too_long")
        overlapping = (
            await session.execute(
                select(KopiChannelPromo.id).where(
                    KopiChannelPromo.channel_id == channel.id,
                    KopiChannelPromo.status == PromoStatus.ACTIVE.value,
                    KopiChannelPromo.starts_on <= ends_on,
                    KopiChannelPromo.ends_on >= starts_on,
                )
            )
        ).first()
        if overlapping is not None:
            raise Conflict(
                "Another active promo of this channel covers part of the period.", code="PROMO_OVERLAP"
            )
        now = self._clock.now()
        promo = KopiChannelPromo(
            id=uuid.uuid4(),
            business_unit_id=channel.business_unit_id,
            channel_id=channel.id,
            promo_percent=promo_percent,
            starts_on=starts_on,
            ends_on=ends_on,
            status=PromoStatus.ACTIVE.value,
            created_by=principal.user_id,
            created_at=now,
            step_up_at=principal.session.auth_time,
            ended_by=None,
            ended_at=None,
            end_step_up_at=None,
        )
        session.add(promo)
        await session.flush()
        uow.record(
            event(
                principal,
                action="kopi.channel_promo.published",
                resource_type="kopi_channel_promo",
                resource_id=promo.id,
                business_unit_id=promo.business_unit_id,
                metadata={
                    "channel_id": str(channel.id),
                    "promo_percent": str(promo_percent),
                    "starts_on": starts_on.isoformat(),
                    "ends_on": ends_on.isoformat(),
                },
            )
        )
        return promo_view(promo)

    async def end_promo(self, uow: UnitOfWork, principal: Principal, promo_id: uuid.UUID) -> PromoView:
        """End an ACTIVE promo (step-up). Ending an ended promo changes and records nothing."""
        promo = await changeable(
            uow.session,
            principal,
            KopiChannelPromo,
            promo_id,
            Permission.KOPI_CATALOG_MANAGE,
            read=Permission.KOPI_CATALOG_READ,
            resource_type="kopi_channel_promo",
            authorizer=self._authorizer,
            action="kopi.channel_promo.end",
        )
        if not self._has_fresh_mfa(principal):
            raise StepUpRequired()
        if promo.status == PromoStatus.ACTIVE:
            promo.status = PromoStatus.ENDED.value
            promo.ended_by = principal.user_id
            promo.ended_at = self._clock.now()
            promo.end_step_up_at = principal.session.auth_time
            await uow.session.flush()
            uow.record(
                event(
                    principal,
                    action="kopi.channel_promo.ended",
                    resource_type="kopi_channel_promo",
                    resource_id=promo.id,
                    business_unit_id=promo.business_unit_id,
                    metadata={"channel_id": str(promo.channel_id)},
                )
            )
        return promo_view(promo)

    async def list_promos(
        self, uow: UnitOfWork, principal: Principal, channel_id: uuid.UUID
    ) -> builtins.list[PromoView]:
        channel = await self._visible(uow.session, principal, channel_id, action="kopi.channel_promo.list")
        rows = (
            await uow.session.execute(
                select(KopiChannelPromo)
                .where(KopiChannelPromo.channel_id == channel.id)
                .order_by(KopiChannelPromo.starts_on.desc(), KopiChannelPromo.created_at.desc())
            )
        ).scalars()
        return [promo_view(promo) for promo in rows]

    # ------------------------------------------------------------------ discount policy
    async def get_policy(
        self, uow: UnitOfWork, principal: Principal, business_unit_id: uuid.UUID
    ) -> PolicyView:
        await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_READ, business_unit_id, action="kopi.discount_policy.get"
        )
        await require_kopi_unit(uow.session, business_unit_id)
        policy = (
            await uow.session.execute(
                select(KopiDiscountPolicy)
                .where(KopiDiscountPolicy.business_unit_id == business_unit_id)
                .order_by(KopiDiscountPolicy.version_number.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if policy is None:
            return PolicyView(business_unit_id, DEFAULT_DISCOUNT_PERCENT, None, None)
        return PolicyView(
            business_unit_id, policy.max_manual_percent, policy.version_number, policy.created_at
        )

    async def publish_policy(
        self, uow: UnitOfWork, principal: Principal, business_unit_id: uuid.UUID, *, max_manual_percent: int
    ) -> PolicyView:
        await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_MANAGE, business_unit_id, action="kopi.discount_policy.publish"
        )
        await require_kopi_unit(uow.session, business_unit_id)
        if isinstance(max_manual_percent, bool) or not 0 <= max_manual_percent <= 100:
            raise _refuse("max_manual_percent", "out_of_range")
        session = uow.session
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"kopi-discount-policy:{business_unit_id}"},
        )
        highest = (
            await session.execute(
                select(func.max(KopiDiscountPolicy.version_number)).where(
                    KopiDiscountPolicy.business_unit_id == business_unit_id
                )
            )
        ).scalar_one()
        policy = KopiDiscountPolicy(
            id=uuid.uuid4(),
            business_unit_id=business_unit_id,
            version_number=int(highest or 0) + 1,
            max_manual_percent=max_manual_percent,
            created_by=principal.user_id,
            created_at=self._clock.now(),
        )
        session.add(policy)
        await session.flush()
        uow.record(
            event(
                principal,
                action="kopi.discount_policy.published",
                resource_type="kopi_discount_policy",
                resource_id=policy.id,
                business_unit_id=business_unit_id,
                metadata={
                    "version_number": policy.version_number,
                    "max_manual_percent": str(max_manual_percent),
                },
            )
        )
        return PolicyView(business_unit_id, max_manual_percent, policy.version_number, policy.created_at)

    # ------------------------------------------------------------------ shared
    def _view(self, channel: KopiChannel, fee: KopiChannelFee) -> ChannelView:
        return ChannelView(
            id=channel.id,
            business_unit_id=channel.business_unit_id,
            code=channel.code,
            name=channel.name,
            kind=channel.kind,
            status=channel.status,
            fee_percent=fee.fee_percent,
            fee_version=fee.version_number,
            created_at=channel.created_at,
            updated_at=channel.updated_at,
            version=channel.version,
        )

    async def _changeable(
        self, session: AsyncSession, principal: Principal, channel_id: uuid.UUID, *, action: str
    ) -> KopiChannel:
        return await changeable(
            session,
            principal,
            KopiChannel,
            channel_id,
            Permission.KOPI_CATALOG_MANAGE,
            read=Permission.KOPI_CATALOG_READ,
            resource_type="kopi_channel",
            authorizer=self._authorizer,
            action=action,
        )

    async def _visible(
        self, session: AsyncSession, principal: Principal, channel_id: uuid.UUID, *, action: str
    ) -> KopiChannel:
        return await visible(
            session,
            principal,
            KopiChannel,
            channel_id,
            Permission.KOPI_CATALOG_READ,
            authorizer=self._authorizer,
            action=action,
        )

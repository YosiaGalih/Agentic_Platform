"""Versioned selling prices of a Kopi product (docs/phase-5/DESIGN.md sections 5.7 and 6).

A price version holds the base price, optional prices per channel, and the add-on of each option code; the
newest version is the price, and a version never changes once published. Money is whole rupiah: a price is
1-10 000 000, an add-on 0-10 000 000. An add-on names an option code of the product's DRAFT or ACTIVE recipe
(400 ``UNKNOWN_OPTION_CODE`` otherwise), and a channel price an ACTIVE channel of the product's unit.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import FieldError, ValidationFailed
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.pricing import rupiah_text
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.catalog import RecordStatus
from app.domains.kopi.records import event
from app.domains.kopi.units import changeable, visible
from app.infrastructure.models import (
    KopiChannel,
    KopiOption,
    KopiOptionPrice,
    KopiProduct,
    KopiProductChannelPrice,
    KopiProductPrice,
    KopiRecipe,
)

MIN_PRICE = Decimal(1)
MAX_PRICE = Decimal(10_000_000)


class UnknownOptionCode(ValidationFailed):
    code, message = "UNKNOWN_OPTION_CODE", "An add-on names an option the product's recipe does not have."


@dataclass(frozen=True)
class PriceInput:
    base_price: Decimal
    channel_prices: Sequence[tuple[uuid.UUID, Decimal]] = ()
    option_add_ons: Sequence[tuple[str, Decimal]] = ()


@dataclass(frozen=True)
class PriceView:
    id: uuid.UUID
    product_id: uuid.UUID
    version_number: int
    base_price: Decimal
    channel_prices: builtins.list[tuple[uuid.UUID, Decimal]]
    option_add_ons: builtins.list[tuple[str, Decimal]]
    created_at: datetime


@dataclass(frozen=True)
class ResolvedPrice:
    """What one unit of a product costs on a channel now, and the add-on of each option code."""

    price_id: uuid.UUID
    unit_price: Decimal
    add_ons: Mapping[str, Decimal] = field(default_factory=dict)


def _refuse(field_name: str, code: str) -> ValidationFailed:
    return ValidationFailed(field_errors=[FieldError(field=field_name, code=code)])


def _money(value: Decimal, field_name: str, *, minimum: Decimal) -> Decimal:
    if not value.is_finite() or value != value.to_integral_value() or not minimum <= value <= MAX_PRICE:
        raise _refuse(field_name, "out_of_range")
    return value


async def option_codes(session: AsyncSession, product_id: uuid.UUID) -> set[str]:
    """The option codes of the product's DRAFT and ACTIVE recipes."""
    rows = await session.execute(
        select(KopiOption.code)
        .join(KopiRecipe, KopiRecipe.id == KopiOption.recipe_id)
        .where(KopiRecipe.product_id == product_id, KopiRecipe.status.in_(("DRAFT", "ACTIVE")))
    )
    return {code for (code,) in rows}


async def _views(session: AsyncSession, prices: Sequence[KopiProductPrice]) -> builtins.list[PriceView]:
    ids = [price.id for price in prices]
    channel_rows = (
        (
            await session.execute(
                select(KopiProductChannelPrice).where(KopiProductChannelPrice.price_id.in_(ids))
            )
        )
        .scalars()
        .all()
        if ids
        else []
    )
    option_rows = (
        (await session.execute(select(KopiOptionPrice).where(KopiOptionPrice.price_id.in_(ids))))
        .scalars()
        .all()
        if ids
        else []
    )
    return [
        PriceView(
            id=price.id,
            product_id=price.product_id,
            version_number=price.version_number,
            base_price=price.base_price,
            channel_prices=sorted(
                ((row.channel_id, row.price) for row in channel_rows if row.price_id == price.id),
                key=lambda pair: str(pair[0]),
            ),
            option_add_ons=sorted(
                (row.option_code, row.add_on) for row in option_rows if row.price_id == price.id
            ),
            created_at=price.created_at,
        )
        for price in prices
    ]


async def current_price(
    session: AsyncSession, product_id: uuid.UUID, channel_id: uuid.UUID
) -> ResolvedPrice | None:
    """The newest price version of the product: its channel price on ``channel_id`` if it has one, else its
    base price. ``None`` when the product was never priced."""
    price = (
        await session.execute(
            select(KopiProductPrice)
            .where(KopiProductPrice.product_id == product_id)
            .order_by(KopiProductPrice.version_number.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if price is None:
        return None
    on_channel = (
        await session.execute(
            select(KopiProductChannelPrice.price).where(
                KopiProductChannelPrice.price_id == price.id, KopiProductChannelPrice.channel_id == channel_id
            )
        )
    ).scalar_one_or_none()
    add_ons = await session.execute(
        select(KopiOptionPrice.option_code, KopiOptionPrice.add_on).where(
            KopiOptionPrice.price_id == price.id
        )
    )
    return ResolvedPrice(
        price_id=price.id,
        unit_price=price.base_price if on_channel is None else on_channel,
        add_ons={row.option_code: row.add_on for row in add_ons},
    )


async def current_prices(
    session: AsyncSession, product_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, PriceView]:
    """Each product's newest price version; a product that was never priced is left out."""
    if not product_ids:
        return {}
    newest = (
        (
            await session.execute(
                select(KopiProductPrice)
                .where(KopiProductPrice.product_id.in_(product_ids))
                .ext(distinct_on(KopiProductPrice.product_id))
                .order_by(KopiProductPrice.product_id, KopiProductPrice.version_number.desc())
            )
        )
        .scalars()
        .all()
    )
    return {view.product_id: view for view in await _views(session, newest)}


class PriceService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def publish(
        self, uow: UnitOfWork, principal: Principal, product_id: uuid.UUID, new: PriceInput
    ) -> PriceView:
        session = uow.session
        # The product's lock serialises its version numbers.
        product = await changeable(
            session,
            principal,
            KopiProduct,
            product_id,
            Permission.KOPI_CATALOG_MANAGE,
            read=Permission.KOPI_CATALOG_READ,
            resource_type="kopi_product",
            authorizer=self._authorizer,
            action="kopi.price.publish",
        )
        base_price = _money(new.base_price, "base_price", minimum=MIN_PRICE)
        channel_prices: builtins.list[tuple[uuid.UUID, Decimal]] = []
        seen_channels: set[uuid.UUID] = set()
        for index, (channel_id, amount) in enumerate(new.channel_prices):
            where = f"channel_prices[{index}]"
            if channel_id in seen_channels:
                raise _refuse(f"{where}.channel_id", "duplicate")
            seen_channels.add(channel_id)
            status = (
                await session.execute(
                    select(KopiChannel.status).where(
                        KopiChannel.id == channel_id, KopiChannel.business_unit_id == product.business_unit_id
                    )
                )
            ).scalar_one_or_none()
            if status != RecordStatus.ACTIVE:
                raise _refuse(f"{where}.channel_id", "channel_not_active")
            channel_prices.append((channel_id, _money(amount, f"{where}.price", minimum=MIN_PRICE)))
        add_ons: builtins.list[tuple[str, Decimal]] = []
        known = await option_codes(session, product.id)
        seen_codes: set[str] = set()
        for index, (code, add_on) in enumerate(new.option_add_ons):
            where = f"option_add_ons[{index}]"
            if code in seen_codes:
                raise _refuse(f"{where}.option_code", "duplicate")
            seen_codes.add(code)
            if code not in known:
                raise UnknownOptionCode(
                    field_errors=[FieldError(field=f"{where}.option_code", code="unknown")]
                )
            add_ons.append((code, _money(add_on, f"{where}.add_on", minimum=Decimal(0))))

        highest = (
            await session.execute(
                select(func.max(KopiProductPrice.version_number)).where(
                    KopiProductPrice.product_id == product.id
                )
            )
        ).scalar_one()
        price = KopiProductPrice(
            id=uuid.uuid4(),
            business_unit_id=product.business_unit_id,
            product_id=product.id,
            version_number=int(highest or 0) + 1,
            base_price=base_price,
            currency_code="IDR",
            created_by=principal.user_id,
            created_at=self._clock.now(),
        )
        session.add(price)
        await session.flush()
        for channel_id, amount in channel_prices:
            session.add(
                KopiProductChannelPrice(
                    id=uuid.uuid4(),
                    business_unit_id=product.business_unit_id,
                    price_id=price.id,
                    channel_id=channel_id,
                    price=amount,
                )
            )
        for code, add_on in add_ons:
            session.add(
                KopiOptionPrice(
                    id=uuid.uuid4(),
                    business_unit_id=product.business_unit_id,
                    price_id=price.id,
                    option_code=code,
                    add_on=add_on,
                )
            )
        await session.flush()
        uow.record(
            event(
                principal,
                action="kopi.price.published",
                resource_type="kopi_product",
                resource_id=product.id,
                business_unit_id=product.business_unit_id,
                metadata={"version_number": price.version_number, "base_price": rupiah_text(base_price)},
            )
        )
        return (await _views(session, [price]))[0]

    async def list(
        self, uow: UnitOfWork, principal: Principal, product_id: uuid.UUID
    ) -> builtins.list[PriceView]:
        product = await visible(
            uow.session,
            principal,
            KopiProduct,
            product_id,
            Permission.KOPI_CATALOG_READ,
            authorizer=self._authorizer,
            action="kopi.price.list",
        )
        prices = (
            (
                await uow.session.execute(
                    select(KopiProductPrice)
                    .where(KopiProductPrice.product_id == product.id)
                    .order_by(KopiProductPrice.version_number.desc())
                )
            )
            .scalars()
            .all()
        )
        return await _views(uow.session, prices)

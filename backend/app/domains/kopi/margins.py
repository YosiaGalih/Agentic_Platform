"""What one unit of a product leaves on each channel: its price there, less the channel's fee, less the HPP.

One calculation for the HPP preview (``drafts.py``) and the thin-margin recommendation
(docs/phase-6/DESIGN.md section 5.3), so both show the same rupiah. Promotions and discounts are left out.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.kopi import costing
from app.domains.kopi.catalog import ProductKind, RecordStatus
from app.domains.kopi.channels import current_fees
from app.domains.kopi.costing import CostingRejected
from app.domains.kopi.menu import active_sale_recipes
from app.domains.kopi.prices import PriceView, current_prices
from app.domains.kopi.recipes import GroupRule, LoadedOption, LoadedRecipe, loaded
from app.infrastructure.models import KopiChannel, KopiProduct, KopiStockBalance

_ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class ChannelPrice:
    """One unit with its chosen options on one ACTIVE channel."""

    channel_id: uuid.UUID
    code: str
    name: str
    fee_percent: Decimal | None
    add_on: Decimal
    price: Decimal | None  # with the add-ons; None while the product was never priced


@dataclass(frozen=True, slots=True)
class DefaultMargin:
    """A product with its default options on one channel; None where a price, a fee or a cost is missing."""

    product_id: uuid.UUID
    product_name: str
    channel_id: uuid.UUID
    channel_name: str
    price: Decimal | None
    margin: Decimal | None


@dataclass(frozen=True)
class PriceList:
    channels: Sequence[KopiChannel]
    fees: Mapping[uuid.UUID, Decimal]
    prices: Mapping[uuid.UUID, PriceView]  # each product's newest version

    def of(self, product_id: uuid.UUID, chosen: Sequence[LoadedOption]) -> list[ChannelPrice]:
        """Per channel, by code: the channel price if the product has one, else its base price, plus the
        add-ons of the chosen options."""
        version = self.prices.get(product_id)
        add_ons = {} if version is None else dict(version.option_add_ons)
        on_channel = {} if version is None else dict(version.channel_prices)
        add_on = sum((add_ons.get(option.code, _ZERO) for option in chosen), _ZERO)
        return [
            ChannelPrice(
                channel_id=channel.id,
                code=channel.code,
                name=channel.name,
                fee_percent=self.fees.get(channel.id),
                add_on=add_on,
                price=None if version is None else on_channel.get(channel.id, version.base_price) + add_on,
            )
            for channel in self.channels
        ]


async def price_list(
    session: AsyncSession, business_unit_id: uuid.UUID, product_ids: Sequence[uuid.UUID]
) -> PriceList:
    channels = (
        (
            await session.execute(
                select(KopiChannel)
                .where(
                    KopiChannel.business_unit_id == business_unit_id,
                    KopiChannel.status == RecordStatus.ACTIVE.value,
                )
                .order_by(KopiChannel.code)
            )
        )
        .scalars()
        .all()
    )
    fees = await current_fees(session, [channel.id for channel in channels])
    return PriceList(
        channels=channels,
        fees={channel_id: fee.fee_percent for channel_id, fee in fees.items()},
        prices=await current_prices(session, product_ids),
    )


def selection(recipe: LoadedRecipe, codes: Sequence[str]) -> list[LoadedOption] | None:
    """The named options and, in each group none of them is in, its default, in recipe order; ``None`` when
    the recipe no longer allows the choice (an unknown code, two in a choose-one group, too many add-ons)."""
    named = set(codes)
    if named - {option.code for group in recipe.groups for option in group.options}:
        return None
    chosen: list[LoadedOption] = []
    for group in recipe.groups:
        picked = [option for option in group.options if option.code in named] or [
            option for option in group.options if option.is_default
        ]
        if group.rule == GroupRule.PILIH_SATU and len(picked) != 1:
            return None
        if group.rule == GroupRule.TAMBAHAN and len(picked) > group.max_select:
            return None
        chosen.extend(picked)
    return chosen


async def averages(session: AsyncSession, item_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    ids = list(item_ids)
    found = {
        row.item_id: row.avg_cost
        for row in await session.execute(
            select(KopiStockBalance.item_id, KopiStockBalance.avg_cost).where(
                KopiStockBalance.item_id.in_(ids)
            )
        )
    }
    return {item_id: found.get(item_id, _ZERO) for item_id in ids}


def unit_hpp(
    kind: str, used: Mapping[uuid.UUID, Decimal], waste_percent: Decimal, avg: Mapping[uuid.UUID, Decimal]
) -> Decimal:
    if kind == ProductKind.STOK.value:
        (item_id,) = used  # a STOK product's HPP is its item's average, as an order records it
        return avg[item_id].quantize(costing.VALUE, rounding=ROUND_HALF_UP)
    return costing.racik_hpp(used, waste_percent, avg)


def margin(price: Decimal | None, fee_percent: Decimal | None, hpp: Decimal) -> Decimal | None:
    if price is None or fee_percent is None:
        return None
    return costing.unit_margin(price, fee_percent, hpp)


def _default_use(
    product: KopiProduct, recipe: LoadedRecipe | None
) -> tuple[list[LoadedOption], dict[uuid.UUID, Decimal], Decimal] | None:
    """The default options, what one unit uses, and the recipe's waste; None when it cannot be made."""
    if product.kind == ProductKind.STOK.value:
        return None if product.stock_item_id is None else ([], {product.stock_item_id: Decimal(1)}, _ZERO)
    chosen = None if recipe is None else selection(recipe, ())
    if recipe is None or chosen is None:
        return None
    try:
        return chosen, costing.usage(recipe.lines, [option.deltas for option in chosen]), recipe.waste_percent
    except CostingRejected:
        return None


async def default_margins(session: AsyncSession, business_unit_id: uuid.UUID) -> list[DefaultMargin]:
    """Every ACTIVE product of the unit on every ACTIVE channel, by product name and channel code. An HPP of
    zero means no cost is known yet, so there is no margin to judge."""
    products = (
        (
            await session.execute(
                select(KopiProduct)
                .where(
                    KopiProduct.business_unit_id == business_unit_id,
                    KopiProduct.status == RecordStatus.ACTIVE.value,
                )
                .order_by(KopiProduct.name, KopiProduct.id)
            )
        )
        .scalars()
        .all()
    )
    if not products:
        return []
    recipes = await active_sale_recipes(session, [p.id for p in products if p.kind == ProductKind.RACIK])
    prices = await price_list(session, business_unit_id, [product.id for product in products])
    uses = {
        product.id: _default_use(
            product, None if (recipe := recipes.get(product.id)) is None else loaded(recipe)
        )
        for product in products
    }
    avg = await averages(session, {item for use in uses.values() if use is not None for item in use[1]})
    found: list[DefaultMargin] = []
    for product in products:
        use = uses[product.id]
        chosen, used, waste = use if use is not None else ([], {}, _ZERO)
        hpp = _ZERO if use is None else unit_hpp(product.kind, used, waste, avg)
        found.extend(
            DefaultMargin(
                product_id=product.id,
                product_name=product.name,
                channel_id=row.channel_id,
                channel_name=row.name,
                price=row.price,
                margin=margin(row.price, row.fee_percent, hpp) if hpp > 0 else None,
            )
            for row in prices.of(product.id, chosen)
        )
    return found

"""The cashier's menu (docs/phase-5/DESIGN.md sections 5.3 and 6; plan Task 9).

* Reading the menu needs ``kopi.orders.manage`` or ``kopi.catalog.read`` in the unit. The channel is one of
  the unit's ACTIVE channels (400 ``channel_id`` ``unknown`` or ``not_active`` otherwise).
* Every ACTIVE product is listed, by its position and then its name, with what one unit costs on the channel
  now (its newest price version: the channel price if it has one, else the base price). A product is
  ``sellable`` when it has a price and, for ``RACIK``, an active recipe; an unpriced product shows no price.
* A ``RACIK`` product lists its recipe's option groups and options, each option with its add-on from the same
  price version (``None`` when that version names no add-on for it: such an option cannot be ordered). A
  ``STOK`` product shows the stock of its finished-goods item instead.
* Nothing here is a cost: the menu never shows an average or an HPP.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import FieldError, ValidationFailed
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.catalog import ProductKind, RecordStatus
from app.domains.kopi.prices import prices_on_channel
from app.domains.kopi.recipes import RecipeStatus, RecipeView, _views
from app.domains.kopi.units import require_kopi_unit
from app.infrastructure.models import KopiChannel, KopiProduct, KopiRecipe, KopiStockBalance


@dataclass(frozen=True)
class MenuOption:
    id: uuid.UUID
    code: str
    name: str
    is_default: bool
    add_on: Decimal | None


@dataclass(frozen=True)
class MenuGroup:
    code: str
    name: str
    rule: str
    max_select: int
    options: tuple[MenuOption, ...]


@dataclass(frozen=True)
class MenuProduct:
    id: uuid.UUID
    code: str
    name: str
    kind: str
    unit_price: Decimal | None
    sellable: bool
    on_hand: Decimal | None  # STOK only
    groups: tuple[MenuGroup, ...]


@dataclass(frozen=True)
class MenuView:
    business_unit_id: uuid.UUID
    channel_id: uuid.UUID
    products: tuple[MenuProduct, ...]


async def order_channel(
    session: AsyncSession, business_unit_id: uuid.UUID, channel_id: uuid.UUID
) -> KopiChannel:
    """One of the unit's ACTIVE channels (400 ``channel_id`` ``unknown`` or ``not_active``)."""
    channel = (
        await session.execute(
            select(KopiChannel).where(
                KopiChannel.id == channel_id, KopiChannel.business_unit_id == business_unit_id
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        raise ValidationFailed(field_errors=[FieldError(field="channel_id", code="unknown")])
    if channel.status != RecordStatus.ACTIVE.value:
        raise ValidationFailed(field_errors=[FieldError(field="channel_id", code="not_active")])
    return channel


async def active_sale_recipes(
    session: AsyncSession, product_ids: list[uuid.UUID]
) -> dict[uuid.UUID, RecipeView]:
    """The active recipe of each product that has one, with its names and positions."""
    if not product_ids:
        return {}
    recipes = (
        (
            await session.execute(
                select(KopiRecipe).where(
                    KopiRecipe.product_id.in_(product_ids), KopiRecipe.status == RecipeStatus.ACTIVE.value
                )
            )
        )
        .scalars()
        .all()
    )
    views = await _views(session, recipes)
    return {view.product_id: view for view in views if view.product_id is not None}


class MenuService:
    def __init__(self, *, authorizer: Authorizer) -> None:
        self._authorizer = authorizer

    async def menu(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID, channel_id: uuid.UUID
    ) -> MenuView:
        if not principal.can_in_business_unit(Permission.KOPI_ORDERS_MANAGE, business_unit_id):
            await self._authorizer.units_for(
                principal, Permission.KOPI_CATALOG_READ, business_unit_id, action="kopi.menu.read"
            )
        session = uow.session
        await require_kopi_unit(session, business_unit_id)
        await order_channel(session, business_unit_id, channel_id)
        products = (
            (
                await session.execute(
                    select(KopiProduct)
                    .where(
                        KopiProduct.business_unit_id == business_unit_id,
                        KopiProduct.status == RecordStatus.ACTIVE.value,
                    )
                    .order_by(KopiProduct.position, KopiProduct.name, KopiProduct.id)
                )
            )
            .scalars()
            .all()
        )
        recipes = await active_sale_recipes(session, [p.id for p in products if p.kind == ProductKind.RACIK])
        stock_ids = [p.stock_item_id for p in products if p.stock_item_id is not None]
        on_hand = (
            {
                row.item_id: row.on_hand
                for row in await session.execute(
                    select(KopiStockBalance.item_id, KopiStockBalance.on_hand).where(
                        KopiStockBalance.item_id.in_(stock_ids)
                    )
                )
            }
            if stock_ids
            else {}
        )
        prices = await prices_on_channel(session, [p.id for p in products], channel_id)
        listed: list[MenuProduct] = []
        for product in products:
            price = prices.get(product.id)
            recipe = recipes.get(product.id)
            add_ons = price.add_ons if price is not None else {}
            groups = (
                tuple(
                    MenuGroup(
                        code=group.code,
                        name=group.name,
                        rule=group.rule,
                        max_select=group.max_select,
                        options=tuple(
                            MenuOption(
                                id=option.id,
                                code=option.code,
                                name=option.name,
                                is_default=option.is_default,
                                add_on=add_ons.get(option.code),
                            )
                            for option in group.options
                        ),
                    )
                    for group in recipe.groups
                )
                if recipe is not None
                else ()
            )
            is_stok = product.kind == ProductKind.STOK
            listed.append(
                MenuProduct(
                    id=product.id,
                    code=product.code,
                    name=product.name,
                    kind=product.kind,
                    unit_price=None if price is None else price.unit_price,
                    sellable=price is not None and (is_stok or recipe is not None),
                    on_hand=(
                        on_hand.get(product.stock_item_id, Decimal(0))
                        if is_stok and product.stock_item_id is not None
                        else None
                    ),
                    groups=groups,
                )
            )
        return MenuView(business_unit_id=business_unit_id, channel_id=channel_id, products=tuple(listed))

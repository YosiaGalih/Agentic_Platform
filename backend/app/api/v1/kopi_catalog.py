"""KOPI BUKA TUTUP settings, catalog, channels and prices (docs/phase-5/DESIGN.md sections 5, 9 and 11).

Reads need ``kopi.catalog.read`` and changes ``kopi.catalog.manage`` in the unit; publishing or ending a
channel promo also needs a recent step-up (401 ``STEP_UP_REQUIRED``).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.kopi_schemas import (
    ChannelCreate,
    ChannelListOut,
    ChannelOut,
    ChannelPriceOut,
    ChannelUpdate,
    DiscountPolicyCreate,
    DiscountPolicyOut,
    FeeCreate,
    FeeOut,
    ItemCreate,
    ItemKindName,
    ItemListOut,
    ItemOut,
    ItemUpdate,
    OptionAddOnOut,
    PriceCreate,
    PriceListOut,
    PriceOut,
    ProductCreate,
    ProductListOut,
    ProductOut,
    ProductUpdate,
    PromoCreate,
    PromoListOut,
    PromoOut,
    SettingsOut,
    SettingsUpdate,
    StatusName,
    SupplierCreate,
    SupplierListOut,
    SupplierOut,
    SupplierUpdate,
)
from app.domains.clients.pricing import rupiah_text
from app.domains.kopi.catalog import (
    ItemInput,
    ItemView,
    ProductInput,
    ProductView,
    SupplierInput,
    SupplierView,
)
from app.domains.kopi.channels import ChannelView, PolicyView, PromoView
from app.domains.kopi.prices import PriceInput, PriceView
from app.domains.kopi.quantities import parse_quantity, percent_text, quantity_text
from app.domains.kopi.settings import SettingsView

router = APIRouter(prefix="/kopi", tags=["kopi"])


def _quantity(value: str | None) -> Decimal | None:
    return None if value is None else parse_quantity(value)


def _changes(body: ItemUpdate | ProductUpdate | SupplierUpdate | ChannelUpdate) -> dict[str, object]:
    fields = body.model_fields_set - {"expected_version"}
    return {name: getattr(body, name) for name in fields}


def settings_out(view: SettingsView) -> SettingsOut:
    return SettingsOut(
        business_unit_id=view.business_unit_id,
        day_cutoff_hour=view.day_cutoff_hour,
        business_date=view.business_date,
    )


def item_out(item: ItemView) -> ItemOut:
    return ItemOut(
        id=item.id,
        business_unit_id=item.business_unit_id,
        code=item.code,
        name=item.name,
        kind=item.kind,
        base_unit=item.base_unit,
        purchase_unit_name=item.purchase_unit_name,
        purchase_factor=None if item.purchase_factor is None else quantity_text(item.purchase_factor),
        min_stock=quantity_text(item.min_stock),
        status=item.status,
        created_at=item.created_at,
        updated_at=item.updated_at,
        version=item.version,
    )


def product_out(product: ProductView) -> ProductOut:
    return ProductOut(
        id=product.id,
        business_unit_id=product.business_unit_id,
        code=product.code,
        name=product.name,
        kind=product.kind,
        stock_item_id=product.stock_item_id,
        position=product.position,
        status=product.status,
        created_at=product.created_at,
        updated_at=product.updated_at,
        version=product.version,
    )


def supplier_out(supplier: SupplierView) -> SupplierOut:
    return SupplierOut(
        id=supplier.id,
        business_unit_id=supplier.business_unit_id,
        name=supplier.name,
        note=supplier.note,
        status=supplier.status,
        created_at=supplier.created_at,
        updated_at=supplier.updated_at,
        version=supplier.version,
    )


def channel_out(channel: ChannelView) -> ChannelOut:
    return ChannelOut(
        id=channel.id,
        business_unit_id=channel.business_unit_id,
        code=channel.code,
        name=channel.name,
        kind=channel.kind,
        status=channel.status,
        fee_percent=percent_text(channel.fee_percent),
        fee_version=channel.fee_version,
        created_at=channel.created_at,
        updated_at=channel.updated_at,
        version=channel.version,
    )


def promo_out(promo: PromoView) -> PromoOut:
    return PromoOut(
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


def policy_out(policy: PolicyView) -> DiscountPolicyOut:
    return DiscountPolicyOut(
        business_unit_id=policy.business_unit_id,
        max_manual_percent=policy.max_manual_percent,
        version_number=policy.version_number,
        created_at=policy.created_at,
    )


def price_out(price: PriceView) -> PriceOut:
    return PriceOut(
        id=price.id,
        product_id=price.product_id,
        version_number=price.version_number,
        base_price=rupiah_text(price.base_price),
        currency_code="IDR",
        channel_prices=[
            ChannelPriceOut(channel_id=channel_id, price=rupiah_text(amount))
            for channel_id, amount in price.channel_prices
        ],
        option_add_ons=[
            OptionAddOnOut(option_code=code, add_on=rupiah_text(add_on))
            for code, add_on in price.option_add_ons
        ],
        created_at=price.created_at,
    )


# ---------------------------------------------------------------------- settings
@router.get("/settings", response_model=SettingsOut)
async def get_settings(
    business_unit_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> SettingsOut:
    """The cut-off hour and today's business date in the unit."""
    return settings_out(await services.kopi_settings.get(uow, principal, business_unit_id))


@router.put("/settings", response_model=SettingsOut)
async def update_settings(
    body: SettingsUpdate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> SettingsOut:
    view = await services.kopi_settings.update(
        uow, principal, body.business_unit_id, day_cutoff_hour=body.day_cutoff_hour
    )
    await uow.commit()
    return settings_out(view)


# ---------------------------------------------------------------------- items
@router.get("/items", response_model=ItemListOut)
async def list_items(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    kind: ItemKindName | None = None,
    status: StatusName | None = None,
) -> ItemListOut:
    """By code. Stock levels are read from the inventory routes."""
    items = await services.kopi_catalog.list_items(
        uow, principal, business_unit_id=business_unit_id, kind=kind, status=status
    )
    return ItemListOut(items=[item_out(item) for item in items])


@router.post("/items", status_code=201, response_model=ItemOut)
async def create_item(
    body: ItemCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ItemOut:
    """409 ``CODE_TAKEN``; 400 ``CODE_RESERVED`` for ``PJ_`` codes; 409 ``NOT_A_KOPI_UNIT``."""
    item = await services.kopi_catalog.create_item(
        uow,
        principal,
        ItemInput(
            business_unit_id=body.business_unit_id,
            code=body.code,
            name=body.name,
            kind=body.kind,
            base_unit=body.base_unit,
            purchase_unit_name=body.purchase_unit_name,
            purchase_factor=_quantity(body.purchase_factor),
            min_stock=parse_quantity(body.min_stock),
        ),
    )
    await uow.commit()
    return item_out(item)


@router.patch("/items/{item_id}", response_model=ItemOut)
async def update_item(
    item_id: uuid.UUID, body: ItemUpdate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ItemOut:
    """409 ``ITEM_IN_USE`` when archiving an item an active recipe uses; 409 ``VERSION_CONFLICT``."""
    changes = _changes(body)
    for name in ("min_stock", "purchase_factor"):
        if name in changes:
            changes[name] = _quantity(getattr(body, name))
    item = await services.kopi_catalog.update_item(
        uow, principal, item_id, expected_version=body.expected_version, changes=changes
    )
    await uow.commit()
    return item_out(item)


# ---------------------------------------------------------------------- products
@router.get("/products", response_model=ProductListOut)
async def list_products(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: StatusName | None = None,
) -> ProductListOut:
    """By position, then code."""
    products = await services.kopi_catalog.list_products(
        uow, principal, business_unit_id=business_unit_id, status=status
    )
    return ProductListOut(items=[product_out(product) for product in products])


@router.post("/products", status_code=201, response_model=ProductOut)
async def create_product(
    body: ProductCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ProductOut:
    """A ``STOK`` product also makes its finished-goods item ``PJ_<code>``."""
    product = await services.kopi_catalog.create_product(
        uow,
        principal,
        ProductInput(
            business_unit_id=body.business_unit_id,
            code=body.code,
            name=body.name,
            kind=body.kind,
            position=body.position,
        ),
    )
    await uow.commit()
    return product_out(product)


@router.patch("/products/{product_id}", response_model=ProductOut)
async def update_product(
    product_id: uuid.UUID, body: ProductUpdate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ProductOut:
    product = await services.kopi_catalog.update_product(
        uow, principal, product_id, expected_version=body.expected_version, changes=_changes(body)
    )
    await uow.commit()
    return product_out(product)


@router.get("/products/{product_id}/prices", response_model=PriceListOut)
async def list_prices(
    product_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PriceListOut:
    """Newest version first; the first one is the price."""
    prices = await services.kopi_prices.list(uow, principal, product_id)
    return PriceListOut(items=[price_out(price) for price in prices])


@router.post("/products/{product_id}/prices", status_code=201, response_model=PriceOut)
async def publish_price(
    product_id: uuid.UUID, body: PriceCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PriceOut:
    """A new price version. 400 ``UNKNOWN_OPTION_CODE`` for an add-on the product's recipe lacks."""
    price = await services.kopi_prices.publish(
        uow,
        principal,
        product_id,
        PriceInput(
            base_price=Decimal(body.base_price),
            channel_prices=[(row.channel_id, Decimal(row.price)) for row in body.channel_prices],
            option_add_ons=[(row.option_code, Decimal(row.add_on)) for row in body.option_add_ons],
        ),
    )
    await uow.commit()
    return price_out(price)


# ---------------------------------------------------------------------- suppliers
@router.get("/suppliers", response_model=SupplierListOut)
async def list_suppliers(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: StatusName | None = None,
) -> SupplierListOut:
    suppliers = await services.kopi_catalog.list_suppliers(
        uow, principal, business_unit_id=business_unit_id, status=status
    )
    return SupplierListOut(items=[supplier_out(supplier) for supplier in suppliers])


@router.post("/suppliers", status_code=201, response_model=SupplierOut)
async def create_supplier(
    body: SupplierCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> SupplierOut:
    supplier = await services.kopi_catalog.create_supplier(
        uow, principal, SupplierInput(business_unit_id=body.business_unit_id, name=body.name, note=body.note)
    )
    await uow.commit()
    return supplier_out(supplier)


@router.patch("/suppliers/{supplier_id}", response_model=SupplierOut)
async def update_supplier(
    supplier_id: uuid.UUID, body: SupplierUpdate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> SupplierOut:
    supplier = await services.kopi_catalog.update_supplier(
        uow, principal, supplier_id, expected_version=body.expected_version, changes=_changes(body)
    )
    await uow.commit()
    return supplier_out(supplier)


# ---------------------------------------------------------------------- channels
@router.get("/channels", response_model=ChannelListOut)
async def list_channels(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: StatusName | None = None,
) -> ChannelListOut:
    """Each channel with its current platform fee."""
    channels = await services.kopi_channels.list_channels(
        uow, principal, business_unit_id=business_unit_id, status=status
    )
    return ChannelListOut(items=[channel_out(channel) for channel in channels])


@router.post("/channels", status_code=201, response_model=ChannelOut)
async def create_channel(
    body: ChannelCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ChannelOut:
    """Starts with fee version 1 at 0 %."""
    channel = await services.kopi_channels.create_channel(
        uow, principal, body.business_unit_id, code=body.code, name=body.name, kind=body.kind
    )
    await uow.commit()
    return channel_out(channel)


@router.patch("/channels/{channel_id}", response_model=ChannelOut)
async def update_channel(
    channel_id: uuid.UUID, body: ChannelUpdate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ChannelOut:
    channel = await services.kopi_channels.update_channel(
        uow, principal, channel_id, expected_version=body.expected_version, changes=_changes(body)
    )
    await uow.commit()
    return channel_out(channel)


@router.post("/channels/{channel_id}/fees", status_code=201, response_model=FeeOut)
async def publish_fee(
    channel_id: uuid.UUID, body: FeeCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> FeeOut:
    """A new fee version; 400 ``FEE_NOT_ALLOWED`` for a non-zero fee on a ``LANGSUNG`` channel."""
    fee = await services.kopi_channels.publish_fee(
        uow, principal, channel_id, fee_percent=Decimal(body.fee_percent)
    )
    await uow.commit()
    return FeeOut(
        id=fee.id,
        channel_id=fee.channel_id,
        version_number=fee.version_number,
        fee_percent=percent_text(fee.fee_percent),
        created_at=fee.created_at,
    )


@router.get("/channels/{channel_id}/promos", response_model=PromoListOut)
async def list_promos(
    channel_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PromoListOut:
    """Latest start first."""
    promos = await services.kopi_channels.list_promos(uow, principal, channel_id)
    return PromoListOut(items=[promo_out(promo) for promo in promos])


@router.post("/channels/{channel_id}/promos", status_code=201, response_model=PromoOut)
async def publish_promo(
    channel_id: uuid.UUID, body: PromoCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PromoOut:
    """Step-up. 409 ``PROMO_OVERLAP`` when another active promo of the channel covers part of the period."""
    promo = await services.kopi_channels.publish_promo(
        uow,
        principal,
        channel_id,
        promo_percent=body.promo_percent,
        starts_on=body.starts_on,
        ends_on=body.ends_on,
    )
    await uow.commit()
    return promo_out(promo)


@router.post("/channel-promos/{promo_id}/end", response_model=PromoOut)
async def end_promo(
    promo_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PromoOut:
    """Step-up. Ending an ended promo changes nothing."""
    promo = await services.kopi_channels.end_promo(uow, principal, promo_id)
    await uow.commit()
    return promo_out(promo)


# ---------------------------------------------------------------------- discount policy
@router.get("/discount-policy", response_model=DiscountPolicyOut)
async def get_discount_policy(
    business_unit_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> DiscountPolicyOut:
    """The highest manual discount without another person's approval (10 until one is published)."""
    return policy_out(await services.kopi_channels.get_policy(uow, principal, business_unit_id))


@router.post("/discount-policy", status_code=201, response_model=DiscountPolicyOut)
async def publish_discount_policy(
    body: DiscountPolicyCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> DiscountPolicyOut:
    policy = await services.kopi_channels.publish_policy(
        uow, principal, body.business_unit_id, max_manual_percent=body.max_manual_percent
    )
    await uow.commit()
    return policy_out(policy)

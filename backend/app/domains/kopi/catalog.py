"""Items, products and suppliers of a Kopi unit (docs/phase-5/DESIGN.md sections 5.2-5.4 and 9).

* Reading needs ``kopi.catalog.read`` and changing ``kopi.catalog.manage`` in the record's unit
  (``kopi/units.py``); creating anything outside the ``KOPI_RETAIL`` unit is a 409 ``NOT_A_KOPI_UNIT``.
* Codes are refused, never rewritten (``kopi/text.py``), unique per unit (409 ``CODE_TAKEN``) and fixed once
  made, as are an item's kind and base unit and a product's kind (the database guards them too).
* Every item has a stock balance from the start (0 on hand at 0). A ``STOK`` product owns a finished-goods
  item ``PJ_<code>`` (``PRODUK_JADI``, counted in ``PCS``) that the system makes with it.
* An item that an ``ACTIVE`` recipe uses cannot be archived (409 ``ITEM_IN_USE``). Edits carry
  ``expected_version`` (409 ``VERSION_CONFLICT``). Records are archived, never deleted.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, ValidationFailed
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.records import add_unique, code_taken, event, version_conflict
from app.domains.kopi.text import RESERVED_PREFIX, UNIT_NAME_MAX, clean_code, clean_name, clean_note
from app.domains.kopi.units import KopiRow, changeable, require_kopi_unit
from app.infrastructure.models import (
    KopiItem,
    KopiOptionRecipeLine,
    KopiProduct,
    KopiRecipe,
    KopiRecipeLine,
    KopiStockBalance,
    KopiSupplier,
)

MAX_POSITION = 10_000


class RecordStatus(StrEnum):
    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"


class ItemKind(StrEnum):
    BAHAN = "BAHAN"
    BAHAN_OLAHAN = "BAHAN_OLAHAN"
    KEMASAN = "KEMASAN"
    PRODUK_JADI = "PRODUK_JADI"  # made by the system for a STOK product, never by a person


class BaseUnit(StrEnum):
    GRAM = "GRAM"
    ML = "ML"
    PCS = "PCS"


class ProductKind(StrEnum):
    RACIK = "RACIK"  # made to order from a recipe
    STOK = "STOK"  # sold from finished-goods stock


MANUAL_ITEM_KINDS = frozenset({ItemKind.BAHAN, ItemKind.BAHAN_OLAHAN, ItemKind.KEMASAN})
ITEM_FIELDS = frozenset({"name", "min_stock", "purchase_unit_name", "purchase_factor", "status"})
PRODUCT_FIELDS = frozenset({"name", "position", "status"})
SUPPLIER_FIELDS = frozenset({"name", "note", "status"})


@dataclass(frozen=True)
class ItemInput:
    business_unit_id: uuid.UUID
    code: str
    name: str
    kind: str
    base_unit: str
    purchase_unit_name: str | None = None
    purchase_factor: Decimal | None = None
    min_stock: Decimal = Decimal(0)


@dataclass(frozen=True)
class ProductInput:
    business_unit_id: uuid.UUID
    code: str
    name: str
    kind: str
    position: int = 0


@dataclass(frozen=True)
class SupplierInput:
    business_unit_id: uuid.UUID
    name: str
    note: str | None = None


@dataclass(frozen=True)
class ItemView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    name: str
    kind: str
    base_unit: str
    purchase_unit_name: str | None
    purchase_factor: Decimal | None
    min_stock: Decimal
    status: str
    created_at: datetime
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class ProductView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    name: str
    kind: str
    stock_item_id: uuid.UUID | None
    position: int
    status: str
    created_at: datetime
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class SupplierView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    name: str
    note: str | None
    status: str
    created_at: datetime
    updated_at: datetime
    version: int


def _refuse(field: str, code: str) -> ValidationFailed:
    return ValidationFailed(field_errors=[FieldError(field=field, code=code)])


def _check_changes(changes: Mapping[str, Any], editable: frozenset[str]) -> None:
    unknown = set(changes) - editable
    if unknown or not changes:
        raise ValidationFailed(
            field_errors=[FieldError(field=f, code="not_editable") for f in sorted(unknown)]
            or [FieldError(field="body", code="no_changes")]
        )
    for name in ("name", "status", "min_stock", "position"):
        if name in changes and changes[name] is None:
            raise _refuse(name, "null_not_allowed")
    if "status" in changes and changes["status"] not in set(RecordStatus):
        raise _refuse("status", "invalid_choice")


def _purchase_unit(kind: str, name: str | None, factor: Decimal | None) -> tuple[str | None, Decimal | None]:
    """A purchase unit is a name and how many base units it holds, both or neither."""
    if name is not None and not name.strip():
        name = None
    if (name is None) != (factor is None):
        if name is None:
            raise _refuse("purchase_unit_name", "required_with_purchase_factor")
        raise _refuse("purchase_factor", "required_with_purchase_unit")
    if name is None or factor is None:
        return None, None
    if kind == ItemKind.PRODUK_JADI:
        raise _refuse("purchase_unit_name", "not_for_finished_goods")
    if not factor.is_finite() or factor <= 0:
        raise _refuse("purchase_factor", "out_of_range")
    return clean_name(name, field="purchase_unit_name", max_length=UNIT_NAME_MAX), factor


def _min_stock(value: Decimal) -> Decimal:
    if not value.is_finite() or value < 0:
        raise _refuse("min_stock", "out_of_range")
    return value


def _position(value: int) -> int:
    if isinstance(value, bool) or not 0 <= value <= MAX_POSITION:
        raise _refuse("position", "out_of_range")
    return value


def item_view(item: KopiItem) -> ItemView:
    return ItemView(
        id=item.id,
        business_unit_id=item.business_unit_id,
        code=item.code,
        name=item.name,
        kind=item.kind,
        base_unit=item.base_unit,
        purchase_unit_name=item.purchase_unit_name,
        purchase_factor=item.purchase_factor,
        min_stock=item.min_stock,
        status=item.status,
        created_at=item.created_at,
        updated_at=item.updated_at,
        version=item.version,
    )


def product_view(product: KopiProduct) -> ProductView:
    return ProductView(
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


def supplier_view(supplier: KopiSupplier) -> SupplierView:
    return SupplierView(
        id=supplier.id,
        business_unit_id=supplier.business_unit_id,
        name=supplier.name,
        note=supplier.note,
        status=supplier.status,
        created_at=supplier.created_at,
        updated_at=supplier.updated_at,
        version=supplier.version,
    )


async def item_in_use(session: AsyncSession, item_id: uuid.UUID) -> bool:
    """Whether an ACTIVE recipe uses the item: in its lines, an option's lines, or as what it produces."""
    active = KopiRecipe.status == "ACTIVE"
    in_lines = exists().where(
        KopiRecipeLine.item_id == item_id, KopiRecipeLine.recipe_id == KopiRecipe.id, active
    )
    in_options = exists().where(
        KopiOptionRecipeLine.item_id == item_id, KopiOptionRecipeLine.recipe_id == KopiRecipe.id, active
    )
    output = exists().where(KopiRecipe.output_item_id == item_id, active)
    return bool((await session.execute(select(or_(in_lines, in_options, output)))).scalar_one())


class CatalogService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    # ------------------------------------------------------------------ items
    async def create_item(self, uow: UnitOfWork, principal: Principal, new: ItemInput) -> ItemView:
        await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_MANAGE, new.business_unit_id, action="kopi.item.create"
        )
        await require_kopi_unit(uow.session, new.business_unit_id)
        code = clean_code(new.code, field="code")
        if new.kind not in MANUAL_ITEM_KINDS:
            raise _refuse("kind", "invalid_choice")
        if new.base_unit not in set(BaseUnit):
            raise _refuse("base_unit", "invalid_choice")
        name = clean_name(new.name)
        unit_name, factor = _purchase_unit(new.kind, new.purchase_unit_name, new.purchase_factor)
        item = await self._add_item(
            uow,
            principal,
            new.business_unit_id,
            code=code,
            name=name,
            kind=new.kind,
            base_unit=new.base_unit,
            purchase_unit_name=unit_name,
            purchase_factor=factor,
            min_stock=_min_stock(new.min_stock),
        )
        return item_view(item)

    async def update_item(
        self,
        uow: UnitOfWork,
        principal: Principal,
        item_id: uuid.UUID,
        *,
        expected_version: int,
        changes: Mapping[str, Any],
    ) -> ItemView:
        """Change the fields in ``changes``; code, kind and base unit stay what they are."""
        _check_changes(changes, ITEM_FIELDS)
        item = await self._changeable(
            uow.session, principal, KopiItem, item_id, "kopi_item", "kopi.item.update"
        )
        if item.version != expected_version:
            raise version_conflict()
        updated: dict[str, Any] = {}
        if "name" in changes:
            updated["name"] = clean_name(changes["name"])
        if "min_stock" in changes:
            updated["min_stock"] = _min_stock(changes["min_stock"])
        if "purchase_unit_name" in changes or "purchase_factor" in changes:
            name, factor = _purchase_unit(
                item.kind,
                changes.get("purchase_unit_name", item.purchase_unit_name),
                changes.get("purchase_factor", item.purchase_factor),
            )
            updated["purchase_unit_name"], updated["purchase_factor"] = name, factor
        if "status" in changes:
            updated["status"] = changes["status"]
            archiving = changes["status"] == RecordStatus.ARCHIVED and item.status != RecordStatus.ARCHIVED
            if archiving and await item_in_use(uow.session, item.id):
                raise Conflict(
                    "An active recipe uses this item. Retire the recipe first.", code="ITEM_IN_USE"
                )
        await self._apply(
            uow, principal, item, updated, resource_type="kopi_item", action="kopi.item.updated"
        )
        return item_view(item)

    async def list_items(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        kind: str | None = None,
        status: str | None = None,
    ) -> builtins.list[ItemView]:
        units = await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_READ, business_unit_id, action="kopi.item.list"
        )
        statement = select(KopiItem).where(KopiItem.business_unit_id.in_(units))
        if kind is not None:
            statement = statement.where(KopiItem.kind == kind)
        if status is not None:
            statement = statement.where(KopiItem.status == status)
        rows = (await uow.session.execute(statement.order_by(KopiItem.code, KopiItem.id))).scalars()
        return [item_view(item) for item in rows]

    # ------------------------------------------------------------------ products
    async def create_product(self, uow: UnitOfWork, principal: Principal, new: ProductInput) -> ProductView:
        await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_MANAGE, new.business_unit_id, action="kopi.product.create"
        )
        await require_kopi_unit(uow.session, new.business_unit_id)
        code = clean_code(new.code, field="code", product=True)
        if new.kind not in set(ProductKind):
            raise _refuse("kind", "invalid_choice")
        name = clean_name(new.name)
        position = _position(new.position)
        stock_item_id: uuid.UUID | None = None
        if new.kind == ProductKind.STOK:
            finished = await self._add_item(
                uow,
                principal,
                new.business_unit_id,
                code=RESERVED_PREFIX + code,
                name=name,
                kind=ItemKind.PRODUK_JADI.value,
                base_unit=BaseUnit.PCS.value,
                purchase_unit_name=None,
                purchase_factor=None,
                min_stock=Decimal(0),
            )
            stock_item_id = finished.id
        now = self._clock.now()
        product = KopiProduct(
            id=uuid.uuid4(),
            business_unit_id=new.business_unit_id,
            code=code,
            name=name,
            kind=new.kind,
            stock_item_id=stock_item_id,
            position=position,
            status=RecordStatus.ACTIVE.value,
            created_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
        )
        await add_unique(uow.session, product, constraint="uq_kopi_products_code", error=code_taken())
        uow.record(
            event(
                principal,
                action="kopi.product.created",
                resource_type="kopi_product",
                resource_id=product.id,
                business_unit_id=product.business_unit_id,
                metadata={"code": code, "kind": new.kind},
            )
        )
        return product_view(product)

    async def update_product(
        self,
        uow: UnitOfWork,
        principal: Principal,
        product_id: uuid.UUID,
        *,
        expected_version: int,
        changes: Mapping[str, Any],
    ) -> ProductView:
        _check_changes(changes, PRODUCT_FIELDS)
        product = await self._changeable(
            uow.session, principal, KopiProduct, product_id, "kopi_product", "kopi.product.update"
        )
        if product.version != expected_version:
            raise version_conflict()
        updated: dict[str, Any] = {}
        if "name" in changes:
            updated["name"] = clean_name(changes["name"])
        if "position" in changes:
            updated["position"] = _position(changes["position"])
        if "status" in changes:
            updated["status"] = changes["status"]
        await self._apply(
            uow, principal, product, updated, resource_type="kopi_product", action="kopi.product.updated"
        )
        return product_view(product)

    async def list_products(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: str | None = None,
    ) -> builtins.list[ProductView]:
        units = await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_READ, business_unit_id, action="kopi.product.list"
        )
        statement = select(KopiProduct).where(KopiProduct.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(KopiProduct.status == status)
        statement = statement.order_by(KopiProduct.position, KopiProduct.code, KopiProduct.id)
        return [product_view(product) for product in (await uow.session.execute(statement)).scalars()]

    # ------------------------------------------------------------------ suppliers
    async def create_supplier(
        self, uow: UnitOfWork, principal: Principal, new: SupplierInput
    ) -> SupplierView:
        await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_MANAGE, new.business_unit_id, action="kopi.supplier.create"
        )
        await require_kopi_unit(uow.session, new.business_unit_id)
        now = self._clock.now()
        supplier = KopiSupplier(
            id=uuid.uuid4(),
            business_unit_id=new.business_unit_id,
            name=clean_name(new.name),
            note=clean_note(new.note),
            status=RecordStatus.ACTIVE.value,
            created_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
        )
        uow.session.add(supplier)
        await uow.session.flush()
        uow.record(
            event(
                principal,
                action="kopi.supplier.created",
                resource_type="kopi_supplier",
                resource_id=supplier.id,
                business_unit_id=supplier.business_unit_id,
            )
        )
        return supplier_view(supplier)

    async def update_supplier(
        self,
        uow: UnitOfWork,
        principal: Principal,
        supplier_id: uuid.UUID,
        *,
        expected_version: int,
        changes: Mapping[str, Any],
    ) -> SupplierView:
        _check_changes(changes, SUPPLIER_FIELDS)
        supplier = await self._changeable(
            uow.session, principal, KopiSupplier, supplier_id, "kopi_supplier", "kopi.supplier.update"
        )
        if supplier.version != expected_version:
            raise version_conflict()
        updated: dict[str, Any] = {}
        if "name" in changes:
            updated["name"] = clean_name(changes["name"])
        if "note" in changes:
            updated["note"] = clean_note(changes["note"])
        if "status" in changes:
            updated["status"] = changes["status"]
        await self._apply(
            uow, principal, supplier, updated, resource_type="kopi_supplier", action="kopi.supplier.updated"
        )
        return supplier_view(supplier)

    async def list_suppliers(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: str | None = None,
    ) -> builtins.list[SupplierView]:
        units = await self._authorizer.units_for(
            principal, Permission.KOPI_CATALOG_READ, business_unit_id, action="kopi.supplier.list"
        )
        statement = select(KopiSupplier).where(KopiSupplier.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(KopiSupplier.status == status)
        statement = statement.order_by(KopiSupplier.name, KopiSupplier.id)
        return [supplier_view(supplier) for supplier in (await uow.session.execute(statement)).scalars()]

    # ------------------------------------------------------------------ shared
    async def _add_item(
        self,
        uow: UnitOfWork,
        principal: Principal,
        business_unit_id: uuid.UUID,
        *,
        code: str,
        name: str,
        kind: str,
        base_unit: str,
        purchase_unit_name: str | None,
        purchase_factor: Decimal | None,
        min_stock: Decimal,
    ) -> KopiItem:
        """An item and its empty balance, audited ``kopi.item.created``."""
        now = self._clock.now()
        item = KopiItem(
            id=uuid.uuid4(),
            business_unit_id=business_unit_id,
            code=code,
            name=name,
            kind=kind,
            base_unit=base_unit,
            purchase_unit_name=purchase_unit_name,
            purchase_factor=purchase_factor,
            min_stock=min_stock,
            status=RecordStatus.ACTIVE.value,
            created_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
        )
        await add_unique(uow.session, item, constraint="uq_kopi_items_code", error=code_taken())
        uow.session.add(
            KopiStockBalance(
                item_id=item.id,
                business_unit_id=business_unit_id,
                on_hand=Decimal(0),
                avg_cost=Decimal(0),
                updated_at=now,
            )
        )
        await uow.session.flush()
        uow.record(
            event(
                principal,
                action="kopi.item.created",
                resource_type="kopi_item",
                resource_id=item.id,
                business_unit_id=business_unit_id,
                metadata={"code": code},
            )
        )
        return item

    async def _apply(
        self,
        uow: UnitOfWork,
        principal: Principal,
        row: KopiItem | KopiProduct | KopiSupplier,
        updated: Mapping[str, Any],
        *,
        resource_type: str,
        action: str,
    ) -> None:
        """Write the values that differ, bump the version and audit the changed column names."""
        changed = sorted(name for name, value in updated.items() if getattr(row, name) != value)
        if not changed:
            return
        for name in changed:
            setattr(row, name, updated[name])
        row.version += 1
        row.updated_at = self._clock.now()
        await uow.session.flush()
        uow.record(
            event(
                principal,
                action=action,
                resource_type=resource_type,
                resource_id=row.id,
                business_unit_id=row.business_unit_id,
                metadata={"changed": changed, "version": row.version},
            )
        )

    async def _changeable[Row: KopiRow](
        self,
        session: AsyncSession,
        principal: Principal,
        model: type[Row],
        record_id: uuid.UUID,
        resource_type: str,
        action: str,
    ) -> Row:
        return await changeable(
            session,
            principal,
            model,
            record_id,
            Permission.KOPI_CATALOG_MANAGE,
            read=Permission.KOPI_CATALOG_READ,
            resource_type=resource_type,
            authorizer=self._authorizer,
            action=action,
        )

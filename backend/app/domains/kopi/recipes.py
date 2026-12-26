"""Versioned recipes with option groups (docs/phase-5/DESIGN.md sections 5.1 #3-#4 and 7).

* A ``PENJUALAN`` recipe says what one made-to-order (``RACIK``) product uses; a ``PRODUKSI`` recipe what one
  batch of a ``BAHAN_OLAHAN`` item or of a ``STOK`` product's finished goods (``PJ_``) uses, with its standard
  yield, no waste and no option groups (400 ``OPTIONS_NOT_ALLOWED``).
* Versions go ``DRAFT`` -> ``ACTIVE`` -> ``RETIRED``. Only a draft's content changes, replaced whole
  (409 ``RECIPE_LOCKED`` otherwise; the database refuses it too). Activating a draft retires the active
  version of the same product or item in the same transaction.
* Activation collects every problem it finds into one 409 ``RECIPE_INVALID`` (``details.problems``): each is
  a string, the problem code followed by ``group=``, ``option=`` and ``item=`` where they apply.
* Reading a recipe needs ``kopi.catalog.read`` (quantities only); its cost needs ``kopi.costs.read``. Every
  cost is computed by ``costing.py`` from the items' moving averages when it is asked for; nothing is stored.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import AppError, Conflict, FieldError, ValidationFailed
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi import costing
from app.domains.kopi.catalog import ItemKind, ProductKind, RecordStatus
from app.domains.kopi.records import add_unique, event, version_conflict
from app.domains.kopi.text import clean_code, clean_name, clean_note
from app.domains.kopi.units import changeable, visible
from app.infrastructure.models import (
    KopiItem,
    KopiOption,
    KopiOptionGroup,
    KopiOptionRecipeLine,
    KopiProduct,
    KopiRecipe,
    KopiRecipeLine,
    KopiStockBalance,
)

MAX_LINES = 30
MAX_GROUPS = 8
MAX_OPTIONS = 12
MAX_DELTAS = 30
MAX_TAMBAHAN = 10
MAX_WASTE = Decimal(50)
PRODUCED_KINDS = frozenset({ItemKind.BAHAN_OLAHAN, ItemKind.PRODUK_JADI})


class RecipePurpose(StrEnum):
    PENJUALAN = "PENJUALAN"  # one unit of a RACIK product
    PRODUKSI = "PRODUKSI"  # one batch of an item


class RecipeStatus(StrEnum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    RETIRED = "RETIRED"


class GroupRule(StrEnum):
    PILIH_SATU = "PILIH_SATU"  # exactly one, with a default
    TAMBAHAN = "TAMBAHAN"  # none up to max_select, no default


class OptionsNotAllowed(AppError):
    status_code, code, message = 400, "OPTIONS_NOT_ALLOWED", "A production recipe has no option groups."


def _locked() -> Conflict:
    return Conflict("Only a draft recipe changes; make a new version instead.", code="RECIPE_LOCKED")


def _refuse(field: str, code: str) -> ValidationFailed:
    return ValidationFailed(field_errors=[FieldError(field=field, code=code)])


# ---------------------------------------------------------------------- input
@dataclass(frozen=True)
class OptionInput:
    code: str
    name: str
    is_default: bool = False
    deltas: tuple[tuple[uuid.UUID, Decimal], ...] = ()


@dataclass(frozen=True)
class GroupInput:
    code: str
    name: str
    rule: str
    max_select: int
    options: tuple[OptionInput, ...] = ()


@dataclass(frozen=True)
class RecipeContent:
    lines: tuple[tuple[uuid.UUID, Decimal], ...]
    waste_percent: Decimal = Decimal(0)
    standard_yield: Decimal | None = None
    note: str | None = None
    groups: tuple[GroupInput, ...] = ()


# ---------------------------------------------------------------------- views
@dataclass(frozen=True)
class LineView:
    item_id: uuid.UUID
    item_code: str
    quantity: Decimal
    position: int


@dataclass(frozen=True)
class DeltaView:
    item_id: uuid.UUID
    item_code: str
    delta: Decimal


@dataclass(frozen=True)
class OptionView:
    id: uuid.UUID
    code: str
    name: str
    is_default: bool
    position: int
    deltas: tuple[DeltaView, ...]


@dataclass(frozen=True)
class GroupView:
    id: uuid.UUID
    code: str
    name: str
    rule: str
    max_select: int
    position: int
    options: tuple[OptionView, ...]


@dataclass(frozen=True)
class RecipeView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    purpose: str
    product_id: uuid.UUID | None
    output_item_id: uuid.UUID | None
    version_number: int
    status: str
    waste_percent: Decimal
    standard_yield: Decimal | None
    note: str | None
    lines: tuple[LineView, ...]
    groups: tuple[GroupView, ...]
    created_at: datetime
    activated_at: datetime | None
    retired_at: datetime | None
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class CostLine:
    item_id: uuid.UUID
    item_code: str
    quantity: Decimal
    avg_cost: Decimal
    value: Decimal


@dataclass(frozen=True)
class OptionCost:
    code: str
    hpp_delta: Decimal


@dataclass(frozen=True)
class RecipeCost:
    recipe_id: uuid.UUID
    base_hpp: Decimal
    standard_unit_cost: Decimal | None
    lines: tuple[CostLine, ...]
    options: tuple[OptionCost, ...]


# ---------------------------------------------------------------------- loaded (for orders and production)
@dataclass(frozen=True)
class LoadedOption:
    id: uuid.UUID
    code: str
    group: str
    is_default: bool
    deltas: dict[uuid.UUID, Decimal]


@dataclass(frozen=True)
class LoadedGroup:
    code: str
    rule: str
    max_select: int
    options: tuple[LoadedOption, ...]


@dataclass(frozen=True)
class LoadedRecipe:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    purpose: str
    version_number: int
    waste_percent: Decimal
    standard_yield: Decimal | None
    lines: dict[uuid.UUID, Decimal]
    groups: tuple[LoadedGroup, ...]

    def option(self, code: str) -> LoadedOption | None:
        return next(
            (option for group in self.groups for option in group.options if option.code == code), None
        )

    def defaults(self) -> builtins.list[LoadedOption]:
        return [option for group in self.groups for option in group.options if option.is_default]


async def active_recipe(
    session: AsyncSession, *, product_id: uuid.UUID | None = None, item_id: uuid.UUID | None = None
) -> LoadedRecipe | None:
    """The active recipe of a product (sale) or of an item (production), with its options and deltas."""
    if (product_id is None) == (item_id is None):
        raise ValueError("name a product or an item")
    owner = KopiRecipe.product_id == product_id if product_id else KopiRecipe.output_item_id == item_id
    recipe = (
        await session.execute(select(KopiRecipe).where(owner, KopiRecipe.status == RecipeStatus.ACTIVE))
    ).scalar_one_or_none()
    if recipe is None:
        return None
    return loaded((await _views(session, [recipe]))[0])


def loaded(view: RecipeView) -> LoadedRecipe:
    """What orders and calculations need of a recipe."""
    return LoadedRecipe(
        id=view.id,
        business_unit_id=view.business_unit_id,
        purpose=view.purpose,
        version_number=view.version_number,
        waste_percent=view.waste_percent,
        standard_yield=view.standard_yield,
        lines={line.item_id: line.quantity for line in view.lines},
        groups=tuple(
            LoadedGroup(
                code=group.code,
                rule=group.rule,
                max_select=group.max_select,
                options=tuple(
                    LoadedOption(
                        id=option.id,
                        code=option.code,
                        group=group.code,
                        is_default=option.is_default,
                        deltas={delta.item_id: delta.delta for delta in option.deltas},
                    )
                    for option in group.options
                ),
            )
            for group in view.groups
        ),
    )


# ---------------------------------------------------------------------- reading content
async def _views(session: AsyncSession, recipes: Sequence[KopiRecipe]) -> builtins.list[RecipeView]:
    """The recipes with their lines, groups, options and deltas, in their positions. A delta follows its
    item's line in the recipe, and deltas on items outside the recipe come last, by item code."""
    ids = [recipe.id for recipe in recipes]
    lines = (
        await session.execute(
            select(KopiRecipeLine, KopiItem.code)
            .join(KopiItem, KopiItem.id == KopiRecipeLine.item_id)
            .where(KopiRecipeLine.recipe_id.in_(ids))
            .order_by(KopiRecipeLine.position)
        )
    ).all()
    groups = (
        (
            await session.execute(
                select(KopiOptionGroup)
                .where(KopiOptionGroup.recipe_id.in_(ids))
                .order_by(KopiOptionGroup.position)
            )
        )
        .scalars()
        .all()
    )
    options = (
        (
            await session.execute(
                select(KopiOption).where(KopiOption.recipe_id.in_(ids)).order_by(KopiOption.position)
            )
        )
        .scalars()
        .all()
    )
    deltas = (
        await session.execute(
            select(KopiOptionRecipeLine, KopiItem.code)
            .join(KopiItem, KopiItem.id == KopiOptionRecipeLine.item_id)
            .where(KopiOptionRecipeLine.recipe_id.in_(ids))
            .order_by(KopiItem.code)
        )
    ).all()
    line_views: dict[uuid.UUID, builtins.list[LineView]] = {recipe_id: [] for recipe_id in ids}
    positions: dict[tuple[uuid.UUID, uuid.UUID], int] = {}
    for line, code in lines:
        line_views[line.recipe_id].append(LineView(line.item_id, code, line.quantity, line.position))
        positions[line.recipe_id, line.item_id] = line.position
    delta_views: dict[uuid.UUID, builtins.list[DeltaView]] = {}
    for row, code in sorted(
        deltas, key=lambda pair: positions.get((pair[0].recipe_id, pair[0].item_id), MAX_LINES + 1)
    ):
        delta_views.setdefault(row.option_id, []).append(DeltaView(row.item_id, code, row.delta))
    option_views: dict[uuid.UUID, builtins.list[OptionView]] = {}
    for option in options:
        option_views.setdefault(option.group_id, []).append(
            OptionView(
                id=option.id,
                code=option.code,
                name=option.name,
                is_default=option.is_default,
                position=option.position,
                deltas=tuple(delta_views.get(option.id, ())),
            )
        )
    group_views: dict[uuid.UUID, builtins.list[GroupView]] = {recipe_id: [] for recipe_id in ids}
    for group in groups:
        group_views[group.recipe_id].append(
            GroupView(
                id=group.id,
                code=group.code,
                name=group.name,
                rule=group.rule,
                max_select=group.max_select,
                position=group.position,
                options=tuple(option_views.get(group.id, ())),
            )
        )
    return [
        RecipeView(
            id=recipe.id,
            business_unit_id=recipe.business_unit_id,
            purpose=recipe.purpose,
            product_id=recipe.product_id,
            output_item_id=recipe.output_item_id,
            version_number=recipe.version_number,
            status=recipe.status,
            waste_percent=recipe.waste_percent,
            standard_yield=recipe.standard_yield,
            note=recipe.note,
            lines=tuple(line_views[recipe.id]),
            groups=tuple(group_views[recipe.id]),
            created_at=recipe.created_at,
            activated_at=recipe.activated_at,
            retired_at=recipe.retired_at,
            updated_at=recipe.updated_at,
            version=recipe.version,
        )
        for recipe in recipes
    ]


# ---------------------------------------------------------------------- checks
def _check_head(purpose: str, content: RecipeContent) -> tuple[Decimal, Decimal | None, str | None]:
    """The waste, the standard yield and the note, as the purpose allows them."""
    production = purpose == RecipePurpose.PRODUKSI
    if production and content.groups:
        raise OptionsNotAllowed()
    waste = content.waste_percent
    if production and waste != 0:
        raise _refuse("waste_percent", "not_for_production")
    if not 0 <= waste <= MAX_WASTE:
        raise _refuse("waste_percent", "out_of_range")
    target = content.standard_yield
    if production and target is None:
        raise _refuse("standard_yield", "required")
    if not production and target is not None:
        raise _refuse("standard_yield", "not_allowed")
    if target is not None and target <= 0:
        raise _refuse("standard_yield", "out_of_range")
    return waste, target, clean_note(content.note)


def _check_lines(content: RecipeContent) -> None:
    if len(content.lines) > MAX_LINES:
        raise _refuse("lines", "too_many")
    seen: set[uuid.UUID] = set()
    for index, (item_id, quantity) in enumerate(content.lines):
        if quantity <= 0:
            raise _refuse(f"lines[{index}].quantity", "out_of_range")
        if item_id in seen:
            raise _refuse(f"lines[{index}].item_id", "duplicate")
        seen.add(item_id)


def _check_groups(content: RecipeContent) -> tuple[GroupInput, ...]:
    """The groups with their codes and names cleaned; option codes are unique in the whole recipe."""
    if len(content.groups) > MAX_GROUPS:
        raise _refuse("groups", "too_many")
    group_codes: set[str] = set()
    option_codes: set[str] = set()
    cleaned: builtins.list[GroupInput] = []
    for g, group in enumerate(content.groups):
        where = f"groups[{g}]"
        code = clean_code(group.code, field=f"{where}.code")
        if code in group_codes:
            raise _refuse(f"{where}.code", "duplicate")
        group_codes.add(code)
        name = clean_name(group.name, field=f"{where}.name")
        if group.rule not in set(GroupRule):
            raise _refuse(f"{where}.rule", "invalid_choice")
        if group.rule == GroupRule.PILIH_SATU and group.max_select != 1:
            raise _refuse(f"{where}.max_select", "must_be_one")
        if not 1 <= group.max_select <= MAX_TAMBAHAN:
            raise _refuse(f"{where}.max_select", "out_of_range")
        if len(group.options) > MAX_OPTIONS:
            raise _refuse(f"{where}.options", "too_many")
        options: builtins.list[OptionInput] = []
        for o, option in enumerate(group.options):
            at = f"{where}.options[{o}]"
            option_code = clean_code(option.code, field=f"{at}.code")
            if option_code in option_codes:
                raise _refuse(f"{at}.code", "duplicate")
            option_codes.add(option_code)
            option_name = clean_name(option.name, field=f"{at}.name")
            if len(option.deltas) > MAX_DELTAS:
                raise _refuse(f"{at}.deltas", "too_many")
            items: set[uuid.UUID] = set()
            for d, (item_id, amount) in enumerate(option.deltas):
                if amount == 0:
                    raise _refuse(f"{at}.deltas[{d}].delta", "out_of_range")
                if item_id in items:
                    raise _refuse(f"{at}.deltas[{d}].item_id", "duplicate")
                items.add(item_id)
            options.append(OptionInput(option_code, option_name, option.is_default, option.deltas))
        cleaned.append(GroupInput(code, name, group.rule, group.max_select, tuple(options)))
    return tuple(cleaned)


async def _check_items(session: AsyncSession, unit: uuid.UUID, content: RecipeContent) -> None:
    """Every item the content names is an item of the recipe's unit."""
    wanted = {item_id for item_id, _ in content.lines} | {
        item_id for group in content.groups for option in group.options for item_id, _ in option.deltas
    }
    known = set(
        (
            await session.execute(
                select(KopiItem.id).where(KopiItem.id.in_(wanted), KopiItem.business_unit_id == unit)
            )
        ).scalars()
    )
    for index, (item_id, _) in enumerate(content.lines):
        if item_id not in known:
            raise _refuse(f"lines[{index}].item_id", "unknown")
    for g, group in enumerate(content.groups):
        for o, option in enumerate(group.options):
            for d, (item_id, _) in enumerate(option.deltas):
                if item_id not in known:
                    raise _refuse(f"groups[{g}].options[{o}].deltas[{d}].item_id", "unknown")


def _problem(
    code: str, *, group: str | None = None, option: str | None = None, item: str | None = None
) -> str:
    parts = [
        code,
        *(f"{key}={value}" for key, value in (("group", group), ("option", option), ("item", item)) if value),
    ]
    return " ".join(parts)


async def _problems(session: AsyncSession, recipe: KopiRecipe, view: RecipeView) -> builtins.list[str]:
    """Every reason the draft cannot be activated, in the order of its lines, groups and options."""
    used = {line.item_id for line in view.lines} | {
        delta.item_id for group in view.groups for option in group.options for delta in option.deltas
    }
    items = {
        item.id: item
        for item in (await session.execute(select(KopiItem).where(KopiItem.id.in_(used)))).scalars()
    }

    def item_problems(item_id: uuid.UUID, **where: str) -> builtins.list[str]:
        item = items[item_id]
        found = []
        if item.kind == ItemKind.PRODUK_JADI:
            found.append(_problem("ITEM_KIND_NOT_ALLOWED", item=item.code, **where))
        if item.status != RecordStatus.ACTIVE:
            found.append(_problem("ITEM_INACTIVE", item=item.code, **where))
        return found

    found: builtins.list[str] = [] if view.lines else [_problem("NO_LINES")]
    base = {line.item_id: line.quantity for line in view.lines}
    for line in view.lines:
        found += item_problems(line.item_id)
        if line.item_id == recipe.output_item_id:
            found.append(_problem("OUTPUT_IN_LINES", item=line.item_code))
    for group in view.groups:
        defaults = sum(option.is_default for option in group.options)
        if group.rule == GroupRule.PILIH_SATU and defaults != 1:
            found.append(_problem("DEFAULT_COUNT", group=group.code))
        if group.rule == GroupRule.TAMBAHAN and defaults:
            found.append(_problem("DEFAULT_IN_TAMBAHAN", group=group.code))
        if group.max_select > len(group.options):
            found.append(_problem("MAX_SELECT_TOO_HIGH", group=group.code))
        for option in group.options:
            for delta in option.deltas:
                found += item_problems(delta.item_id, group=group.code, option=option.code)
                if delta.delta < 0 and -delta.delta > base.get(delta.item_id, Decimal(0)):
                    found.append(
                        _problem(
                            "NEGATIVE_DELTA_EXCEEDS_BASE",
                            group=group.code,
                            option=option.code,
                            item=delta.item_code,
                        )
                    )
    return found


# ---------------------------------------------------------------------- service
class RecipeService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def create(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        product_id: uuid.UUID | None = None,
        output_item_id: uuid.UUID | None = None,
        content: RecipeContent,
    ) -> RecipeView:
        """A new draft version for a ``RACIK`` product (sale) or a produced item (production)."""
        session = uow.session
        if product_id is not None:
            product = await self._owner(session, principal, KopiProduct, product_id, "kopi_product")
            if product.kind != ProductKind.RACIK:
                raise _refuse("product_id", "not_made_to_order")
            unit, purpose, owner_id = product.business_unit_id, RecipePurpose.PENJUALAN, product.id
            same_owner = KopiRecipe.product_id == product.id
        elif output_item_id is not None:
            item = await self._owner(session, principal, KopiItem, output_item_id, "kopi_item")
            if item.kind not in PRODUCED_KINDS:
                raise _refuse("item_id", "not_produced")
            unit, purpose, owner_id = item.business_unit_id, RecipePurpose.PRODUKSI, item.id
            same_owner = KopiRecipe.output_item_id == item.id
        else:
            raise ValueError("name a product or an item")
        waste, target, note, groups = await self._checked(session, unit, purpose, content)
        await self._lock_owner(session, owner_id)
        latest = (
            await session.execute(
                select(KopiRecipe.version_number)
                .where(same_owner)
                .order_by(KopiRecipe.version_number.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        now = self._clock.now()
        recipe = KopiRecipe(
            id=uuid.uuid4(),
            business_unit_id=unit,
            purpose=purpose,
            product_id=product_id if purpose == RecipePurpose.PENJUALAN else None,
            output_item_id=output_item_id if purpose == RecipePurpose.PRODUKSI else None,
            version_number=(latest or 0) + 1,
            status=RecipeStatus.DRAFT,
            waste_percent=waste,
            standard_yield=target,
            note=note,
            created_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
        )
        constraint = (
            "uq_kopi_recipes_product_version"
            if purpose == RecipePurpose.PENJUALAN
            else "uq_kopi_recipes_output_version"
        )
        await add_unique(session, recipe, constraint=constraint, error=version_conflict())
        await self._add_content(session, recipe, content.lines, groups)
        uow.record(
            event(
                principal,
                action="kopi.recipe.created",
                resource_type="kopi_recipe",
                resource_id=recipe.id,
                business_unit_id=unit,
                metadata={"version_number": recipe.version_number, "purpose": purpose.value},
            )
        )
        return (await _views(session, [recipe]))[0]

    async def replace(
        self,
        uow: UnitOfWork,
        principal: Principal,
        recipe_id: uuid.UUID,
        *,
        expected_version: int,
        content: RecipeContent,
    ) -> RecipeView:
        """Replace a draft's whole content."""
        session = uow.session
        recipe = await self._recipe(session, principal, recipe_id, "kopi.recipe.update")
        if recipe.status != RecipeStatus.DRAFT:
            raise _locked()
        if recipe.version != expected_version:
            raise version_conflict()
        waste, target, note, groups = await self._checked(
            session, recipe.business_unit_id, recipe.purpose, content
        )
        for model in (KopiOptionRecipeLine, KopiOption, KopiOptionGroup, KopiRecipeLine):
            await session.execute(delete(model).where(model.recipe_id == recipe.id))
        await self._add_content(session, recipe, content.lines, groups)
        recipe.waste_percent, recipe.standard_yield, recipe.note = waste, target, note
        recipe.version += 1
        recipe.updated_at = self._clock.now()
        await session.flush()
        uow.record(
            event(
                principal,
                action="kopi.recipe.updated",
                resource_type="kopi_recipe",
                resource_id=recipe.id,
                business_unit_id=recipe.business_unit_id,
                metadata={"version": recipe.version},
            )
        )
        return (await _views(session, [recipe]))[0]

    async def activate(
        self, uow: UnitOfWork, principal: Principal, recipe_id: uuid.UUID, *, expected_version: int
    ) -> RecipeView:
        """Activate a draft with no problems; the version it replaces is retired in the same transaction."""
        session = uow.session
        recipe = await self._recipe(session, principal, recipe_id, "kopi.recipe.activate")
        if recipe.status != RecipeStatus.DRAFT:
            raise _locked()
        if recipe.version != expected_version:
            raise version_conflict()
        view = (await _views(session, [recipe]))[0]
        problems = await _problems(session, recipe, view)
        if problems:
            raise Conflict(
                "The recipe cannot be activated yet.", code="RECIPE_INVALID", details={"problems": problems}
            )
        owner_id = recipe.product_id or recipe.output_item_id
        if owner_id is None:  # the database requires one of them
            raise ValueError("a recipe belongs to a product or an item")
        await self._lock_owner(session, owner_id)
        same_owner = (
            KopiRecipe.product_id == recipe.product_id
            if recipe.product_id
            else KopiRecipe.output_item_id == recipe.output_item_id
        )
        now = self._clock.now()
        current = (
            await session.execute(
                select(KopiRecipe)
                .where(same_owner, KopiRecipe.status == RecipeStatus.ACTIVE)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if current is not None:
            current.status, current.retired_at, current.updated_at = RecipeStatus.RETIRED, now, now
            current.version += 1
            await session.flush()
        recipe.status, recipe.activated_by, recipe.activated_at = RecipeStatus.ACTIVE, principal.user_id, now
        recipe.updated_at = now
        recipe.version += 1
        await session.flush()
        uow.record(
            event(
                principal,
                action="kopi.recipe.activated",
                resource_type="kopi_recipe",
                resource_id=recipe.id,
                business_unit_id=recipe.business_unit_id,
                metadata={
                    "version_number": recipe.version_number,
                    "retired_recipe_id": str(current.id) if current is not None else None,
                },
            )
        )
        return (await _views(session, [recipe]))[0]

    async def get(self, uow: UnitOfWork, principal: Principal, recipe_id: uuid.UUID) -> RecipeView:
        recipe = await visible(
            uow.session,
            principal,
            KopiRecipe,
            recipe_id,
            Permission.KOPI_CATALOG_READ,
            authorizer=self._authorizer,
            action="kopi.recipe.read",
        )
        return (await _views(uow.session, [recipe]))[0]

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        product_id: uuid.UUID | None = None,
        item_id: uuid.UUID | None = None,
    ) -> builtins.list[RecipeView]:
        """The versions of a product's or an item's recipe, newest first."""
        session = uow.session
        if product_id is not None:
            await self._readable(session, principal, KopiProduct, product_id)
            owner = KopiRecipe.product_id == product_id
        elif item_id is not None:
            await self._readable(session, principal, KopiItem, item_id)
            owner = KopiRecipe.output_item_id == item_id
        else:
            raise ValueError("name a product or an item")
        recipes = (
            (
                await session.execute(
                    select(KopiRecipe).where(owner).order_by(KopiRecipe.version_number.desc())
                )
            )
            .scalars()
            .all()
        )
        return await _views(session, recipes)

    async def cost(self, uow: UnitOfWork, principal: Principal, recipe_id: uuid.UUID) -> RecipeCost:
        """The recipe's cost at today's moving averages: its base with the default options, and what each
        option adds or takes away (waste included)."""
        session = uow.session
        recipe = await visible(
            session,
            principal,
            KopiRecipe,
            recipe_id,
            Permission.KOPI_COSTS_READ,
            authorizer=self._authorizer,
            action="kopi.recipe.cost",
        )
        view = (await _views(session, [recipe]))[0]
        options = [option for group in view.groups for option in group.options]
        codes = {line.item_id: line.item_code for line in view.lines} | {
            delta.item_id: delta.item_code for option in options for delta in option.deltas
        }
        avg = await _averages(session, codes)
        base = {line.item_id: line.quantity for line in view.lines}
        defaults = [
            {delta.item_id: delta.delta for delta in option.deltas} for option in options if option.is_default
        ]
        try:
            used = costing.usage(base, defaults)
        except costing.CostingRejected:
            raise Conflict(
                "The default options use more of an item than the recipe has.", code="OPTION_USAGE_NEGATIVE"
            ) from None
        waste = view.waste_percent
        base_hpp = costing.racik_hpp(used, waste, avg)
        lines = tuple(
            CostLine(
                item_id=item_id,
                item_code=codes[item_id],
                quantity=quantity,
                avg_cost=avg[item_id],
                value=costing.racik_hpp({item_id: quantity}, waste, avg),
            )
            for item_id, quantity in _in_recipe_order(used, view)
        )
        option_costs = tuple(
            OptionCost(
                code=option.code,
                hpp_delta=costing.racik_hpp(
                    {delta.item_id: delta.delta for delta in option.deltas}, waste, avg
                ),
            )
            for option in options
        )
        unit_cost = (
            costing.unit_cost(base_hpp, view.standard_yield) if view.standard_yield is not None else None
        )
        return RecipeCost(
            recipe_id=recipe.id,
            base_hpp=base_hpp,
            standard_unit_cost=unit_cost,
            lines=lines,
            options=option_costs,
        )

    # ------------------------------------------------------------------ helpers
    async def _checked(
        self, session: AsyncSession, unit: uuid.UUID, purpose: str, content: RecipeContent
    ) -> tuple[Decimal, Decimal | None, str | None, tuple[GroupInput, ...]]:
        waste, target, note = _check_head(purpose, content)
        _check_lines(content)
        groups = _check_groups(content)
        await _check_items(session, unit, content)
        return waste, target, note, groups

    @staticmethod
    async def _add_content(
        session: AsyncSession,
        recipe: KopiRecipe,
        lines: Iterable[tuple[uuid.UUID, Decimal]],
        groups: Iterable[GroupInput],
    ) -> None:
        """Insert the content table by table (the ORM knows no foreign keys, so it would not order them)."""
        unit = recipe.business_unit_id
        line_rows = [
            KopiRecipeLine(
                id=uuid.uuid4(),
                business_unit_id=unit,
                recipe_id=recipe.id,
                item_id=item_id,
                quantity=quantity,
                position=position,
            )
            for position, (item_id, quantity) in enumerate(lines, start=1)
        ]
        group_rows: builtins.list[KopiOptionGroup] = []
        option_rows: builtins.list[KopiOption] = []
        delta_rows: builtins.list[KopiOptionRecipeLine] = []
        for g, group in enumerate(groups, start=1):
            group_row = KopiOptionGroup(
                id=uuid.uuid4(),
                business_unit_id=unit,
                recipe_id=recipe.id,
                code=group.code,
                name=group.name,
                rule=group.rule,
                max_select=group.max_select,
                position=g,
            )
            group_rows.append(group_row)
            for o, option in enumerate(group.options, start=1):
                option_row = KopiOption(
                    id=uuid.uuid4(),
                    business_unit_id=unit,
                    group_id=group_row.id,
                    recipe_id=recipe.id,
                    code=option.code,
                    name=option.name,
                    is_default=option.is_default,
                    position=o,
                )
                option_rows.append(option_row)
                delta_rows += [
                    KopiOptionRecipeLine(
                        id=uuid.uuid4(),
                        business_unit_id=unit,
                        option_id=option_row.id,
                        recipe_id=recipe.id,
                        item_id=item_id,
                        delta=amount,
                    )
                    for item_id, amount in option.deltas
                ]
        rows: Sequence[Sequence[Any]] = (line_rows, group_rows, option_rows, delta_rows)
        for batch in rows:
            session.add_all(batch)
            await session.flush()

    async def _owner[Row: KopiProduct | KopiItem](
        self, session: AsyncSession, principal: Principal, model: type[Row], record_id: uuid.UUID, kind: str
    ) -> Row:
        return await changeable(
            session,
            principal,
            model,
            record_id,
            Permission.KOPI_CATALOG_MANAGE,
            read=Permission.KOPI_CATALOG_READ,
            resource_type=kind,
            authorizer=self._authorizer,
            action="kopi.recipe.create",
        )

    async def _readable(
        self,
        session: AsyncSession,
        principal: Principal,
        model: type[KopiProduct] | type[KopiItem],
        record_id: uuid.UUID,
    ) -> None:
        await visible(
            session,
            principal,
            model,
            record_id,
            Permission.KOPI_CATALOG_READ,
            authorizer=self._authorizer,
            action="kopi.recipe.list",
        )

    async def _recipe(
        self, session: AsyncSession, principal: Principal, recipe_id: uuid.UUID, action: str
    ) -> KopiRecipe:
        return await changeable(
            session,
            principal,
            KopiRecipe,
            recipe_id,
            Permission.KOPI_CATALOG_MANAGE,
            read=Permission.KOPI_CATALOG_READ,
            resource_type="kopi_recipe",
            authorizer=self._authorizer,
            action=action,
        )

    @staticmethod
    async def _lock_owner(session: AsyncSession, owner_id: uuid.UUID) -> None:
        """One version number and one activation at a time per product or item."""
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"kopi-recipes:{owner_id}"},
        )


async def _averages(session: AsyncSession, items: Mapping[uuid.UUID, str]) -> dict[uuid.UUID, Decimal]:
    rows = await session.execute(
        select(KopiStockBalance.item_id, KopiStockBalance.avg_cost).where(KopiStockBalance.item_id.in_(items))
    )
    found = {row.item_id: row.avg_cost for row in rows}
    return {item_id: found.get(item_id, Decimal(0)) for item_id in items}


def _in_recipe_order(
    used: Mapping[uuid.UUID, Decimal], view: RecipeView
) -> builtins.list[tuple[uuid.UUID, Decimal]]:
    """The used items in the recipe's line order; items the default options add come after, as listed."""
    order = {line.item_id: line.position for line in view.lines}
    return sorted(used.items(), key=lambda pair: order.get(pair[0], MAX_LINES + 1))

"""Production batches (docs/phase-5/DESIGN.md sections 5.2 and 6; IMPLEMENTATION_PLAN.md Task 6).

Sales/CS (``kopi.inventory.record``) makes ``batch_count`` batches of an item from its active ``PRODUKSI``
recipe: a syrup (``BAHAN_OLAHAN``) or bottled coffee (a ``STOK`` product's finished-goods item). Every line
is used at its quantity times ``batch_count`` (3 places) as a ``PRODUKSI_PAKAI`` movement valued at the moving
average of the moment; the output comes in as ``PRODUKSI_HASIL`` at what was consumed over what was actually
yielded, which may differ from the standard yield. Stock may go below zero. The consumed value and unit cost
are seen only with ``kopi.costs.read``. ``Idempotency-Key`` as for receipts: the same key and body return the
same batch.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, ValidationFailed
from app.domains.agents.canonical import payload_hash
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi import costing, inventory
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.day_close import ensure_open
from app.domains.kopi.quantities import quantity_text
from app.domains.kopi.recipes import RecipePurpose, RecipeStatus, active_recipe
from app.domains.kopi.records import check_idempotency_key, check_period, event, key_reused
from app.domains.kopi.text import clean_note
from app.domains.kopi.units import require_permission, visible
from app.infrastructure.models import KopiItem, KopiProductionBatch, KopiRecipe

MAX_BATCHES = Decimal(100)
MAX_YIELD = Decimal(10_000_000)
BATCH_PLACES = Decimal("0.01")
LIST_LIMIT = 200


def batch_text(value: Decimal) -> str:
    return f"{value.quantize(BATCH_PLACES) + 0:f}"


@dataclass(frozen=True)
class BatchView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    recipe_id: uuid.UUID
    recipe_version: int
    output_item_id: uuid.UUID
    output_item_code: str
    output_item_name: str
    batch_count: Decimal
    standard_yield_total: Decimal
    actual_yield: Decimal
    consumed_value: Decimal | None  # kopi.costs.read only
    unit_cost: Decimal | None  # kopi.costs.read only
    business_date: date
    note: str | None
    recorded_by: uuid.UUID
    recorded_at: datetime


@dataclass(frozen=True)
class BatchPage:
    batches: tuple[BatchView, ...]
    truncated: bool


def _not_active() -> Conflict:
    return Conflict("Only an item's active production recipe is produced.", code="RECIPE_NOT_ACTIVE")


def _view(principal: Principal, batch: KopiProductionBatch, recipe: KopiRecipe, item: KopiItem) -> BatchView:
    costs = principal.can_in_business_unit(Permission.KOPI_COSTS_READ, batch.business_unit_id)
    return BatchView(
        id=batch.id,
        business_unit_id=batch.business_unit_id,
        recipe_id=batch.recipe_id,
        recipe_version=recipe.version_number,
        output_item_id=batch.output_item_id,
        output_item_code=item.code,
        output_item_name=item.name,
        batch_count=batch.batch_count,
        standard_yield_total=batch.standard_yield_total,
        actual_yield=batch.actual_yield,
        consumed_value=batch.consumed_value if costs else None,
        unit_cost=batch.unit_cost if costs else None,
        business_date=batch.business_date,
        note=batch.note,
        recorded_by=batch.recorded_by,
        recorded_at=batch.recorded_at,
    )


class ProductionService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def record(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        recipe_id: uuid.UUID,
        batch_count: Decimal,
        actual_yield: Decimal,
        note: str | None,
        idempotency_key: str,
    ) -> BatchView:
        """Key (400) → the recipe, seen with ``kopi.catalog.read`` (404) → ``kopi.inventory.record`` (403) →
        batch count, yield and note (400) → replay → an active production recipe (409) → the movements."""
        action = "kopi.production.record"
        check_idempotency_key(idempotency_key)
        session = uow.session
        # Locked so that activating a newer version waits for this batch (or this batch sees it retired).
        recipe = await visible(
            session,
            principal,
            KopiRecipe,
            recipe_id,
            Permission.KOPI_CATALOG_READ,
            authorizer=self._authorizer,
            action=action,
            for_update=True,
        )
        await require_permission(
            principal,
            recipe,
            Permission.KOPI_INVENTORY_RECORD,
            resource_type="kopi_recipe",
            authorizer=self._authorizer,
            action=action,
        )
        errors: list[FieldError] = []
        if not batch_count.is_finite() or batch_count <= 0 or batch_count > MAX_BATCHES:
            errors.append(FieldError(field="batch_count", code="out_of_range"))
        if not actual_yield.is_finite() or actual_yield <= 0 or actual_yield > MAX_YIELD:
            errors.append(FieldError(field="actual_yield", code="out_of_range"))
        try:
            note = clean_note(note)
        except ValidationFailed as exc:
            errors.extend(exc.field_errors or ())
        if errors:
            raise ValidationFailed(field_errors=errors)
        fingerprint = payload_hash(
            {
                "recipe_id": str(recipe.id),
                "batch_count": batch_text(batch_count),
                "actual_yield": quantity_text(actual_yield),
                "note": note,
            }
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        if (
            recipe.purpose != RecipePurpose.PRODUKSI
            or recipe.status != RecipeStatus.ACTIVE
            or recipe.output_item_id is None
        ):
            raise _not_active()
        loaded = await active_recipe(session, item_id=recipe.output_item_id)
        if loaded is None or loaded.id != recipe.id or loaded.standard_yield is None:
            raise _not_active()
        standard_total = costing.batch_quantity(loaded.standard_yield, batch_count)
        used = {
            item_id: quantity
            for item_id, per_batch in loaded.lines.items()
            if (quantity := costing.batch_quantity(per_batch, batch_count)) > 0  # below 0.0005 is nothing
        }
        if standard_total <= 0:
            raise ValidationFailed(field_errors=[FieldError(field="batch_count", code="out_of_range")])
        output = recipe.output_item_id
        unit = recipe.business_unit_id
        today = await current_business_date(session, unit, self._clock)
        await ensure_open(uow, principal, unit, today, action="kopi.production.record")
        now = self._clock.now()
        # The batch is insert-only, so its values are known before it is written: the balances stay locked to
        # the end of the transaction, and the movements below are valued at the same averages.
        current = await inventory.balances(session, [*used, output], lock=True)
        issued = {item_id: costing.issue(current[item_id], quantity)[1] for item_id, quantity in used.items()}
        consumed = -sum(issued.values(), costing.ZERO)
        unit_cost = costing.production_unit_cost(consumed, actual_yield)
        batch = KopiProductionBatch(
            id=uuid.uuid4(),
            business_unit_id=unit,
            recipe_id=recipe.id,
            output_item_id=output,
            batch_count=batch_count,
            standard_yield_total=standard_total,
            actual_yield=actual_yield,
            consumed_value=consumed,
            unit_cost=unit_cost,
            business_date=today,
            note=note,
            recorded_by=principal.user_id,
            recorded_at=now,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        try:
            async with session.begin_nested():
                session.add(batch)
                await session.flush()
        except IntegrityError:
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            raise
        moves = [
            inventory.MovementInput(
                item_id=item_id, kind=inventory.MovementKind.PRODUKSI_PAKAI, quantity=-quantity
            )
            for item_id, quantity in sorted(used.items())
        ]
        moves.append(
            inventory.MovementInput(
                item_id=output,
                kind=inventory.MovementKind.PRODUKSI_HASIL,
                quantity=actual_yield,
                unit_cost=unit_cost,
            )
        )
        posted = await inventory.post(
            session,
            unit_id=unit,
            business_date=today,
            source_type=inventory.SourceType.PRODUCTION,
            source_id=batch.id,
            recorded_by=principal.user_id,
            moves=moves,
            now=now,
        )
        if any(row.value != issued[row.item_id] for row in posted if row.item_id in issued):
            raise RuntimeError("a production value changed while the balances were locked")
        uow.record(
            event(
                principal,
                action="kopi.production.recorded",
                resource_type="kopi_production_batch",
                resource_id=batch.id,
                business_unit_id=unit,
                metadata={
                    "recipe_id": str(recipe.id),
                    "output_item_id": str(output),
                    "batch_count": batch_text(batch_count),
                    "actual_yield": quantity_text(actual_yield),
                },
            )
        )
        item = (await session.execute(select(KopiItem).where(KopiItem.id == output))).scalar_one()
        return _view(principal, batch, recipe, item)

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        start: date | None = None,
        end: date | None = None,
    ) -> BatchPage:
        """Newest first, at most 200 (``truncated`` when there are more)."""
        units = await self._authorizer.units_for(
            principal, Permission.KOPI_INVENTORY_RECORD, business_unit_id, action="kopi.production.list"
        )
        if start is not None and end is not None:
            check_period(start, end)
        statement = (
            select(KopiProductionBatch, KopiRecipe, KopiItem)
            .join(KopiRecipe, KopiRecipe.id == KopiProductionBatch.recipe_id)
            .join(KopiItem, KopiItem.id == KopiProductionBatch.output_item_id)
            .where(KopiProductionBatch.business_unit_id.in_(units))
        )
        if start is not None:
            statement = statement.where(KopiProductionBatch.business_date >= start)
        if end is not None:
            statement = statement.where(KopiProductionBatch.business_date <= end)
        statement = statement.order_by(
            KopiProductionBatch.business_date.desc(),
            KopiProductionBatch.recorded_at.desc(),
            KopiProductionBatch.id,
        ).limit(LIST_LIMIT + 1)
        rows = (await uow.session.execute(statement)).all()
        return BatchPage(
            batches=tuple(_view(principal, *row) for row in rows[:LIST_LIMIT]),
            truncated=len(rows) > LIST_LIMIT,
        )

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> BatchView | None:
        found = (
            await session.execute(
                select(KopiProductionBatch, KopiRecipe, KopiItem)
                .join(KopiRecipe, KopiRecipe.id == KopiProductionBatch.recipe_id)
                .join(KopiItem, KopiItem.id == KopiProductionBatch.output_item_id)
                .where(
                    KopiProductionBatch.recorded_by == principal.user_id,
                    KopiProductionBatch.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if found is None:
            return None
        batch, recipe, item = found
        if batch.request_fingerprint != fingerprint:
            raise key_reused()
        return _view(principal, batch, recipe, item)


__all__ = ["BatchPage", "BatchView", "ProductionService", "batch_text"]

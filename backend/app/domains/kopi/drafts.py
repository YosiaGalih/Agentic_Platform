"""What an agent run on a KOPI BUKA TUTUP task is shown, the drafts it writes, and the drafts people read
(docs/phase-5/DESIGN.md section 10).

* ``kopi_context`` is frozen into the run's input snapshot when the run is requested (as the API, with the
  requester's permissions). ``kopi_unit`` says whether the task is in the Kopi unit. ``kopi_catalog`` is there
  only when the requester may read the catalog and also costs or reports (``kopi.catalog.read`` and
  ``kopi.costs.read`` or ``kopi.reports.read``): the current business date, the ACTIVE products in menu order
  with the options of their active sale recipe (code, name, group) and its option groups (code, rule,
  max_select: which selections the recipe sells), the ACTIVE items and the ACTIVE channels, each by code and
  name. Never a cost, a price, a fee, a stock level, an order, a payment or a customer.
  Names are untrusted user text, invisible characters removed and cut short; the prompt labels them as data.
  Lists are capped (``SNAPSHOT_*``) and whole products are taken in menu order; ``truncated`` says something
  was left out.
* ``draft_preview`` and ``draft_summary`` run as the agent worker, in the run's unit. They check again what
  the planner checked against the snapshot (the product, its options and the items still exist, the date is
  one of the last ``SUMMARY_DAYS`` business days) and insert the draft without ``RETURNING``: the worker reads
  only the codes, kinds and states migration 0007 grants it, and never a draft.
* ``KopiDraftService`` lists a task's drafts for people who read its unit's tasks, each kind only for those
  who may read what filling it shows (``kopi.costs.read`` for an HPP preview, ``kopi.reports.read`` for a
  daily summary), and fills a draft for its reader: an HPP preview is computed from today's averages,
  prices and fees (``costing.py``; nothing is stored), a summary's placeholders from the daily report. The
  model never writes a figure.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, NotFound
from app.core.text import strip_invisible
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.placeholders import placeholders_in
from app.domains.clients.pricing import format_rupiah, rupiah_text
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi import costing
from app.domains.kopi.business_day import business_date, cutoff_hour
from app.domains.kopi.catalog import ProductKind, RecordStatus
from app.domains.kopi.channels import current_fees
from app.domains.kopi.costing import CostingRejected
from app.domains.kopi.placeholders import fill_summary
from app.domains.kopi.prices import current_price
from app.domains.kopi.quantities import percent_text, value_text
from app.domains.kopi.recipes import GroupRule, LoadedOption, LoadedRecipe, RecipePurpose, RecipeStatus
from app.domains.kopi.recipes import active_recipe as load_active_recipe
from app.domains.kopi.reports import DailyReport, ReportService
from app.domains.kopi.units import KOPI_UNIT_CODE, require_kopi_unit, require_permission, visible
from app.infrastructure.models import (
    AgentRun,
    BusinessUnit,
    KopiAgentDraft,
    KopiChannel,
    KopiItem,
    KopiOption,
    KopiOptionGroup,
    KopiProduct,
    KopiRecipe,
    KopiStockBalance,
    Task,
)

RESOURCE_TYPE = "kopi_agent_draft"
LIST_LIMIT = 50
SUMMARY_DAYS = 31  # a daily summary is for today or one of the 31 business days before it
SNAPSHOT_MAX_PRODUCTS = 30
SNAPSHOT_MAX_OPTIONS = 96  # over all products; a sale recipe has at most 12 options (recipes.MAX_OPTIONS)
SNAPSHOT_MAX_ITEMS = 50
SNAPSHOT_MAX_CHANNELS = 10
SNAPSHOT_NAME_MAX = 60
SNAPSHOT_OPTION_NAME_MAX = 30
STOCK_LIST_MAX = 5  # low or negative stock items named in a summary
# What an HPP preview may ask (the tool's arguments): a cost change of -50 % to +200 % (never 0) on at most
# MAX_COST_CHANGES items, at most MAX_PREVIEW_OPTIONS options, a new base price of 1 to MAX_PRICE rupiah.
MIN_CHANGE_PERCENT = -50
MAX_CHANGE_PERCENT = 200
MAX_COST_CHANGES = 5
MAX_PREVIEW_OPTIONS = 10
NONE_TEXT = "tidak ada"
NOT_CLOSED_TEXT = "belum ditutup"


class DraftKind(StrEnum):
    HPP_PREVIEW = "HPP_PREVIEW"
    DAILY_SUMMARY = "DAILY_SUMMARY"


# What a reader needs to see a draft of each kind: filling it shows costs, or the day's figures.
KIND_PERMISSION: Mapping[str, Permission] = {
    DraftKind.HPP_PREVIEW.value: Permission.KOPI_COSTS_READ,
    DraftKind.DAILY_SUMMARY.value: Permission.KOPI_REPORTS_READ,
}


def _stale() -> Conflict:
    return Conflict("The menu changed since this draft was written; ask the agent again.", code="DRAFT_STALE")


def _name(value: str, max_length: int = SNAPSHOT_NAME_MAX) -> str:
    return strip_invisible(value, max_length=max_length, single_line=True)


# ---------------------------------------------------------------------- what the agent is shown
async def kopi_context(
    session: AsyncSession, *, business_unit_id: uuid.UUID, can_draft: bool, now: datetime
) -> dict[str, Any]:
    """``kopi_unit``: the task is in the Kopi unit. ``kopi_catalog``: the codes and names a draft may name,
    when the requester may draft (``can_draft``)."""
    code = (
        await session.execute(select(BusinessUnit.code).where(BusinessUnit.id == business_unit_id))
    ).scalar_one_or_none()
    if code != KOPI_UNIT_CODE:
        return {"kopi_unit": False, "kopi_catalog": None}
    if not can_draft:
        return {"kopi_unit": True, "kopi_catalog": None}
    unit = business_unit_id
    products, cut_products = await _snapshot_products(session, unit)
    items = (
        await session.execute(
            select(KopiItem.code, KopiItem.name)
            .where(KopiItem.business_unit_id == unit, KopiItem.status == RecordStatus.ACTIVE.value)
            .order_by(KopiItem.code)
            .limit(SNAPSHOT_MAX_ITEMS + 1)
        )
    ).all()
    channels = (
        await session.execute(
            select(KopiChannel.code, KopiChannel.name)
            .where(KopiChannel.business_unit_id == unit, KopiChannel.status == RecordStatus.ACTIVE.value)
            .order_by(KopiChannel.code)
            .limit(SNAPSHOT_MAX_CHANNELS + 1)
        )
    ).all()
    return {
        "kopi_unit": True,
        "kopi_catalog": {
            "business_date": business_date(now, await cutoff_hour(session, unit)).isoformat(),
            "products": products,
            "items": [{"code": row.code, "name": _name(row.name)} for row in items[:SNAPSHOT_MAX_ITEMS]],
            "channels": [
                {"code": row.code, "name": _name(row.name)} for row in channels[:SNAPSHOT_MAX_CHANNELS]
            ],
            "truncated": cut_products
            or len(items) > SNAPSHOT_MAX_ITEMS
            or len(channels) > SNAPSHOT_MAX_CHANNELS,
        },
    }


async def _snapshot_products(
    session: AsyncSession, unit: uuid.UUID
) -> tuple[builtins.list[dict[str, Any]], bool]:
    rows = (
        await session.execute(
            select(KopiProduct.id, KopiProduct.code, KopiProduct.name, KopiProduct.kind)
            .where(KopiProduct.business_unit_id == unit, KopiProduct.status == RecordStatus.ACTIVE.value)
            .order_by(KopiProduct.position, KopiProduct.code)
            .limit(SNAPSHOT_MAX_PRODUCTS + 1)
        )
    ).all()
    ids = [row.id for row in rows]
    options: dict[uuid.UUID, builtins.list[dict[str, str]]] = {product_id: [] for product_id in ids}
    groups: dict[uuid.UUID, builtins.list[dict[str, Any]]] = {product_id: [] for product_id in ids}
    if ids:
        group_rows = await session.execute(
            select(
                KopiRecipe.product_id, KopiOptionGroup.code, KopiOptionGroup.rule, KopiOptionGroup.max_select
            )
            .join(KopiOptionGroup, KopiOptionGroup.recipe_id == KopiRecipe.id)
            .where(
                KopiRecipe.product_id.in_(ids),
                KopiRecipe.purpose == RecipePurpose.PENJUALAN.value,
                KopiRecipe.status == RecipeStatus.ACTIVE.value,
            )
            .order_by(KopiRecipe.product_id, KopiOptionGroup.position)
        )
        for group in group_rows:
            groups[group.product_id].append(
                {"code": group.code, "rule": group.rule, "max_select": group.max_select}
            )
        option_rows = await session.execute(
            select(
                KopiRecipe.product_id, KopiOption.code, KopiOption.name, KopiOptionGroup.code.label("group")
            )
            .join(KopiOption, KopiOption.recipe_id == KopiRecipe.id)
            .join(KopiOptionGroup, KopiOptionGroup.id == KopiOption.group_id)
            .where(
                KopiRecipe.product_id.in_(ids),
                KopiRecipe.purpose == RecipePurpose.PENJUALAN.value,
                KopiRecipe.status == RecipeStatus.ACTIVE.value,
            )
            .order_by(KopiRecipe.product_id, KopiOptionGroup.position, KopiOption.position)
        )
        for row in option_rows:
            options[row.product_id].append(
                {"code": row.code, "name": _name(row.name, SNAPSHOT_OPTION_NAME_MAX), "group": row.group}
            )
    products: builtins.list[dict[str, Any]] = []
    shown_options = 0
    for row in rows:
        own = options[row.id]
        if len(products) == SNAPSHOT_MAX_PRODUCTS or shown_options + len(own) > SNAPSHOT_MAX_OPTIONS:
            return products, True
        products.append(
            {
                "code": row.code,
                "name": _name(row.name),
                "kind": row.kind,
                "options": own,
                "groups": groups[row.id],
            }
        )
        shown_options += len(own)
    return products, False


# ---------------------------------------------------------------------- drafts the agent writes
@dataclass(frozen=True, slots=True)
class Drafted:
    id: uuid.UUID
    kind: DraftKind
    business_date: date


async def _today(session: AsyncSession, unit: uuid.UUID, now: datetime) -> date:
    return business_date(now, await cutoff_hour(session, unit))


async def _check_preview(session: AsyncSession, unit: uuid.UUID, content: Mapping[str, Any]) -> None:
    """The product is still sold, every option is one of its active sale recipe's and every item is active
    (409 ``UNKNOWN_PRODUCT``, ``UNKNOWN_OPTION``, ``UNKNOWN_ITEM``). Codes and states only."""
    product = (
        await session.execute(
            select(KopiProduct.id, KopiProduct.kind).where(
                KopiProduct.business_unit_id == unit,
                KopiProduct.code == content["product_code"],
                KopiProduct.status == RecordStatus.ACTIVE.value,
            )
        )
    ).one_or_none()
    if product is None:
        raise Conflict("That product is not on the menu.", code="UNKNOWN_PRODUCT")
    wanted = set(content["option_codes"])
    if wanted:
        known = set(
            (
                await session.execute(
                    select(KopiOption.code)
                    .join(KopiRecipe, KopiRecipe.id == KopiOption.recipe_id)
                    .where(
                        KopiRecipe.product_id == product.id,
                        KopiRecipe.purpose == RecipePurpose.PENJUALAN.value,
                        KopiRecipe.status == RecipeStatus.ACTIVE.value,
                    )
                )
            ).scalars()
        )
        if wanted - known:
            raise Conflict("That option is not one of the product's.", code="UNKNOWN_OPTION")
    changed = {str(change["item_code"]) for change in content["cost_changes"]}
    if changed:
        active = set(
            (
                await session.execute(
                    select(KopiItem.code).where(
                        KopiItem.business_unit_id == unit,
                        KopiItem.code.in_(changed),
                        KopiItem.status == RecordStatus.ACTIVE.value,
                    )
                )
            ).scalars()
        )
        if changed - active:
            raise Conflict("That item is not in the catalog.", code="UNKNOWN_ITEM")


async def _insert(
    session: AsyncSession,
    *,
    run: AgentRun,
    kind: DraftKind,
    day: date,
    content: dict[str, Any],
    now: datetime,
) -> Drafted:
    if run.task_id is None:  # pragma: no cover - a run always belongs to a task
        raise Conflict("The run has no task.", code="NO_TASK")
    draft_id = uuid.uuid4()
    await session.execute(
        insert(KopiAgentDraft).values(
            id=draft_id,
            business_unit_id=run.business_unit_id,
            kind=kind.value,
            task_id=run.task_id,
            created_by_run_id=run.id,
            content=content,
            business_date=day,
            created_at=now,
        )
    )
    return Drafted(id=draft_id, kind=kind, business_date=day)


async def draft_preview(
    session: AsyncSession, *, run: AgentRun, content: dict[str, Any], now: datetime
) -> Drafted:
    """An HPP what-if, from arguments the tool already validated, dated the business day it was drafted on."""
    unit = run.business_unit_id
    await require_kopi_unit(session, unit)
    await _check_preview(session, unit, content)
    return await _insert(
        session,
        run=run,
        kind=DraftKind.HPP_PREVIEW,
        day=await _today(session, unit, now),
        content=content,
        now=now,
    )


async def draft_summary(
    session: AsyncSession, *, run: AgentRun, day: date, text: str, now: datetime
) -> Drafted:
    """A daily summary for ``day``: today's business date or one of the ``SUMMARY_DAYS`` before it, at the
    unit's cut-off now (409 ``DATE_OUT_OF_RANGE``)."""
    unit = run.business_unit_id
    await require_kopi_unit(session, unit)
    if not in_summary_range(day, await _today(session, unit, now)):
        raise Conflict(
            "A summary is for today or one of the last 31 business days.", code="DATE_OUT_OF_RANGE"
        )
    return await _insert(
        session, run=run, kind=DraftKind.DAILY_SUMMARY, day=day, content={"text": text}, now=now
    )


def in_summary_range(day: date, today: date) -> bool:
    return today - timedelta(days=SUMMARY_DAYS) <= day <= today


# ---------------------------------------------------------------------- a daily summary's values
def _signed_rupiah(value: Decimal) -> str:
    whole = costing.whole_rupiah(value)
    return ("-" if whole < 0 else "") + format_rupiah(abs(whole))


def _best[T](rows: Iterable[T], key: Any) -> T | None:
    return min(rows, key=key, default=None)


def summary_values(report: DailyReport) -> dict[str, str]:
    """The ten placeholders of a daily summary, from one daily report, in whole rupiah. A figure whose list
    the report cut (``truncated``) is left out rather than understated: its placeholder stays unfilled."""
    figures = report.summary.figures
    top = _best(report.by_product, lambda row: (-row.quantity, row.product_name, row.product_code))
    channel = _best(report.by_channel, lambda row: (-row.figures.net, row.channel_name, row.channel_code))
    cash = next((method for method in report.payments_by_method if method.method == "TUNAI"), None)
    if cash is None or cash.difference is None:
        difference = NOT_CLOSED_TEXT
    elif cash.difference == 0:
        difference = "Rp 0"
    else:
        difference = ("lebih " if cash.difference > 0 else "kurang ") + format_rupiah(
            abs(costing.whole_rupiah(cash.difference))
        )
    values = {
        "jumlah_pesanan": str(report.summary.order_count),
        "penjualan_bersih": _signed_rupiah(figures.net),
        "potongan_platform": _signed_rupiah(figures.platform_fee),
        "hpp": _signed_rupiah(figures.hpp),
        "laba_kotor": _signed_rupiah(figures.gross_profit),
        "produk_terlaris": NONE_TEXT if top is None else f"{top.product_name} ({top.quantity})",
        "kanal_terbesar": NONE_TEXT if channel is None else channel.channel_name,
        "selisih_kas": difference,
        "stok_menipis": _stock_text(report),
    }
    if "waste" not in report.truncated:
        values["waste"] = _signed_rupiah(sum((row.value for row in report.waste), Decimal(0)))
    return values


def _stock_text(report: DailyReport) -> str:
    stock = report.current_stock
    named: dict[str, str] = {}
    for level in (*stock.negative_stock, *stock.low_stock):
        named.setdefault(level.item_code, level.item_name)
    names = sorted(named.values())
    cut = "current_stock" in report.truncated
    if not names:
        return NONE_TEXT
    shown = ", ".join(names[:STOCK_LIST_MAX])
    if cut:
        return f"{shown}, dan lainnya"
    if len(names) > STOCK_LIST_MAX:
        return f"{shown}, dan {len(names) - STOCK_LIST_MAX} lainnya"
    return shown


# ---------------------------------------------------------------------- drafts people read
@dataclass(frozen=True, slots=True)
class DraftView:
    id: uuid.UUID
    kind: str
    business_date: date
    content: dict[str, Any]
    created_by_run_id: uuid.UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class NamedOption:
    code: str
    name: str
    group: str


@dataclass(frozen=True, slots=True)
class CostChange:
    item_code: str
    item_name: str
    percent: int


@dataclass(frozen=True, slots=True)
class ChannelMargin:
    code: str
    name: str
    fee_percent: str | None
    price_now: str | None
    price_new: str | None
    margin_now: str | None
    margin_new: str | None


@dataclass(frozen=True, slots=True)
class PreviewView:
    product_code: str
    product_name: str
    product_kind: str
    options: builtins.list[NamedOption]
    cost_changes: builtins.list[CostChange]
    new_price: str | None
    current_hpp: str
    what_if_hpp: str
    channels: builtins.list[ChannelMargin]
    computed_at: datetime


@dataclass(frozen=True, slots=True)
class SummaryView:
    text: str
    filled: builtins.list[str]
    unfilled: builtins.list[str]


@dataclass(frozen=True, slots=True)
class FilledDraft:
    kind: str
    preview: PreviewView | None
    summary: SummaryView | None


def _selection(recipe: LoadedRecipe, codes: Sequence[str]) -> builtins.list[LoadedOption] | None:
    """The named options and, in each group none of them is in, its default, in recipe order; ``None`` when
    the recipe no longer allows the choice (an unknown code, two in a choose-one group, too many add-ons)."""
    named = set(codes)
    if named - {option.code for group in recipe.groups for option in group.options}:
        return None
    chosen: builtins.list[LoadedOption] = []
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


async def _averages(session: AsyncSession, item_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    ids = list(item_ids)
    found = {
        row.item_id: row.avg_cost
        for row in await session.execute(
            select(KopiStockBalance.item_id, KopiStockBalance.avg_cost).where(
                KopiStockBalance.item_id.in_(ids)
            )
        )
    }
    return {item_id: found.get(item_id, Decimal(0)) for item_id in ids}


def _hpp(
    kind: str, used: Mapping[uuid.UUID, Decimal], waste_percent: Decimal, avg: Mapping[uuid.UUID, Decimal]
) -> Decimal:
    if kind == ProductKind.STOK.value:
        (item_id,) = used  # a STOK product's HPP is its item's average, as an order records it
        return avg[item_id].quantize(costing.VALUE, rounding=ROUND_HALF_UP)
    return costing.racik_hpp(used, waste_percent, avg)


def _margin(price: Decimal | None, fee_percent: Decimal | None, hpp: Decimal) -> str | None:
    if price is None or fee_percent is None:
        return None
    return value_text(costing.unit_margin(price, fee_percent, hpp))


class KopiDraftService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._reports = ReportService(authorizer=authorizer, clock=clock)

    async def list(
        self, uow: UnitOfWork, principal: Principal, task_id: uuid.UUID
    ) -> builtins.list[DraftView]:
        """The task's drafts the caller may fill, newest first (at most ``LIST_LIMIT``)."""
        session = uow.session
        readable = await self._authorizer.units_for(
            principal, Permission.TASKS_READ, None, action="kopi.draft.list"
        )
        task = (
            await session.execute(
                select(Task.id, Task.business_unit_id).where(
                    Task.id == task_id, Task.business_unit_id.in_(readable)
                )
            )
        ).one_or_none()
        if task is None:
            raise NotFound()
        kinds = [
            kind
            for kind, permission in KIND_PERMISSION.items()
            if principal.can_in_business_unit(permission, task.business_unit_id)
        ]
        if not kinds:
            return []
        rows = await session.execute(
            select(KopiAgentDraft)
            .where(KopiAgentDraft.task_id == task.id, KopiAgentDraft.kind.in_(kinds))
            .order_by(KopiAgentDraft.created_at.desc(), KopiAgentDraft.id.desc())
            .limit(LIST_LIMIT)
        )
        return [
            DraftView(
                id=draft.id,
                kind=draft.kind,
                business_date=draft.business_date,
                content=dict(draft.content),
                created_by_run_id=draft.created_by_run_id,
                created_at=draft.created_at,
            )
            for draft in rows.scalars()
        ]

    async def fill(self, uow: UnitOfWork, principal: Principal, draft_id: uuid.UUID) -> FilledDraft:
        """The draft computed for its reader: 404 outside the units whose tasks they read, 403 without
        ``kopi.costs.read`` (preview) or ``kopi.reports.read`` (summary), 409 ``DRAFT_STALE`` for a preview
        the menu no longer allows. Nothing is stored."""
        session = uow.session
        action = "kopi.draft.fill"
        draft = await visible(
            session,
            principal,
            KopiAgentDraft,
            draft_id,
            Permission.TASKS_READ,
            authorizer=self._authorizer,
            action=action,
        )
        await require_permission(
            principal,
            draft,
            KIND_PERMISSION[draft.kind],
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        if draft.kind == DraftKind.HPP_PREVIEW.value:
            return FilledDraft(kind=draft.kind, preview=await self._preview(session, draft), summary=None)
        report = await self._reports.daily(
            uow, principal, business_unit_id=draft.business_unit_id, business_date=draft.business_date
        )
        text = str(draft.content.get("text", ""))
        values = summary_values(report)
        named = placeholders_in(text)
        filled = [name for name in named if name in values]
        return FilledDraft(
            kind=draft.kind,
            preview=None,
            summary=SummaryView(
                text=fill_summary(text, {name: values[name] for name in filled}),
                filled=filled,
                unfilled=[name for name in named if name not in values],
            ),
        )

    async def _preview(self, session: AsyncSession, draft: KopiAgentDraft) -> PreviewView:
        content, unit = draft.content, draft.business_unit_id
        product = (
            await session.execute(
                select(KopiProduct).where(
                    KopiProduct.business_unit_id == unit,
                    KopiProduct.code == content["product_code"],
                    KopiProduct.status == RecordStatus.ACTIVE.value,
                )
            )
        ).scalar_one_or_none()
        if product is None:
            raise _stale()
        changes = [(str(change["item_code"]), int(change["percent"])) for change in content["cost_changes"]]
        items = {
            item.code: item
            for item in (
                await session.execute(
                    select(KopiItem).where(
                        KopiItem.business_unit_id == unit,
                        KopiItem.code.in_([code for code, _ in changes]),
                        KopiItem.status == RecordStatus.ACTIVE.value,
                    )
                )
            ).scalars()
        }
        if any(code not in items for code, _ in changes):
            raise _stale()
        chosen: builtins.list[LoadedOption] = []
        waste = Decimal(0)
        if product.kind == ProductKind.RACIK.value:
            recipe = await load_active_recipe(session, product_id=product.id)
            selected = None if recipe is None else _selection(recipe, content["option_codes"])
            if recipe is None or selected is None:
                raise _stale()
            chosen, waste = selected, recipe.waste_percent
            try:
                used = costing.usage(recipe.lines, [option.deltas for option in chosen])
            except CostingRejected:
                raise _stale() from None
        elif content["option_codes"] or product.stock_item_id is None:
            raise _stale()
        else:
            used = {product.stock_item_id: Decimal(1)}
        avg = await _averages(session, used)
        percent = {items[code].id: change for code, change in changes}
        what_if = {
            item_id: costing.adjusted_avg(value, percent[item_id]) if item_id in percent else value
            for item_id, value in avg.items()
        }
        current_hpp = _hpp(product.kind, used, waste, avg)
        what_if_hpp = _hpp(product.kind, used, waste, what_if)
        new_price = content.get("new_price")
        return PreviewView(
            product_code=product.code,
            product_name=product.name,
            product_kind=product.kind,
            options=await self._named(session, chosen),
            cost_changes=[CostChange(code, items[code].name, change) for code, change in changes],
            new_price=None if new_price is None else str(int(new_price)),
            current_hpp=value_text(current_hpp),
            what_if_hpp=value_text(what_if_hpp),
            channels=await self._margins(
                session,
                product,
                chosen,
                None if new_price is None else Decimal(int(new_price)),
                current_hpp,
                what_if_hpp,
            ),
            computed_at=self._clock.now(),
        )

    @staticmethod
    async def _named(session: AsyncSession, chosen: Sequence[LoadedOption]) -> builtins.list[NamedOption]:
        names = {
            row.id: row.name
            for row in await session.execute(
                select(KopiOption.id, KopiOption.name).where(KopiOption.id.in_([o.id for o in chosen]))
            )
        }
        return [NamedOption(code=o.code, name=names.get(o.id, o.code), group=o.group) for o in chosen]

    @staticmethod
    async def _margins(
        session: AsyncSession,
        product: KopiProduct,
        chosen: Sequence[LoadedOption],
        new_price: Decimal | None,
        current_hpp: Decimal,
        what_if_hpp: Decimal,
    ) -> builtins.list[ChannelMargin]:
        """Per ACTIVE channel: today's price of the chosen product (its channel price, or the base price, plus
        the add-ons), a new base price plus the same add-ons, and what one unit leaves after the channel's fee
        and the HPP. Promotions and discounts are left out; a product never priced has no price or margin
        now."""
        channels = (
            (
                await session.execute(
                    select(KopiChannel)
                    .where(
                        KopiChannel.business_unit_id == product.business_unit_id,
                        KopiChannel.status == RecordStatus.ACTIVE.value,
                    )
                    .order_by(KopiChannel.code)
                )
            )
            .scalars()
            .all()
        )
        fees = await current_fees(session, [channel.id for channel in channels])
        margins = []
        for channel in channels:
            price = await current_price(session, product.id, channel.id)
            add_ons = {} if price is None else price.add_ons
            add_on = sum((add_ons.get(option.code, Decimal(0)) for option in chosen), Decimal(0))
            now_price = None if price is None else price.unit_price + add_on
            new = None if new_price is None else new_price + add_on
            fee = fees[channel.id].fee_percent if channel.id in fees else None
            margins.append(
                ChannelMargin(
                    code=channel.code,
                    name=channel.name,
                    fee_percent=None if fee is None else percent_text(fee),
                    price_now=None if now_price is None else rupiah_text(now_price),
                    price_new=None if new is None else rupiah_text(new),
                    margin_now=_margin(now_price, fee, current_hpp),
                    margin_new=_margin(now_price if new is None else new, fee, what_if_hpp),
                )
            )
        return margins

"""KOPI BUKA TUTUP stock: the stock list and card, goods received and waste (docs/phase-5/DESIGN.md sections
5.2, 6 and 11).

The stock list and card need ``kopi.catalog.read``; receiving goods and recording waste need
``kopi.inventory.record`` (paying a receipt from the drawer also ``kopi.cash.record``). Costs, averages and
values are shown only with ``kopi.costs.read``. Every command takes an ``Idempotency-Key``: the same key and
body return the same record, another body is 409 ``IDEMPOTENCY_KEY_REUSED``.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Header, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.kopi_schemas import (
    KopiReceiptIn,
    KopiReceiptLineOut,
    KopiReceiptListOut,
    KopiReceiptOut,
    KopiReceiptPreviewLineOut,
    KopiReceiptPreviewOut,
    KopiStockCardOut,
    KopiStockListOut,
    KopiStockMovementOut,
    KopiStockRowOut,
    WasteIn,
    WasteListOut,
    WasteOut,
)
from app.domains.clients.pricing import rupiah_text
from app.domains.kopi.inventory import StockCard, StockRow
from app.domains.kopi.quantities import cost_text, parse_quantity, quantity_text, value_text
from app.domains.kopi.receipts import ReceiptInput, ReceiptLineInput, ReceiptPreview, ReceiptView
from app.domains.kopi.waste import WasteView

router = APIRouter(prefix="/kopi", tags=["kopi"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]
From = Annotated[date | None, Query(alias="from")]
To = Annotated[date | None, Query(alias="to")]


def _optional(value: Decimal | None, text: Callable[[Decimal], str]) -> str | None:
    return None if value is None else text(value)


def _stock_row(row: StockRow) -> KopiStockRowOut:
    return KopiStockRowOut(
        item_id=row.item_id,
        business_unit_id=row.business_unit_id,
        code=row.code,
        name=row.name,
        kind=row.kind,
        base_unit=row.base_unit,
        on_hand=quantity_text(row.on_hand),
        min_stock=quantity_text(row.min_stock),
        below_min=row.below_min,
        negative=row.negative,
        avg_cost=_optional(row.avg_cost, cost_text),
        value=_optional(row.value, value_text),
    )


def _card(card: StockCard) -> KopiStockCardOut:
    return KopiStockCardOut(
        item_id=card.item_id,
        business_unit_id=card.business_unit_id,
        code=card.code,
        name=card.name,
        base_unit=card.base_unit,
        start=card.start,
        end=card.end,
        movements=[
            KopiStockMovementOut(
                seq=row.seq,
                business_date=row.business_date,
                kind=row.kind,
                quantity=quantity_text(row.quantity),
                on_hand_after=quantity_text(row.on_hand_after),
                source_type=row.source_type,
                source_id=row.source_id,
                recorded_by=row.recorded_by,
                created_at=row.created_at,
                unit_cost=_optional(row.unit_cost, cost_text),
                value=_optional(row.value, value_text),
            )
            for row in card.movements
        ],
        next_after_seq=card.next_after_seq,
    )


def _receipt_input(body: KopiReceiptIn) -> ReceiptInput:
    return ReceiptInput(
        business_unit_id=body.business_unit_id,
        supplier_id=body.supplier_id,
        received_on=body.received_on,
        payment_source=body.payment_source,
        note=body.note,
        lines=[
            ReceiptLineInput(
                item_id=line.item_id,
                quantity=parse_quantity(line.quantity),
                entered_in=line.entered_in,
                total_cost=Decimal(line.total_cost),
            )
            for line in body.lines
        ],
    )


def _preview(preview: ReceiptPreview) -> KopiReceiptPreviewOut:
    return KopiReceiptPreviewOut(
        total=rupiah_text(preview.total),
        lines=[
            KopiReceiptPreviewLineOut(
                line_no=line.line_no,
                item_id=line.item_id,
                base_quantity=quantity_text(line.base_quantity),
                unit_cost=cost_text(line.unit_cost),
                avg_cost=_optional(line.avg_cost, cost_text),
                cost_jump=line.cost_jump,
            )
            for line in preview.lines
        ],
    )


def _receipt(receipt: ReceiptView) -> KopiReceiptOut:
    return KopiReceiptOut(
        id=receipt.id,
        business_unit_id=receipt.business_unit_id,
        supplier_id=receipt.supplier_id,
        received_on=receipt.received_on,
        business_date=receipt.business_date,
        payment_source=receipt.payment_source,
        total=rupiah_text(receipt.total),
        note=receipt.note,
        recorded_by=receipt.recorded_by,
        recorded_at=receipt.recorded_at,
        lines=[
            KopiReceiptLineOut(
                line_no=line.line_no,
                item_id=line.item_id,
                item_code=line.item_code,
                item_name=line.item_name,
                entered_quantity=quantity_text(line.entered_quantity),
                entered_in=line.entered_in,
                base_quantity=quantity_text(line.base_quantity),
                total_cost=rupiah_text(line.total_cost),
                unit_cost=cost_text(line.unit_cost),
            )
            for line in receipt.lines
        ],
        cash_movement_id=receipt.cash_movement_id,
    )


def _waste(entry: WasteView) -> WasteOut:
    return WasteOut(
        id=entry.id,
        business_unit_id=entry.business_unit_id,
        item_id=entry.item_id,
        item_code=entry.item_code,
        item_name=entry.item_name,
        quantity=quantity_text(entry.quantity),
        reason=entry.reason,
        value=_optional(entry.value, value_text),
        business_date=entry.business_date,
        recorded_by=entry.recorded_by,
        recorded_at=entry.recorded_at,
    )


@router.get("/stock", response_model=KopiStockListOut)
async def list_stock(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
) -> KopiStockListOut:
    """Active items with what is on hand, by code, flagged below their minimum or below zero."""
    rows = await services.kopi_stock.list(uow, principal, business_unit_id=business_unit_id)
    return KopiStockListOut(items=[_stock_row(row) for row in rows])


@router.get("/stock/{item_id}/card", response_model=KopiStockCardOut)
async def stock_card(
    item_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    start: From = None,
    end: To = None,
    after_seq: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> KopiStockCardOut:
    """The item's movements in a period of business days (default: the last 31, up to today), oldest first,
    with the balance after each; at most 366 days (400 ``PERIOD_TOO_LONG``)."""
    card = await services.kopi_stock.card(
        uow, principal, item_id, start=start, end=end, after_seq=after_seq, limit=limit
    )
    return _card(card)


@router.post("/receipts/preview", response_model=KopiReceiptPreviewOut)
async def preview_receipt(
    body: KopiReceiptIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KopiReceiptPreviewOut:
    """What a receipt would record, with each line's unit cost and a flag on one far from the average; nothing
    is written."""
    return _preview(await services.kopi_receipts.preview(uow, principal, _receipt_input(body)))


@router.post("/receipts", status_code=201, response_model=KopiReceiptOut)
async def record_receipt(
    body: KopiReceiptIn,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> KopiReceiptOut:
    """Goods received: stock in at each line's unit cost; from the drawer, the drawer's cash out too."""
    receipt = await services.kopi_receipts.record(
        uow, principal, _receipt_input(body), idempotency_key=idempotency_key
    )
    await uow.commit()
    return _receipt(receipt)


@router.get("/receipts", response_model=KopiReceiptListOut)
async def list_receipts(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    start: From = None,
    end: To = None,
) -> KopiReceiptListOut:
    """Receipts newest first, at most 200."""
    page = await services.kopi_receipts.list(
        uow, principal, business_unit_id=business_unit_id, start=start, end=end
    )
    return KopiReceiptListOut(
        receipts=[_receipt(receipt) for receipt in page.receipts], truncated=page.truncated
    )


@router.post("/waste", status_code=201, response_model=WasteOut)
async def record_waste(
    body: WasteIn,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> WasteOut:
    """Stock thrown away, valued at the moving average."""
    entry = await services.kopi_waste.record(
        uow,
        principal,
        item_id=body.item_id,
        quantity=parse_quantity(body.quantity),
        reason=body.reason,
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return _waste(entry)


@router.get("/waste", response_model=WasteListOut)
async def list_waste(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    start: From = None,
    end: To = None,
) -> WasteListOut:
    """Waste entries newest first, at most 200."""
    page = await services.kopi_waste.list(
        uow, principal, business_unit_id=business_unit_id, start=start, end=end
    )
    return WasteListOut(entries=[_waste(entry) for entry in page.entries], truncated=page.truncated)

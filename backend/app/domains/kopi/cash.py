"""The cash drawer (docs/phase-5/DESIGN.md section 5.6).

Task 5 adds only what a goods receipt paid from the drawer needs: one ``KAS_KELUAR`` entry for the receipt's
total on the same business date, written in the receipt's transaction. It carries the receipt as its source
(at most one per receipt, the database's ``uq_kopi_cash_movements_source``) and therefore no idempotency key
of its own. The rest of the drawer (opening float, owner deposits and withdrawals, reversal) comes in Task 12.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.pricing import rupiah_text
from app.domains.identity.principal import Principal
from app.domains.kopi.records import event
from app.infrastructure.models import KopiCashMovement

RECEIPT_REASON = "Pembelian barang"


class CashKind(StrEnum):
    MODAL_AWAL = "MODAL_AWAL"
    KAS_KELUAR = "KAS_KELUAR"
    SETORAN_OWNER = "SETORAN_OWNER"
    PENGAMBILAN_OWNER = "PENGAMBILAN_OWNER"


class CashStatus(StrEnum):
    TERCATAT = "TERCATAT"
    DIBALIK = "DIBALIK"


async def record_receipt_cash_out(
    uow: UnitOfWork,
    principal: Principal,
    *,
    unit_id: uuid.UUID,
    business_date: date,
    receipt_id: uuid.UUID,
    amount: Decimal,
    now: datetime,
) -> KopiCashMovement:
    """Cash paid from the drawer for a receipt (``amount`` > 0, whole rupiah); audited
    ``kopi.cash.recorded``. The caller has checked ``kopi.cash.record``."""
    movement = KopiCashMovement(
        id=uuid.uuid4(),
        business_unit_id=unit_id,
        business_date=business_date,
        kind=CashKind.KAS_KELUAR.value,
        amount=amount,
        currency_code="IDR",
        reason=RECEIPT_REASON,
        status=CashStatus.TERCATAT.value,
        reversed_by=None,
        reversed_at=None,
        reverse_reason=None,
        source_type="RECEIPT",
        source_id=receipt_id,
        recorded_by=principal.user_id,
        recorded_at=now,
        idempotency_key=None,
        request_fingerprint=None,
        updated_at=now,
        version=1,
    )
    uow.session.add(movement)
    await uow.session.flush()
    uow.record(
        event(
            principal,
            action="kopi.cash.recorded",
            resource_type="kopi_cash_movement",
            resource_id=movement.id,
            business_unit_id=unit_id,
            metadata={"kind": movement.kind, "amount": rupiah_text(amount), "source_type": "RECEIPT"},
        )
    )
    return movement


__all__ = ["RECEIPT_REASON", "CashKind", "CashStatus", "record_receipt_cash_out"]

"""A price inside the text of a post (docs/phase-8/DESIGN.md section 5): ``{{harga:KOPI_SUSU}}``.

It becomes the newest base price of that product when approval is asked for, and the publication remembers
which code said which amount. So an old price never goes online unseen: one that changed since stops the
publication (``PRICE_CHANGED``) until somebody asks again."""

from __future__ import annotations

import re
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.clients.pricing import format_rupiah, rupiah_text
from app.domains.kopi.catalog import RecordStatus
from app.domains.kopi.prices import current_prices
from app.domains.kopi.text import PRODUCT_CODE_PATTERN
from app.domains.publishing.text import check_length
from app.domains.stock.text import TextRejected
from app.infrastructure.models import KopiProduct

_PRICE: Final = re.compile(r"\{\{harga:(" + PRODUCT_CODE_PATTERN.pattern + r")\}\}", re.ASCII)
_FOUND: Final = "\x00"  # no text holds it
# One brace, a full-width one, a space or capitals: meant as a price all the same.
_ALMOST: Final = re.compile(r"[{\uff5b]\s*harga\b|\bharga\s*:\s*\w+\s*[}\uff5d]", re.IGNORECASE)
# What fills it in says "Rp 18.000" itself: "Rp Rp 18.000" and "Rp 18.000rb" are not meant.
_SAID_TWICE: Final = re.compile(rf"\brp\.?\s*{_FOUND}|{_FOUND}\w", re.IGNORECASE)


def price_codes(caption: str) -> list[str]:
    """The products whose price the text names, each once. Other double braces, and what was almost written as
    a price, are a mistake somebody would read online: ``PLACEHOLDER_INVALID``."""
    rest = _PRICE.sub(_FOUND, caption)
    doubled = any(part in rest for part in ("{{", "}}", "{" + _FOUND, _FOUND + "}"))
    if doubled or _ALMOST.search(rest) or _SAID_TWICE.search(rest):
        raise TextRejected("PLACEHOLDER_INVALID")
    return list(dict.fromkeys(_PRICE.findall(caption)))


def with_prices(caption: str, amounts: Mapping[str, Decimal]) -> str:
    return _PRICE.sub(lambda found: format_rupiah(amounts[found[1]]), caption)


def without_prices(caption: str) -> str:
    return _PRICE.sub(" ", caption)


async def current_amounts(
    session: AsyncSession, business_unit_id: uuid.UUID, codes: Collection[str]
) -> dict[str, Decimal]:
    """What these products cost now. One that is unknown here, archived or never priced is left out."""
    if not codes:
        return {}
    found = await session.execute(
        select(KopiProduct.id, KopiProduct.code).where(
            KopiProduct.business_unit_id == business_unit_id,
            KopiProduct.code.in_(codes),
            KopiProduct.status == RecordStatus.ACTIVE.value,
        )
    )
    products: dict[uuid.UUID, str] = dict(found.all())
    prices = await current_prices(session, products.keys())
    return {products[id_]: price.base_price for id_, price in prices.items()}


@dataclass(frozen=True)
class Filled:
    """A text as it would go online now."""

    caption: str | None  # None when there is a problem
    prices: dict[str, Decimal | None]  # by code, in the order of the text; None: no such price
    problem: str | None  # a code for the field ``caption``


async def filled(
    session: AsyncSession, business_unit_id: uuid.UUID, caption: str, hashtags: Sequence[str]
) -> Filled:
    try:
        codes = price_codes(caption)
    except TextRejected as refused:
        return Filled(None, {}, refused.code)
    amounts = await current_amounts(session, business_unit_id, codes)
    named: dict[str, Decimal | None] = {code: amounts.get(code) for code in codes}
    if len(amounts) < len(codes):
        return Filled(None, named, "PRICE_UNKNOWN")
    text = with_prices(caption, amounts)
    try:
        check_length(text, hashtags)
    except TextRejected as refused:
        return Filled(None, named, refused.code)
    return Filled(text, named, None)


def stored(prices: Mapping[str, Decimal]) -> list[dict[str, str]]:
    """As the publication keeps them."""
    return [{"code": code, "amount": rupiah_text(amount)} for code, amount in prices.items()]


def read(rows: list[dict[str, Any]]) -> dict[str, Decimal]:
    return {str(row["code"]): Decimal(str(row["amount"])) for row in rows}

"""Quantities, unit costs, values and percentages at the API boundary (docs/phase-5/IMPLEMENTATION_PLAN.md,
Global Constraints): exact decimal strings in, fixed-place strings out, never a float."""

from __future__ import annotations

import re
from decimal import Decimal

from app.domains.kopi.costing import COST, QUANTITY, VALUE

_QUANTITY = re.compile(r"(0|[1-9][0-9]{0,10})(\.[0-9]{1,3})?", re.ASCII)
_SIGNED_QUANTITY = re.compile(r"-?(0|[1-9][0-9]{0,10})(\.[0-9]{1,3})?", re.ASCII)
_PERCENT = re.compile(r"(0|[1-9][0-9]?)(\.[0-9]{1,2})?", re.ASCII)
_PERCENT_PLACES = Decimal("0.01")


def parse_quantity(text: str, *, signed: bool = False) -> Decimal:
    """A quantity in base units (at most 3 places); ``signed`` allows a leading minus (an option's delta)."""
    if (_SIGNED_QUANTITY if signed else _QUANTITY).fullmatch(text) is None:
        raise ValueError("a quantity is a decimal number with at most 3 places")
    return Decimal(text) + 0  # "-0" is 0


def quantity_text(value: Decimal) -> str:
    return f"{value.quantize(QUANTITY) + 0:f}"


def cost_text(value: Decimal) -> str:
    return f"{value.quantize(COST) + 0:f}"


def value_text(value: Decimal) -> str:
    return f"{value.quantize(VALUE) + 0:f}"


def parse_percent(text: str) -> Decimal:
    """A fee or waste percentage: 0 to 99.99, at most 2 places (the services bound it further)."""
    if _PERCENT.fullmatch(text) is None:
        raise ValueError("a percentage is a decimal number below 100 with at most 2 places")
    return Decimal(text)


def percent_text(value: Decimal) -> str:
    return f"{value.quantize(_PERCENT_PLACES) + 0:f}"

"""The recommendation rules and their bounds (docs/phase-6/DESIGN.md section 5.3, docs/phase-9/DESIGN.md
section 5).

Code is the source of truth: the Owner may switch a rule off or move its one threshold inside the bounds here;
nothing else about a rule can be changed at run time.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from app.core.errors import FieldError, ValidationFailed
from app.domains.clients.units import CLIENT_UNIT_CODE
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.stock.units import STOCK_UNIT_CODE

COMPANY = "COMPANY"  # the rules of finance and personal data: for every unit, and for what belongs to none


class Level(StrEnum):
    """In order of urgency."""

    PENTING = "PENTING"
    PERIKSA = "PERIKSA"
    IDE = "IDE"


@dataclass(frozen=True, slots=True)
class RuleSpec:
    key: str
    unit_code: str  # or ``COMPANY``
    level: Level
    default: int | None
    minimum: int | None
    maximum: int | None


@dataclass(frozen=True, slots=True)
class RuleSetting:
    enabled: bool
    threshold: int | None


_KOPI, _CLIENT, _STOCK = KOPI_UNIT_CODE, CLIENT_UNIT_CODE, STOCK_UNIT_CODE
_SPECS = (
    RuleSpec("KOPI_STOCK_LOW", _KOPI, Level.PENTING, 7, 1, 30),
    RuleSpec("KOPI_STOCK_NEGATIVE", _KOPI, Level.PENTING, None, None, None),
    RuleSpec("KOPI_THIN_MARGIN", _KOPI, Level.PERIKSA, 30, 0, 90),
    RuleSpec("KOPI_DAY_NOT_CLOSED", _KOPI, Level.PENTING, 1, 1, 7),
    RuleSpec("KOPI_CASH_SHORT", _KOPI, Level.PERIKSA, 3, 1, 7),
    RuleSpec("KOPI_PAYOUT_LATE", _KOPI, Level.PERIKSA, 14, 1, 60),
    RuleSpec("MARKETING_POST_MISSED", _KOPI, Level.PERIKSA, 2, 1, 14),
    RuleSpec("MARKETING_WEEK_EMPTY", _KOPI, Level.IDE, 7, 1, 30),
    RuleSpec("CLIENT_INVOICE_OVERDUE", _CLIENT, Level.PENTING, 1, 1, 60),
    RuleSpec("CLIENT_QUOTE_EXPIRING", _CLIENT, Level.PERIKSA, 3, 0, 14),
    RuleSpec("CLIENT_MILESTONE_OVERDUE", _CLIENT, Level.PENTING, 1, 1, 30),
    RuleSpec("CLIENT_SLIP_MISSING", _CLIENT, Level.PERIKSA, 30, 1, 120),
    RuleSpec("CLIENT_PAYMENT_UNVERIFIED", _CLIENT, Level.PENTING, 2, 1, 14),
    RuleSpec("STOCK_READY_NOT_SUBMITTED", _STOCK, Level.PERIKSA, 7, 1, 60),
    RuleSpec("STOCK_REVIEW_STALE", _STOCK, Level.PERIKSA, 30, 7, 120),
    RuleSpec("STOCK_REJECTED_OPEN", _STOCK, Level.PERIKSA, 14, 1, 90),
    RuleSpec("STOCK_BEST_SELLER", _STOCK, Level.IDE, 3, 1, 50),
    RuleSpec("FINANCE_BILL_DUE", COMPANY, Level.PENTING, 3, 0, 30),
    RuleSpec("FINANCE_COST_WAITING", COMPANY, Level.PENTING, 1, 0, 14),
    RuleSpec("FINANCE_NO_COSTS", COMPANY, Level.PERIKSA, None, None, None),
    RuleSpec("FINANCE_LOSS", COMPANY, Level.PERIKSA, None, None, None),
    RuleSpec("PRIVACY_REQUEST_DUE", COMPANY, Level.PENTING, 1, 0, 3),
)
RULES: Mapping[str, RuleSpec] = MappingProxyType({spec.key: spec for spec in _SPECS})


def default_setting(rule: str) -> RuleSetting:
    return RuleSetting(enabled=True, threshold=RULES[rule].default)


def checked_threshold(rule: str, threshold: int | None) -> int | None:
    """``threshold`` when the rule takes it, else ``ValidationFailed``."""
    spec = RULES[rule]
    if spec.minimum is None or spec.maximum is None:
        if threshold is not None:
            raise ValidationFailed(field_errors=[FieldError(field="threshold", code="not_applicable")])
        return None
    if threshold is None or not spec.minimum <= threshold <= spec.maximum:
        raise ValidationFailed(field_errors=[FieldError(field="threshold", code="out_of_range")])
    return threshold

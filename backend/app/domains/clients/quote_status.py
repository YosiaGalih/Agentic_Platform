"""The quote state machine (docs/phase-4/DESIGN.md section 5.3).

Pure code: the service reads and locks the rows, this module decides which moves exist. A changed quote is a
new version, never an edit: the version in force becomes SUPERSEDED and the quote returns to DRAFT. Migration
0006's guard allows the same moves (plus the return to DRAFT that a new version makes), so a bug here cannot
reach the database as an illegal status.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from enum import StrEnum
from types import MappingProxyType

from app.core.errors import Conflict


class QuoteStatus(StrEnum):
    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    SENT = "SENT"
    ACCEPTED = "ACCEPTED"
    DECLINED = "DECLINED"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"


_S = QuoteStatus
QUOTE_TRANSITIONS: Mapping[QuoteStatus, frozenset[QuoteStatus]] = MappingProxyType(
    {
        _S.DRAFT: frozenset({_S.PENDING_APPROVAL, _S.WITHDRAWN}),
        _S.PENDING_APPROVAL: frozenset({_S.APPROVED, _S.REJECTED, _S.WITHDRAWN}),
        _S.APPROVED: frozenset({_S.SENT, _S.WITHDRAWN}),
        _S.SENT: frozenset({_S.ACCEPTED, _S.DECLINED}),
        _S.ACCEPTED: frozenset(),
        _S.DECLINED: frozenset(),
        _S.REJECTED: frozenset(),
        _S.WITHDRAWN: frozenset(),
    }
)
# A new version starts from any submitted quote that is neither accepted nor withdrawn: one waiting for the
# Owner (the salesperson spotted a mistake), approved, sent, rejected or declined. A draft is edited in place;
# an expired quote is one of these statuses with a past valid_until, so it is covered.
NEW_VERSION_FROM = frozenset({_S.PENDING_APPROVAL, _S.APPROVED, _S.SENT, _S.REJECTED, _S.DECLINED})
# The statuses whose valid_until still matters: once answered, rejected or withdrawn, expiry changes nothing.
_EXPIRING = frozenset({_S.DRAFT, _S.PENDING_APPROVAL, _S.APPROVED, _S.SENT})
EXPIRED = "EXPIRED"


def require_quote_transition(current: QuoteStatus, target: QuoteStatus) -> None:
    if target not in QUOTE_TRANSITIONS[current]:
        raise Conflict(
            f"A quote cannot move from {current.value} to {target.value}.",
            code="INVALID_QUOTE_TRANSITION",
        )


def require_new_version(current: QuoteStatus) -> None:
    if current not in NEW_VERSION_FROM:
        raise Conflict(
            f"A quote in {current.value} cannot take a new version.",
            code="INVALID_QUOTE_TRANSITION",
        )


def is_expired(status: QuoteStatus, valid_until: date, today: date) -> bool:
    """True once the Jakarta date is past valid_until; an accepted quote never expires."""
    return status is not _S.ACCEPTED and valid_until < today


def shown_status(status: QuoteStatus, valid_until: date, today: date) -> str:
    """The status a person sees: an open quote past its validity reads EXPIRED (it is never stored)."""
    if status in _EXPIRING and valid_until < today:
        return EXPIRED
    return status.value

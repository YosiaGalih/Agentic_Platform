"""The limits of a cost (docs/phase-9/DESIGN.md section 4)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Final

# Rupiah. More waits for the decision of somebody else. ``app.guard_expense`` (0015) holds the same number.
APPROVAL_ABOVE: Final = Decimal(2_000_000)
COST_MAX: Final = Decimal(1_000_000_000)
FIRST_DAY: Final = date(2020, 1, 1)
AHEAD: Final = timedelta(days=62)  # rent of the next month may be written down before it begins
DUE_AHEAD: Final = timedelta(days=366)
NOTE_MAX: Final = 300
PAYEE_MAX: Final = 120
PROOFS_MAX: Final = 5

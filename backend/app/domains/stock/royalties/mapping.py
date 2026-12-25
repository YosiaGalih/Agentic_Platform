"""Royalty column mappings (docs/phase-3/DESIGN.md section 5.8).

No marketplace documents its royalty export, so a person maps the report's columns to these fields once per
marketplace, from the header of a first file. Header names are untrusted text: they are only compared, never
interpreted.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

# ISO 4217 codes a royalty line may carry (DESIGN 5.8); the same list is a CHECK in migration 0005.
CURRENCIES = frozenset({"USD", "EUR", "GBP", "IDR", "AUD", "CAD", "JPY", "SGD"})

DecimalSeparator = Literal[".", ","]
Delimiter = Literal[",", ";", "\t"]


class RoyaltyField(StrEnum):
    PERIOD_DATE = "period_date"
    EXTERNAL_ASSET_ID = "external_asset_id"
    FILENAME = "filename"
    GROSS_AMOUNT = "gross_amount"
    WITHHOLDING_AMOUNT = "withholding_amount"
    NET_AMOUNT = "net_amount"
    CURRENCY = "currency"
    UNITS = "units"
    TRANSACTION_REF = "transaction_ref"
    LICENSE_TYPE = "license_type"
    TITLE = "title"


class DateFormat(StrEnum):
    ISO = "YYYY-MM-DD"
    MONTH_FIRST = "MM/DD/YYYY"
    DAY_FIRST = "DD/MM/YYYY"
    MONTH = "YYYY-MM"


@dataclass(frozen=True)
class MappingSpec:
    columns: dict[RoyaltyField, str]
    fixed_currency: str | None
    date_format: DateFormat
    decimal_separator: DecimalSeparator
    delimiter: Delimiter


class MappingInvalid(ValueError):
    """A mapping that cannot read the file: ``code`` and the royalty ``field`` it concerns."""

    def __init__(self, code: str, field: str) -> None:
        self.code = code
        self.field = field
        super().__init__(f"{code}: {field}")


def validate_mapping(spec: MappingSpec, header: Sequence[str]) -> None:
    """Refuses a mapping without a date, a clip reference (ID or filename), an amount (gross or net) and a
    currency (a column or a fixed one), or one whose columns are not in ``header`` exactly once."""
    columns = spec.columns
    if RoyaltyField.PERIOD_DATE not in columns:
        raise MappingInvalid("MAPPING_REQUIRED_FIELD", RoyaltyField.PERIOD_DATE)
    if RoyaltyField.EXTERNAL_ASSET_ID not in columns and RoyaltyField.FILENAME not in columns:
        raise MappingInvalid("MAPPING_REQUIRED_FIELD", RoyaltyField.EXTERNAL_ASSET_ID)
    if RoyaltyField.GROSS_AMOUNT not in columns and RoyaltyField.NET_AMOUNT not in columns:
        raise MappingInvalid("MAPPING_REQUIRED_FIELD", RoyaltyField.NET_AMOUNT)
    if spec.fixed_currency is not None and spec.fixed_currency not in CURRENCIES:
        raise MappingInvalid("CURRENCY_NOT_ALLOWED", "fixed_currency")
    if RoyaltyField.CURRENCY not in columns and spec.fixed_currency is None:
        raise MappingInvalid("MAPPING_REQUIRED_FIELD", RoyaltyField.CURRENCY)
    names = [name.strip() for name in header]
    for field in RoyaltyField:
        column = columns.get(field)
        if column is None:
            continue
        if not column.strip():
            raise MappingInvalid("MAPPING_COLUMN_MISSING", field)
        count = names.count(column.strip())
        if count == 0:
            raise MappingInvalid("MAPPING_COLUMN_MISSING", field)
        if count > 1:
            raise MappingInvalid("MAPPING_COLUMN_AMBIGUOUS", field)

"""The royalty CSV parser (docs/phase-3/DESIGN.md sections 5.8 and 7): pure, deterministic, never a float.

The file is untrusted input. It is refused whole (``RoyaltyFileRejected``) when it is larger than 1,000,000
bytes, not strict UTF-8 (a BOM is allowed; a NUL byte is refused), has no header, has more than 20,000 rows or
60 columns, has a cell longer than 2,000 characters, or has an unclosed or misplaced quote (``MALFORMED_CSV``:
read leniently, it would swallow the lines after it). Otherwise every non-blank row after the header becomes
a ``ParsedRow``: ``OK``, ``ERROR`` with the first problem found, or ``SKIPPED`` for a summary row (no date and
no clip reference, such as a total at the end of a report). A row with a filled cell past the header is
``EXTRA_CELLS``: its cells are shifted, so reading them by position would give wrong amounts.

Row numbers count the header as row 1 and include blank rows, so they match the spreadsheet in simple files.
Text cells are refused (``TEXT_REJECTED``), never rewritten, when they hold invisible or bidi characters or
are longer than their column; they are shown through ``safeText.ts`` and exported with a ``'`` prefix.
"""

from __future__ import annotations

import csv
import dataclasses
import hashlib
import io
import json
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from app.domains.stock.royalties.mapping import (
    CURRENCIES,
    DateFormat,
    DecimalSeparator,
    MappingSpec,
    RoyaltyField,
    validate_mapping,
)
from app.domains.stock.text import TextRejected, clean_line

MAX_FILE_BYTES = 1_000_000
MAX_ROWS = 20_000
MAX_COLUMNS = 60
MAX_CELL = 2_000
MAX_AMOUNT = Decimal(1_000_000)
MAX_SCALE = 4
MAX_UNITS = 1_000_000

# Column lengths of app.royalty_lines (migration 0005).
TEXT_LENGTHS = {
    RoyaltyField.EXTERNAL_ASSET_ID: 200,
    RoyaltyField.FILENAME: 255,
    RoyaltyField.TRANSACTION_REF: 200,
    RoyaltyField.LICENSE_TYPE: 200,
    RoyaltyField.TITLE: 2_000,
}

_DIGITS = frozenset("0123456789")
_GROUP_SEPARATORS = frozenset({",", ".", " ", "\u00a0"})
_SCALE = Decimal(1).scaleb(-MAX_SCALE)
_UNITS = re.compile(r"-?[0-9]{1,7}")
_DATES = {
    DateFormat.ISO: re.compile(r"(?P<y>[0-9]{4})-(?P<m>[0-9]{2})-(?P<d>[0-9]{2})"),
    DateFormat.MONTH_FIRST: re.compile(r"(?P<m>[0-9]{1,2})/(?P<d>[0-9]{1,2})/(?P<y>[0-9]{4})"),
    DateFormat.DAY_FIRST: re.compile(r"(?P<d>[0-9]{1,2})/(?P<m>[0-9]{1,2})/(?P<y>[0-9]{4})"),
    DateFormat.MONTH: re.compile(r"(?P<y>[0-9]{4})-(?P<m>[0-9]{2})"),
}

RowStatus = Literal["OK", "ERROR", "SKIPPED"]


class RoyaltyFileRejected(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class AmountRejected(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _RowRejected(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ParsedRow:
    row_number: int
    status: RowStatus
    error_code: str | None
    period_date: date | None = None
    external_asset_id: str | None = None
    filename: str | None = None
    gross: Decimal | None = None
    withholding: Decimal | None = None
    net: Decimal | None = None
    currency: str | None = None
    units: int | None = None
    transaction_ref: str | None = None
    license_type: str | None = None
    title_text: str | None = None
    line_hash: str | None = None


@dataclass(frozen=True)
class ParsedImport:
    rows: list[ParsedRow]
    header: list[str]


def _digits(text: str) -> bool:
    return bool(text) and all(char in _DIGITS for char in text)


def parse_amount(text: str, decimal_separator: DecimalSeparator) -> Decimal:
    """A money amount from report text: thousands separators (``.``, ``,`` or a space other than the decimal
    separator) only between consistent groups of three digits, after a first group of one to three digits
    that does not start with 0; brackets or a leading ``-`` for a negative; at most four decimals (trailing
    zeros past them are dropped) and |amount| <= 1,000,000. Anything else, a currency symbol included, is
    refused."""
    value = text.strip()
    negative = False
    if value.startswith("(") and value.endswith(")"):
        value, negative = value[1:-1], True
    elif value.startswith("-"):
        value, negative = value[1:], True
    if value.count(decimal_separator) > 1:
        raise AmountRejected("BAD_AMOUNT")
    whole, has_fraction, fraction = value.partition(decimal_separator)
    if has_fraction and not _digits(fraction):
        raise AmountRejected("BAD_AMOUNT")
    if not _digits(whole):
        separators = {char for char in whole if char not in _DIGITS}
        if len(separators) != 1 or not separators <= _GROUP_SEPARATORS:
            raise AmountRejected("BAD_AMOUNT")
        groups = whole.split(separators.pop())
        # A grouped number never starts with 0: "0,123" is a decimal written with the wrong separator.
        if not (1 <= len(groups[0]) <= 3 and _digits(groups[0])) or groups[0].startswith("0"):
            raise AmountRejected("BAD_AMOUNT")
        if not all(len(group) == 3 and _digits(group) for group in groups[1:]):
            raise AmountRejected("BAD_AMOUNT")
        whole = "".join(groups)
    if len(fraction) > MAX_SCALE:
        if fraction[MAX_SCALE:].strip("0"):
            raise AmountRejected("SCALE_TOO_LARGE")
        fraction = fraction[:MAX_SCALE]
    amount = Decimal(f"{whole}.{fraction}" if fraction else whole)
    if amount > MAX_AMOUNT:
        raise AmountRejected("AMOUNT_OUT_OF_RANGE")
    return -amount if negative else amount


def _decode(data: bytes) -> str:
    if len(data) > MAX_FILE_BYTES:
        raise RoyaltyFileRejected("TOO_LARGE")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise RoyaltyFileRejected("ENCODING") from None
    if "\x00" in text:
        raise RoyaltyFileRejected("ENCODING")
    return text.removeprefix("\ufeff")


def _records(text: str, delimiter: str) -> Iterator[list[str]]:
    # Strict: an unclosed or misplaced quote refuses the file instead of swallowing the lines after it.
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    try:
        for record in reader:
            if len(record) > MAX_COLUMNS:
                raise RoyaltyFileRejected("TOO_MANY_COLUMNS")
            if any(len(cell) > MAX_CELL for cell in record):
                raise RoyaltyFileRejected("CELL_TOO_LONG")
            yield record
    except csv.Error as error:
        code = "CELL_TOO_LONG" if "field larger than field limit" in str(error) else "MALFORMED_CSV"
        raise RoyaltyFileRejected(code) from None


def _blank(record: Sequence[str]) -> bool:
    return all(not cell.strip() for cell in record)


def _header_and_rows(data: bytes, delimiter: str) -> tuple[list[str], Iterator[list[str]]]:
    records = _records(_decode(data), delimiter)
    for record in records:
        if not _blank(record):
            return [cell.strip() for cell in record], records
    raise RoyaltyFileRejected("NO_HEADER")


def read_header(data: bytes, delimiter: str) -> list[str]:
    """The first non-blank row, each name stripped: what the mapping editor offers to map."""
    header, _ = _header_and_rows(data, delimiter)
    return header


def _date(text: str, date_format: DateFormat) -> date:
    match = _DATES[date_format].fullmatch(text)
    if match is None:
        raise _RowRejected("BAD_DATE")
    parts = match.groupdict()
    try:
        return date(int(parts["y"]), int(parts["m"]), int(parts.get("d") or 1))
    except ValueError:
        raise _RowRejected("BAD_DATE") from None


def _text(text: str, field: RoyaltyField) -> str | None:
    if not text:
        return None
    try:
        return clean_line(text, max_length=TEXT_LENGTHS[field])
    except TextRejected:
        raise _RowRejected("TEXT_REJECTED") from None


def _amount(text: str, decimal_separator: DecimalSeparator) -> Decimal | None:
    if not text:
        return None
    try:
        return parse_amount(text, decimal_separator)
    except AmountRejected as rejected:
        raise _RowRejected(rejected.code) from None


def _canonical(amount: Decimal | None) -> str | None:
    return None if amount is None else str((amount + 0).quantize(_SCALE))


def line_hash(row: ParsedRow, occurrence: int = 1) -> str:
    """SHA-256 of the money facts of a row and of its place among the rows of its file with the same facts:
    what makes two report lines the same payment (DESIGN 5.8). Two sales of a clip on one day at one price
    are two copies of the same facts; the n-th copy hashes the same in every file, so a later report that
    lists one more copy adds one new line instead of none."""
    facts = {
        "period_date": row.period_date.isoformat() if row.period_date else None,
        "external_asset_id": row.external_asset_id,
        "filename": row.filename,
        "gross": _canonical(row.gross),
        "withholding": _canonical(row.withholding),
        "net": _canonical(row.net),
        "currency": row.currency,
        "units": row.units,
        "license_type": row.license_type,
        "occurrence": occurrence,
    }
    canonical = json.dumps(facts, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


class _Row:
    """Reads the mapped cells of one record; a mapped column past the end of a short row reads as blank."""

    def __init__(self, record: Sequence[str], positions: dict[RoyaltyField, int], width: int) -> None:
        self._record = record
        self._positions = positions
        # A filled cell past the header means the cells are shifted (an unquoted "1,234.50", say): read by
        # position they would give wrong amounts, so the row is an error. Blank trailing cells are not data.
        self.extra_cells = any(cell.strip() for cell in record[width:])

    def __getitem__(self, field: RoyaltyField) -> str:
        position = self._positions.get(field)
        if position is None or position >= len(self._record):
            return ""
        return self._record[position].strip()


def _parse_row(row_number: int, cells: _Row, spec: MappingSpec) -> ParsedRow:
    F = RoyaltyField  # noqa: N806 - a short alias keeps the field-by-field reading on one line each
    if not cells[F.PERIOD_DATE] and not cells[F.EXTERNAL_ASSET_ID] and not cells[F.FILENAME]:
        return ParsedRow(row_number=row_number, status="SKIPPED", error_code=None)
    if cells.extra_cells:
        return ParsedRow(row_number=row_number, status="ERROR", error_code="EXTRA_CELLS")
    values: dict[str, object] = {}
    try:
        values["period_date"] = _date(cells[F.PERIOD_DATE], spec.date_format)
        values["external_asset_id"] = _text(cells[F.EXTERNAL_ASSET_ID], F.EXTERNAL_ASSET_ID)
        values["filename"] = _text(cells[F.FILENAME], F.FILENAME)
        if values["external_asset_id"] is None and values["filename"] is None:
            raise _RowRejected("MISSING_ASSET_REF")
        values["gross"] = _amount(cells[F.GROSS_AMOUNT], spec.decimal_separator)
        values["withholding"] = _amount(cells[F.WITHHOLDING_AMOUNT], spec.decimal_separator)
        values["net"] = _amount(cells[F.NET_AMOUNT], spec.decimal_separator)
        if values["gross"] is None and values["net"] is None:
            raise _RowRejected("MISSING_AMOUNT")
        currency = cells[F.CURRENCY].upper() or spec.fixed_currency
        if currency not in CURRENCIES:
            raise _RowRejected("CURRENCY_NOT_ALLOWED")
        values["currency"] = currency
        units = cells[F.UNITS]
        if units:
            if not _UNITS.fullmatch(units) or abs(int(units)) > MAX_UNITS:
                raise _RowRejected("BAD_UNITS")
            values["units"] = int(units)
        values["transaction_ref"] = _text(cells[F.TRANSACTION_REF], F.TRANSACTION_REF)
        values["license_type"] = _text(cells[F.LICENSE_TYPE], F.LICENSE_TYPE)
        values["title_text"] = _text(cells[F.TITLE], F.TITLE)
    except _RowRejected as rejected:
        return ParsedRow(row_number=row_number, status="ERROR", error_code=rejected.code, **values)  # type: ignore[arg-type]
    return ParsedRow(row_number=row_number, status="OK", error_code=None, **values)  # type: ignore[arg-type]


def with_line_hashes(rows: Sequence[ParsedRow]) -> list[ParsedRow]:
    """The rows with the hash of every ``OK`` row, each copy of the same facts numbered in row order."""
    seen: Counter[str] = Counter()
    hashed: list[ParsedRow] = []
    for row in rows:
        if row.status != "OK":
            hashed.append(row)
            continue
        facts = line_hash(row, occurrence=0)
        seen[facts] += 1
        hashed.append(dataclasses.replace(row, line_hash=line_hash(row, occurrence=seen[facts])))
    return hashed


def parse_csv(data: bytes, spec: MappingSpec) -> ParsedImport:
    """Parses a royalty report with a mapping checked against its header (``MappingInvalid`` otherwise)."""
    header, records = _header_and_rows(data, spec.delimiter)
    validate_mapping(spec, header)
    positions = {field: header.index(column.strip()) for field, column in spec.columns.items()}
    rows: list[ParsedRow] = []
    for row_number, record in enumerate(records, start=2):
        if _blank(record):
            continue
        if row_number > MAX_ROWS + 1:
            raise RoyaltyFileRejected("TOO_MANY_ROWS")
        rows.append(_parse_row(row_number, _Row(record, positions, len(header)), spec))
    return ParsedImport(rows=with_line_hashes(rows), header=header)

"""Royalty column mapping and CSV parser (docs/phase-3/DESIGN.md section 5.8): pure, no database.

Every number the parser returns is a ``Decimal`` or an ``int``, never a ``float``; bidi and other invisible
characters are built from escapes (``make unicode-scan`` refuses them in tracked files).
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal

import pytest
from app.domains.stock.royalties.mapping import (
    DateFormat,
    MappingInvalid,
    MappingSpec,
    RoyaltyField,
    validate_mapping,
)
from app.domains.stock.royalties.parser import (
    AmountRejected,
    ParsedRow,
    RoyaltyFileRejected,
    parse_amount,
    parse_csv,
    read_header,
)

F = RoyaltyField
RLO = "\u202e"

BASIC_COLUMNS = {
    F.PERIOD_DATE: "Date",
    F.EXTERNAL_ASSET_ID: "Asset ID",
    F.NET_AMOUNT: "Net",
    F.CURRENCY: "Currency",
}


def spec(
    columns: dict[RoyaltyField, str] | None = None,
    *,
    fixed_currency: str | None = None,
    date_format: DateFormat = DateFormat.ISO,
    decimal_separator: str = ".",
    delimiter: str = ",",
) -> MappingSpec:
    return MappingSpec(
        columns=dict(BASIC_COLUMNS if columns is None else columns),
        fixed_currency=fixed_currency,
        date_format=date_format,
        decimal_separator=decimal_separator,  # type: ignore[arg-type]
        delimiter=delimiter,  # type: ignore[arg-type]
    )


def csv_bytes(rows: list[list[str]], delimiter: str = ",") -> bytes:
    def cell(value: str) -> str:
        if any(char in value for char in (delimiter, '"', "\n", "\r")):
            return '"' + value.replace('"', '""') + '"'
        return value

    return "".join(delimiter.join(cell(value) for value in row) + "\r\n" for row in rows).encode()


HEADER = ["Date", "Asset ID", "Net", "Currency"]


def one_row(row: list[str], mapping: MappingSpec | None = None, header: list[str] = HEADER) -> ParsedRow:
    parsed = parse_csv(csv_bytes([header, row], (mapping or spec()).delimiter), mapping or spec())
    assert len(parsed.rows) == 1
    return parsed.rows[0]


def rejected_file(data: bytes, mapping: MappingSpec | None = None) -> str:
    with pytest.raises(RoyaltyFileRejected) as caught:
        parse_csv(data, mapping or spec())
    return caught.value.code


# --- file level


def test_a_utf8_bom_is_dropped_from_the_first_header():
    data = b"\xef\xbb\xbf" + csv_bytes([HEADER, ["2026-11-03", "A1", "1.50", "USD"]])
    parsed = parse_csv(data, spec())
    assert parsed.header == HEADER
    assert parsed.rows[0].status == "OK"
    assert read_header(data, ",") == HEADER


def test_bytes_that_are_not_utf8_reject_the_file():
    data = csv_bytes([HEADER]) + b"2026-11-03,Caf\xe9,1.50,USD\r\n"
    assert rejected_file(data) == "ENCODING"


def test_a_nul_byte_rejects_the_file():
    assert rejected_file(csv_bytes([HEADER, ["2026-11-03", "A\x001", "1", "USD"]])) == "ENCODING"


def test_a_file_over_one_million_bytes_is_refused_before_anything_else():
    assert rejected_file(b"\xe9" * 1_000_001) == "TOO_LARGE"


def test_no_header_rejects_the_file():
    assert rejected_file(b"") == "NO_HEADER"
    assert rejected_file(b"\r\n , \r\n\r\n") == "NO_HEADER"
    with pytest.raises(RoyaltyFileRejected) as caught:
        read_header(b"\r\n", ",")
    assert caught.value.code == "NO_HEADER"


def test_more_than_sixty_columns_reject_the_file():
    header = HEADER + [f"Extra {n}" for n in range(57)]
    assert len(header) == 61
    assert rejected_file(csv_bytes([header])) == "TOO_MANY_COLUMNS"
    assert parse_csv(csv_bytes([header[:60]]), spec()).rows == []
    wide_row = ["2026-11-03", "A1", "1", "USD"] + [""] * 57
    assert rejected_file(csv_bytes([HEADER, wide_row])) == "TOO_MANY_COLUMNS"


def test_a_cell_longer_than_two_thousand_characters_rejects_the_file():
    title = {**BASIC_COLUMNS, F.TITLE: "Title"}
    header = [*HEADER, "Title"]
    ok = parse_csv(csv_bytes([header, ["2026-11-03", "A1", "1", "USD", "x" * 2000]]), spec(title))
    assert ok.rows[0].title_text == "x" * 2000
    assert rejected_file(csv_bytes([header, ["2026-11-03", "A1", "1", "USD", "x" * 2001]]), spec(title)) == (
        "CELL_TOO_LONG"
    )
    # Past the csv module's own field limit (131,072) it is still CELL_TOO_LONG, not a crash.
    assert (
        rejected_file(csv_bytes([header, ["2026-11-03", "A1", "1", "USD", "x" * 200_000]]), spec(title))
        == "CELL_TOO_LONG"
    )


def test_more_than_twenty_thousand_rows_reject_the_file():
    row = ["2026-11-03", "A1", "1", "USD"]
    assert len(parse_csv(csv_bytes([HEADER] + [row] * 20_000), spec()).rows) == 20_000
    assert rejected_file(csv_bytes([HEADER] + [row] * 20_001)) == "TOO_MANY_ROWS"


def test_row_numbers_count_the_header_as_one_and_blank_lines_produce_no_row():
    data = csv_bytes([HEADER, ["2026-11-03", "A1", "1", "USD"], [], ["2026-11-04", "A2", "2", "USD"]])
    parsed = parse_csv(data, spec())
    assert [row.row_number for row in parsed.rows] == [2, 4]


def test_semicolons_tabs_and_quoted_cells():
    semicolon = parse_csv(
        csv_bytes([HEADER, ["2026-11-03", "A;1", "1.234,56", "EUR"]], ";"),
        spec(decimal_separator=",", delimiter=";"),
    )
    assert semicolon.rows[0].external_asset_id == "A;1"
    assert semicolon.rows[0].net == Decimal("1234.56")
    tab = parse_csv(csv_bytes([HEADER, ["2026-11-03", "A1", "7.5", "USD"]], "\t"), spec(delimiter="\t"))
    assert tab.rows[0].net == Decimal("7.5")


def test_an_unclosed_or_misplaced_quote_rejects_the_file_instead_of_swallowing_rows():
    # Read leniently, the open quote would swallow the next line into one cell and the row would vanish.
    unclosed = b'Date,Asset ID,Net,Currency\r\n2026-11-03,"A1,1.50,USD\r\n2026-11-04,A2,2.00,USD\r\n'
    assert rejected_file(unclosed) == "MALFORMED_CSV"
    assert rejected_file(b'Date,Asset ID,Net,Currency\r\n2026-11-03,"A1"x,1.50,USD\r\n') == "MALFORMED_CSV"
    with pytest.raises(RoyaltyFileRejected) as caught:
        read_header(b'"Date,Asset ID\r\n', ",")
    assert caught.value.code == "MALFORMED_CSV"


def test_a_row_with_more_filled_cells_than_the_header_is_an_error_not_shifted_amounts():
    header = ["Date", "Asset ID", "Currency", "Net"]
    columns = {
        F.PERIOD_DATE: "Date",
        F.EXTERNAL_ASSET_ID: "Asset ID",
        F.CURRENCY: "Currency",
        F.NET_AMOUNT: "Net",
    }
    # An unquoted "1,234.50" splits into two cells: read by position, the net would be 1.
    row = one_row(["2026-11-03", "A1", "USD", "1", "234.50"], spec(columns), header)
    assert (row.status, row.error_code, row.net) == ("ERROR", "EXTRA_CELLS", None)
    # Blank cells past the header (a trailing delimiter) are not data, and stay accepted.
    ok = one_row(["2026-11-03", "A1", "USD", "1.50", "", " "], spec(columns), header)
    assert (ok.status, ok.net) == ("OK", Decimal("1.50"))


def test_short_rows_read_missing_cells_as_blank():
    row = one_row(["2026-11-03", "A1"])
    assert (row.status, row.error_code) == ("ERROR", "MISSING_AMOUNT")


# --- amounts


@pytest.mark.parametrize(
    ("text", "separator", "expected"),
    [
        ("1.234,56", ",", Decimal("1234.56")),
        ("1,234.56", ".", Decimal("1234.56")),
        ("1 234,56", ",", Decimal("1234.56")),
        ("1\u00a0234,56", ",", Decimal("1234.56")),
        ("1.000.000,00", ",", Decimal("1000000")),
        ("999 999,9999", ",", Decimal("999999.9999")),
        ("(12.50)", ".", Decimal("-12.50")),
        ("-12.5", ".", Decimal("-12.5")),
        ("  0.25 ", ".", Decimal("0.25")),
        ("12", ".", Decimal("12")),
        ("12.3000", ".", Decimal("12.3")),
        ("12.30000", ".", Decimal("12.3")),
        ("1000000", ".", Decimal("1000000")),
        ("-1000000.0000", ".", Decimal("-1000000")),
    ],
)
def test_amounts_are_read_as_decimals(text: str, separator: str, expected: Decimal):
    value = parse_amount(text, separator)  # type: ignore[arg-type]
    assert type(value) is Decimal
    assert value == expected


@pytest.mark.parametrize(
    ("text", "separator", "code"),
    [
        ("1,2345", ".", "BAD_AMOUNT"),
        ("12,34.5", ".", "BAD_AMOUNT"),
        ("1.234 567,8", ",", "BAD_AMOUNT"),
        ("1.234.56", ".", "BAD_AMOUNT"),
        ("0,123", ".", "BAD_AMOUNT"),
        ("01,234", ".", "BAD_AMOUNT"),
        ("0.123,45", ",", "BAD_AMOUNT"),
        ("$12", ".", "BAD_AMOUNT"),
        ("12 USD", ".", "BAD_AMOUNT"),
        ("1e5", ".", "BAD_AMOUNT"),
        ("--1", ".", "BAD_AMOUNT"),
        ("-(1)", ".", "BAD_AMOUNT"),
        ("(1", ".", "BAD_AMOUNT"),
        ("+12", ".", "BAD_AMOUNT"),
        (".5", ".", "BAD_AMOUNT"),
        ("12.", ".", "BAD_AMOUNT"),
        ("", ".", "BAD_AMOUNT"),
        ("12\u0663", ".", "BAD_AMOUNT"),
        ("12.34567", ".", "SCALE_TOO_LARGE"),
        ("1000000.0001", ".", "AMOUNT_OUT_OF_RANGE"),
        ("-1000001", ".", "AMOUNT_OUT_OF_RANGE"),
        ("9" * 1500, ".", "AMOUNT_OUT_OF_RANGE"),
    ],
)
def test_amounts_that_are_refused(text: str, separator: str, code: str):
    with pytest.raises(AmountRejected) as caught:
        parse_amount(text, separator)  # type: ignore[arg-type]
    assert caught.value.code == code


def test_an_amount_error_marks_the_row():
    assert one_row(["2026-11-03", "A1", "$12", "USD"]).error_code == "BAD_AMOUNT"
    assert one_row(["2026-11-03", "A1", "12.34567", "USD"]).error_code == "SCALE_TOO_LARGE"
    assert one_row(["2026-11-03", "A1", "1000000.0001", "USD"]).error_code == "AMOUNT_OUT_OF_RANGE"


def test_gross_withholding_and_net_are_kept_apart():
    columns = {**BASIC_COLUMNS, F.GROSS_AMOUNT: "Gross", F.WITHHOLDING_AMOUNT: "Tax"}
    header = [*HEADER, "Gross", "Tax"]
    row = one_row(["2026-11-03", "A1", "0.70", "USD", "1.00", "0.30"], spec(columns), header)
    assert (row.gross, row.withholding, row.net) == (Decimal("1.00"), Decimal("0.30"), Decimal("0.70"))
    gross_only = {F.PERIOD_DATE: "Date", F.EXTERNAL_ASSET_ID: "Asset ID", F.GROSS_AMOUNT: "Gross"}
    only = one_row(
        ["2026-11-03", "A1", "5"], spec(gross_only, fixed_currency="USD"), ["Date", "Asset ID", "Gross"]
    )
    assert (only.status, only.gross, only.net) == ("OK", Decimal("5"), None)


def test_a_row_without_any_amount_is_an_error():
    assert one_row(["2026-11-03", "A1", "", "USD"]).error_code == "MISSING_AMOUNT"


def test_negative_amounts_are_allowed_for_refunds():
    assert one_row(["2026-11-03", "A1", "(0.35)", "USD"]).net == Decimal("-0.35")


# --- dates


@pytest.mark.parametrize(
    ("text", "fmt", "expected"),
    [
        ("2026-11-03", DateFormat.ISO, date(2026, 11, 3)),
        ("31/12/2026", DateFormat.DAY_FIRST, date(2026, 12, 31)),
        ("12/31/2026", DateFormat.MONTH_FIRST, date(2026, 12, 31)),
        ("1/2/2026", DateFormat.MONTH_FIRST, date(2026, 1, 2)),
        ("2026-11", DateFormat.MONTH, date(2026, 11, 1)),
    ],
)
def test_dates_follow_the_mapping_format(text: str, fmt: DateFormat, expected: date):
    assert one_row([text, "A1", "1", "USD"], spec(date_format=fmt)).period_date == expected


@pytest.mark.parametrize(
    ("text", "fmt"),
    [
        ("2026-13-01", DateFormat.ISO),
        ("2026-02-30", DateFormat.ISO),
        ("31/12/2026", DateFormat.MONTH_FIRST),
        ("2026-11-03", DateFormat.MONTH),
        ("2026-11", DateFormat.ISO),
        ("03-11-2026", DateFormat.DAY_FIRST),
        ("2026-11-03T10:00", DateFormat.ISO),
        ("2026-\u0661\u0661-03", DateFormat.ISO),
        ("", DateFormat.ISO),
    ],
)
def test_dates_that_do_not_match_are_errors(text: str, fmt: DateFormat):
    row = one_row([text, "A1", "1", "USD"], spec(date_format=fmt))
    assert (row.status, row.error_code, row.period_date) == ("ERROR", "BAD_DATE", None)


# --- currency, units, references, text


def test_currency_is_uppercased_and_must_be_allowlisted():
    assert one_row(["2026-11-03", "A1", "1", " usd "]).currency == "USD"
    assert one_row(["2026-11-03", "A1", "1", "xyz"]).error_code == "CURRENCY_NOT_ALLOWED"
    assert one_row(["2026-11-03", "A1", "1", ""]).error_code == "CURRENCY_NOT_ALLOWED"


def test_a_fixed_currency_fills_rows_and_a_currency_column_wins_over_it():
    no_column = {F.PERIOD_DATE: "Date", F.EXTERNAL_ASSET_ID: "Asset ID", F.NET_AMOUNT: "Net"}
    row = one_row(
        ["2026-11-03", "A1", "1"], spec(no_column, fixed_currency="IDR"), ["Date", "Asset ID", "Net"]
    )
    assert row.currency == "IDR"
    both = spec(fixed_currency="IDR")
    assert one_row(["2026-11-03", "A1", "1", "EUR"], both).currency == "EUR"
    assert one_row(["2026-11-03", "A1", "1", ""], both).currency == "IDR"


def test_units_are_whole_numbers():
    columns = {**BASIC_COLUMNS, F.UNITS: "Units"}
    header = [*HEADER, "Units"]
    assert one_row(["2026-11-03", "A1", "1", "USD", "3"], spec(columns), header).units == 3
    assert one_row(["2026-11-03", "A1", "1", "USD", "-1"], spec(columns), header).units == -1
    assert one_row(["2026-11-03", "A1", "1", "USD", ""], spec(columns), header).units is None
    for bad in ("1.5", "x", "1000001", "1e3"):
        assert one_row(["2026-11-03", "A1", "1", "USD", bad], spec(columns), header).error_code == "BAD_UNITS"


def test_a_row_names_the_clip_by_id_or_filename():
    by_name = {F.PERIOD_DATE: "Date", F.FILENAME: "File", F.NET_AMOUNT: "Net", F.CURRENCY: "Currency"}
    header = ["Date", "File", "Net", "Currency"]
    row = one_row(["2026-11-03", "kbt_abcdefabcdef.mp4", "1", "USD"], spec(by_name), header)
    assert (row.status, row.filename, row.external_asset_id) == ("OK", "kbt_abcdefabcdef.mp4", None)
    assert one_row(["2026-11-03", "", "1", "USD"]).error_code == "MISSING_ASSET_REF"


def test_a_total_row_without_date_and_clip_is_skipped():
    row = one_row(["", "", "123.45", "USD"])
    assert (row.status, row.error_code, row.line_hash) == ("SKIPPED", None, None)


def test_text_cells_with_invisible_or_bidi_characters_are_refused():
    columns = {**BASIC_COLUMNS, F.TITLE: "Title", F.LICENSE_TYPE: "License", F.TRANSACTION_REF: "Ref"}
    header = [*HEADER, "Title", "License", "Ref"]
    ok = one_row(["2026-11-03", "A1", "1", "USD", "  Uap kopi  ", "Standard", "T-1"], spec(columns), header)
    assert (ok.title_text, ok.license_type, ok.transaction_ref) == ("Uap kopi", "Standard", "T-1")
    bad = one_row(["2026-11-03", "A1", "1", "USD", f"Kopi{RLO}", "Standard", "T-1"], spec(columns), header)
    assert (bad.status, bad.error_code) == ("ERROR", "TEXT_REJECTED")
    zero_width = one_row(["2026-11-03", "A\u200b1", "1", "USD", "", "", ""], spec(columns), header)
    assert zero_width.error_code == "TEXT_REJECTED"


def test_a_reference_longer_than_its_column_is_refused():
    assert one_row(["2026-11-03", "A" * 201, "1", "USD"]).error_code == "TEXT_REJECTED"
    assert one_row(["2026-11-03", "A" * 200, "1", "USD"]).status == "OK"


def test_no_number_is_ever_a_float():
    columns = {**BASIC_COLUMNS, F.GROSS_AMOUNT: "Gross", F.WITHHOLDING_AMOUNT: "Tax", F.UNITS: "Units"}
    header = [*HEADER, "Gross", "Tax", "Units"]
    data = csv_bytes(
        [
            header,
            ["2026-11-03", "A1", "0.7", "USD", "1", "0.3", "2"],
            ["2026-11-03", "A2", "x", "USD", "1", "", ""],
        ]
    )
    for row in parse_csv(data, spec(columns)).rows:
        for field in dataclasses.fields(row):
            value = getattr(row, field.name)
            assert not isinstance(value, float), field.name
        for value in (row.gross, row.withholding, row.net):
            assert value is None or type(value) is Decimal
        assert row.units is None or type(row.units) is int


# --- line hash


def test_the_line_hash_is_canonical_over_the_money_facts():
    first = one_row(["2026-11-03", "A1", "12.5", "USD"])
    same = one_row(["2026-11-03", "A1", "12.50", "usd"])
    other_currency = one_row(["2026-11-03", "A1", "12.5", "EUR"])
    other_day = one_row(["2026-11-04", "A1", "12.5", "USD"])
    assert first.line_hash is not None
    assert len(first.line_hash) == 64
    assert int(first.line_hash, 16) >= 0
    assert first.line_hash == same.line_hash
    assert first.line_hash != other_currency.line_hash
    assert first.line_hash != other_day.line_hash
    assert one_row(["2026-11-03", "A1", "$1", "USD"]).line_hash is None


def test_copies_of_a_line_in_one_file_are_told_apart_by_their_place_among_the_copies():
    sale = ["2026-11-03", "A1", "0.33", "USD"]
    first = parse_csv(csv_bytes([HEADER, sale, ["2026-11-03", "A2", "1", "USD"], sale]), spec()).rows
    later = parse_csv(csv_bytes([HEADER, sale, sale, sale]), spec()).rows
    assert first[0].line_hash != first[2].line_hash
    # The n-th copy hashes the same in every file: a later report with one more sale adds one new line.
    assert [row.line_hash for row in later[:2]] == [first[0].line_hash, first[2].line_hash]
    assert later[2].line_hash not in {row.line_hash for row in first}


def test_the_line_hash_separates_gross_from_net_and_the_title_does_not_count():
    columns = {
        F.PERIOD_DATE: "Date",
        F.EXTERNAL_ASSET_ID: "Asset ID",
        F.GROSS_AMOUNT: "Gross",
        F.NET_AMOUNT: "Net",
        F.CURRENCY: "Currency",
        F.TITLE: "Title",
    }
    header = ["Date", "Asset ID", "Gross", "Net", "Currency", "Title"]
    gross = one_row(["2026-11-03", "A1", "5", "", "USD", "a"], spec(columns), header)
    net = one_row(["2026-11-03", "A1", "", "5", "USD", "a"], spec(columns), header)
    retitled = one_row(["2026-11-03", "A1", "5", "", "USD", "b"], spec(columns), header)
    assert gross.line_hash != net.line_hash
    assert gross.line_hash == retitled.line_hash


# --- header and mapping


def test_read_header_returns_the_first_non_blank_row_stripped():
    assert read_header(b"\r\n ; \r\n Date ;Net\r\n1;2\r\n", ";") == ["Date", "Net"]


def test_a_mapping_without_gross_and_net_is_refused():
    columns = {F.PERIOD_DATE: "Date", F.EXTERNAL_ASSET_ID: "Asset ID", F.CURRENCY: "Currency"}
    with pytest.raises(MappingInvalid) as caught:
        validate_mapping(spec(columns), HEADER)
    assert (caught.value.code, caught.value.field) == ("MAPPING_REQUIRED_FIELD", "net_amount")


@pytest.mark.parametrize(
    ("drop", "field"),
    [
        ((F.PERIOD_DATE,), "period_date"),
        ((F.EXTERNAL_ASSET_ID,), "external_asset_id"),
        ((F.CURRENCY,), "currency"),
    ],
)
def test_a_mapping_needs_a_date_a_clip_reference_and_a_currency(drop: tuple[RoyaltyField, ...], field: str):
    columns = {key: value for key, value in BASIC_COLUMNS.items() if key not in drop}
    with pytest.raises(MappingInvalid) as caught:
        validate_mapping(spec(columns), HEADER)
    assert (caught.value.code, caught.value.field) == ("MAPPING_REQUIRED_FIELD", field)


def test_a_mapped_column_must_be_in_the_header_exactly_once():
    with pytest.raises(MappingInvalid) as caught:
        validate_mapping(spec({**BASIC_COLUMNS, F.NET_AMOUNT: "Earnings"}), HEADER)
    assert (caught.value.code, caught.value.field) == ("MAPPING_COLUMN_MISSING", "net_amount")
    with pytest.raises(MappingInvalid) as caught:
        validate_mapping(spec(), [*HEADER, "Net"])
    assert (caught.value.code, caught.value.field) == ("MAPPING_COLUMN_AMBIGUOUS", "net_amount")
    with pytest.raises(MappingInvalid) as caught:
        parse_csv(csv_bytes([["Date", "Asset ID", "Currency"], ["2026-11-03", "A1", "USD"]]), spec())
    assert caught.value.code == "MAPPING_COLUMN_MISSING"


def test_a_fixed_currency_must_be_allowlisted():
    columns = {F.PERIOD_DATE: "Date", F.EXTERNAL_ASSET_ID: "Asset ID", F.NET_AMOUNT: "Net"}
    validate_mapping(spec(columns, fixed_currency="SGD"), HEADER)
    with pytest.raises(MappingInvalid) as caught:
        validate_mapping(spec(columns, fixed_currency="XYZ"), HEADER)
    assert (caught.value.code, caught.value.field) == ("CURRENCY_NOT_ALLOWED", "fixed_currency")


def test_a_complete_mapping_is_accepted():
    validate_mapping(spec(), HEADER)
    by_filename = {
        F.PERIOD_DATE: "Date",
        F.FILENAME: "Asset ID",
        F.GROSS_AMOUNT: "Net",
        F.CURRENCY: "Currency",
    }
    validate_mapping(spec(by_filename), HEADER)

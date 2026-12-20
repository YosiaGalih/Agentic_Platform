"""The marketplace CSV of a package (docs/phase-3/DESIGN.md sections 5.7, 6 and 7; IMPLEMENTATION_PLAN.md
Task 7). The package file name is tested with the submission payload (test_stock_submission_status.py)."""

from __future__ import annotations

import csv
import io

import pytest
from app.core.errors import Conflict
from app.domains.stock.package import (
    PACKAGE_CSV_MAX_BYTES,
    PackageRow,
    adobe_csv,
    package_csv,
    shutterstock_csv,
)
from app.domains.stock.rules.base import PlatformKey
from app.domains.stock.text import clean_description, clean_keywords, clean_release_names, clean_title

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

ROW = PackageRow(
    filename="kbt_aaaaaaaaaaaa.mp4",
    title='Kopi "tubruk" di pagi hari',
    description="Uap kopi panas; cahaya pagi dari samping.",
    keywords=("kopi susu", "café", "pagi"),
    categories=("Food", "Drink"),
    releases=("Rilis model A", "Rilis properti B"),
)


def parse(data: bytes) -> list[list[str]]:
    text = data.decode("utf-8")
    assert not text.startswith("\ufeff")
    return list(csv.reader(io.StringIO(text, newline="")))


def test_the_adobe_csv_has_the_marketplace_columns() -> None:
    assert parse(adobe_csv([ROW])) == [
        ["Filename", "Title", "Keywords", "Category", "Releases"],
        [
            "kbt_aaaaaaaaaaaa.mp4",
            'Kopi "tubruk" di pagi hari',
            "kopi susu,café,pagi",
            "Food,Drink",
            "Rilis model A,Rilis properti B",
        ],
    ]


def test_the_shutterstock_csv_has_the_marketplace_columns() -> None:
    assert parse(shutterstock_csv([ROW])) == [
        ["Filename", "Description", "Keywords", "Categories", "Illustration", "Mature Content", "Editorial"],
        [
            "kbt_aaaaaaaaaaaa.mp4",
            "Uap kopi panas; cahaya pagi dari samping.",
            "kopi susu,café,pagi",
            "Food,Drink",
            "no",
            "no",
            "no",
        ],
    ]


def test_every_cell_is_quoted_and_every_line_ends_with_crlf() -> None:
    data = adobe_csv([ROW, ROW])

    assert data.startswith(b'"Filename","Title","Keywords","Category","Releases"\r\n')
    assert b'"Kopi ""tubruk"" di pagi hari"' in data
    assert data.count(b"\r\n") == 3
    assert data.endswith(b"\r\n")
    assert "café".encode() in data


def test_empty_lists_are_empty_cells() -> None:
    row = PackageRow(
        filename="kbt_bbbbbbbbbbbb.mov",
        title="Kopi",
        description="Kopi",
        keywords=("kopi",),
        categories=(),
        releases=(),
    )

    assert parse(adobe_csv([row]))[1] == ["kbt_bbbbbbbbbbbb.mov", "Kopi", "kopi", "", ""]


def test_metadata_at_the_limits_never_starts_a_cell_with_a_formula_character() -> None:
    row = PackageRow(
        filename="kbt_cccccccccccc.mp4",
        title=clean_title("  Kopi-susu @pagi =manis  "),
        description=clean_description("  Kopi +gula, -es  "),
        keywords=tuple(clean_keywords(["  kopi-susu ", "a@b", "x=y"])),
        categories=("Food",),
        releases=tuple(clean_release_names(["  Model -A "])),
    )

    for data in (adobe_csv([row]), shutterstock_csv([row])):
        for line in parse(data):
            assert not [cell for cell in line if cell.startswith(FORMULA_PREFIXES)]


@pytest.mark.parametrize("cell", ['=HYPERLINK("http://x")', "+1", "-1", "@SUM(A1)", "\tkopi"])
def test_a_formula_cell_that_slipped_past_validation_is_refused(cell: str) -> None:
    for row in (
        PackageRow("kbt_dddddddddddd.mp4", cell, "Kopi", ("kopi",), (), ()),
        PackageRow("kbt_dddddddddddd.mp4", "Kopi", "Kopi", (cell,), (), ()),
        PackageRow("kbt_dddddddddddd.mp4", "Kopi", "Kopi", ("kopi",), (), (cell,)),
    ):
        with pytest.raises(ValueError, match="formula"):
            adobe_csv([row])


def test_a_csv_over_one_megabyte_is_refused() -> None:
    keywords = tuple(f"{index:02d}" + "k" * 48 for index in range(50))
    big = PackageRow("kbt_eeeeeeeeeeee.mp4", "K" * 200, "D" * 200, keywords, (), ("R" * 100,) * 10)
    rows = [big] * 500

    with pytest.raises(Conflict) as refused:
        package_csv(PlatformKey.ADOBE_STOCK, rows)

    assert refused.value.code == "PACKAGE_CSV_TOO_LARGE"
    assert len(adobe_csv(rows)) > PACKAGE_CSV_MAX_BYTES


def test_package_csv_writes_the_marketplace_format() -> None:
    assert package_csv(PlatformKey.ADOBE_STOCK, [ROW]) == adobe_csv([ROW])
    assert package_csv(PlatformKey.SHUTTERSTOCK, [ROW]) == shutterstock_csv([ROW])

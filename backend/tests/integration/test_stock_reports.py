"""The performance report of posted royalties and its CSV export (docs/phase-3/DESIGN.md section 5.9;
IMPLEMENTATION_PLAN.md Task 11), and the royalties an item's detail shows."""

from __future__ import annotations

import csv
import io
import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors
from tests.support.creative import Member, member
from tests.support.royalties import COLUMNS, HEADER, IMPORTS, accepted, create_mapping, csv_file, line, posted
from tests.support.stock import ITEMS, stock_events

REPORT = "/api/v1/stock/reports/performance"
UNITS_HEADER = [*HEADER, "Units"]


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "STOCK_VIDEO")


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


@pytest.fixture
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "STOCK_VIDEO")


@pytest.fixture
async def viewer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "auditor", "viewer_auditor", "STOCK_VIDEO")


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "STOCK_VIDEO")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "stock_operator", "CLIENT_SERVICES")


# ---------------------------------------------------------------------- helpers
def sale(*, units: str = "1", **values: str) -> list[str]:
    return [*line(**values), units]


async def report(
    who: Member,
    group_by: str,
    start: str = "2026-11",
    end: str = "2026-12",
    unit: uuid.UUID | None = None,
    **params: str,
) -> httpx.Response:
    return await who.client.get(
        REPORT,
        params={
            "business_unit_id": str(unit or who.unit),
            "from": start,
            "to": end,
            "group_by": group_by,
            **params,
        },
    )


async def rows_of(who: Member, group_by: str, start: str = "2026-11", end: str = "2026-12") -> list[Any]:
    response = await report(who, group_by, start, end)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["group_by"], body["from"], body["to"]) == (group_by, start, end)
    return list(body["rows"])


def by_key(rows: list[dict[str, Any]]) -> dict[tuple[str | None, str], tuple[Any, ...]]:
    """(key, currency) -> (label, gross, withholding, net, units, lines); the pair is unique."""
    pairs = {(row["key"], row["currency"]) for row in rows}
    assert len(pairs) == len(rows)
    return {
        (row["key"], row["currency"]): (
            row["label"],
            row["gross"],
            row["withholding"],
            row["net"],
            row["units"],
            row["lines"],
        )
        for row in rows
    }


async def asset_title(who: Member, item_id: str) -> str:
    response = await who.client.get(f"{ITEMS}/{item_id}")
    assert response.status_code == 200, response.text
    return str(response.json()["asset_title"])


# ---------------------------------------------------------------------- the report
async def test_currencies_and_amount_columns_stay_apart_in_every_grouping(
    owner: Member, operator: Member, finance: Member, viewer: Member, admin_db: asyncpg.Connection
) -> None:
    food = await accepted(owner, operator, admin_db, "AS1")
    animals = await accepted(
        owner, operator, admin_db, "AS2", meta={"categories": {"adobe_stock": "Animals"}}
    )
    mapping = await create_mapping(operator, columns={**COLUMNS, "units": "Units"})
    await posted(
        operator,
        finance,
        csv_file(
            sale(asset="AS1", date="2026-11-03", gross="1.00", tax="0.30", net="0.70", units="2"),
            sale(asset="AS1", date="2026-11-05", gross="12.34", tax="", net="10.00"),
            sale(asset="AS1", date="2026-12-01", gross="", tax="", net="5000", currency="IDR", units="3"),
            sale(asset="AS2", date="2026-11-10", gross="12.34", tax="", net=""),
            sale(asset="NOPE", date="2026-11-11", gross="3.00", tax="0", net="3.00"),
            sale(asset="AS1", date="2027-01-02", gross="9", tax="", net="9"),
            header=UNITS_HEADER,
        ),
        mapping,
    )
    food_title = await asset_title(operator, food["item_id"])
    animals_title = await asset_title(operator, animals["item_id"])

    items = await rows_of(viewer, "item")
    assert by_key(items) == {
        (food["item_id"], "USD"): (food_title, "13.3400", "0.3000", "10.7000", 3, 2),
        (food["item_id"], "IDR"): (food_title, None, None, "5000.0000", 3, 1),
        (animals["item_id"], "USD"): (animals_title, "12.3400", None, None, 1, 1),
        (None, "USD"): ("Belum dicocokkan", "3.0000", "0.0000", "3.0000", 1, 1),
    }
    assert items[-1]["key"] is None
    assert by_key(await rows_of(finance, "month")) == {
        ("2026-11", "USD"): ("2026-11", "28.6800", "0.3000", "13.7000", 5, 4),
        ("2026-12", "IDR"): ("2026-12", None, None, "5000.0000", 3, 1),
    }
    assert [row["key"] for row in await rows_of(finance, "month")] == ["2026-11", "2026-12"]
    assert by_key(await rows_of(operator, "category")) == {
        ("Food", "USD"): ("Food", "13.3400", "0.3000", "10.7000", 3, 2),
        ("Food", "IDR"): ("Food", None, None, "5000.0000", 3, 1),
        ("Animals", "USD"): ("Animals", "12.3400", None, None, 1, 1),
        (None, "USD"): ("Belum dicocokkan", "3.0000", "0.0000", "3.0000", 1, 1),
    }
    assert by_key(await rows_of(owner, "platform")) == {
        ("adobe_stock", "USD"): ("Adobe Stock", "28.6800", "0.3000", "13.7000", 5, 4),
        ("adobe_stock", "IDR"): ("Adobe Stock", None, None, "5000.0000", 3, 1),
    }
    assert by_key(await rows_of(finance, "month", "2026-12", "2026-12")) == {
        ("2026-12", "IDR"): ("2026-12", None, None, "5000.0000", 3, 1),
    }
    assert by_key(await rows_of(finance, "month", "2027-01", "2027-01")) == {
        ("2027-01", "USD"): ("2027-01", "9.0000", None, "9.0000", 1, 1),
    }


async def test_an_item_counts_under_its_first_category_or_without_one(
    owner: Member, operator: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    await accepted(owner, operator, admin_db, "AS8", meta={"categories": {"adobe_stock": ["Drinks", "Food"]}})
    await accepted(owner, operator, admin_db, "AS9", meta={"categories": {}})
    await posted(
        operator,
        finance,
        csv_file(line(asset="AS8"), line(asset="AS9"), line(asset="NOPE", date="2026-11-04")),
    )
    assert by_key(await rows_of(finance, "category")) == {
        ("Drinks", "USD"): ("Drinks", "1.0000", "0.3000", "0.7000", 0, 1),
        ("", "USD"): ("Tanpa kategori", "1.0000", "0.3000", "0.7000", 0, 1),
        (None, "USD"): ("Belum dicocokkan", "1.0000", "0.3000", "0.7000", 0, 1),
    }


async def test_voided_imports_and_duplicate_lines_stay_out_and_the_item_shows_its_royalties(
    owner: Member, operator: Member, finance: Member, viewer: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await accepted(owner, operator, admin_db, "AS1")
    first = await posted(operator, finance, csv_file(line(asset="AS1")))
    second = await posted(
        operator,
        finance,
        csv_file(line(asset="AS1"), line(asset="AS1", date="2026-11-04", gross="2.00", net="1.50")),
    )
    assert second["line_counts"] == {"OK": 1, "ERROR": 0, "DUPLICATE": 1, "SKIPPED": 0}
    third = await posted(
        operator, finance, csv_file(line(asset="AS1", date="2026-11-20", gross="50", net="40"))
    )
    voided = await finance.client.post(f"{IMPORTS}/{third['id']}/void", json={"reason": "Periode salah"})
    assert voided.status_code == 200, voided.text

    assert by_key(await rows_of(viewer, "item", "2026-11", "2026-11")) == {
        (submission["item_id"], "USD"): (
            await asset_title(operator, submission["item_id"]),
            "3.0000",
            "0.6000",
            "2.2000",
            0,
            2,
        ),
    }
    detail = (await viewer.client.get(f"{ITEMS}/{submission['item_id']}")).json()
    assert detail["royalties"] == [
        {
            "currency": "USD",
            "gross": "3.0000",
            "withholding": "0.6000",
            "net": "2.2000",
            "units": 0,
            "lines": 2,
        }
    ]
    royalty_steps = [
        (entry["event"], entry["ref_id"], entry["by"]["id"], entry["params"])
        for entry in detail["timeline"]
        if entry["event"].startswith("ROYALTY_")
    ]
    finance_id = str(finance.user.id)
    assert royalty_steps == [
        ("ROYALTY_POSTED", first["id"], finance_id, {"platform_key": "adobe_stock", "lines": 1}),
        ("ROYALTY_POSTED", second["id"], finance_id, {"platform_key": "adobe_stock", "lines": 1}),
        ("ROYALTY_POSTED", third["id"], finance_id, {"platform_key": "adobe_stock", "lines": 1}),
        ("ROYALTY_VOIDED", third["id"], finance_id, {"platform_key": "adobe_stock", "lines": 1}),
    ]


async def test_an_item_without_royalties_shows_none(
    owner: Member, operator: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await accepted(owner, operator, admin_db, "AS1")
    await posted(operator, finance, csv_file(line(asset="OTHER")))
    detail = (await operator.client.get(f"{ITEMS}/{submission['item_id']}")).json()
    assert detail["royalties"] == []
    assert not [entry for entry in detail["timeline"] if entry["event"].startswith("ROYALTY_")]


async def test_the_range_and_grouping_are_checked(operator: Member) -> None:
    assert field_errors(await report(operator, "item", "2026-12", "2026-11")) == [("to", "BEFORE_FROM")]
    assert field_errors(await report(operator, "item", "2024-01", "2027-01")) == [("to", "RANGE_TOO_LONG")]
    longest = await report(operator, "month", "2024-01", "2026-12")
    assert longest.status_code == 200, longest.text
    assert longest.json()["rows"] == []
    assert error_of(await report(operator, "item", "2026-13", "2026-12")) == (400, "VALIDATION_FAILED")
    assert error_of(await report(operator, "item", "2026-1", "2026-12")) == (400, "VALIDATION_FAILED")
    assert error_of(await report(operator, "asset")) == (400, "VALIDATION_FAILED")
    assert error_of(await report(operator, "item", format="xlsx")) == (400, "VALIDATION_FAILED")
    missing_unit = await operator.client.get(
        REPORT, params={"from": "2026-11", "to": "2026-12", "group_by": "item"}
    )
    assert error_of(missing_unit) == (400, "VALIDATION_FAILED")


async def test_only_royalty_readers_of_the_unit_see_the_report(
    operator: Member, finance: Member, viewer: Member, creative: Member, outsider: Member
) -> None:
    for allowed in (operator, finance, viewer):
        assert (await report(allowed, "platform")).status_code == 200
    assert error_of(await report(creative, "platform")) == (403, "PERMISSION_DENIED")
    assert error_of(await report(creative, "platform", format="csv")) == (403, "PERMISSION_DENIED")
    assert error_of(await report(outsider, "platform", unit=operator.unit)) == (403, "SCOPE_DENIED")
    assert error_of(await report(outsider, "platform")) == (409, "NOT_A_STOCK_UNIT")


async def test_the_csv_export_neutralises_formulas_and_is_audited(
    owner: Member, operator: Member, finance: Member, viewer: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await accepted(owner, operator, admin_db, "AS1")
    title = '=HYPERLINK("http://contoh.invalid","klik")'
    await admin_db.execute(
        "UPDATE app.assets SET title = $1 WHERE id = (SELECT asset_id FROM app.stock_items WHERE id = $2)",
        title,
        uuid.UUID(submission["item_id"]),
    )
    await posted(
        operator,
        finance,
        csv_file(line(asset="AS1"), line(asset="NOPE", gross="-1.00", tax="", net="-0.70")),
    )

    assert (await report(viewer, "item", "2026-11", "2026-11")).status_code == 200
    exported = await report(viewer, "item", "2026-11", "2026-11", format="csv")
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"] == "text/csv; charset=utf-8"
    assert (
        exported.headers["content-disposition"] == 'attachment; filename="performa-item-2026-11-2026-11.csv"'
    )
    assert exported.headers["cache-control"] == "no-store"
    assert exported.headers["x-content-type-options"] == "nosniff"
    assert exported.content.startswith(b"\xef\xbb\xbf")
    cells = list(csv.reader(io.StringIO(exported.content.decode("utf-8-sig"), newline="")))
    assert cells == [
        ["Kunci", "Nama", "Mata uang", "Bruto", "Potongan", "Neto", "Unit", "Baris"],
        [submission["item_id"], f"'{title}", "USD", "1.0000", "0.3000", "0.7000", "0", "1"],
        ["", "Belum dicocokkan", "USD", "-1.0000", "", "-0.7000", "0", "1"],
    ]
    assert await stock_events(admin_db, "stock_report", operator.unit, "stock.report.exported") == [
        (
            "stock.report.exported",
            viewer.user.id,
            {"group_by": "item", "from": "2026-11", "to": "2026-11", "rows": 2},
        )
    ]

"""Royalty import helpers shared by the royalty and report tests (docs/phase-3/DESIGN.md section 5.8)."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import httpx

from tests.support.creative import Member
from tests.support.stock_submissions import approve, mark, requested

ROYALTIES = "/api/v1/stock/royalties"
MAPPINGS = f"{ROYALTIES}/mappings"
IMPORTS = f"{ROYALTIES}/imports"

HEADER = ["Date", "Asset ID", "File", "Gross", "Tax", "Net", "Currency", "Ref"]
COLUMNS = {
    "period_date": "Date",
    "external_asset_id": "Asset ID",
    "filename": "File",
    "gross_amount": "Gross",
    "withholding_amount": "Tax",
    "net_amount": "Net",
    "currency": "Currency",
    "transaction_ref": "Ref",
}


def line(
    *,
    date: str = "2026-11-03",
    asset: str = "A1",
    file: str = "",
    gross: str = "1.00",
    tax: str = "0.30",
    net: str = "0.70",
    currency: str = "USD",
    ref: str = "",
) -> list[str]:
    return [date, asset, file, gross, tax, net, currency, ref]


def csv_file(*rows: list[str], header: list[str] | None = None) -> bytes:
    def cell(value: str) -> str:
        return f'"{value}"' if "," in value else value

    lines = [header or HEADER, *rows]
    return "".join(",".join(cell(value) for value in row) + "\r\n" for row in lines).encode()


def mapping_body(member: Member, *, platform: str = "adobe_stock", **overrides: Any) -> dict[str, Any]:
    return {
        "business_unit_id": str(member.unit),
        "platform_key": platform,
        "name": "Laporan bulanan",
        "columns": COLUMNS,
        "fixed_currency": None,
        "date_format": "YYYY-MM-DD",
        "decimal_separator": ".",
        "delimiter": ",",
        **overrides,
    }


async def create_mapping(
    member: Member, *, platform: str = "adobe_stock", **overrides: Any
) -> dict[str, Any]:
    response = await member.client.post(MAPPINGS, json=mapping_body(member, platform=platform, **overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


async def upload(
    member: Member,
    mapping: dict[str, Any],
    data: bytes,
    *,
    key: str | None = None,
    filename: str | None = "laporan.csv",
    content_type: str = "text/csv",
    unit: uuid.UUID | None = None,
) -> httpx.Response:
    params = {
        "business_unit_id": str(unit or member.unit),
        "platform_key": mapping["platform_key"],
        "mapping_id": mapping["id"],
    }
    if filename is not None:
        params["filename"] = filename
    return await member.client.post(
        IMPORTS,
        params=params,
        content=data,
        headers={"Content-Type": content_type, "Idempotency-Key": key or f"imp-{uuid.uuid4().hex}"},
    )


async def imported(member: Member, data: bytes, mapping: dict[str, Any] | None = None) -> dict[str, Any]:
    response = await upload(member, mapping or await create_mapping(member), data)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def request_posting(member: Member, royalty_import: dict[str, Any]) -> httpx.Response:
    return await member.client.post(f"{IMPORTS}/{royalty_import['id']}/request-posting")


async def approve_import(
    client: httpx.AsyncClient, royalty_import: dict[str, Any], digest: str | None = None
) -> httpx.Response:
    return await client.post(
        f"{IMPORTS}/{royalty_import['id']}/approve",
        json={"approval_hash": digest or royalty_import["approval_hash"]},
    )


async def pending(member: Member, data: bytes, mapping: dict[str, Any] | None = None) -> dict[str, Any]:
    """An import waiting for the posting approval."""
    response = await request_posting(member, await imported(member, data, mapping))
    assert response.status_code == 200, response.text
    return dict(response.json())


async def posted(
    importer: Member, approver: Member, data: bytes, mapping: dict[str, Any] | None = None
) -> dict[str, Any]:
    response = await approve_import(approver.client, await pending(importer, data, mapping))
    assert response.status_code == 200, response.text
    return dict(response.json())


async def lines_of(
    client: httpx.AsyncClient, royalty_import: dict[str, Any], **params: str
) -> list[dict[str, Any]]:
    response = await client.get(f"{IMPORTS}/{royalty_import['id']}/lines", params={"limit": "500", **params})
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


async def accepted(
    owner: Member, operator: Member, admin_db: asyncpg.Connection, external_id: str, **ready: Any
) -> dict[str, Any]:
    """An Adobe Stock submission the marketplace accepted under ``external_id`` (``ready``: as for
    ``ready_item``)."""
    submission = await requested(operator, admin_db, **ready)
    response = await approve(owner.client, submission)
    assert response.status_code == 200, response.text
    assert (await mark(operator, submission, "submitted")).status_code == 200
    response = await mark(operator, submission, "accepted", external_asset_id=external_id)
    assert response.status_code == 200, response.text
    return dict(response.json())

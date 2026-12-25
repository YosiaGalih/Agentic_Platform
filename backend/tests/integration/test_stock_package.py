"""The submission package: the file under its package name and the marketplace CSV (docs/phase-3/DESIGN.md
section 5.7; IMPLEMENTATION_PLAN.md Task 7)."""

from __future__ import annotations

import csv
import io
import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, HarnessFactory, SeedUser
from tests.support.agents import signed_in
from tests.support.assets import all_audit_text, error_of, field_errors, last_denial, signed_query
from tests.support.creative import Member, member
from tests.support.stock import stock_events
from tests.support.stock_submissions import SUBMISSIONS, approved, mark, requested

CSV_ROUTE = f"{SUBMISSIONS}/package/csv"
FILE_URL_ISSUED = "stock.package.file_url_issued"
CSV_EXPORTED = "stock.package.csv_exported"


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "STOCK_VIDEO")


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


@pytest.fixture
async def viewer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "auditor", "viewer_auditor", "STOCK_VIDEO")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "stock_operator", "CLIENT_SERVICES")


def file_url(submission: dict[str, Any]) -> str:
    return f"{SUBMISSIONS}/{submission['id']}/package/file-url"


async def revoke_rights(admin_db: asyncpg.Connection, submission: dict[str, Any]) -> None:
    await admin_db.execute(
        "UPDATE app.assets SET rights_status = 'REVOKED' "
        "WHERE id = (SELECT asset_id FROM app.stock_items WHERE id = $1)",
        uuid.UUID(submission["item_id"]),
    )


def conflict_fields(response: httpx.Response) -> list[tuple[str, str]]:
    """The (field, code) pairs a 409 carries."""
    assert response.status_code == 409, response.text
    return [(error["field"], error["code"]) for error in response.json()["field_errors"]]


def parse(content: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(content.decode("utf-8"), newline="")))


# ---------------------------------------------------------------------- file URL
async def test_an_approved_package_file_is_served_under_its_package_name(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await approved(owner, operator, admin_db)

    response = await operator.client.post(file_url(submission))

    assert response.status_code == 200, response.text
    signed = response.json()
    assert signed["filename"] == submission["package_filename"]
    assert signed["expires_in_seconds"] == 300
    disposition = signed_query(signed["url"])["response-content-disposition"]
    assert disposition.startswith(f'attachment; filename="{submission["package_filename"]}"')
    events = await stock_events(admin_db, "stock_submission", submission["id"], FILE_URL_ISSUED)
    assert [(action, actor) for action, actor, _ in events] == [(FILE_URL_ISSUED, operator.user.id)]
    assert events[0][2]["package_filename"] == submission["package_filename"]
    audit = await all_audit_text(admin_db)
    assert "X-Amz" not in audit
    assert signed_query(signed["url"])["X-Amz-Signature"] not in audit

    assert (await mark(operator, submission, "submitted")).status_code == 200
    assert (await operator.client.post(file_url(submission))).status_code == 200


async def test_only_an_approved_or_submitted_package_is_served(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    waiting = await requested(operator, admin_db)
    assert error_of(await operator.client.post(file_url(waiting))) == (409, "NOT_APPROVED")

    withdrawn = await approved(owner, operator, admin_db)
    path = f"{SUBMISSIONS}/{withdrawn['id']}/withdraw"
    assert (await operator.client.post(path, json={})).status_code == 200
    assert error_of(await operator.client.post(file_url(withdrawn))) == (409, "NOT_APPROVED")


async def test_rights_revoked_after_the_approval_block_the_file(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await approved(owner, operator, admin_db)
    await revoke_rights(admin_db, submission)

    response = await operator.client.post(file_url(submission))

    assert error_of(response) == (409, "RIGHTS_BLOCKED")
    assert ("rights", "RIGHTS_NOT_CONFIRMED") in conflict_fields(response)
    assert await stock_events(admin_db, "stock_submission", submission["id"], FILE_URL_ISSUED) == []


async def test_a_marketplace_the_owner_switched_off_gets_no_package(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await approved(owner, operator, admin_db)
    await admin_db.execute(
        "UPDATE app.stock_platforms SET is_enabled = false WHERE business_unit_id = $1",
        operator.unit,
    )

    assert error_of(await operator.client.post(file_url(submission))) == (409, "PLATFORM_DISABLED")
    exported = await operator.client.post(
        CSV_ROUTE, json={"platform_key": "adobe_stock", "submission_ids": [submission["id"]]}
    )
    assert error_of(exported) == (409, "PLATFORM_DISABLED")
    assert await stock_events(admin_db, "stock_submission", submission["id"], FILE_URL_ISSUED) == []
    assert await stock_events(admin_db, "stock_submission", submission["id"], CSV_EXPORTED) == []


async def test_the_csv_releases_are_the_ones_the_approver_saw(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    releases = ["Rilis properti kedai", "Rilis model A"]
    submission = await requested(
        operator, admin_db, facts={"has_identifiable_property": True, "release_names": releases}
    )
    response = await owner.client.post(
        f"{SUBMISSIONS}/{submission['id']}/approve", json={"payload_hash": submission["payload_hash"]}
    )
    assert response.status_code == 200, response.text
    # Past the API (which freezes the facts while the submission is approved): the row says otherwise now.
    await admin_db.execute(
        "UPDATE app.stock_items SET release_names = ARRAY['Rilis lain'] WHERE id = $1",
        uuid.UUID(submission["item_id"]),
    )

    exported = await operator.client.post(
        CSV_ROUTE, json={"platform_key": "adobe_stock", "submission_ids": [submission["id"]]}
    )

    assert exported.status_code == 200, exported.text
    assert parse(exported.content)[1][4] == ",".join(releases)


async def test_readers_and_other_units_get_no_file(
    owner: Member, operator: Member, viewer: Member, outsider: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await approved(owner, operator, admin_db)

    assert error_of(await viewer.client.post(file_url(submission))) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, viewer.user.id) == (
        "permission_denied",
        "stock.package.file_url",
        "stock.edit",
    )
    assert error_of(await outsider.client.post(file_url(submission))) == (404, "NOT_FOUND")
    missing = {"id": str(uuid.uuid4())}
    assert error_of(await operator.client.post(file_url(missing))) == (404, "NOT_FOUND")


async def test_package_files_share_the_hourly_full_resolution_quota(
    make_harness: HarnessFactory,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    owner: Member,
    operator: Member,
    admin_db: asyncpg.Connection,
) -> None:
    submission = await approved(owner, operator, admin_db)
    limited = await make_harness(media_url_rate_limit_per_hour=2)
    _, client = await signed_in(limited, seed_user, "stok2", ("stock_operator", "STOCK_VIDEO"))

    issued = [(await client.post(file_url(submission))).status_code for _ in range(2)]
    refused = await client.post(file_url(submission))

    assert issued == [200, 200]
    assert error_of(refused) == (429, "RATE_LIMITED")


# ---------------------------------------------------------------------- CSV
async def test_the_operator_exports_the_marketplace_csv_of_approved_submissions(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    first = await approved(owner, operator, admin_db)
    second = await approved(owner, operator, admin_db)
    ids = [second["id"], first["id"]]

    response = await operator.client.post(
        CSV_ROUTE, json={"platform_key": "adobe_stock", "submission_ids": ids}
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="kbt_adobe_stock_')
    assert disposition.endswith('.csv"')
    assert not response.content.startswith(b"\xef\xbb\xbf")
    rows = parse(response.content)
    assert rows[0] == ["Filename", "Title", "Keywords", "Category", "Releases"]
    assert [row[0] for row in rows[1:]] == [second["package_filename"], first["package_filename"]]
    assert rows[1][1] == second["metadata"]["title"]
    assert rows[1][2] == ",".join(second["metadata"]["keywords"])
    assert rows[1][3] == ""  # Adobe's category list is unverified: the person picks it in the portal
    # One event per exported submission (audit metadata keeps at most 50 list items), one export id.
    exported = [await stock_events(admin_db, "stock_submission", sid, CSV_EXPORTED) for sid in ids]
    assert [[(action, actor) for action, actor, _ in events] for events in exported] == [
        [(CSV_EXPORTED, operator.user.id)],
        [(CSV_EXPORTED, operator.user.id)],
    ]
    metadata = [events[0][2] for events in exported]
    assert {meta["export_id"] for meta in metadata} == {metadata[0]["export_id"]}
    assert [(meta["platform_key"], meta["rows"]) for meta in metadata] == [("adobe_stock", 2)] * 2
    assert second["metadata"]["title"] not in await all_audit_text(admin_db)


async def test_the_csv_takes_approved_submissions_of_the_asked_marketplace_only(
    owner: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    ready = await approved(owner, operator, admin_db)
    waiting = await requested(operator, admin_db)

    other_platform = await operator.client.post(
        CSV_ROUTE, json={"platform_key": "shutterstock", "submission_ids": [ready["id"]]}
    )
    assert error_of(other_platform) == (409, "MIXED_PLATFORMS")
    not_approved = await operator.client.post(
        CSV_ROUTE, json={"platform_key": "adobe_stock", "submission_ids": [ready["id"], waiting["id"]]}
    )
    assert error_of(not_approved) == (409, "NOT_APPROVED")
    assert (f"submission_ids.{waiting['id']}", "READY_FOR_APPROVAL") in conflict_fields(not_approved)

    await revoke_rights(admin_db, ready)
    blocked = await operator.client.post(
        CSV_ROUTE, json={"platform_key": "adobe_stock", "submission_ids": [ready["id"]]}
    )
    assert error_of(blocked) == (409, "RIGHTS_BLOCKED")
    assert (f"submission_ids.{ready['id']}", "RIGHTS_NOT_CONFIRMED") in conflict_fields(blocked)
    for submission in (ready, waiting):
        assert await stock_events(admin_db, "stock_submission", submission["id"], CSV_EXPORTED) == []


async def test_the_csv_is_bounded_and_scoped(
    owner: Member,
    operator: Member,
    viewer: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
) -> None:
    ready = await approved(owner, operator, admin_db)
    body = {"platform_key": "adobe_stock", "submission_ids": [ready["id"]]}

    assert error_of(await outsider.client.post(CSV_ROUTE, json=body)) == (404, "NOT_FOUND")
    unknown = {"platform_key": "adobe_stock", "submission_ids": [ready["id"], str(uuid.uuid4())]}
    assert error_of(await operator.client.post(CSV_ROUTE, json=unknown)) == (404, "NOT_FOUND")
    assert error_of(await viewer.client.post(CSV_ROUTE, json=body)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, viewer.user.id) == (
        "permission_denied",
        "stock.package.csv",
        "stock.edit",
    )
    too_many = {"platform_key": "adobe_stock", "submission_ids": [str(uuid.uuid4()) for _ in range(501)]}
    assert field_errors(await operator.client.post(CSV_ROUTE, json=too_many))[0][0] == "submission_ids"
    empty = {"platform_key": "adobe_stock", "submission_ids": []}
    assert field_errors(await operator.client.post(CSV_ROUTE, json=empty))[0][0] == "submission_ids"

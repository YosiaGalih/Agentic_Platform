"""Royalty imports: mapping, CSV and manual preview, posting approved by someone else with a step-up, void,
discard and matching (docs/phase-3/DESIGN.md section 5.8; IMPLEMENTATION_PLAN.md Task 10)."""

from __future__ import annotations

import hashlib
import uuid

import asyncpg
import httpx
import pytest
from app.domains.agents.canonical import payload_hash

from tests.conftest import Harness, SeedUser, TestDatabase, login
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.creative import Member, member, released_together
from tests.support.royalties import (
    IMPORTS,
    MAPPINGS,
    ROYALTIES,
    accepted,
    approve_import,
    create_mapping,
    csv_file,
    imported,
    line,
    lines_of,
    mapping_body,
    pending,
    posted,
    request_posting,
    upload,
)
from tests.support.stock import stock_events


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "STOCK_VIDEO")


@pytest.fixture
async def admin(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "admin", "administrator", "STOCK_VIDEO")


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
async def stale(harness: Harness, who: Member) -> httpx.AsyncClient:
    """``who`` signed in with MFA 20 minutes ago: past the 15-minute step-up window."""
    client = harness.client()
    await login(harness, client, who.user, auth_age_seconds=20 * 60)
    return client


def clean_report() -> bytes:
    return csv_file(
        line(asset="A1", gross="1.00", tax="0.30", net="0.70", currency="USD"),
        line(asset="A2", gross="2.50", tax="0.50", net="2.00", currency="usd"),
        line(asset="A3", gross="4", tax="", net="4", currency="EUR"),
        ["", "", "", "7.50", "", "6.70", "USD", ""],
    )


async def import_status(admin_db: asyncpg.Connection, import_id: str) -> asyncpg.Record:
    row = await admin_db.fetchrow(
        "SELECT status, file_sha256, file_bytes IS NULL AS dropped FROM app.royalty_imports WHERE id = $1",
        uuid.UUID(import_id),
    )
    assert row is not None
    return row


# ---------------------------------------------------------------------- mappings and header
async def test_a_mapping_is_versioned_by_name_and_checked(operator: Member, finance: Member) -> None:
    first = await create_mapping(operator)
    assert (first["version_number"], first["name"], first["columns"]) == (
        1,
        "Laporan bulanan",
        mapping_body(operator)["columns"],
    )
    second = await create_mapping(operator, fixed_currency="USD")
    assert (second["version_number"], second["fixed_currency"]) == (2, "USD")
    other = await create_mapping(operator, name="Laporan lain")
    assert other["version_number"] == 1

    listed = await operator.client.get(MAPPINGS, params={"business_unit_id": str(operator.unit)})
    assert listed.status_code == 200
    assert {(entry["name"], entry["version_number"]) for entry in listed.json()["items"]} == {
        ("Laporan bulanan", 1),
        ("Laporan bulanan", 2),
        ("Laporan lain", 1),
    }

    no_amount = {
        k: v for k, v in mapping_body(operator)["columns"].items() if k not in ("gross_amount", "net_amount")
    }
    refused = await operator.client.post(MAPPINGS, json=mapping_body(operator, columns=no_amount))
    assert field_errors(refused) == [("columns.net_amount", "MAPPING_REQUIRED_FIELD")]
    unknown = await operator.client.post(MAPPINGS, json=mapping_body(operator, columns={"price": "Gross"}))
    assert error_of(unknown) == (400, "VALIDATION_FAILED")
    bad_currency = await operator.client.post(MAPPINGS, json=mapping_body(operator, fixed_currency="XYZ"))
    assert error_of(bad_currency) == (400, "VALIDATION_FAILED")

    assert error_of(await finance.client.post(MAPPINGS, json=mapping_body(finance))) == (
        403,
        "PERMISSION_DENIED",
    )


async def test_the_header_of_a_file_is_read_for_the_mapping_editor(operator: Member, finance: Member) -> None:
    data = b"\xef\xbb\xbf" + csv_file(line())
    response = await operator.client.post(
        f"{ROYALTIES}/header", params={"delimiter": ","}, content=data, headers={"Content-Type": "text/csv"}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "header": ["Date", "Asset ID", "File", "Gross", "Tax", "Net", "Currency", "Ref"]
    }

    latin1 = await operator.client.post(
        f"{ROYALTIES}/header", content=b"Caf\xe9,Net\r\n", headers={"Content-Type": "text/csv"}
    )
    assert field_errors(latin1) == [("file", "ENCODING")]
    as_json = await operator.client.post(f"{ROYALTIES}/header", json={"a": 1})
    assert error_of(as_json) == (415, "UNSUPPORTED_MEDIA_TYPE")
    denied = await finance.client.post(
        f"{ROYALTIES}/header", content=data, headers={"Content-Type": "text/csv"}
    )
    assert error_of(denied) == (403, "PERMISSION_DENIED")


# ---------------------------------------------------------------------- permissions
async def test_who_may_import_approve_and_read(
    operator: Member,
    finance: Member,
    viewer: Member,
    creative: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
) -> None:
    mapping = await create_mapping(operator)
    created = await upload(operator, mapping, clean_report())
    assert created.status_code == 201, created.text
    royalty_import = created.json()
    assert (royalty_import["status"], royalty_import["kind"], royalty_import["original_filename"]) == (
        "PREVIEW",
        "CSV",
        "laporan.csv",
    )
    assert royalty_import["file_sha256"] == hashlib.sha256(clean_report()).hexdigest()
    assert royalty_import["line_counts"] == {"OK": 3, "ERROR": 0, "DUPLICATE": 0, "SKIPPED": 1}

    # Finance approves but does not import; a reader reads; a creative operator sees no royalties.
    assert error_of(await upload(finance, mapping, csv_file(line(asset="F1")))) == (403, "PERMISSION_DENIED")
    assert error_of(await upload(viewer, mapping, csv_file(line(asset="V1")))) == (403, "PERMISSION_DENIED")
    assert (await viewer.client.get(f"{IMPORTS}/{royalty_import['id']}")).status_code == 200
    assert len(await lines_of(viewer.client, royalty_import)) == 4
    assert error_of(await creative.client.get(f"{IMPORTS}/{royalty_import['id']}")) == (
        403,
        "PERMISSION_DENIED",
    )
    assert error_of(await upload(creative, mapping, csv_file(line(asset="C1")))) == (403, "PERMISSION_DENIED")

    waiting = (await request_posting(operator, royalty_import)).json()
    refused = await approve_import(operator.client, waiting)
    assert error_of(refused) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, operator.user.id) == (
        "permission_denied",
        "stock.royalty.approve",
        "stock.royalties.approve",
    )
    assert error_of(await approve_import(viewer.client, waiting)) == (403, "PERMISSION_DENIED")

    # Another unit's import is not there, whatever is asked of it.
    for path in ("", "/lines"):
        assert error_of(await outsider.client.get(f"{IMPORTS}/{royalty_import['id']}{path}")) == (
            404,
            "NOT_FOUND",
        )
    assert error_of(await approve_import(outsider.client, waiting)) == (404, "NOT_FOUND")
    assert error_of(await upload(outsider, mapping, csv_file(line()), unit=operator.unit)) == (
        403,
        "SCOPE_DENIED",
    )

    approved_import = await approve_import(finance.client, waiting)
    assert approved_import.status_code == 200, approved_import.text
    assert approved_import.json()["status"] == "POSTED"

    # A CSV route takes only text/csv.
    as_json = await operator.client.post(
        IMPORTS,
        params={
            "business_unit_id": str(operator.unit),
            "platform_key": "adobe_stock",
            "mapping_id": mapping["id"],
        },
        json={"rows": []},
        headers={"Idempotency-Key": "imp-json-0001"},
    )
    assert error_of(as_json) == (415, "UNSUPPORTED_MEDIA_TYPE")


# ---------------------------------------------------------------------- preview and posting
async def test_a_file_the_mapping_does_not_fit_or_the_parser_refuses(operator: Member) -> None:
    mapping = await create_mapping(operator)
    missing = await upload(operator, mapping, csv_file(["2026-11-03", "1"], header=["Date", "Net"]))
    assert error_of(missing) == (409, "MAPPING_MISMATCH")
    assert ("columns.external_asset_id", "MAPPING_COLUMN_MISSING") in [
        (error["field"], error["code"]) for error in missing.json()["field_errors"]
    ]
    assert field_errors(await upload(operator, mapping, b"")) == [("file", "NO_HEADER")]
    assert field_errors(
        await upload(operator, mapping, csv_file(line(asset="\xe9")).replace(b"\xc3\xa9", b"\xe9"))
    ) == [("file", "ENCODING")]
    other_platform = await create_mapping(operator, platform="shutterstock")
    crossed = await operator.client.post(
        IMPORTS,
        params={
            "business_unit_id": str(operator.unit),
            "platform_key": "adobe_stock",
            "mapping_id": other_platform["id"],
        },
        content=csv_file(line()),
        headers={"Content-Type": "text/csv", "Idempotency-Key": "imp-cross-0001"},
    )
    assert error_of(crossed) == (409, "PLATFORM_MISMATCH")


async def test_posting_needs_a_clean_preview_and_an_approver_with_a_fresh_step_up(
    harness: Harness,
    operator: Member,
    finance: Member,
    admin: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
) -> None:
    mapping = await create_mapping(operator)
    with_error = await imported(operator, csv_file(line(asset="E1"), line(asset="E2", net="$5")), mapping)
    assert with_error["line_counts"]["ERROR"] == 1
    errors = await lines_of(operator.client, with_error, parse_status="ERROR")
    assert [(entry["row_number"], entry["error_code"]) for entry in errors] == [(3, "BAD_AMOUNT")]
    assert error_of(await request_posting(operator, with_error)) == (409, "IMPORT_HAS_ERRORS")

    clean = await imported(operator, clean_report(), mapping)
    response = await request_posting(operator, clean)
    assert response.status_code == 200, response.text
    waiting = response.json()
    assert waiting["status"] == "PENDING_APPROVAL"
    assert waiting["requested_by"]["id"] == str(operator.user.id)
    assert waiting["totals"] == [
        {"currency": "EUR", "gross": "4.0000", "withholding": None, "net": "4.0000"},
        {"currency": "USD", "gross": "3.5000", "withholding": "0.8000", "net": "2.7000"},
    ]
    assert waiting["approval_hash"] == payload_hash(
        {
            "import_id": waiting["id"],
            "file_sha256": waiting["file_sha256"],
            "counts": {"OK": 3, "ERROR": 0, "DUPLICATE": 0, "SKIPPED": 1},
            "totals": {
                "EUR": {"gross": "4.0000", "withholding": None, "net": "4.0000"},
                "USD": {"gross": "3.5000", "withholding": "0.8000", "net": "2.7000"},
            },
        }
    )
    assert error_of(await request_posting(operator, waiting)) == (409, "INVALID_IMPORT_TRANSITION")

    stale_finance = await stale(harness, finance)
    assert error_of(await approve_import(stale_finance, waiting)) == (401, "STEP_UP_REQUIRED")
    assert error_of(await approve_import(finance.client, waiting, "0" * 64)) == (409, "PAYLOAD_CHANGED")

    done = await approve_import(finance.client, waiting)
    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["status"], body["approved_by"]["id"]) == ("POSTED", str(finance.user.id))
    events = await stock_events(
        admin_db,
        "royalty_import",
        waiting["id"],
        "stock.royalty.import_previewed",
        "stock.royalty.posting_requested",
        "stock.royalty.posting_approved",
    )
    assert [(action, actor) for action, actor, _ in events] == [
        ("stock.royalty.import_previewed", operator.user.id),
        ("stock.royalty.posting_requested", operator.user.id),
        ("stock.royalty.posting_approved", finance.user.id),
    ]
    assert events[2][2]["approval_hash"] == waiting["approval_hash"]

    # An administrator does not approve the import they made; the Owner may approve their own.
    own = await pending(admin, csv_file(line(asset="AD1")), await create_mapping(admin))
    assert error_of(await approve_import(admin.client, own)) == (409, "SELF_APPROVAL")
    assert await last_denial(admin_db, admin.user.id) == (
        "self_approval_forbidden",
        "stock.royalty.approve",
        None,
    )
    owners = await pending(owner, csv_file(line(asset="OW1")), await create_mapping(owner))
    assert (await approve_import(owner.client, owners)).status_code == 200


async def test_a_rejected_posting_returns_to_preview_with_the_note(operator: Member, finance: Member) -> None:
    waiting = await pending(operator, clean_report())
    note = "Periode salah,\nunggah ulang."
    rejected = await finance.client.post(f"{IMPORTS}/{waiting['id']}/reject", json={"note": note})
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()
    assert (body["status"], body["rejection_note"], body["rejected_by"]["id"]) == (
        "PREVIEW",
        note,
        str(finance.user.id),
    )
    assert error_of(await approve_import(finance.client, waiting)) == (409, "INVALID_IMPORT_TRANSITION")
    again = await request_posting(operator, body)
    assert again.json()["status"] == "PENDING_APPROVAL"


async def test_posting_matches_lines_to_accepted_submissions(
    owner: Member, operator: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    submission = await accepted(owner, operator, admin_db, "AS123")
    report = csv_file(
        line(asset="AS123", gross="1.00"),
        line(asset="", file=submission["package_filename"], gross="2.00"),
        line(asset="NOPE", gross="3.00"),
    )
    royalty_import = await posted(operator, finance, report)
    matched = {
        entry["row_number"]: (entry["match_status"], entry["submission_id"])
        for entry in await lines_of(finance.client, royalty_import)
    }
    assert matched == {
        2: ("MATCHED", submission["id"]),
        3: ("MATCHED", submission["id"]),
        4: ("UNMATCHED", None),
    }
    unmatched = await lines_of(finance.client, royalty_import, match_status="UNMATCHED")
    assert [entry["row_number"] for entry in unmatched] == [4]


async def test_a_manual_import_follows_the_same_preview_and_posting(
    operator: Member, finance: Member
) -> None:
    body = {
        "business_unit_id": str(operator.unit),
        "platform_key": "adobe_stock",
        "lines": [
            {"period_date": "2026-11-03", "external_asset_id": "M1", "net_amount": "1.25", "currency": "USD"},
            {
                "period_date": "2026-11-04",
                "filename": "kbt_aaaaaaaaaaaa.mp4",
                "gross_amount": "2",
                "currency": "IDR",
                "units": 1,
            },
        ],
    }
    refused = await operator.client.post(
        f"{IMPORTS}/manual",
        json={**body, "lines": [{**body["lines"][0], "net_amount": "12.34567"}]},
        headers={"Idempotency-Key": "manual-bad-0001"},
    )
    assert field_errors(refused) == [("lines.0.net_amount", "SCALE_TOO_LARGE")]
    no_ref = await operator.client.post(
        f"{IMPORTS}/manual",
        json={**body, "lines": [{"period_date": "2026-11-03", "net_amount": "1", "currency": "USD"}]},
        headers={"Idempotency-Key": "manual-bad-0002"},
    )
    assert field_errors(no_ref) == [("lines.0.external_asset_id", "MISSING_ASSET_REF")]
    too_many = await operator.client.post(
        f"{IMPORTS}/manual",
        json={**body, "lines": body["lines"] * 26},
        headers={"Idempotency-Key": "manual-bad-0003"},
    )
    assert error_of(too_many) == (400, "VALIDATION_FAILED")

    created = await operator.client.post(
        f"{IMPORTS}/manual", json=body, headers={"Idempotency-Key": "manual-0001"}
    )
    assert created.status_code == 201, created.text
    manual = created.json()
    assert (manual["kind"], manual["mapping"], manual["file_sha256"], manual["line_counts"]["OK"]) == (
        "MANUAL",
        None,
        None,
        2,
    )
    replay = await operator.client.post(
        f"{IMPORTS}/manual", json=body, headers={"Idempotency-Key": "manual-0001"}
    )
    assert (replay.status_code, replay.headers["Idempotent-Replayed"], replay.json()["id"]) == (
        201,
        "true",
        manual["id"],
    )

    waiting = (await request_posting(operator, manual)).json()
    done = await approve_import(finance.client, waiting)
    assert done.json()["status"] == "POSTED"


# ---------------------------------------------------------------------- duplicates
async def test_the_same_file_twice_is_refused(operator: Member) -> None:
    mapping = await create_mapping(operator)
    first = await upload(operator, mapping, clean_report(), key="imp-same-0001")
    assert first.status_code == 201
    replay = await upload(operator, mapping, clean_report(), key="imp-same-0001")
    assert (replay.status_code, replay.headers["Idempotent-Replayed"], replay.json()["id"]) == (
        201,
        "true",
        first.json()["id"],
    )
    assert error_of(await upload(operator, mapping, csv_file(line()), key="imp-same-0001")) == (
        409,
        "IDEMPOTENCY_KEY_REUSED",
    )
    assert error_of(await upload(operator, mapping, clean_report())) == (409, "DUPLICATE_FILE")


async def test_lines_already_posted_are_duplicates_and_stay_out_of_the_totals(
    operator: Member, finance: Member
) -> None:
    mapping = await create_mapping(operator)
    await posted(
        operator, finance, csv_file(line(asset="D1", net="0.70"), line(asset="R1", ref="TX-1")), mapping
    )

    later = await imported(
        operator,
        csv_file(
            line(asset="D1", net="0.700"),  # the same payment, written differently
            line(asset="R2", net="9.99", ref="TX-1"),  # the same transaction reference
            line(asset="D2", net="5.00"),
        ),
        mapping,
    )
    assert later["line_counts"] == {"OK": 1, "ERROR": 0, "DUPLICATE": 2, "SKIPPED": 0}
    statuses = {
        entry["row_number"]: entry["parse_status"] for entry in await lines_of(operator.client, later)
    }
    assert statuses == {2: "DUPLICATE", 3: "DUPLICATE", 4: "OK"}
    waiting = (await request_posting(operator, later)).json()
    assert waiting["totals"] == [
        {"currency": "USD", "gross": "1.0000", "withholding": "0.3000", "net": "5.0000"}
    ]


async def test_a_later_report_with_references_finds_the_lines_posted_without_them(
    operator: Member, finance: Member
) -> None:
    mapping = await create_mapping(operator)
    # January went in before anyone mapped the reference column: its lines carry no reference.
    earlier = await posted(
        operator, finance, csv_file(line(asset="N1"), line(asset="N2", net="2.00")), mapping
    )

    # The same January, exported again with the reference column mapped, plus one new sale.
    later = await imported(
        operator,
        csv_file(
            line(asset="N1", ref="TX-N1"),
            line(asset="N2", net="2.00", ref="TX-N2"),
            line(asset="N3", net="5.00", ref="TX-N3"),
        ),
        mapping,
    )
    assert later["line_counts"] == {"OK": 1, "ERROR": 0, "DUPLICATE": 2, "SKIPPED": 0}
    waiting = (await request_posting(operator, later)).json()
    assert waiting["totals"] == [
        {"currency": "USD", "gross": "1.0000", "withholding": "0.3000", "net": "5.0000"}
    ]
    assert (await approve_import(finance.client, waiting)).status_code == 200
    # Voiding January would leave the two re-exported lines counted nowhere: the void dialog says so.
    detail = (await finance.client.get(f"{IMPORTS}/{earlier['id']}")).json()
    assert detail["dependent_duplicates"] == [
        {"import_id": later["id"], "original_filename": "laporan.csv", "lines": 2}
    ]


async def test_two_imports_with_the_same_line_approved_at_once_post_it_once(
    operator: Member, finance: Member, admin_db: asyncpg.Connection, test_database: TestDatabase
) -> None:
    mapping = await create_mapping(operator)
    shared = line(asset="S1", net="3.00")
    first = await pending(operator, csv_file(shared, line(asset="X1")), mapping)
    second = await pending(operator, csv_file(shared, line(asset="Y1")), mapping)

    # Both approvals wait on their own import row, then run at the same time: only the posting lock of the
    # unit and marketplace keeps them from both finding the shared line unposted.
    responses = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT id FROM app.royalty_imports WHERE id = ANY($1::uuid[]) FOR UPDATE",
        [[uuid.UUID(first["id"]), uuid.UUID(second["id"])]],
        [approve_import(finance.client, first), approve_import(finance.client, second)],
    )

    assert sorted(response.status_code for response in responses) == [200, 409], [r.text for r in responses]
    assert {response.json()["code"] for response in responses if response.status_code == 409} == {
        "DUPLICATES_CHANGED"
    }
    counted = await admin_db.fetchval(
        "SELECT count(*) FROM app.royalty_lines l JOIN app.royalty_imports i ON i.id = l.import_id "
        "WHERE i.status = 'POSTED' AND l.parse_status = 'OK' AND l.external_asset_id = 'S1'"
    )
    assert counted == 1

    # The refused import goes back to preview through a rejection; its next request marks the line.
    loser = first if responses[0].status_code == 409 else second
    rejected = await finance.client.post(f"{IMPORTS}/{loser['id']}/reject", json={"note": "Duplikat"})
    assert rejected.status_code == 200
    again = (await request_posting(operator, rejected.json())).json()
    assert again["line_counts"] == {"OK": 1, "ERROR": 0, "DUPLICATE": 1, "SKIPPED": 0}


# ---------------------------------------------------------------------- void and discard
async def test_void_needs_a_step_up_and_keeps_the_lines(
    harness: Harness, operator: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    royalty_import = await posted(operator, finance, clean_report())
    path = f"{IMPORTS}/{royalty_import['id']}/void"
    stale_finance = await stale(harness, finance)
    assert error_of(await stale_finance.post(path, json={"reason": "Laporan ganda"})) == (
        401,
        "STEP_UP_REQUIRED",
    )
    assert error_of(await operator.client.post(path, json={"reason": "x"})) == (403, "PERMISSION_DENIED")
    assert field_errors(await finance.client.post(path, json={"reason": "  "})) == [("reason", "EMPTY")]

    voided = await finance.client.post(path, json={"reason": "Laporan ganda"})
    assert voided.status_code == 200, voided.text
    body = voided.json()
    assert (body["status"], body["void_reason"], body["voided_by"]["id"]) == (
        "VOIDED",
        "Laporan ganda",
        str(finance.user.id),
    )
    assert len(await lines_of(finance.client, royalty_import)) == 4
    assert error_of(await finance.client.post(path, json={"reason": "lagi"})) == (
        409,
        "INVALID_IMPORT_TRANSITION",
    )
    events = await stock_events(
        admin_db, "royalty_import", royalty_import["id"], "stock.royalty.import_voided"
    )
    assert [(action, actor) for action, actor, _ in events] == [
        ("stock.royalty.import_voided", finance.user.id)
    ]
    assert "Laporan ganda" not in str(events[0][2])


async def test_the_importer_cannot_void_their_own_import_unless_they_are_the_owner(
    harness: Harness, admin: Member, owner: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    own = await posted(admin, finance, csv_file(line(asset="SV1")))
    path = f"{IMPORTS}/{own['id']}/void"
    # Refused before any step-up (no MFA re-login can change it) and audited as a denial.
    assert error_of(await (await stale(harness, admin)).post(path, json={"reason": "Salah periode"})) == (
        409,
        "SELF_APPROVAL",
    )
    assert await last_denial(admin_db, admin.user.id) == (
        "self_approval_forbidden",
        "stock.royalty.void",
        None,
    )
    assert error_of(await admin.client.post(path, json={"reason": "Salah periode"})) == (409, "SELF_APPROVAL")
    assert (await import_status(admin_db, own["id"]))["status"] == "POSTED"
    voided = await finance.client.post(path, json={"reason": "Salah periode"})
    assert voided.status_code == 200, voided.text

    owners = await posted(owner, finance, csv_file(line(asset="SV2")))
    by_owner = await owner.client.post(f"{IMPORTS}/{owners['id']}/void", json={"reason": "Salah periode"})
    assert by_owner.status_code == 200, by_owner.text


async def test_discard_drops_the_file_and_keeps_its_digest(
    operator: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    mapping = await create_mapping(operator)
    royalty_import = await imported(operator, clean_report(), mapping)
    assert error_of(await finance.client.post(f"{IMPORTS}/{royalty_import['id']}/discard")) == (
        403,
        "PERMISSION_DENIED",
    )

    discarded = await operator.client.post(f"{IMPORTS}/{royalty_import['id']}/discard")
    assert discarded.status_code == 200, discarded.text
    assert discarded.json()["status"] == "DISCARDED"
    row = await import_status(admin_db, royalty_import["id"])
    assert (row["status"], row["dropped"], row["file_sha256"]) == (
        "DISCARDED",
        True,
        royalty_import["file_sha256"],
    )
    assert error_of(await request_posting(operator, royalty_import)) == (409, "INVALID_IMPORT_TRANSITION")

    # The file may be imported again once its earlier import is discarded.
    assert (await upload(operator, mapping, clean_report())).status_code == 201


# ---------------------------------------------------------------------- manual match
async def test_a_person_matches_an_unmatched_line_and_every_match_is_audited(
    owner: Member,
    operator: Member,
    finance: Member,
    viewer: Member,
    admin_db: asyncpg.Connection,
) -> None:
    first = await accepted(owner, operator, admin_db, "AS201")
    second = await accepted(owner, operator, admin_db, "AS202")
    royalty_import = await posted(operator, finance, csv_file(line(asset="NOPE")))
    (entry,) = await lines_of(operator.client, royalty_import)
    assert entry["match_status"] == "UNMATCHED"
    path = f"{ROYALTIES}/lines/{entry['id']}/match"

    assert error_of(await viewer.client.post(path, json={"submission_id": first["id"]})) == (
        403,
        "PERMISSION_DENIED",
    )
    assert error_of(await finance.client.post(path, json={"submission_id": first["id"]})) == (
        403,
        "PERMISSION_DENIED",
    )
    assert error_of(await operator.client.post(path, json={"submission_id": str(uuid.uuid4())})) == (
        404,
        "NOT_FOUND",
    )

    matched = await operator.client.post(path, json={"submission_id": first["id"]})
    assert matched.status_code == 200, matched.text
    assert (matched.json()["match_status"], matched.json()["submission_id"]) == ("MANUAL", first["id"])
    rematched = await operator.client.post(path, json={"submission_id": second["id"]})
    assert (rematched.json()["match_status"], rematched.json()["submission_id"]) == ("MANUAL", second["id"])
    events = await stock_events(admin_db, "royalty_line", entry["id"], "stock.royalty.line_matched")
    assert [(meta["submission_id"], meta["previous_submission_id"]) for _, _, meta in events] == [
        (first["id"], None),
        (second["id"], first["id"]),
    ]

    # A line of another marketplace's report, or of an import not posted, is not matched to this submission.
    shutter = await posted(
        operator,
        finance,
        csv_file(line(asset="SS1")),
        await create_mapping(operator, platform="shutterstock"),
    )
    (shutter_line,) = await lines_of(operator.client, shutter)
    crossed = await operator.client.post(
        f"{ROYALTIES}/lines/{shutter_line['id']}/match", json={"submission_id": first["id"]}
    )
    assert error_of(crossed) == (409, "PLATFORM_MISMATCH")
    preview = await imported(operator, csv_file(line(asset="PV1")))
    (preview_line,) = await lines_of(operator.client, preview)
    not_posted = await operator.client.post(
        f"{ROYALTIES}/lines/{preview_line['id']}/match", json={"submission_id": first["id"]}
    )
    assert error_of(not_posted) == (409, "LINE_NOT_MATCHABLE")


# ---------------------------------------------------------------------- untrusted text, a void in between
async def test_hidden_characters_are_refused_not_rewritten(operator: Member) -> None:
    mapping = await create_mapping(operator)
    refused = await upload(operator, mapping, clean_report(), filename="laporan\u202evsc.csv")
    assert field_errors(refused) == [("filename", "INVISIBLE_CHARACTER")]
    hidden = await imported(operator, csv_file(line(asset="A\u200bB"), line(asset="OK1")), mapping)
    errors = await lines_of(operator.client, hidden, parse_status="ERROR")
    assert [(entry["row_number"], entry["error_code"]) for entry in errors] == [(2, "TEXT_REJECTED")]
    manual = await operator.client.post(
        f"{IMPORTS}/manual",
        json={
            "business_unit_id": str(operator.unit),
            "platform_key": "adobe_stock",
            "lines": [
                {
                    "period_date": "2026-11-03",
                    "external_asset_id": "M1",
                    "net_amount": "1",
                    "currency": "USD",
                    "title": "Judul\u2066",
                }
            ],
        },
        headers={"Idempotency-Key": "manual-hidden-0001"},
    )
    assert field_errors(manual) == [("lines.0.title", "INVISIBLE_CHARACTER")]
    named = await operator.client.post(MAPPINGS, json=mapping_body(operator, name="Nama\u200d"))
    assert field_errors(named) == [("name", "INVISIBLE_CHARACTER")]


async def test_a_void_between_request_and_approval_sends_the_import_back(
    operator: Member, finance: Member
) -> None:
    mapping = await create_mapping(operator)
    earlier = await posted(operator, finance, csv_file(line(asset="V1")), mapping)
    later = await pending(operator, csv_file(line(asset="V1"), line(asset="V2")), mapping)
    assert later["line_counts"] == {"OK": 1, "ERROR": 0, "DUPLICATE": 1, "SKIPPED": 0}

    voided = await finance.client.post(f"{IMPORTS}/{earlier['id']}/void", json={"reason": "Periode salah"})
    assert voided.status_code == 200, voided.text
    # The line counted as already posted is not posted anywhere now: approving would lose it.
    assert error_of(await approve_import(finance.client, later)) == (409, "DUPLICATES_CHANGED")

    back = await finance.client.post(f"{IMPORTS}/{later['id']}/reject", json={"note": "Ajukan ulang"})
    again = (await request_posting(operator, back.json())).json()
    assert again["line_counts"] == {"OK": 2, "ERROR": 0, "DUPLICATE": 0, "SKIPPED": 0}
    assert (await approve_import(finance.client, again)).json()["status"] == "POSTED"


async def test_a_posted_import_names_the_later_lines_a_void_would_leave_counted_nowhere(
    operator: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    mapping = await create_mapping(operator)
    earlier = await posted(
        operator,
        finance,
        csv_file(line(asset="W1", ref="TX-E"), line(asset="W2", ref="TX-W"), line(asset="W4")),
        mapping,
    )
    # The same money facts as W1 under another reference: two references that differ are two payments, so
    # W1 is posted twice over.
    beside = await posted(
        operator, finance, csv_file(line(asset="W1", ref="TX-C"), line(asset="C1")), mapping
    )
    later = await posted(
        operator,
        finance,
        csv_file(line(asset="W1"), line(asset="W2b", ref="TX-W"), line(asset="W4"), line(asset="B1")),
        mapping,
    )
    assert later["line_counts"] == {"OK": 1, "ERROR": 0, "DUPLICATE": 3, "SKIPPED": 0}

    detail = (await finance.client.get(f"{IMPORTS}/{earlier['id']}")).json()
    # W1 stays posted through the other import; TX-W and W4 would count nowhere once the earlier one is void.
    assert detail["dependent_duplicates"] == [
        {"import_id": later["id"], "original_filename": "laporan.csv", "lines": 2}
    ]
    assert (await finance.client.get(f"{IMPORTS}/{beside['id']}")).json()["dependent_duplicates"] == []
    waiting = await pending(operator, csv_file(line(asset="P1")), mapping)
    assert waiting["dependent_duplicates"] is None
    listed = (
        await finance.client.get(IMPORTS, params={"business_unit_id": earlier["business_unit_id"]})
    ).json()
    assert {entry["dependent_duplicates"] is None for entry in listed["items"]} == {True}

    voided = await finance.client.post(f"{IMPORTS}/{earlier['id']}/void", json={"reason": "Periode salah"})
    assert voided.status_code == 200, voided.text
    events = await stock_events(admin_db, "royalty_import", earlier["id"], "stock.royalty.import_voided")
    assert events[0][2]["dependent_duplicate_lines"] == 2
    assert events[0][2]["dependent_imports"] == 1


async def test_a_line_repeated_in_one_report_counts_each_copy_once(operator: Member, finance: Member) -> None:
    mapping = await create_mapping(operator)
    sale = line(asset="M1", net="0.33")
    await posted(operator, finance, csv_file(sale, sale, line(asset="M0")), mapping)

    # Two sales were posted; the later report lists three: one is new.
    later = await imported(operator, csv_file(sale, sale, sale, line(asset="M2")), mapping)
    assert later["line_counts"] == {"OK": 2, "ERROR": 0, "DUPLICATE": 2, "SKIPPED": 0}


async def test_an_import_counts_its_lines_whose_clip_day_and_currency_were_posted_with_other_amounts(
    operator: Member, finance: Member
) -> None:
    mapping = await create_mapping(operator)
    await posted(operator, finance, csv_file(line(asset="O1"), line(asset="O2", file="o2.mp4")), mapping)
    later = await imported(
        operator,
        csv_file(
            line(asset="O1"),  # the same payment: a duplicate, not an overlap
            line(asset="O1", gross="3.00", tax="0.90", net="2.10"),  # a half-month total over a full month?
            line(asset="O1", date="2026-11-04"),  # another day
            line(asset="", file="O2.MP4", gross="2.00", tax="0.60", net="1.40"),  # the same clip by filename
            line(asset="O3"),
        ),
        mapping,
    )
    assert later["line_counts"] == {"OK": 4, "ERROR": 0, "DUPLICATE": 1, "SKIPPED": 0}
    assert later["overlapping_lines"] is None  # only on the import read on its own

    detail = (await operator.client.get(f"{IMPORTS}/{later['id']}")).json()
    assert detail["overlapping_lines"] == 2
    waiting = (await request_posting(operator, later)).json()
    assert (await finance.client.get(f"{IMPORTS}/{later['id']}")).json()["overlapping_lines"] == 2
    assert (await approve_import(finance.client, waiting)).status_code == 200
    assert (await finance.client.get(f"{IMPORTS}/{later['id']}")).json()["overlapping_lines"] is None

"""Database-level defences of personal data (docs/phase-10/DESIGN.md section 4; migration 0018), as the real
roles.

* A request names one person of its unit, is due 72 hours after it came in, and holds no free text. Nobody's
  data is copied, corrected or erased before somebody recognised the person. A closed request never changes,
  for any role.
* An erased person has no contact left, is archived under a name that says so, and never changes again, for
  any role.
* The note on an order of an erased customer may be emptied, on a closed day too, and nothing else of that
  order.
* The drafts an agent wrote for a client can be deleted once that client was erased, and not before.
* A proof nobody used may be retired by the media worker, a used or a young one never.
"""

# ruff: noqa: F811 - fixtures of another module are parameters here
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest

from tests.integration.test_kopi_db_security import (  # noqa: F401 - fixtures among them
    HASH,
    _confirm,
    _day_close,
    _insert,
    agent_db,
    app_db,
    media_db,
    seeded,
)
from tests.integration.test_video_db_security import CheckFailed, Denied, Duplicate
from tests.support.finance import insert_cost

ForeignKeyFailed = asyncpg.exceptions.ForeignKeyViolationError
ASKED = datetime(2027, 1, 1, 3, tzinfo=UTC)
ERASE_CUSTOMER = (
    "UPDATE app.kopi_customers SET name = 'Pelanggan dihapus 3F2A', phone = NULL, status = 'ARCHIVED', "
    "archived_by = $2, archived_at = now(), erased_by = $2, erased_at = now() WHERE id = $1"
)
ERASE_CLIENT = (
    "UPDATE app.clients SET display_name = 'Klien dihapus 3F2A', contact_name = NULL, phone = NULL, "
    "email = NULL, billing_address = NULL, npwp = NULL, note = NULL, status = 'ARCHIVED', archived_by = $2, "
    "archived_at = now(), erased_by = $2, erased_at = now() WHERE id = $1"
)
EMPTY_NOTE = "UPDATE app.kopi_orders SET note = NULL, updated_at = now(), version = version + 1 WHERE id = $1"

type Seeded = dict[str, Any]


def _asks(ids: dict[str, uuid.UUID], user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": ids["unit"],
        "kind": "HAPUS",
        "kopi_customer_id": ids["customer"],
        "received_at": ASKED,
        "received_via": "WHATSAPP",
        "due_at": ASKED + timedelta(hours=72),
        "status": "OPEN",
        "created_by": user,
        "created_at": ASKED + timedelta(hours=1),
        "updated_at": ASKED + timedelta(hours=1),
    } | fields


async def _sees(conn: asyncpg.Connection, unit: uuid.UUID) -> None:
    await conn.execute("SELECT set_config('app.business_unit_ids', $1, false)", f"{{{unit}}}")


async def _client(admin: asyncpg.Connection, unit: uuid.UUID, user: uuid.UUID) -> uuid.UUID:
    client = uuid.uuid4()
    await admin.execute(
        "INSERT INTO app.clients (id, business_unit_id, display_name, contact_name, phone, status, "
        "created_by, created_at, updated_at) "
        "VALUES ($1, $2, 'PT Kopi Nusantara', 'Rina', '0812-3456-7890', 'ACTIVE', $3, now(), now())",
        client,
        unit,
        user,
    )
    return client


async def _proof(admin: asyncpg.Connection, unit: uuid.UUID, user: uuid.UUID, **fields: Any) -> uuid.UUID:
    row = {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "purpose": "PAYMENT_PROOF",
        "storage_key": f"documents/{uuid.uuid4()}",
        "mime_type": "image/jpeg",
        "sha256": HASH,
        "size_bytes": 100,
        "scan_status": "CLEAN",
        "scanned_at": ASKED,
        "uploaded_by": user,
        "created_at": ASKED,
        "updated_at": ASKED,
    } | fields
    await _insert(admin, "client_document_files", row)
    return uuid.UUID(str(row["id"]))


# ------------------------------------------------------------------ the requests
async def test_a_request_is_read_and_written_in_its_unit_only(
    app_db: asyncpg.Connection,
    seeded: Seeded,
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    await _sees(app_db, mine["unit"])
    await _insert(app_db, "privacy_requests", _asks(mine, user))
    assert await app_db.fetchval("SELECT count(*) FROM app.privacy_requests") == 1
    async with app_db.transaction():
        with pytest.raises(ForeignKeyFailed):  # a person of another unit
            async with app_db.transaction():
                await _insert(
                    app_db,
                    "privacy_requests",
                    _asks(mine, user, kopi_customer_id=seeded["other"]["customer"]),
                )
        with pytest.raises(Denied):
            async with app_db.transaction():
                await _insert(app_db, "privacy_requests", _asks(seeded["other"], user))
    await _sees(app_db, seeded["other"]["unit"])
    assert await app_db.fetchval("SELECT count(*) FROM app.privacy_requests") == 0


async def test_neither_worker_reads_what_people_asked(
    media_db: asyncpg.Connection,
    agent_db: asyncpg.Connection,
) -> None:
    for conn in (media_db, agent_db):
        with pytest.raises(Denied):
            async with conn.transaction():
                await conn.fetch("SELECT id FROM app.privacy_requests")


@pytest.mark.parametrize(
    "fields",
    [
        {"due_at": ASKED + timedelta(hours=73)},
        {"received_at": ASKED + timedelta(hours=2), "due_at": ASKED + timedelta(hours=74)},
        {"kind": "LAIN"},
        {"received_via": "SURAT"},
        {"kopi_customer_id": None},
        {"refusal": "WITHDRAWN"},
        {"status": "DONE"},
        {"identity_checked_at": ASKED},
    ],
    ids=lambda fields: ",".join(fields),
)
async def test_a_request_that_contradicts_itself_is_refused(
    admin_db: asyncpg.Connection,
    seeded: Seeded,
    fields: dict[str, Any],
) -> None:
    with pytest.raises(CheckFailed):
        await _insert(admin_db, "privacy_requests", _asks(seeded["mine"], seeded["user"], **fields))


async def test_nothing_is_done_for_a_person_nobody_recognised(
    admin_db: asyncpg.Connection,
    seeded: Seeded,
) -> None:
    user = seeded["user"]
    closed = {"status": "DONE", "closed_by": user, "closed_at": ASKED, "step_up_at": ASKED}
    with pytest.raises(CheckFailed, match="ck_privacy_requests_known"):
        await _insert(admin_db, "privacy_requests", _asks(seeded["mine"], user, **closed))
    known = closed | {"identity_checked_by": user, "identity_checked_at": ASKED}
    with pytest.raises(CheckFailed, match="ck_privacy_requests_done"):  # a copy that was never made
        await _insert(admin_db, "privacy_requests", _asks(seeded["mine"], user, kind="SALINAN", **known))
    await _insert(admin_db, "privacy_requests", _asks(seeded["mine"], user, **known))


async def test_one_open_request_of_a_kind_for_each_person(
    admin_db: asyncpg.Connection,
    seeded: Seeded,
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    await _insert(admin_db, "privacy_requests", _asks(mine, user))
    await _insert(admin_db, "privacy_requests", _asks(mine, user, kind="SALINAN"))
    with pytest.raises(Duplicate):
        await _insert(admin_db, "privacy_requests", _asks(mine, user))


async def test_what_was_asked_and_what_was_decided_stays(
    admin_db: asyncpg.Connection,
    app_db: asyncpg.Connection,
    seeded: Seeded,
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    request = _asks(mine, user)
    await _insert(admin_db, "privacy_requests", request)
    with pytest.raises(Denied, match="does not change"):
        await admin_db.execute(
            "UPDATE app.privacy_requests SET kind = 'SALINAN' WHERE id = $1", request["id"]
        )
    with pytest.raises(Denied, match="never removed"):
        await admin_db.execute("DELETE FROM app.privacy_requests")
    await _sees(app_db, mine["unit"])
    refused = (
        "UPDATE app.privacy_requests SET status = 'REFUSED', refusal = 'WITHDRAWN', closed_by = $2, "
        "closed_at = now(), version = version + 1 WHERE id = $1"
    )
    assert await app_db.execute(refused, request["id"], user) == "UPDATE 1"
    with pytest.raises(Denied, match="closed request"):
        async with app_db.transaction():
            await app_db.execute(
                "UPDATE app.privacy_requests SET updated_at = now() WHERE id = $1", request["id"]
            )


# ------------------------------------------------------------------ the people
async def test_an_erased_person_never_changes_again(
    admin_db: asyncpg.Connection,
    app_db: asyncpg.Connection,
    seeded: Seeded,
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    client = await _client(admin_db, mine["unit"], user)
    await _sees(app_db, mine["unit"])
    assert await app_db.execute(ERASE_CUSTOMER, mine["customer"], user) == "UPDATE 1"
    assert await app_db.execute(ERASE_CLIENT, client, user) == "UPDATE 1"
    for statement, person in (
        ("UPDATE app.kopi_customers SET name = 'Budi' WHERE id = $1", mine["customer"]),
        ("UPDATE app.kopi_customers SET erased_at = NULL, erased_by = NULL WHERE id = $1", mine["customer"]),
        ("DELETE FROM app.kopi_customers WHERE id = $1", mine["customer"]),
        ("UPDATE app.clients SET phone = '0812' WHERE id = $1", client),
        ("DELETE FROM app.clients WHERE id = $1", client),
    ):
        with pytest.raises(Denied, match="erased does not change"):
            await admin_db.execute(statement, person)


@pytest.mark.parametrize(
    "keeps",
    [
        "phone = '0812'",
        "name = 'Budi'",
        "status = 'ACTIVE', archived_by = NULL, archived_at = NULL",
        "erased_by = NULL",
    ],
)
async def test_an_erased_customer_keeps_nothing(
    admin_db: asyncpg.Connection,
    seeded: Seeded,
    keeps: str,
) -> None:
    fields = {
        "name": "'Pelanggan dihapus 3F2A'",
        "phone": "NULL",
        "status": "'ARCHIVED'",
        "archived_by": "$2",
        "archived_at": "now()",
        "erased_by": "$2",
        "erased_at": "now()",
    }
    for part in keeps.split(", "):
        column, value = part.split(" = ")
        fields[column] = value
    assignments = ", ".join(f"{column} = {value}" for column, value in fields.items())
    with pytest.raises(CheckFailed):
        await admin_db.execute(
            f"UPDATE app.kopi_customers SET {assignments}, created_by = $2 WHERE id = $1",
            seeded["mine"]["customer"],
            seeded["user"],
        )


async def test_nobody_is_recorded_as_erased_from_the_start(
    app_db: asyncpg.Connection,
    seeded: Seeded,
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    await _sees(app_db, mine["unit"])
    row = {
        "id": uuid.uuid4(),
        "business_unit_id": mine["unit"],
        "name": "Pelanggan dihapus 3F2A",
        "status": "ARCHIVED",
        "created_by": user,
        "created_at": ASKED,
        "updated_at": ASKED,
        "archived_by": user,
        "archived_at": ASKED,
        "erased_by": user,
        "erased_at": ASKED,
    }
    with pytest.raises(Denied):
        await _insert(app_db, "kopi_customers", row)


# ------------------------------------------------------------------ what was written about them
async def test_only_the_note_of_an_erased_customers_order_can_be_emptied_on_a_closed_day(
    admin_db: asyncpg.Connection,
    app_db: asyncpg.Connection,
    seeded: Seeded,
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    order = mine["order"]
    await admin_db.execute("UPDATE app.kopi_orders SET note = 'Untuk Ibu Rina' WHERE id = $1", order)
    await _confirm(admin_db, mine, user)
    assert (
        await admin_db.fetchval("SELECT customer_id FROM app.kopi_orders WHERE id = $1", order)
        == mine["customer"]
    )
    day = await admin_db.fetchval("SELECT business_date FROM app.kopi_orders WHERE id = $1", order)
    await _insert(admin_db, "kopi_day_closes", _day_close(mine["unit"], user, business_date=day))

    await _sees(app_db, mine["unit"])
    with pytest.raises(Denied):  # the customer is still a customer
        async with app_db.transaction():
            await app_db.execute(EMPTY_NOTE, order)
    await app_db.execute(ERASE_CUSTOMER, mine["customer"], user)
    for change in (
        "note = NULL, total = 1",
        "note = NULL, customer_id = NULL",
        "note = NULL, status = 'SELESAI'",
        "note = 'lain'",
    ):
        with pytest.raises((Denied, CheckFailed)):
            async with app_db.transaction():
                await app_db.execute(
                    f"UPDATE app.kopi_orders SET {change} WHERE id = $1",
                    order,
                )
    assert await app_db.execute(EMPTY_NOTE, order) == "UPDATE 1"
    assert await app_db.fetchval("SELECT note FROM app.kopi_orders WHERE id = $1", order) is None


async def test_what_the_agent_was_shown_leaves_with_its_client_and_not_before(
    admin_db: asyncpg.Connection,
    app_db: asyncpg.Connection,
    seeded: Seeded,
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    client = await _client(admin_db, mine["unit"], user)
    run = await admin_db.fetchrow(
        "SELECT created_by_run_id, task_id FROM app.kopi_agent_drafts WHERE business_unit_id = $1",
        mine["unit"],
    )
    await _insert(
        admin_db,
        "client_agent_drafts",
        {
            "id": uuid.uuid4(),
            "business_unit_id": mine["unit"],
            "kind": "INTAKE",
            "client_id": client,
            "task_id": run["task_id"],
            "created_by_run_id": run["created_by_run_id"],
            "content": {"summary": "Rina ingin video hangat."},
            "created_at": ASKED,
        },
    )
    await _sees(app_db, mine["unit"])
    traces = "SELECT app.erase_client_traces($1, 'Rina')"
    with pytest.raises(asyncpg.InsufficientPrivilegeError, match="was not erased"):
        await app_db.execute(traces, client)
    await app_db.execute(ERASE_CLIENT, client, user)
    await app_db.execute(traces, client)
    assert await admin_db.fetchval("SELECT count(*) FROM app.client_agent_drafts") == 0
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_db.execute("DELETE FROM app.client_agent_drafts")


async def test_no_other_role_reaches_what_the_agent_was_shown(
    agent_db: asyncpg.Connection, media_db: asyncpg.Connection
) -> None:
    for connection in (agent_db, media_db):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.execute("SELECT app.erase_client_traces($1, 'Rina')", uuid.uuid4())


# ------------------------------------------------------------------ proofs nobody used
RETIRE = "SELECT file_id, key FROM app.retire_unused_proofs($1, $2, 50)"


async def test_the_worker_retires_an_unused_proof_once_it_is_old(
    admin_db: asyncpg.Connection,
    media_db: asyncpg.Connection,
    seeded: Seeded,
) -> None:
    unit, user = seeded["mine"]["unit"], seeded["user"]
    now = ASKED + timedelta(days=40)
    old = await _proof(admin_db, unit, user)
    await _proof(admin_db, unit, user, created_at=now - timedelta(days=29))
    await _proof(admin_db, unit, user, purpose="INVOICE_PDF", storage_key=None, mime_type="application/pdf")
    await _proof(admin_db, unit, user, scan_status="SCANNING", scanned_at=None)
    infected = await _proof(admin_db, unit, user, scan_status="INFECTED")

    async def retired() -> set[uuid.UUID]:
        return {row["file_id"] for row in await media_db.fetch(RETIRE, now - timedelta(days=30), now)}

    assert await retired() == {old, infected}
    # Until the file is gone it is handed out again; then never.
    assert {row["file_id"] for row in await media_db.fetch(RETIRE, now - timedelta(days=30), now)} == {
        old,
        infected,
    }
    await _sees(media_db, unit)
    gone = "UPDATE app.client_document_files SET removed_at = $2, updated_at = $2 WHERE id = $1"
    assert await media_db.execute(gone, old, now) == "UPDATE 1"
    assert {row["file_id"] for row in await media_db.fetch(RETIRE, now - timedelta(days=30), now)} == {
        infected
    }


async def test_a_used_proof_is_never_retired(
    admin_db: asyncpg.Connection,
    media_db: asyncpg.Connection,
    seeded: Seeded,
) -> None:
    unit, user = seeded["mine"]["unit"], seeded["user"]
    proof = await _proof(admin_db, unit, user, purpose="EXPENSE_PROOF")
    expense = await insert_cost(admin_db, unit, user)
    await _insert(
        admin_db,
        "expense_files",
        {
            "file_id": proof,
            "expense_id": expense,
            "business_unit_id": unit,
            "added_by": user,
            "added_at": ASKED,
        },
    )
    now = ASKED + timedelta(days=400)
    assert await media_db.fetch(RETIRE, now, now) == []


async def test_nobody_else_marks_a_proof_as_removed(
    admin_db: asyncpg.Connection,
    app_db: asyncpg.Connection,
    media_db: asyncpg.Connection,
    seeded: Seeded,
) -> None:
    unit, user = seeded["mine"]["unit"], seeded["user"]
    proof = await _proof(admin_db, unit, user)
    with pytest.raises(Denied):
        async with app_db.transaction():
            await app_db.fetch(RETIRE, ASKED + timedelta(days=40), ASKED + timedelta(days=80))
    await _sees(media_db, unit)
    with pytest.raises(Denied):  # the worker alone, without the function that looks for its uses
        async with media_db.transaction():
            await media_db.execute(
                "UPDATE app.client_document_files SET scan_status = 'PURGED' WHERE id = $1", proof
            )

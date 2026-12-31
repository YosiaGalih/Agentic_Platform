"""What of the Knowledge Base an AI run is shown (docs/phase-9/DESIGN.md section 6): chosen by code before the
one call to the model, from documents in force that the requester may read, and remembered by the run."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
from app.domains.clients.numbering import jakarta_today
from app.domains.knowledge.text import cut

from tests.conftest import Harness, SeedUser
from tests.support.agents import create_task, run_detail, signed_in, start_run
from tests.support.creative import Member
from tests.support.eval_shapes import cases_unlike
from tests.support.knowledge import insert_approved, insert_document, insert_version, submit


@pytest.fixture
async def author(admin_db: asyncpg.Connection) -> uuid.UUID:
    person: uuid.UUID = await admin_db.fetchval(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES (gen_random_uuid(), 'penulis@example.test', 'Penulis', 'ACTIVE', "
        "'i', 'penulis', now(), now()) RETURNING id"
    )
    return person


@pytest.fixture
async def marketer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    user, client = await signed_in(harness, seed_user, "iklan", ("marketing_operator", "KOPI_RETAIL"))
    return Member(user, client, business_units["KOPI_RETAIL"])


async def publish(
    admin_db: asyncpg.Connection,
    unit: uuid.UUID | None,
    author: uuid.UUID,
    title: str,
    body: str,
    **more: Any,
) -> tuple[uuid.UUID, uuid.UUID]:
    sections = [(section.heading, section.text) for section in cut(body)]
    return await insert_approved(
        admin_db, unit, author, author, sections=sections, title=title, body=body, **more
    )


async def shown(
    admin_db: asyncpg.Connection, who: Member, title: str, description: str | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The passages a run about this task is given, and what the page of the run says of them."""
    task = await create_task(who.client, who.unit, title, description)
    response = await start_run(who.client, task["id"], mode="PLAN_ONLY")
    assert response.status_code in (200, 201, 202), response.text
    snapshot = json.loads(
        await admin_db.fetchval(
            "SELECT input_snapshot::text FROM app.agent_runs WHERE id = $1", uuid.UUID(response.json()["id"])
        )
    )
    return snapshot["company_documents"], await run_detail(who.client, response.json()["id"])


async def test_the_fitting_parts_are_shown_and_the_run_names_their_documents(
    marketer: Member, admin_db: asyncpg.Connection, author: uuid.UUID
) -> None:
    document, version = await publish(
        admin_db,
        marketer.unit,
        author,
        "Gaya tulisan media sosial",
        "Umum.\n\n# Caption\nCaption paling panjang tiga kalimat.\n\n# Foto\nFoto memakai cahaya pagi.",
    )
    await publish(admin_db, marketer.unit, author, "Membersihkan mesin", "Mesin dibilas setiap malam.")
    passages, detail = await shown(admin_db, marketer, "Tulis caption untuk cokelat panas")
    assert passages == [
        {
            "document_id": str(document),
            "version_id": str(version),
            "version": 1,
            "title": "Gaya tulisan media sosial",
            "heading": "Caption",
            "text": "Caption paling panjang tiga kalimat.",
        }
    ]
    assert detail["documents"] == [
        {
            "document_id": str(document),
            "version_id": str(version),
            "version": 1,
            "title": "Gaya tulisan media sosial",
            "heading": "Caption",
        }
    ]


async def test_at_most_three_and_a_single_common_word_is_not_enough(
    marketer: Member, admin_db: asyncpg.Connection, author: uuid.UUID
) -> None:
    for number in range(4):
        body = f"Kiriman promo ditulis singkat, cara {number}."
        await publish(admin_db, marketer.unit, author, f"Aturan kiriman {number}", body)
    await publish(admin_db, marketer.unit, author, "Suhu kulkas", "Kulkas dicek sebelum promo dimulai.")
    passages, _ = await shown(admin_db, marketer, "Kiriman promo sore")
    assert len(passages) == 3
    assert {passage["title"] for passage in passages} <= {f"Aturan kiriman {n}" for n in range(4)}
    none, detail = await shown(admin_db, marketer, "Rapikan promo")  # one word, and only in a text
    assert [passage["title"] for passage in none] == []
    assert detail["documents"] == []


async def test_a_draft_a_replaced_version_and_another_unit_never_reach_the_model(
    harness: Harness,
    marketer: Member,
    admin_db: asyncpg.Connection,
    author: uuid.UUID,
    business_units: dict[str, uuid.UUID],
) -> None:
    stock, kopi = business_units["STOCK_VIDEO"], marketer.unit
    await publish(admin_db, stock, author, "Caption unit lain", "Caption rahasia unit lain.")
    old, _ = await publish(admin_db, kopi, author, "Caption lama", "Caption lama tidak berlaku.")
    await publish(
        admin_db, kopi, author, "Caption baru", "Caption baru berlaku.", document=old, version_number=2
    )
    tomorrow = jakarta_today(harness.clock) + timedelta(days=1)
    await publish(admin_db, kopi, author, "Caption besok", "Caption besok.", effective_from=tomorrow)
    for waits in (False, True):
        document = await insert_document(admin_db, kopi, author)
        version = await insert_version(
            admin_db, kopi, author, document, title="Caption draf", body="Caption belum disetujui."
        )
        if waits:
            await submit(admin_db, version, author)
    await publish(admin_db, None, author, "Caption bersama", "Caption untuk semua unit.")
    passages, _ = await shown(admin_db, marketer, "Tulis caption")
    assert {passage["title"] for passage in passages} == {"Caption baru", "Caption bersama"}


async def test_a_task_that_matches_nothing_has_no_passages(
    marketer: Member, admin_db: asyncpg.Connection
) -> None:
    passages, detail = await shown(admin_db, marketer, "Tulis caption", "Tolong yang singkat.")
    assert (passages, detail["documents"]) == ([], [])


async def test_the_evaluation_shows_passages_as_a_run_does(
    marketer: Member, admin_db: asyncpg.Connection, author: uuid.UUID
) -> None:
    await publish(admin_db, marketer.unit, author, "Gaya caption", "Caption ditulis singkat.")
    task = await create_task(marketer.client, marketer.unit, "Tulis caption")
    run = (await start_run(marketer.client, task["id"], mode="PLAN_ONLY")).json()
    snapshot = await admin_db.fetchval(
        "SELECT input_snapshot::text FROM app.agent_runs WHERE id = $1", uuid.UUID(run["id"])
    )
    real = json.loads(snapshot)
    assert len(real["company_documents"]) == 1
    assert [line for line in cases_unlike(real, "company_documents") if "company_documents[" in line] == []

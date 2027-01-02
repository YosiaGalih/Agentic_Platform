"""What of the Knowledge Base an AI run is shown (docs/phase-9/DESIGN.md section 6): chosen by code before the
one call to the model, from documents in force that the requester may read, and remembered by the run."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
from app.domains.agents.knowledge import knowledge_snapshot
from app.domains.clients.numbering import jakarta_today
from app.domains.knowledge.passages import SHOWN_MAX
from app.domains.knowledge.text import cut
from app.infrastructure.models import Task

from tests.conftest import Harness, SeedUser
from tests.support.agents import create_task, run_detail, signed_in, start_run
from tests.support.creative import Member
from tests.support.eval_shapes import cases_unlike
from tests.support.knowledge import insert_approved, insert_document, insert_version, submit
from tests.support.video_desk import principal_of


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
    # "Tulis" stands in the title of the short document, so all of it is shown.
    assert [(passage["heading"], passage["text"]) for passage in passages] == [
        ("", "Umum."),
        ("Caption", "Caption paling panjang tiga kalimat."),
        ("Foto", "Foto memakai cahaya pagi."),
    ]
    assert passages[1] == {
        "document_id": str(document),
        "version_id": str(version),
        "version": 1,
        "title": "Gaya tulisan media sosial",
        "heading": "Caption",
        "text": "Caption paling panjang tiga kalimat.",
    }
    assert detail["documents"] == [
        {
            "document_id": str(document),
            "version_id": str(version),
            "version": 1,
            "title": "Gaya tulisan media sosial",
            "heading": heading,
        }
        for heading in ("", "Caption", "Foto")
    ]


HOUSE = {
    "Gaya tulisan Instagram": "# Tujuan\nSupaya semua kiriman terdengar dari satu gerai.\n\n"
    "# Sapaan\nPembaca disapa kamu.\n\n# Yang dilarang\nMenyebut gerai lain atau kata murah.",
    "Gaya caption": "# Panjang\nPaling banyak tiga kalimat.\n\n# Nada\nHangat dan tenang.",
    "Jadwal kebersihan": "# Sore\nMeja dibersihkan sore hari dengan air panas.",
    "Penerimaan barang": "# Bubuk\nBubuk cokelat disimpan jauh dari tempat panas.",
    "Membuka gerai": "# Lampu\nLampu dan musik dinyalakan untuk suasana sore, minuman contoh disiapkan.",
}


@pytest.mark.parametrize(
    ("title", "description", "first", "sections"),
    [
        # The subject stands in the title: the whole of a short document, not its introduction.
        (
            "Buat kiriman Instagram untuk Cokelat Panas",
            None,
            "Gaya tulisan Instagram",
            ["Tujuan", "Sapaan", "Yang dilarang"],
        ),
        # Words of the mood stand in many texts; they do not push the subject out.
        ("Tulis caption", "Untuk minuman cokelat panas, suasana sore.", "Gaya caption", ["Panjang", "Nada"]),
        # Only one section of a document is about it.
        ("Simpan bubuk cokelat yang baru datang", None, "Penerimaan barang", ["Bubuk"]),
    ],
)
async def test_the_document_about_the_subject_comes_first_and_as_a_whole_when_it_is_short(
    marketer: Member,
    admin_db: asyncpg.Connection,
    author: uuid.UUID,
    title: str,
    description: str | None,
    first: str,
    sections: list[str],
) -> None:
    for name, body in HOUSE.items():
        await publish(admin_db, marketer.unit, author, name, body)
    passages, detail = await shown(admin_db, marketer, title, description)
    assert passages[0]["title"] == first
    assert [passage["heading"] for passage in passages if passage["title"] == first] == sections
    assert [(row["title"], row["heading"]) for row in detail["documents"]] == [
        (passage["title"], passage["heading"]) for passage in passages
    ]


async def test_a_long_document_gives_the_sections_about_the_task_and_no_more_than_fits(
    marketer: Member, admin_db: asyncpg.Connection, author: uuid.UUID
) -> None:
    filler = "Kalimat tentang hal lain. " * 40
    body = "\n\n".join(
        [f"# Bagian {number}\n{filler}" for number in range(8)] + ["# Tagar\nPaling banyak lima tagar."]
    )
    await publish(admin_db, marketer.unit, author, "Buku gaya kiriman", body)
    await publish(admin_db, marketer.unit, author, "Kiriman promo", f"# Aturan\n{filler}")
    passages, _ = await shown(admin_db, marketer, "Kiriman dengan tagar baru")
    assert "Tagar" in [passage["heading"] for passage in passages]
    assert {passage["title"] for passage in passages} == {"Buku gaya kiriman", "Kiriman promo"}
    assert sum(len(p["title"] + p["heading"] + p["text"]) for p in passages) <= SHOWN_MAX
    assert len(passages) > 2


async def test_at_most_three_documents_and_a_single_common_word_is_not_enough(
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


async def test_nothing_is_read_out_to_a_requester_who_may_not_read_it(
    harness: Harness,
    seed_user: SeedUser,
    marketer: Member,
    admin_db: asyncpg.Connection,
    author: uuid.UUID,
) -> None:
    """The permission itself, with the rows of the unit in reach: not only the row security behind it."""
    await publish(admin_db, marketer.unit, author, "Gaya caption", "Caption ditulis singkat.")
    await publish(admin_db, None, author, "Caption bersama", "Caption untuk semua unit.")
    _, elsewhere = await signed_in(harness, seed_user, "klip", ("stock_operator", "STOCK_VIDEO"))
    may, may_not = [await principal_of(harness, client) for client in (marketer.client, elsewhere)]
    task = Task(title="Tulis caption", description=None, business_unit_id=marketer.unit)
    async with harness.services.database.session(may.rls_context()) as session:
        found = [
            await knowledge_snapshot(session, person, task, jakarta_today(harness.clock))
            for person in (may, may_not)
        ]
    assert [len(one["company_documents"]) for one in found] == [2, 0]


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

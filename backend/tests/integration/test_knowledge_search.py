"""Searching the documents in force (docs/phase-9/DESIGN.md section 6)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
from app.domains.clients.numbering import jakarta_today
from app.domains.knowledge.text import cut

from tests.conftest import Harness, SeedUser
from tests.support.agents import signed_in
from tests.support.assets import error_of, field_errors
from tests.support.creative import Member
from tests.support.knowledge import insert_approved, insert_document, insert_version, submit

SEARCH = "/api/v1/knowledge/search"


@pytest.fixture
async def writer(admin_db: asyncpg.Connection) -> uuid.UUID:
    person: uuid.UUID = await admin_db.fetchval(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES (gen_random_uuid(), 'penulis@example.test', 'Penulis', 'ACTIVE', "
        "'i', 'penulis', now(), now()) RETURNING id"
    )
    return person


@pytest.fixture
async def reader(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    user, client = await signed_in(harness, seed_user, "iklan", ("marketing_operator", "KOPI_RETAIL"))
    return Member(user, client, business_units["KOPI_RETAIL"])


async def publish(
    admin_db: asyncpg.Connection, unit: uuid.UUID | None, writer: uuid.UUID, *, body: str, **values: Any
) -> tuple[uuid.UUID, uuid.UUID]:
    sections = [(section.heading, section.text) for section in cut(body)]
    return await insert_approved(admin_db, unit, writer, writer, sections=sections, body=body, **values)


async def found(who: Member, asked: str, **params: Any) -> list[dict[str, Any]]:
    response = await who.client.get(SEARCH, params={"q": asked} | params)
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


async def test_what_has_more_of_the_words_comes_first_with_the_part_that_has_them(
    reader: Member, admin_db: asyncpg.Connection, writer: uuid.UUID
) -> None:
    milk, _ = await publish(
        admin_db,
        reader.unit,
        writer,
        title="Menyimpan bahan",
        body="Baca sampai selesai.\n\n# Susu\nSusu dingin disimpan di kulkas, paling lama dua hari.\n\n"
        "# Bubuk\nBubuk disimpan di tempat kering.",
    )
    drink, _ = await publish(
        admin_db,
        reader.unit,
        writer,
        title="Resep es kopi",
        body="# Takaran\nDua takar bubuk dan susu dingin.",
    )
    (first, second) = await found(reader, "berapa lama susu dingin disimpan")
    assert (first["document_id"], first["heading"], first["title"]) == (str(milk), "Susu", "Menyimpan bahan")
    assert first["excerpt"] == "Susu dingin disimpan di kulkas, paling lama dua hari."
    assert second["document_id"] == str(drink)
    # A title or a heading counts, a beginning of a word too, and the ending of a word does not matter.
    assert [row["title"] for row in await found(reader, "resep")] == ["Resep es kopi"]
    assert [row["heading"] for row in await found(reader, "takar")] == ["Takaran"]
    assert [row["title"] for row in await found(reader, "penyimpanan kulk")] == ["Menyimpan bahan"]
    # Small words are left out beside others; alone they are what was asked for ("tentang kami").
    assert [row["title"] for row in await found(reader, "di")] == ["Menyimpan bahan"]
    assert await found(reader, "yang untuk") == []
    assert await found(reader, "' | & !( :* <->") == []
    assert await found(reader, "pajak") == []


async def test_every_word_a_person_can_see_in_a_text_is_found(
    reader: Member, admin_db: asyncpg.Connection, writer: uuid.UUID
) -> None:
    """PostgreSQL alone reads "a/b" as one path, "25.000" as one number and "<b>" as nothing."""
    await publish(
        admin_db,
        reader.unit,
        writer,
        title="Balasan WhatsApp/Instagram",
        body="# Ongkos-kirim\nMinimal Rp 25.000, tanya di gerai@contoh.test atau kbt.test/menu.",
    )
    for asked in ("instagram", "whatsapp/instagram", "25.000", "Rp25.000", "kirim", "contoh", "menu"):
        assert [row["title"] for row in await found(reader, asked)] == ["Balasan WhatsApp/Instagram"], asked


async def test_only_what_is_in_force_is_found(
    harness: Harness, reader: Member, admin_db: asyncpg.Connection, writer: uuid.UUID
) -> None:
    today = jakarta_today(harness.clock)
    old, _ = await publish(admin_db, reader.unit, writer, title="Suhu lama", body="Suhu kulkas empat.")
    await publish(
        admin_db,
        reader.unit,
        writer,
        document=old,
        version_number=2,
        title="Suhu baru",
        body="Suhu kulkas tiga.",
    )
    await publish(
        admin_db,
        reader.unit,
        writer,
        title="Suhu nanti",
        body="Suhu kulkas dua.",
        effective_from=today + timedelta(days=1),
    )
    draft = await insert_document(admin_db, reader.unit, writer)
    await insert_version(admin_db, reader.unit, writer, draft, title="Suhu draf", body="Suhu kulkas satu.")
    waiting = await insert_document(admin_db, reader.unit, writer)
    version = await insert_version(
        admin_db, reader.unit, writer, waiting, title="Suhu menunggu", body="Suhu kulkas nol."
    )
    await submit(admin_db, version, writer)
    gone, _ = await publish(admin_db, reader.unit, writer, title="Suhu pensiun", body="Suhu kulkas lima.")
    await admin_db.execute(
        "UPDATE app.knowledge_documents SET retired_by = $2, retired_at = now(), retired_reason = 'Lama' "
        "WHERE id = $1",
        gone,
        writer,
    )
    (only,) = await found(reader, "suhu kulkas")
    assert (only["title"], only["excerpt"]) == ("Suhu baru", "Suhu kulkas tiga.")


async def test_another_unit_is_not_searched_and_all_units_read_what_is_for_all(
    reader: Member, admin_db: asyncpg.Connection, writer: uuid.UUID, business_units: dict[str, uuid.UUID]
) -> None:
    stock = business_units["STOCK_VIDEO"]
    await publish(admin_db, stock, writer, title="Ekspor video", body="Kirim berkas <b>mp4</b>.")
    await publish(admin_db, None, writer, title="Berkas bersama", body="Berkas disimpan & dicadangkan.")
    (only,) = await found(reader, "berkas")
    assert (only["title"], only["business_unit_id"]) == ("Berkas bersama", None)
    assert only["excerpt"] == "Berkas disimpan & dicadangkan."
    assert [row["title"] for row in await found(reader, "berkas", company="true")] == ["Berkas bersama"]
    assert await found(reader, "berkas", business_unit_id=str(reader.unit)) == []
    response = await reader.client.get(SEARCH, params={"q": "berkas", "business_unit_id": str(stock)})
    assert error_of(response) == (403, "SCOPE_DENIED")


async def test_marks_in_a_text_stay_text(
    reader: Member, admin_db: asyncpg.Connection, writer: uuid.UUID
) -> None:
    await publish(admin_db, reader.unit, writer, title="Ekspor", body="Tulis <b>mp4</b> apa adanya.")
    (only,) = await found(reader, "mp4")
    assert only["excerpt"] == "Tulis <b>mp4</b> apa adanya."


async def test_a_long_part_is_shown_around_the_words(
    reader: Member, admin_db: asyncpg.Connection, writer: uuid.UUID
) -> None:
    filler = " ".join(["Kalimat pengisi yang tidak dicari siapa pun."] * 12)
    body = f"{filler} Mesin espresso dibilas pagi hari. {filler}"[:1_150]
    await publish(admin_db, reader.unit, writer, title="Bersih-bersih", body=body)
    (only,) = await found(reader, "espresso")
    assert "Mesin espresso dibilas" in only["excerpt"]
    assert len(only["excerpt"]) < 400


async def test_the_question_has_a_length(reader: Member) -> None:
    assert field_errors(await reader.client.get(SEARCH, params={"q": "a"})) == [("q", "string_too_short")]
    assert (await reader.client.get(SEARCH, params={"q": "a" * 101})).status_code == 400

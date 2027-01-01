"""Documents of the Knowledge Base (docs/phase-9/DESIGN.md section 6): who writes, who approves, which version
is in force, and what is never shown to whom."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.clients.numbering import jakarta_today

from tests.conftest import Harness, SeedUser
from tests.support.agents import signed_in
from tests.support.assets import all_audit_text, error_of, field_errors, last_denial
from tests.support.clients import stale
from tests.support.creative import Member
from tests.support.knowledge import BODY, IN_FORCE_FROM, TITLE

DOCUMENTS = "/api/v1/knowledge/documents"
SECRET = "Resep rahasia hanya untuk tim inti."

type People = Callable[..., Awaitable[Member]]


@pytest.fixture
async def person(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> People:
    async def make(name: str, *roles: tuple[str, str | None], unit: str = "KOPI_RETAIL") -> Member:
        user, client = await signed_in(harness, seed_user, name, *roles)
        return Member(user, client, business_units[unit])

    return make


@pytest.fixture
async def owner(person: People) -> Member:
    return await person("pemilik", ("owner", None))


@pytest.fixture
async def admin(person: People) -> Member:
    return await person("admin", ("administrator", None))


@pytest.fixture
async def writer(person: People) -> Member:
    return await person("penulis", ("marketing_operator", "KOPI_RETAIL"))


@pytest.fixture
async def outsider(person: People) -> Member:
    """Works in the Stock unit only."""
    return await person("stok", ("stock_operator", "STOCK_VIDEO"), unit="STOCK_VIDEO")


def text(**values: Any) -> dict[str, Any]:
    day = IN_FORCE_FROM.isoformat()
    return {"title": TITLE, "body": BODY, "source": None, "effective_from": day} | values


async def start(
    who: Member, *, company: bool = False, kind: str = "SOP", key: str | None = None, **values: Any
) -> httpx.Response:
    unit = None if company else str(who.unit)
    return await who.client.post(
        DOCUMENTS,
        json={"business_unit_id": unit, "kind": kind} | text(**values),
        headers={"Idempotency-Key": key or f"dokumen-{uuid.uuid4()}"},
    )


async def test_a_document_that_is_sent_twice_is_written_once(
    writer: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    """The connection broke before the answer came, and the person pressed the button again."""
    first = await start(writer, key="dokumen-sekali")
    assert first.status_code == 201, first.text
    again = await start(writer, key="dokumen-sekali")
    assert (again.status_code, again.json()["id"]) == (201, first.json()["id"])
    assert await admin_db.fetchval("SELECT count(*) FROM app.knowledge_documents") == 1
    events = await admin_db.fetch(
        "SELECT action FROM app.audit_logs WHERE resource_id = $1", first.json()["id"]
    )
    assert [event["action"] for event in events] == ["knowledge.document.created"]

    # Another text, kind or unit under the same key is another document, and is not taken for the first.
    for other in ({"title": "Judul lain"}, {"kind": "MEREK"}):
        assert error_of(await start(writer, key="dokumen-sekali", **other)) == (409, "IDEMPOTENCY_KEY_REUSED")
    # The key belongs to one person.
    assert (await start(owner, key="dokumen-sekali")).json()["id"] != first.json()["id"]
    assert error_of(await writer.client.post(DOCUMENTS, json={})) == (400, "VALIDATION_FAILED")


async def test_two_at_the_same_moment_make_one_document(writer: Member, admin_db: asyncpg.Connection) -> None:
    both = await asyncio.gather(*(start(writer, key="dokumen-bersamaan") for _ in range(2)))
    assert [response.status_code for response in both] == [201, 201]
    assert both[0].json()["id"] == both[1].json()["id"]
    assert await admin_db.fetchval("SELECT count(*) FROM app.knowledge_documents") == 1


async def write(who: Member, document: str, revision: int | None = None, **values: Any) -> httpx.Response:
    """``revision``: the newest of the document that was read; read now when it is not said."""
    if revision is None:
        seen = (await read(who, document)).json()
        revision = max(version["revision"] for version in seen["versions"])
    return await who.client.put(f"{DOCUMENTS}/{document}/draft", json={"revision": revision} | text(**values))


async def step(who: Member, document: str, name: str, revision: int, **body: Any) -> httpx.Response:
    return await who.client.post(f"{DOCUMENTS}/{document}/draft/{name}", json={"revision": revision} | body)


async def read(who: Member, document: str) -> httpx.Response:
    return await who.client.get(f"{DOCUMENTS}/{document}")


async def listed(who: Member, **params: Any) -> list[dict[str, Any]]:
    response = await who.client.get(DOCUMENTS, params=params)
    assert response.status_code == 200, response.text
    found: list[dict[str, Any]] = response.json()["items"]
    return found


async def made(response: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


async def approved(writer: Member, approver: Member, **values: Any) -> dict[str, Any]:
    document = await made(await start(writer, **values), 201)
    await made(await step(writer, document["id"], "submit", 1))
    return await made(await step(approver, document["id"], "approve", 2))


async def steps(admin_db: asyncpg.Connection, document: str) -> list[tuple[str, uuid.UUID]]:
    """What was done to it and by whom, in order."""
    rows = await admin_db.fetch(
        "SELECT action, actor_user_id FROM app.audit_logs WHERE resource_type = 'knowledge_document' "
        "AND resource_id = $1 AND outcome = 'SUCCESS' ORDER BY seq",
        document,
    )
    return [(row["action"], row["actor_user_id"]) for row in rows]


def days(harness: Harness, ahead: int) -> str:
    return (jakarta_today(harness.clock) + timedelta(days=ahead)).isoformat()


async def test_a_document_is_written_approved_by_somebody_else_and_then_read_by_the_unit(
    owner: Member, writer: Member, person: People, admin_db: asyncpg.Connection
) -> None:
    reader = await person("auditor", ("viewer_auditor", "KOPI_RETAIL"))
    document = await made(await start(writer, source="Rapat 3 Desember"), 201)
    assert (document["current"], document["open"]["standing"], document["open"]["revision"]) == (
        None,
        "DRAFT",
        1,
    )
    assert document["open"]["body"] == BODY
    # Who only reads learns nothing of a draft, not even that it exists.
    assert error_of(await read(reader, document["id"])) == (404, "NOT_FOUND")
    assert await listed(reader) == []

    waiting = await made(await step(writer, document["id"], "submit", 1))
    assert (waiting["open"]["standing"], waiting["open"]["submitted"]["by"]["id"]) == (
        "WAITING",
        str(writer.user.id),
    )
    assert error_of(await step(writer, document["id"], "approve", 2)) == (403, "PERMISSION_DENIED")
    done = await made(await step(owner, document["id"], "approve", 2))
    assert done["open"] is None
    current = done["current"]
    assert (current["standing"], current["number"], current["title"]) == ("IN_FORCE", 1, TITLE)
    assert (current["decided"]["by"]["id"], current["decided"]["own_request"]) == (str(owner.user.id), False)
    assert current["source"] == "Rapat 3 Desember"

    seen = await made(await read(reader, document["id"]))
    assert seen["current"]["body"] == BODY
    (row,) = await listed(reader)
    assert (row["id"], row["title"], row["standing"], row["open"]) == (
        document["id"],
        TITLE,
        "IN_FORCE",
        None,
    )
    sections = await admin_db.fetch(
        "SELECT heading, text FROM app.knowledge_sections WHERE document_id = $1", uuid.UUID(document["id"])
    )
    assert [tuple(row) for row in sections] == [
        ("Takaran", "Satu gelas memakai dua takar bubuk dan susu dingin.")
    ]
    assert await steps(admin_db, document["id"]) == [
        ("knowledge.document.created", writer.user.id),
        ("knowledge.version.submitted", writer.user.id),
        ("knowledge.version.approved", owner.user.id),
    ]
    assert "dua takar" not in await all_audit_text(admin_db)


async def test_a_change_is_a_new_version_and_the_old_one_stays(owner: Member, writer: Member) -> None:
    document = await approved(writer, owner)
    second = await made(await write(writer, document["id"], body="# Takaran\nTiga takar bubuk."))
    assert (second["open"]["number"], second["open"]["revision"]) == (2, 4)  # it goes on counting
    assert second["current"]["number"] == 1  # in force until the new one is
    await made(await step(writer, document["id"], "submit", 4))
    done = await made(await step(owner, document["id"], "approve", 5))
    assert [(row["number"], row["standing"]) for row in done["versions"]] == [
        (2, "IN_FORCE"),
        (1, "REPLACED"),
    ]
    old = await made(
        await writer.client.get(f"{DOCUMENTS}/{document['id']}/versions/{done['versions'][1]['id']}")
    )
    assert (old["body"], old["standing"]) == (BODY, "REPLACED")


async def test_a_version_for_a_later_day_waits_for_that_day(
    harness: Harness, owner: Member, writer: Member
) -> None:
    document = await approved(writer, owner)
    await made(await write(writer, document["id"], title="Cara baru", effective_from=days(harness, 10)))
    await made(await step(writer, document["id"], "submit", 4))
    later = await made(await step(owner, document["id"], "approve", 5))
    assert (later["current"]["number"], later["current"]["standing"]) == (1, "IN_FORCE")
    assert [(row["number"], row["standing"]) for row in later["versions"]] == [
        (2, "UPCOMING"),
        (1, "IN_FORCE"),
    ]
    assert [row["title"] for row in await listed(writer, state="UPCOMING")] == [TITLE]
    # A third one that starts sooner takes the place of both.
    await made(await write(writer, document["id"], title="Cara cepat", effective_from=days(harness, 5)))
    await made(await step(writer, document["id"], "submit", 7))
    sooner = await made(await step(owner, document["id"], "approve", 8))
    assert [(row["number"], row["standing"]) for row in sooner["versions"]] == [
        (3, "UPCOMING"),
        (2, "REPLACED"),
        (1, "IN_FORCE"),
    ]


async def test_nobody_approves_their_own_and_the_owner_is_said_to(
    owner: Member, admin: Member, writer: Member, admin_db: asyncpg.Connection
) -> None:
    mine = await made(await start(admin), 201)
    await made(await step(admin, mine["id"], "submit", 1))
    assert error_of(await step(admin, mine["id"], "approve", 2)) == (409, "SELF_APPROVAL")
    assert (await last_denial(admin_db, admin.user.id))[0] == "self_approval_forbidden"
    # Sending somebody else's text in makes it one's own as well.
    theirs = await made(await start(writer), 201)
    await made(await step(admin, theirs["id"], "submit", 1))
    assert error_of(await step(admin, theirs["id"], "approve", 2)) == (409, "SELF_APPROVAL")
    own = await made(await start(owner), 201)
    await made(await step(owner, own["id"], "submit", 1))
    done = await made(await step(owner, own["id"], "approve", 2))
    assert done["current"]["decided"]["own_request"] is True


async def test_everybody_who_wrote_in_a_draft_leaves_it_to_somebody_else(
    owner: Member, admin: Member, writer: Member, admin_db: asyncpg.Connection
) -> None:
    """Also when somebody else saved and sent it in afterwards."""
    document = await made(await start(admin), 201)
    changed = await made(await write(writer, document["id"], 1, title="Judul baru"))
    names = [person["display_name"] for person in changed["open"]["writers"]]
    assert names == [admin.user.display_name, writer.user.display_name]
    await made(await step(writer, document["id"], "submit", 2))
    assert error_of(await step(admin, document["id"], "approve", 3)) == (409, "SELF_APPROVAL")
    await made(await step(owner, document["id"], "approve", 3))
    # A new version has its own writers.
    await made(await write(writer, document["id"]))
    await made(await step(writer, document["id"], "submit", 5))
    done = await made(await step(admin, document["id"], "approve", 6))
    assert [person["id"] for person in done["current"]["writers"]] == [str(writer.user.id)]
    saved = await admin_db.fetch(
        "SELECT actor_user_id, safe_metadata::jsonb ->> 'version' AS version, "
        "safe_metadata::jsonb ->> 'revision' AS revision FROM app.audit_logs "
        "WHERE action = 'knowledge.version.saved' AND resource_id = $1 ORDER BY seq",
        document["id"],
    )
    assert [tuple(row) for row in saved] == [(writer.user.id, "1", "2"), (writer.user.id, "2", "5")]


async def told(admin_db: asyncpg.Connection, document: str) -> list[tuple[uuid.UUID, str]]:
    """Who was told what about a document, in order."""
    rows = await admin_db.fetch(
        "SELECT recipient_user_id, title FROM app.notifications WHERE kind = 'KNOWLEDGE_UPDATE' "
        "AND link_path = $1 ORDER BY created_at, title, recipient_user_id",
        f"/knowledge/{document}",
    )
    return [(row["recipient_user_id"], row["title"]) for row in rows]


async def test_who_decides_is_told_that_a_document_waits_and_its_writer_what_was_decided(
    harness: Harness,
    owner: Member,
    admin: Member,
    writer: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
) -> None:
    document = await made(await start(writer), 201)
    await made(await step(writer, document["id"], "submit", 1))
    waits = [(who.user.id, f"Dokumen menunggu persetujuan: {TITLE}") for who in (owner, admin)]
    assert sorted(await told(admin_db, document["id"])) == sorted(waits)
    harness.clock.advance(timedelta(minutes=1))
    await made(await step(admin, document["id"], "return", 2, reason="Takarannya belum pasti"))
    assert (await told(admin_db, document["id"]))[2:] == [
        (writer.user.id, f"Draf dokumen dikembalikan: {TITLE}")
    ]
    harness.clock.advance(timedelta(minutes=1))
    # Who changed it is not asked to decide, and is told as well.
    await made(await write(admin, document["id"], 3))
    await made(await step(writer, document["id"], "submit", 4))
    assert (await told(admin_db, document["id"]))[3:] == [waits[0]]
    harness.clock.advance(timedelta(minutes=1))
    await made(await step(owner, document["id"], "approve", 5))
    assert sorted((await told(admin_db, document["id"]))[4:]) == sorted(
        (who.user.id, f"Dokumen disetujui: {TITLE}") for who in (admin, writer)
    )
    reasons = await admin_db.fetch("SELECT body FROM app.notifications WHERE kind = 'KNOWLEDGE_UPDATE'")
    assert {row["body"] for row in reasons} == {None}


async def test_approving_takes_a_fresh_sign_in_and_the_text_that_was_read(
    harness: Harness, owner: Member, writer: Member
) -> None:
    document = await made(await start(writer), 201)
    await made(await step(writer, document["id"], "submit", 1))
    old = Member(owner.user, await stale(harness, owner), owner.unit)
    assert error_of(await step(old, document["id"], "approve", 2)) == (401, "STEP_UP_REQUIRED")
    # Taken back, changed and sent in again: what the Owner read is not what waits.
    await made(await step(writer, document["id"], "withdraw", 2))
    await made(await write(writer, document["id"], 3, body="# Takaran\nLima takar."))
    await made(await step(writer, document["id"], "submit", 4))
    assert error_of(await step(owner, document["id"], "approve", 2)) == (409, "VERSION_CONFLICT")
    assert (await made(await step(owner, document["id"], "approve", 5)))["current"]["number"] == 1


async def test_a_draft_is_returned_with_a_reason_and_may_be_put_away(
    owner: Member, writer: Member, person: People, admin_db: asyncpg.Connection
) -> None:
    document = await made(await start(writer), 201)
    await made(await step(writer, document["id"], "submit", 1))
    assert field_errors(await step(owner, document["id"], "return", 2, reason=" ")) == [
        ("reason", "too_short")
    ]
    back = await made(await step(owner, document["id"], "return", 2, reason="Takarannya belum pasti"))
    assert (back["open"]["standing"], back["open"]["returned"]["reason"]) == (
        "DRAFT",
        "Takarannya belum pasti",
    )
    assert back["open"]["submitted"] is None
    again = await made(await step(writer, document["id"], "submit", 3))
    assert again["open"]["returned"] is None
    assert error_of(await step(writer, document["id"], "discard", 4)) == (409, "INVALID_KNOWLEDGE_TRANSITION")
    await made(await step(writer, document["id"], "withdraw", 4))
    gone = await made(await step(writer, document["id"], "discard", 5))
    assert (gone["open"], gone["current"]) == (None, None)
    assert [row["standing"] for row in gone["versions"]] == ["DISCARDED"]
    assert await listed(writer, state="DRAFT") == []
    # Its writer still finds it, and who only reads does not.
    (put_away,) = await listed(writer, state="DISCARDED")
    assert (put_away["title"], put_away["standing"], put_away["open"]) == (TITLE, "DISCARDED", None)
    assert await listed(await person("auditor", ("viewer_auditor", None)), state="DISCARDED") == []
    # The number is free again.
    assert (await made(await write(writer, document["id"])))["open"]["number"] == 1
    assert [action for action, _ in await steps(admin_db, document["id"])] == [
        "knowledge.document.created",
        "knowledge.version.submitted",
        "knowledge.version.returned",
        "knowledge.version.submitted",
        "knowledge.version.withdrawn",
        "knowledge.version.discarded",
        "knowledge.version.saved",
    ]


async def test_a_draft_is_changed_only_by_who_read_the_newest_of_it(owner: Member, writer: Member) -> None:
    document = await made(await start(writer), 201)
    changed = await made(await write(owner, document["id"], 1, title="Judul baru"))
    assert (changed["open"]["title"], changed["open"]["revision"]) == ("Judul baru", 2)
    assert changed["open"]["written"]["by"]["id"] == str(owner.user.id)
    assert error_of(await write(writer, document["id"], 1)) == (409, "VERSION_CONFLICT")
    await made(await step(writer, document["id"], "submit", 2))
    assert error_of(await write(writer, document["id"], 3)) == (409, "INVALID_KNOWLEDGE_TRANSITION")


async def test_what_was_read_of_a_draft_that_was_put_away_decides_nothing_about_the_next(
    owner: Member, admin: Member, writer: Member
) -> None:
    """The next draft has the number of the one that was put away. A page still open on that one approved, or
    wrote over, a text nobody on it had read."""
    document = (await made(await start(writer), 201))["id"]
    read_by_owner = (await made(await step(writer, document, "submit", 1)))["open"]
    await made(await step(writer, document, "withdraw", 2))
    await made(await step(admin, document, "discard", 3))
    other = await made(await write(admin, document, body="# Takaran\nSembilan takar bubuk."))
    assert (other["open"]["number"], read_by_owner["number"]) == (1, 1)
    assert error_of(await write(writer, document, 1, body="# Takaran\nTiga.")) == (409, "VERSION_CONFLICT")
    await made(await step(admin, document, "submit", other["open"]["revision"]))
    for name, more in (("approve", {}), ("return", {"reason": "Belum"})):
        answer = await step(owner, document, name, read_by_owner["revision"], **more)
        assert error_of(answer) == (409, "VERSION_CONFLICT"), name
    assert (await made(await read(owner, document)))["current"] is None


async def test_a_new_version_is_not_begun_from_a_text_that_was_replaced_meanwhile(
    owner: Member, admin: Member, writer: Member
) -> None:
    document = await approved(writer, owner)
    seen = max(version["revision"] for version in document["versions"])
    # Somebody writes the second version while the first is open in the writer's editor.
    second = await made(await write(admin, document["id"], body="# Takaran\nTiga takar bubuk."))
    revision = second["open"]["revision"]
    await made(await step(admin, document["id"], "submit", revision))
    await made(await step(owner, document["id"], "approve", revision + 1))
    assert error_of(await write(writer, document["id"], seen)) == (409, "VERSION_CONFLICT")
    assert (await made(await write(writer, document["id"])))["open"]["number"] == 3


async def test_two_people_decide_at_once_and_one_of_them_is_told(
    owner: Member, admin: Member, writer: Member
) -> None:
    document = await made(await start(writer), 201)
    await made(await step(writer, document["id"], "submit", 1))
    first, second = await asyncio.gather(
        step(owner, document["id"], "approve", 2), step(admin, document["id"], "return", 2, reason="Belum")
    )
    assert sorted([first.status_code, second.status_code]) == [200, 409]


async def test_the_text_is_checked_field_by_field(harness: Harness, writer: Member) -> None:
    assert field_errors(await start(writer, title=" ")) == [("title", "too_short")]
    assert field_errors(await start(writer, body="# Hanya judul")) == [("body", "no_text")]
    assert field_errors(await start(writer, body=f"# {'j' * 121}\nIsi.")) == [("body", "heading_too_long")]
    # What is pasted from Word is kept as a person sees it.
    pasted = await made(await start(writer, body="1.\tCuci\u00ad tangan\u200b", source="Rapat\u200e"), 201)
    assert (pasted["open"]["body"], pasted["open"]["source"]) == ("1. Cuci tangan", "Rapat")
    assert field_errors(await start(writer, effective_from="2019-12-31")) == [
        ("effective_from", "out_of_range")
    ]
    late = days(harness, 367)
    assert field_errors(await start(writer, effective_from=late)) == [("effective_from", "out_of_range")]
    assert (await start(writer, kind="RAHASIA")).status_code == 400


async def test_a_document_for_every_unit_is_the_owners_to_approve(
    owner: Member, admin: Member, writer: Member, outsider: Member, admin_db: asyncpg.Connection
) -> None:
    assert error_of(await start(writer, company=True)) == (403, "SCOPE_DENIED")
    shared = await made(await start(admin, company=True, body=f"# Umum\n{SECRET}"), 201)
    assert shared["business_unit_id"] is None
    # Somebody with a role in one unit learns nothing of it before it is approved.
    assert error_of(await read(writer, shared["id"])) == (404, "NOT_FOUND")
    assert await listed(writer, state="DRAFT") == []
    await made(await step(admin, shared["id"], "submit", 1))
    assert error_of(await step(admin, shared["id"], "approve", 2)) == (403, "PERMISSION_DENIED")
    assert (await last_denial(admin_db, admin.user.id))[0] == "permission_denied"
    await made(await step(owner, shared["id"], "approve", 2))
    for reader in (writer, outsider):
        assert (await made(await read(reader, shared["id"])))["current"]["body"] == f"# Umum\n{SECRET}"
        assert [row["id"] for row in await listed(reader)] == [shared["id"]]
    assert error_of(await write(writer, shared["id"])) == (403, "PERMISSION_DENIED")
    assert error_of(
        await admin.client.post(f"{DOCUMENTS}/{shared['id']}/retire", json={"reason": "Sudah lama"})
    ) == (403, "PERMISSION_DENIED")
    # A new draft of it stays with who writes for the company.
    await made(await write(admin, shared["id"], body="# Umum\nTeks yang belum disetujui."))
    seen = await made(await read(writer, shared["id"]))
    assert (seen["open"], [row["number"] for row in seen["versions"]]) == (None, [1])


async def test_a_document_of_another_unit_does_not_exist_here(
    owner: Member, writer: Member, outsider: Member
) -> None:
    document = await approved(writer, owner)
    draft = await made(await start(writer), 201)
    for one in (document, draft):
        assert error_of(await read(outsider, one["id"])) == (404, "NOT_FOUND")
        assert error_of(await write(outsider, one["id"], 3)) == (404, "NOT_FOUND")
        assert error_of(await step(outsider, one["id"], "submit", 1)) == (404, "NOT_FOUND")
    version = document["current"]["id"]
    assert error_of(await outsider.client.get(f"{DOCUMENTS}/{document['id']}/versions/{version}")) == (
        404,
        "NOT_FOUND",
    )
    assert await listed(outsider) == []
    params = {"business_unit_id": str(writer.unit)}
    assert error_of(await outsider.client.get(DOCUMENTS, params=params)) == (403, "SCOPE_DENIED")
    assert error_of(await read(owner, str(uuid.uuid4()))) == (404, "NOT_FOUND")
    # A version is asked for through its own document.
    assert error_of(await writer.client.get(f"{DOCUMENTS}/{draft['id']}/versions/{version}")) == (
        404,
        "NOT_FOUND",
    )


async def test_the_auditor_reads_and_never_writes(owner: Member, writer: Member, person: People) -> None:
    auditor = await person("auditor", ("viewer_auditor", None))
    document = await approved(writer, owner)
    assert error_of(await start(auditor)) == (403, "PERMISSION_DENIED")
    assert error_of(await write(auditor, document["id"])) == (403, "PERMISSION_DENIED")
    assert error_of(
        await auditor.client.post(f"{DOCUMENTS}/{document['id']}/retire", json={"reason": "Lama"})
    ) == (403, "PERMISSION_DENIED")
    await made(await write(writer, document["id"], body=f"# Baru\n{SECRET}"))
    seen = await made(await read(auditor, document["id"]))
    assert (seen["open"], len(seen["versions"])) == (None, 1)


async def test_a_document_is_taken_out_of_use_once_and_for_good(
    owner: Member, writer: Member, admin_db: asyncpg.Connection
) -> None:
    document = await approved(writer, owner)
    url = f"{DOCUMENTS}/{document['id']}/retire"
    assert error_of(await writer.client.post(url, json={"reason": "Sudah lama"})) == (
        403,
        "PERMISSION_DENIED",
    )
    await made(await write(writer, document["id"]))
    assert error_of(await owner.client.post(url, json={"reason": "Sudah lama"})) == (
        409,
        "DOCUMENT_HAS_DRAFT",
    )
    await made(await step(writer, document["id"], "discard", 4))
    gone = await made(await owner.client.post(url, json={"reason": "Mesin lama sudah dijual"}))
    assert gone["retired"]["reason"] == "Mesin lama sudah dijual"
    assert (gone["current"]["standing"], gone["current"]["body"]) == ("RETIRED", BODY)
    assert await listed(writer) == []
    assert [row["standing"] for row in await listed(writer, state="RETIRED")] == ["RETIRED"]
    assert error_of(await owner.client.post(url, json={"reason": "Lagi"})) == (409, "DOCUMENT_RETIRED")
    assert error_of(await write(writer, document["id"])) == (409, "DOCUMENT_RETIRED")
    assert (await steps(admin_db, document["id"]))[-1] == ("knowledge.document.retired", owner.user.id)
    # What was never approved has nothing to take out of use.
    draft = await made(await start(writer), 201)
    await made(await step(writer, draft["id"], "discard", 1))
    assert error_of(
        await owner.client.post(f"{DOCUMENTS}/{draft['id']}/retire", json={"reason": "Lama"})
    ) == (
        409,
        "INVALID_KNOWLEDGE_TRANSITION",
    )


async def test_every_decision_asks_who_signed_in_long_ago_to_sign_in_again(
    harness: Harness, owner: Member, writer: Member
) -> None:
    waiting = await made(await start(writer), 201)
    await made(await step(writer, waiting["id"], "submit", 1))
    in_force = await approved(writer, owner)
    old = Member(owner.user, await stale(harness, owner), owner.unit)
    for answer in (
        await step(old, waiting["id"], "approve", 2),
        await step(old, waiting["id"], "return", 2, reason="Belum lengkap"),
        await old.client.post(f"{DOCUMENTS}/{in_force['id']}/retire", json={"reason": "Sudah lama"}),
    ):
        assert error_of(answer) == (401, "STEP_UP_REQUIRED")
    assert (await made(await read(owner, waiting["id"])))["open"]["standing"] == "WAITING"
    assert (await made(await read(owner, in_force["id"])))["retired"] is None


async def test_the_list_is_asked_by_unit_kind_and_state(
    owner: Member, admin: Member, writer: Member, business_units: dict[str, uuid.UUID]
) -> None:
    await approved(writer, owner, title="B. Suhu kulkas")
    await approved(writer, owner, title="A. Nada tulisan", kind="MEREK")
    await approved(admin, owner, title="C. Jam kerja", company=True)
    waiting = await made(await start(writer, title="D. Menunggu"), 201)
    await made(await step(writer, waiting["id"], "submit", 1))
    assert [row["title"] for row in await listed(writer)] == [
        "A. Nada tulisan",
        "B. Suhu kulkas",
        "C. Jam kerja",
    ]
    assert [row["title"] for row in await listed(writer, kind="MEREK")] == ["A. Nada tulisan"]
    assert [row["title"] for row in await listed(writer, company="true")] == ["C. Jam kerja"]
    of_unit = await listed(owner, business_unit_id=str(business_units["KOPI_RETAIL"]))
    assert [row["title"] for row in of_unit] == ["A. Nada tulisan", "B. Suhu kulkas"]
    (row,) = await listed(owner, state="WAITING")
    assert (row["title"], row["standing"], row["open"]) == ("D. Menunggu", "WAITING", "WAITING")

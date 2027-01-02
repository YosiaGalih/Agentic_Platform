"""One question to every module, each answering with what this person may read there (docs/phase-9/DESIGN.md
section 7)."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg
import pytest
from structlog.testing import CapturingLogger

from tests.conftest import Harness, SeedUser
from tests.support.agents import create_task, signed_in
from tests.support.assets import field_errors
from tests.support.clients import accepted_project, create_client, ready_unit, seed_invoice
from tests.support.creative import Member, create_project
from tests.support.knowledge import insert_approved, insert_document, insert_version
from tests.support.kopi import botol, confirmed, create_customer, create_order, order_body, sale_menu
from tests.support.stock import create_item, insert_clip

SEARCH = "/api/v1/search"
KINDS = [
    "TASK",
    "ASSET",
    "KOPI_ORDER",
    "KOPI_CUSTOMER",
    "CLIENT",
    "CLIENT_PROJECT",
    "CLIENT_INVOICE",
    "CREATIVE_PROJECT",
    "STOCK_ITEM",
    "DOCUMENT",
]


@dataclass
class Office:
    owner: Member
    units: dict[str, uuid.UUID]
    ids: dict[str, str]
    order_number: str
    invoice_number: str
    project_code: str


@pytest.fixture
async def office(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> Office:
    """One thing named "melati" in every module."""
    user, http = await signed_in(harness, seed_user, "pemilik", ("owner", None))
    kopi, stock = business_units["KOPI_RETAIL"], business_units["STOCK_VIDEO"]
    clients = Member(user, http, business_units["CLIENT_SERVICES"])
    ids = {"TASK": (await create_task(http, kopi, "Foto teh melati"))["id"]}

    menu = await sale_menu(Member(user, http, kopi), kopi, admin_db)
    customer = await create_customer(http, kopi, "Melati Putri")
    await admin_db.execute("UPDATE app.kopi_customers SET phone = '081234567890'")
    order = await create_order(
        http, order_body(kopi, menu.langsung, botol(menu), customer_id=customer["id"], note="rahasia")
    )
    order = await confirmed(http, order, "85000", "cari-pesanan-01")
    ids |= {"KOPI_CUSTOMER": customer["id"], "KOPI_ORDER": order["id"]}

    await ready_unit(clients)
    client = await create_client(http, clients.unit, display_name="Toko Melati")
    quote, project = await accepted_project(harness, clients, clients, client, title="Profil Melati")
    invoice = await seed_invoice(admin_db, quote["id"], kind="DP", amount="1000000", issued_by=user.id)
    ids |= {"CLIENT": client["id"], "CLIENT_PROJECT": project["id"], "CLIENT_INVOICE": str(invoice)}

    ids["CREATIVE_PROJECT"] = (await create_project(http, stock, title="Bunga melati mekar"))["id"]
    clip = await insert_clip(admin_db, stock, user.id)
    await admin_db.execute("UPDATE app.assets SET title = 'Melati di pagi hari' WHERE id = $1", clip.id)
    ids |= {"ASSET": str(clip.id), "STOCK_ITEM": (await create_item(http, clip.version_id))["id"]}

    writer = await admin_db.fetchval(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES (gen_random_uuid(), 'penulis@example.test', 'Penulis', 'ACTIVE', "
        "'i', 'penulis', now(), now()) RETURNING id"
    )
    body = "# Seduhan\nTeh melati diseduh tiga menit."
    document, _ = await insert_approved(
        admin_db, kopi, writer, writer, title="Menyeduh teh", body=body, sections=[("Seduhan", body[10:])]
    )
    ids["DOCUMENT"] = str(document)
    number = await admin_db.fetchval("SELECT number FROM app.client_invoices WHERE id = $1", invoice)
    return Office(Member(user, http, kopi), business_units, ids, order["number"], number, project["code"])


async def answer(who: Member, asked: str) -> dict[str, Any]:
    response = await who.client.get(SEARCH, params={"q": asked})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def found(who: Member, asked: str) -> dict[str, list[str]]:
    return {
        group["kind"]: [row["id"] for row in group["items"]] for group in (await answer(who, asked))["groups"]
    }


async def test_every_module_is_asked_and_says_what_opens(office: Office) -> None:
    body = await answer(office.owner, "melati")
    assert body["searched"] == KINDS
    assert [group["kind"] for group in body["groups"]] == KINDS  # always in this order
    rows = {group["kind"]: group["items"] for group in body["groups"]}
    assert {kind: [row["id"] for row in items] for kind, items in rows.items()} == {
        kind: [office.ids[kind]] for kind in KINDS
    }
    assert all(group["more"] is False for group in body["groups"])
    kopi, clients = str(office.units["KOPI_RETAIL"]), str(office.units["CLIENT_SERVICES"])
    [order] = rows["KOPI_ORDER"]
    assert order | {"day": None} == {
        "id": office.ids["KOPI_ORDER"],
        "opens": office.ids["KOPI_ORDER"],
        "business_unit_id": kopi,
        "title": "Melati Putri",
        "number": office.order_number,
        "also": None,
        "day": None,
        "archived": False,
    }
    assert order["day"] is not None
    [invoice] = rows["CLIENT_INVOICE"]
    # An invoice has no page of its own: it is read on the page of its project.
    assert (invoice["opens"], invoice["number"]) == (office.ids["CLIENT_PROJECT"], office.invoice_number)
    assert (invoice["title"], invoice["business_unit_id"]) == ("Profil Melati", clients)
    assert rows["CLIENT_PROJECT"][0]["number"] == office.project_code
    assert rows["STOCK_ITEM"][0]["title"] == "Melati di pagi hari"


async def test_a_number_finds_its_order_and_its_invoice(office: Office) -> None:
    assert await found(office.owner, office.order_number.lower()) == {
        "KOPI_ORDER": [office.ids["KOPI_ORDER"]]
    }
    assert await found(office.owner, office.invoice_number) == {
        "CLIENT_INVOICE": [office.ids["CLIENT_INVOICE"]]
    }
    assert office.ids["CLIENT_PROJECT"] in (await found(office.owner, office.project_code))["CLIENT_PROJECT"]


@pytest.mark.parametrize(
    ("role", "unit", "searched", "there"),
    [
        (
            "sales_cs",
            "KOPI_RETAIL",
            "TASK KOPI_ORDER KOPI_CUSTOMER DOCUMENT",
            "TASK KOPI_ORDER KOPI_CUSTOMER DOCUMENT",
        ),
        # Marketing may not open customers or orders of the same shop.
        ("marketing_operator", "KOPI_RETAIL", "TASK ASSET CREATIVE_PROJECT DOCUMENT", "TASK DOCUMENT"),
        (
            "stock_operator",
            "STOCK_VIDEO",
            "TASK ASSET CREATIVE_PROJECT STOCK_ITEM DOCUMENT",
            "ASSET CREATIVE_PROJECT STOCK_ITEM",
        ),
        # Who makes the videos sees projects of clients, not the client's page and not the money.
        (
            "creative_operator",
            "CLIENT_SERVICES",
            "TASK ASSET CLIENT_PROJECT CREATIVE_PROJECT DOCUMENT",
            "CLIENT_PROJECT",
        ),
        (
            "finance",
            "CLIENT_SERVICES",
            "TASK CLIENT CLIENT_PROJECT CLIENT_INVOICE DOCUMENT",
            "CLIENT CLIENT_PROJECT CLIENT_INVOICE",
        ),
    ],
)
async def test_a_person_finds_what_they_may_read_and_the_answer_names_where_it_looked(
    office: Office,
    harness: Harness,
    seed_user: SeedUser,
    admin_db: asyncpg.Connection,
    role: str,
    unit: str,
    searched: str,
    there: str,
) -> None:
    user, http = await signed_in(harness, seed_user, "orang", (role, unit))
    before = await admin_db.fetchval("SELECT count(*) FROM app.audit_logs")
    body = await answer(Member(user, http, office.units[unit]), "melati")
    assert body["searched"] == searched.split()
    assert {group["kind"]: [row["id"] for row in group["items"]] for group in body["groups"]} == {
        kind: [office.ids[kind]] for kind in there.split()
    }
    # Nobody tried a closed door: leaving a module out is no denial.
    assert await admin_db.fetchval("SELECT count(*) FROM app.audit_logs") == before


async def test_somebody_with_two_roles_finds_in_each_unit_only_what_that_role_reads(
    office: Office, harness: Harness, seed_user: SeedUser
) -> None:
    """Both units are theirs to the database, so only the question itself keeps the assets of Stock out."""
    roles = (("finance", "STOCK_VIDEO"), ("creative_operator", "CLIENT_SERVICES"))
    user, http = await signed_in(harness, seed_user, "dua", *roles)
    body = await answer(Member(user, http, office.units["CLIENT_SERVICES"]), "melati")
    assert {"ASSET", "CREATIVE_PROJECT"} <= set(body["searched"])
    assert not {"ASSET", "CREATIVE_PROJECT"} & {group["kind"] for group in body["groups"]}


async def test_words_with_one_stem_are_one_word_of_a_document(
    office: Office, admin_db: asyncpg.Connection
) -> None:
    unit, person = office.owner.unit, office.owner.user.id
    text = "Tehnya dikirim pagi. Setiap kiriman dicatat."
    document, _ = await insert_approved(
        admin_db, unit, person, person, title="Tentang kami", sections=[("Antar", text)]
    )
    for asked in ("dikirim", "kiriman", "kiriman dikirim", "tentang kami"):
        assert (await found(office.owner, asked)).get("DOCUMENT") == [str(document)], asked


async def test_a_result_says_why_it_was_found(office: Office, admin_db: asyncpg.Connection) -> None:
    async def also(asked: str) -> dict[str, str | None]:
        groups = (await answer(office.owner, asked))["groups"]
        return {group["kind"]: group["items"][0]["also"] for group in groups}

    # The client has the word, the project and its invoice do not.
    by_client = await also("toko")
    assert by_client == {"CLIENT": None, "CLIENT_PROJECT": "Toko Melati", "CLIENT_INVOICE": "Toko Melati"}
    assert (await also("melati"))["CLIENT_PROJECT"] is None  # its own title says it
    await admin_db.execute(
        "UPDATE app.assets SET tags = ARRAY['fajar', 'embun'] WHERE id = $1", uuid.UUID(office.ids["ASSET"])
    )
    assert await also("embun") == {"ASSET": "fajar, embun"}


async def test_what_was_called_off_is_marked(office: Office) -> None:
    rows = {group["kind"]: group["items"] for group in (await answer(office.owner, "melati"))["groups"]}
    assert [rows[kind][0]["archived"] for kind in ("KOPI_ORDER", "CLIENT_PROJECT")] == [False, False]
    order, project = office.ids["KOPI_ORDER"], office.ids["CLIENT_PROJECT"]
    for path, body in (
        (f"/api/v1/kopi/orders/{order}/cancel", {"reason": "Salah pesan", "stock": "BELUM_DIBUAT"}),
        (f"/api/v1/client-projects/{project}/cancel", {"reason": "Klien berhenti"}),
    ):
        done = await office.owner.client.post(path, json=body, headers={"Idempotency-Key": "cari-batal-01"})
        assert done.status_code == 200, done.text
    rows = {group["kind"]: group["items"] for group in (await answer(office.owner, "melati"))["groups"]}
    assert [rows[kind][0]["archived"] for kind in ("KOPI_ORDER", "CLIENT_PROJECT")] == [True, True]


async def test_letters_nobody_sees_are_not_part_of_the_question(office: Office) -> None:
    for asked in ("\u202amelati putri\u202c", "mel\u00adati pu\u200btri", "melati\tputri"):
        assert (await found(office.owner, asked)).get("KOPI_CUSTOMER") == [office.ids["KOPI_CUSTOMER"]]


async def test_every_word_has_to_be_there_and_marks_are_only_marks(office: Office) -> None:
    http, unit = office.owner.client, office.owner.unit
    exact = await create_task(http, unit, "Diskon 50% untuk teh_tarik")
    await create_task(http, unit, "Diskon 50 persen untuk tehXtarik")
    assert await found(office.owner, "50%") == {"TASK": [exact["id"]]}
    assert await found(office.owner, "teh_tarik") == {"TASK": [exact["id"]]}
    assert await found(office.owner, "tarik   DISKON 50%") == {"TASK": [exact["id"]]}
    assert await found(office.owner, "melati mawar") == {}
    assert await found(office.owner, "' OR 1=1 --") == {}
    assert await found(office.owner, "\\\\") == {}


async def test_five_of_each_the_best_first_and_it_says_when_there_are_more(office: Office) -> None:
    http, unit = office.owner.client, office.owner.unit
    made = [(await create_task(http, unit, f"Rapikan rak {n}"))["id"] for n in range(6)]
    begins = (await create_task(http, unit, "Rak baru"))["id"]
    late = (await create_task(http, unit, "Cat rak"))["id"]
    [group] = (await answer(office.owner, "rak"))["groups"]
    assert (group["kind"], group["more"]) == ("TASK", True)
    # What begins with the words, then the newest.
    assert [row["id"] for row in group["items"]] == [begins, late, made[5], made[4], made[3]]


async def test_telephones_amounts_and_notes_are_not_searched(office: Office) -> None:
    for asked in ("081234567890", "1234567", "85000", "1000000", "rahasia"):
        assert await found(office.owner, asked) == {}, asked
    text = str(await answer(office.owner, "melati"))
    assert "81234567890" not in text
    # As an amount, not as five digits in the middle of a random id.
    assert re.search(r"(?<![0-9a-f])85000(?![0-9a-f])", text) is None


async def test_what_is_put_away_or_not_approved_is_not_offered_as_current(
    office: Office, admin_db: asyncpg.Connection
) -> None:
    await admin_db.execute(
        "UPDATE app.assets SET archived_at = now(), archived_by = $2, archive_reason = 'x' WHERE id = $1",
        uuid.UUID(office.ids["ASSET"]),
        office.owner.user.id,
    )
    await admin_db.execute(
        "UPDATE app.kopi_customers SET status = 'ARCHIVED', archived_at = now(), archived_by = $2 "
        "WHERE id = $1",
        uuid.UUID(office.ids["KOPI_CUSTOMER"]),
        office.owner.user.id,
    )
    unit, person = office.owner.unit, office.owner.user.id
    draft = await insert_document(admin_db, unit, person)
    await insert_version(admin_db, unit, person, draft, title="Melati yang belum disetujui")
    body = await answer(office.owner, "melati")
    rows = {group["kind"]: group["items"] for group in body["groups"]}
    assert "ASSET" not in rows  # the library leaves them out as well
    assert rows["KOPI_CUSTOMER"][0]["archived"] is True
    assert [row["id"] for row in rows["DOCUMENT"]] == [office.ids["DOCUMENT"]]


async def test_what_somebody_looks_for_is_in_no_log(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    logger = CapturingLogger()  # capture_logs() misses a logger that an earlier test has used
    monkeypatch.setattr("app.core.middleware.log", logger)
    assert await found(office.owner, "melati putri") != {}
    assert {call.kwargs["path"] for call in logger.calls} == {SEARCH}
    assert "melati" not in str(logger.calls)


async def test_the_question_has_a_length(office: Office) -> None:
    for asked, code in (("a", "too_short"), ("a" * 101, "too_long"), ("   ", "too_short")):
        response = await office.owner.client.get(SEARCH, params={"q": asked})
        assert field_errors(response) == [("q", code)]


async def test_somebody_without_a_role_finds_nothing(
    office: Office, harness: Harness, seed_user: SeedUser
) -> None:
    user, http = await signed_in(harness, seed_user, "tamu")
    assert await answer(Member(user, http, office.owner.unit), "melati") == {"searched": [], "groups": []}

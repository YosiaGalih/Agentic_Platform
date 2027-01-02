"""The brand voice (docs/phase-8/DESIGN.md section 6): one short text per unit, in versions that stay, written
by who writes the posts and read by who reads them."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import all_audit_text, error_of, field_errors, last_denial
from tests.support.creative import Member, member
from tests.support.stock import stock_events

VOICE = "/api/v1/marketing/brand-voice"
TEXT = "Akrab, tidak memaksa.\nSapa pembaca dengan \u201ckamu\u201d."


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


@pytest.fixture
async def marketer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "iklan", "marketing_operator", "KOPI_RETAIL")


async def read(who: Member, unit: uuid.UUID | None = None) -> httpx.Response:
    return await who.client.get(VOICE, params={"business_unit_id": str(unit or who.unit)})


async def write(who: Member, text: str = TEXT, version: int = 0, **values: Any) -> httpx.Response:
    body = {"business_unit_id": str(who.unit), "text": text, "expected_version": version} | values
    return await who.client.post(VOICE, json=body)


async def test_every_version_stays_and_the_newest_counts(
    owner: Member, marketer: Member, admin_db: asyncpg.Connection
) -> None:
    empty = await read(marketer)
    assert (empty.status_code, empty.json()) == (200, {"current": None, "history": [], "truncated": False})

    first = await write(marketer, f"  {TEXT}\r\nTanpa huruf besar semua.  ")
    assert first.status_code == 201, first.text
    current = first.json()["current"]
    assert (current["version"], current["text"]) == (1, f"{TEXT}\nTanpa huruf besar semua.")
    assert current["written_by"]["id"] == str(marketer.user.id)
    second = await write(owner, "Singkat dan hangat.", 1)
    assert second.status_code == 201, second.text

    seen = (await read(marketer)).json()
    assert [(row["version"], row["text"]) for row in seen["history"]] == [
        (2, "Singkat dan hangat."),
        (1, f"{TEXT}\nTanpa huruf besar semua."),
    ]
    assert seen["current"] == seen["history"][0]
    for version, row in enumerate(reversed(seen["history"]), start=1):
        [(_, _, metadata)] = await stock_events(
            admin_db, "brand_voice", row["id"], "marketing.brand_voice.saved"
        )
        assert metadata == {"version": version}
    assert "Singkat dan hangat" not in await all_audit_text(admin_db)


async def test_a_save_whose_answer_was_lost_may_be_sent_again(owner: Member) -> None:
    """The text is what is in force already: nobody else changed it, and there is no second version."""
    assert (await write(owner)).status_code == 201
    again = await write(owner)
    assert again.status_code == 201, again.text
    assert [row["version"] for row in again.json()["history"]] == [1]


async def test_two_people_cannot_write_over_each_other(owner: Member, marketer: Member) -> None:
    assert (await write(owner)).status_code == 201
    assert error_of(await write(marketer, "Lain.", 0)) == (409, "VERSION_CONFLICT")
    assert error_of(await write(marketer, "Lain.", 2)) == (409, "VERSION_CONFLICT")
    both = await asyncio.gather(write(owner, "Satu.", 1), write(marketer, "Dua.", 1))
    assert sorted(response.status_code for response in both) == [201, 409]
    assert len((await read(owner)).json()["history"]) == 2


async def test_the_same_text_is_no_new_version(owner: Member) -> None:
    assert (await write(owner)).status_code == 201
    same = await write(owner, f"{TEXT}  ", 1)
    assert same.status_code == 201
    assert len(same.json()["history"]) == 1


@pytest.mark.parametrize(
    ("text", "code"),
    [
        (" \n ", "too_short"),
        ("a" * 1501, "too_long"),
        ("Akrab\u200bsekali", "invisible_characters"),
        ("Akrab \u202esekali", "bidi_control_characters"),
    ],
)
async def test_what_a_reader_would_not_see_is_refused(owner: Member, text: str, code: str) -> None:
    response = await write(owner, text)
    assert field_errors(response) == [("text", code)]


@pytest.mark.parametrize("role", ["sales_cs", "viewer_auditor"])
async def test_readers_of_marketing_read_it_and_write_nothing(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    owner: Member,
    admin_db: asyncpg.Connection,
    role: str,
) -> None:
    reader = await member(harness, seed_user, business_units, "pembaca", role, "KOPI_RETAIL")
    assert (await write(owner)).status_code == 201
    assert (await read(reader)).json()["current"]["text"] == TEXT
    assert error_of(await write(reader, "Lain.", 1)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, reader.user.id) == (
        "permission_denied",
        "marketing.brand_voice.save",
        "marketing.edit",
    )


@pytest.mark.parametrize(("role", "unit"), [("finance", "KOPI_RETAIL"), ("stock_operator", "STOCK_VIDEO")])
async def test_others_do_not_read_it(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    owner: Member,
    role: str,
    unit: str,
) -> None:
    other = await member(harness, seed_user, business_units, "lain", role, unit)
    assert error_of(await read(other, owner.unit)) == (403, "PERMISSION_DENIED")
    assert error_of(await write(other, business_unit_id=str(owner.unit))) == (403, "PERMISSION_DENIED")


async def test_only_the_coffee_shop_has_one(owner: Member, business_units: dict[str, uuid.UUID]) -> None:
    stock = business_units["STOCK_VIDEO"]
    assert error_of(await read(owner, stock)) == (409, "NOT_A_KOPI_UNIT")
    assert error_of(await write(owner, business_unit_id=str(stock))) == (409, "NOT_A_KOPI_UNIT")

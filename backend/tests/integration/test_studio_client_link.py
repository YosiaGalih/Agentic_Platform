"""What the Creative Studio knows about a project's client video (docs/phase-4/DESIGN.md section 12;
IMPLEMENTATION_PLAN.md Task 10). The studio asks "Permintaan klien?" before a change request or a reopening
only for a project linked to a client video, and shows the video's revisions against its allowance.
``GET /creative-projects/{id}/client-link`` answers whether the project is linked to every reader of the
project (``creative.read``); the client project, the video and its revisions only to those who also read
client project summaries (``clients.summary.read``) in the unit."""

from __future__ import annotations

import re
import uuid
from typing import Any

import asyncpg
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, last_denial
from tests.support.clients import CLIENT_PROJECTS, create_client, ready_unit
from tests.support.creative import Member, create_project, member
from tests.support.previews import link

VIDEO_CODE = re.compile(r"^PNW-[0-9]{4}-[0-9]{4,6}-V[0-9]{2}$")
UNLINKED = {"linked": False, "client_project_id": None, "video_id": None, "code": None, "revisions": None}


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")


@pytest.fixture
async def sales(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "sales", "sales_cs", "CLIENT_SERVICES")


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES")


@pytest.fixture
async def stock(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """Reads creative work in Client Services (``creative.read``), not its client projects."""
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "CLIENT_SERVICES")


@pytest.fixture
async def retail_creative(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> Member:
    return await member(
        harness, seed_user, business_units, "kreatif-kopi", "creative_operator", "KOPI_RETAIL"
    )


@pytest.fixture
async def client(owner: Member, sales: Member) -> dict[str, Any]:
    await ready_unit(owner)
    return await create_client(sales.client, sales.unit)


def link_path(studio_id: str) -> str:
    return f"/api/v1/creative-projects/{studio_id}/client-link"


async def client_link(who: Member, studio_id: str) -> dict[str, Any]:
    response = await who.client.get(link_path(studio_id))
    assert response.status_code == 200, response.text
    return dict(response.json())


async def test_an_unlinked_studio_project_is_not_linked(creative: Member, owner: Member) -> None:
    studio = await create_project(creative.client, creative.unit)

    assert await client_link(creative, studio["id"]) == UNLINKED
    assert await client_link(owner, studio["id"]) == UNLINKED


async def test_a_linked_project_names_its_video_and_revisions_to_summary_readers(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    studio = await create_project(creative.client, creative.unit)
    project, video_id = await link(harness, sales, owner, creative, client, admin_db, studio["id"])
    detail = await owner.client.get(f"{CLIENT_PROJECTS}/{project['id']}")
    [video] = [v for v in detail.json()["videos"] if v["id"] == str(video_id)]

    for who in (creative, owner):
        answer = await client_link(who, studio["id"])
        assert answer == {
            "linked": True,
            "client_project_id": project["id"],
            "video_id": str(video_id),
            "code": video["code"],
            "revisions": {"allowance": video["revisions"]["allowance"], "used": 0, "internal": 0},
        }
        assert VIDEO_CODE.match(answer["code"])


async def test_a_reader_without_client_summaries_learns_only_that_the_project_is_linked(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    stock: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    studio = await create_project(creative.client, creative.unit)
    await link(harness, sales, owner, creative, client, admin_db, studio["id"])

    assert await client_link(stock, studio["id"]) == {**UNLINKED, "linked": True}


async def test_another_unit_and_a_missing_project_are_the_same_404(
    creative: Member, retail_creative: Member
) -> None:
    studio = await create_project(creative.client, creative.unit)

    other = await retail_creative.client.get(link_path(studio["id"]))
    missing = await creative.client.get(link_path(str(uuid.uuid4())))

    assert error_of(other) == (404, "NOT_FOUND")
    assert error_of(missing) == (404, "NOT_FOUND")


async def test_a_member_without_creative_read_is_refused_and_audited(
    creative: Member, sales: Member, admin_db: asyncpg.Connection
) -> None:
    studio = await create_project(creative.client, creative.unit)

    response = await sales.client.get(link_path(studio["id"]))

    assert error_of(response) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, sales.user.id) == (
        "permission_denied",
        "client.video.studio_link",
        "creative.read",
    )

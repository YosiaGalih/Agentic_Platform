"""A final video as a stock item (docs/phase-7/DESIGN.md sections 5.6 and 13): only a clip made for
marketplaces, never a simulated one, always known as AI, and sold only while its rights are confirmed."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.agents import signed_in
from tests.support.assets import error_of
from tests.support.creative import StoredAsset, member, planned_project
from tests.support.delivery import approve, render_version
from tests.support.media import Factory
from tests.support.stock import ITEMS, create_item, facts_body
from tests.support.video_desk import VideoDesk, open_desk

SEEN = {"watched": True, "nobody_elses": True, "knows_ai": True, "no_writing": True}


@pytest.fixture
async def desk(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> VideoDesk:
    return await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser) -> httpx.AsyncClient:
    _, client = await signed_in(harness, seed_user, "seller", ("stock_operator", "STOCK_VIDEO"))
    return client


async def final_clip(desk: VideoDesk, *, purpose: str = "STOCK") -> tuple[uuid.UUID, uuid.UUID]:
    """``(project, version of the asset)``."""
    made = await desk.finished(purpose=purpose, format="landscape")
    await desk.finalize(made.version_id, **SEEN)
    return made.project_id, await desk.file_final(made.project_id)


async def confirm(desk: VideoDesk, file: uuid.UUID, status: str = "CONFIRMED") -> None:
    await desk.admin.execute(
        "UPDATE app.assets SET rights_status = $2, rights_decided_by = $3, rights_decided_at = now(), "
        "rights_note = 'Buatan sendiri' WHERE current_version_id = $1",
        file,
        status,
        desk.person.user_id,
    )


async def test_a_final_clip_becomes_a_stock_item_that_is_known_as_ai(
    desk: VideoDesk, operator: httpx.AsyncClient
) -> None:
    project, file = await final_clip(desk)

    item = await create_item(operator, file)

    assert (item["origin"], item["project_id"], item["asset_version_id"]) == ("GENERATED", None, str(file))
    assert (item["content"]["ai_generated"], item["content"]["ai_generated_derived"]) == (True, True)
    assert item["rights_blocks"] == ["RIGHTS_NOT_CONFIRMED"]
    [final] = (await desk.show(project)).finals
    assert final.stock_item_id == uuid.UUID(item["id"])

    refused = await operator.patch(f"{ITEMS}/{item['id']}/facts", json=facts_body(item["version"]))
    assert error_of(refused) == (409, "AI_FLAG_DERIVED")

    await confirm(desk, file)
    assert (await operator.get(f"{ITEMS}/{item['id']}")).json()["rights_blocks"] == []
    await confirm(desk, file, "REVOKED")
    assert (await operator.get(f"{ITEMS}/{item['id']}")).json()["rights_blocks"] == ["RIGHTS_NOT_CONFIRMED"]


async def test_opening_the_video_again_leaves_its_item_alone(
    desk: VideoDesk, operator: httpx.AsyncClient
) -> None:
    project, file = await final_clip(desk)
    await confirm(desk, file)
    item = await create_item(operator, file)

    await desk.reopen(project)

    assert (await operator.get(f"{ITEMS}/{item['id']}")).json() == item


async def test_a_video_for_social_media_is_no_stock_item(
    desk: VideoDesk, operator: httpx.AsyncClient
) -> None:
    _, file = await final_clip(desk, purpose="SOCIAL")
    refused = await operator.post(ITEMS, json={"asset_version_id": str(file)})
    assert error_of(refused) == (409, "NOT_FOR_STOCK")


async def test_a_simulated_clip_is_no_stock_item(desk: VideoDesk, operator: httpx.AsyncClient) -> None:
    desk.director.name = "scripted"
    _, file = await final_clip(desk)
    refused = await operator.post(ITEMS, json={"asset_version_id": str(file)})
    assert error_of(refused) == (409, "SIMULATED_ONLY")


type Rendered = Callable[[uuid.UUID], Awaitable[uuid.UUID]]


@pytest.fixture
async def rendered(
    desk: VideoDesk,
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    make_context: Factory,
) -> Rendered:
    """Cut a final into an approved render of Creative Studio; the version of the render."""
    creative = await member(harness, seed_user, business_units, "cutter", "stock_operator", "STOCK_VIDEO")
    owner = await member(harness, seed_user, business_units, "owner", "owner", "STOCK_VIDEO")

    async def render(file: uuid.UUID) -> uuid.UUID:
        asset = await desk.admin.fetchval(
            "UPDATE app.asset_versions SET duration_seconds = 12.5, display_width = 1920, "
            "display_height = 1080 WHERE id = $1 RETURNING asset_id",
            file,
        )
        project, storyboard = await planned_project(creative, owner, StoredAsset(asset, file))
        version = await render_version(make_context, creative, project["id"], storyboard["id"])
        await approve(owner, project["id"], version)
        return version

    return render


@pytest.mark.parametrize(
    ("purpose", "engine", "code"),
    [("SOCIAL", "claude", "NOT_FOR_STOCK"), ("STOCK", "scripted", "SIMULATED_ONLY")],
)
async def test_a_render_is_no_way_around_what_a_final_was_made_for(
    desk: VideoDesk, operator: httpx.AsyncClient, rendered: Rendered, purpose: str, engine: str, code: str
) -> None:
    desk.director.name = engine
    _, file = await final_clip(desk, purpose=purpose)
    await confirm(desk, file)

    refused = await operator.post(ITEMS, json={"asset_version_id": str(await rendered(file))})

    assert error_of(refused) == (409, code)


async def test_an_item_rendered_from_such_a_final_is_not_sold(
    desk: VideoDesk, operator: httpx.AsyncClient, rendered: Rendered
) -> None:
    """One that is in the catalogue already: the gate looks at what is in the render each time."""
    project, file = await final_clip(desk)
    await confirm(desk, file)
    item = await create_item(operator, await rendered(file))
    assert item["rights_blocks"] == []

    async with desk.admin.transaction():
        await desk.admin.execute("SET LOCAL session_replication_role = replica")  # past the guards
        await desk.admin.execute("UPDATE app.video_projects SET purpose = 'SOCIAL' WHERE id = $1", project)

    shown = (await operator.get(f"{ITEMS}/{item['id']}")).json()
    assert shown["rights_blocks"] == ["INPUT_SOURCE_NOT_ALLOWED"]

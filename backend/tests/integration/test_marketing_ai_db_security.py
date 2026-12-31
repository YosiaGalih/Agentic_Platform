"""Database-level defences of what an AI writes for the coffee shop (docs/phase-8/DESIGN.md section 6), as the
real roles.

* The agent worker adds drafts of the Kopi unit under the name of who asked for the run, and nothing more: it
  gives no time, account or file, reads no post, and changes none.
* The API never says that a run wrote a post, and nobody changes later who wrote it.
* A brand voice is added in versions, for the Kopi unit, and never changed.
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import pytest

from tests.integration.test_publications_db_security import change
from tests.integration.test_video_db_security import CheckFailed, Denied, Duplicate
from tests.integration.test_video_finals_db_security import owner, roles  # noqa: F401
from tests.support.campaigns import insert_campaign
from tests.support.marketing import insert_brand_voice, insert_post, insert_run
from tests.support.video import DAY, insert_row

type Roles = dict[str, asyncpg.Connection]


@pytest.fixture
def unit(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["KOPI_RETAIL"]


def drafted(unit: uuid.UUID, person: uuid.UUID, run: uuid.UUID, **values: Any) -> dict[str, Any]:
    """The columns the agent worker writes."""
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "status": "DRAFT",
        "title": "Es kopi susu sore",
        "note": "Saran gambar: gelas berembun di meja kayu",
        "platform_key": "instagram",
        "product_id": None,
        "campaign_id": None,
        "caption": "Sore begini enaknya es kopi susu",
        "hashtags": ["kopi"],
        "visibility": "PUBLIC",
        "created_by": person,
        "updated_by": person,
        "created_at": DAY,
        "updated_at": DAY,
        "created_by_run_id": run,
    } | values


async def test_the_agent_adds_drafts_of_a_run_and_nothing_else(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    agent, admin = roles["agent"], roles["superuser"]
    run = await insert_run(admin, unit, owner)
    campaign = await insert_campaign(admin, unit, owner)
    row = drafted(unit, owner, run, campaign_id=campaign)
    await insert_row(agent, "social_posts", row)
    await insert_row(agent, "social_posts", drafted(unit, owner, run, status="IDEA", platform_key=None))

    for column, value in (("planned_at", DAY), ("account_name", "@lain"), ("copied_from_id", row["id"])):
        with pytest.raises(Denied):
            await insert_row(agent, "social_posts", drafted(unit, owner, run, **{column: value}))
    for statement in (
        "SELECT id FROM app.social_posts",
        "SELECT caption FROM app.social_posts",
        "UPDATE app.social_posts SET title = 'Lain'",
        "DELETE FROM app.social_posts",
        "INSERT INTO app.social_post_assets (post_id) VALUES (gen_random_uuid())",
        "INSERT INTO app.publications (id) VALUES (gen_random_uuid())",
        "SELECT name FROM app.campaigns",
        "SELECT planned_cost FROM app.campaigns",
        "SELECT text FROM app.brand_voices",
    ):
        with pytest.raises(Denied):
            await agent.execute(statement)
    assert await agent.fetchval("SELECT archived_at FROM app.campaigns WHERE id = $1", campaign) is None


async def test_a_draft_names_a_run_of_its_own_unit_and_who_asked_for_it(
    roles: Roles,  # noqa: F811
    business_units: dict[str, uuid.UUID],
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
    admin_db: asyncpg.Connection,
) -> None:
    agent = roles["agent"]
    run = await insert_run(admin_db, unit, owner)
    stock_run = await insert_run(admin_db, business_units["STOCK_VIDEO"], owner)
    other = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES ($1, 'lain@kbt.test', 'Lain', 'ACTIVE', 'https://idp', 'lain', "
        "now(), now())",
        other,
    )
    for wrong in (
        {"created_by_run_id": None},
        {"created_by_run_id": uuid.uuid4()},
        {"created_by": other},
        {"updated_by": other},
        {"business_unit_id": business_units["STOCK_VIDEO"], "created_by_run_id": stock_run},
    ):
        with pytest.raises(Denied):
            await insert_row(agent, "social_posts", drafted(unit, owner, run, **wrong))
    # The key holds the unit for a superuser too.
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await insert_row(admin_db, "social_posts", drafted(unit, owner, stock_run))


async def test_the_api_never_says_a_run_wrote_a_post(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    run = await insert_run(roles["superuser"], unit, owner)
    with pytest.raises(Denied):
        await insert_post(roles["api"], unit, owner, created_by_run_id=run)
    mine = await insert_post(roles["api"], unit, owner)
    written = drafted(unit, owner, run)
    await insert_row(roles["agent"], "social_posts", written)
    for role in ("api", "superuser"):
        with pytest.raises(Denied):
            await change(roles[role], "social_posts", mine, created_by_run_id=run)
        with pytest.raises(Denied):
            await change(roles[role], "social_posts", written["id"], created_by_run_id=None)
    # A person goes on with it as with any other post.
    await change(roles["api"], "social_posts", written["id"], title="Sore di kedai", version=2)


async def test_a_brand_voice_is_added_and_never_changed(
    roles: Roles,  # noqa: F811
    business_units: dict[str, uuid.UUID],
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    api = roles["api"]
    voice = await insert_brand_voice(api, unit, owner)
    await insert_brand_voice(api, unit, owner, version_number=2, text="x" * 1500)
    with pytest.raises(Duplicate):
        await insert_brand_voice(api, unit, owner, version_number=2)
    for wrong in ({"text": "  "}, {"version_number": 0}):
        with pytest.raises(CheckFailed):
            await insert_brand_voice(api, unit, owner, **({"version_number": 3} | wrong))
    with pytest.raises(asyncpg.StringDataRightTruncationError):
        await insert_brand_voice(api, unit, owner, version_number=3, text="x" * 1501)
    for code in ("STOCK_VIDEO", "CLIENT_SERVICES"):
        with pytest.raises(CheckFailed):
            await insert_brand_voice(api, business_units[code], owner)
    for role in ("api", "superuser"):
        with pytest.raises(Denied):
            await change(roles[role], "brand_voices", voice, text="Lain")
        with pytest.raises(Denied):
            await roles[role].execute("DELETE FROM app.brand_voices WHERE id = $1", voice)
    for role in ("agent", "media", "scheduler"):
        with pytest.raises(Denied):
            await roles[role].execute("SELECT id FROM app.brand_voices")


async def test_another_unit_sees_no_brand_voice(
    roles: Roles,  # noqa: F811
    business_units: dict[str, uuid.UUID],
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    api = roles["api"]
    await insert_brand_voice(api, unit, owner)
    stock = "{" + str(business_units["STOCK_VIDEO"]) + "}"
    await api.execute("SELECT set_config('app.business_unit_ids', $1, false)", stock)
    assert await api.fetchval("SELECT count(*) FROM app.brand_voices") == 0
    with pytest.raises(Denied):
        await insert_brand_voice(api, unit, owner, version_number=2)

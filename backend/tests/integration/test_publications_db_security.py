"""Database-level defences of publications (docs/phase-7/DESIGN.md sections 5.8, 8 and 9), as the real roles.

* Only the API writes a publication. What was asked never changes, also not for a superuser, and it moves only
  along the state machine.
* What was approved and where it went stays; the history is only added to.
* A caption draft is asked for by the API and answered by the agent worker.
"""

from __future__ import annotations

import itertools
import uuid
from typing import Any

import asyncpg
import pytest

from tests.integration.test_video_db_security import CheckFailed, Denied, Duplicate, _connected, _undone
from tests.integration.test_video_finals_db_security import owner, ready, roles, unit  # noqa: F401
from tests.support.creative import insert_asset
from tests.support.publishing import insert_caption, insert_publication
from tests.support.video import DAY, insert_project, insert_row, insert_version

STATUSES = ("WAITING", "APPROVED", "DECLINED", "WITHDRAWN", "PUBLISHED", "REMOVED")
MOVES = {
    ("WAITING", "APPROVED"),
    ("WAITING", "DECLINED"),
    ("WAITING", "WITHDRAWN"),
    ("APPROVED", "WITHDRAWN"),
    ("APPROVED", "PUBLISHED"),
    ("PUBLISHED", "PUBLISHED"),  # its address is corrected
    ("PUBLISHED", "REMOVED"),
}
TABLES = ("publications", "publication_transitions", "video_captions")

type Roles = dict[str, asyncpg.Connection]


@pytest.fixture
async def clip(admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID) -> uuid.UUID:  # noqa: F811
    """The version of a clean video of the library."""
    return (await insert_asset(admin_db, unit, owner, rights="CONFIRMED")).version_id


def moved(new: str, person: uuid.UUID) -> dict[str, Any]:
    """The columns that say who approved and where it went, once ``new`` needs them."""
    values: dict[str, Any] = {"status": new}
    if new == "APPROVED":
        values |= {"approved_by": person, "approved_at": DAY, "step_up_at": DAY}
    if new == "PUBLISHED":
        values |= {"published_at": DAY, "post_url": f"https://www.tiktok.com/@kopi/video/{uuid.uuid4().int}"}
    return values


async def change(conn: asyncpg.Connection, table: str, row: uuid.UUID, **values: Any) -> None:
    sets = ", ".join(f"{column} = ${n}" for n, column in enumerate(values, start=2))
    await conn.execute(f"UPDATE app.{table} SET {sets} WHERE id = $1", row, *values.values())


async def test_only_the_api_asks_to_publish(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,  # noqa: F811
    owner: uuid.UUID,  # noqa: F811
    clip: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    for role in ("agent", "media", "scheduler"):
        with pytest.raises(Denied):
            await roles[role].execute("SELECT count(*) FROM app.publications")
    with pytest.raises(Denied):  # it starts at the beginning
        await insert_publication(roles["api"], unit, owner, clip, status="APPROVED")
    publication = await insert_publication(roles["api"], unit, owner, clip)
    with pytest.raises(Duplicate):  # one open request per file, platform and account
        await insert_publication(roles["api"], unit, owner, clip, account_name="@KopiBukaTutup")
    await insert_publication(roles["api"], unit, owner, clip, platform_key="facebook")
    for conn in (roles["api"], admin_db):
        with pytest.raises(Denied):
            await conn.execute("DELETE FROM app.publications WHERE id = $1", publication)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("caption", "Teks lain"),
        ("hashtags", ["lain"]),
        ("account_name", "@akunlain"),
        ("platform_key", "facebook"),
        ("visibility", "PRIVATE"),
        ("ai_label", False),
        ("payload_hash", "e" * 64),
        ("file_sha256", "e" * 64),
    ],
)
async def test_what_was_asked_never_changes(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,  # noqa: F811
    owner: uuid.UUID,  # noqa: F811
    clip: uuid.UUID,
    column: str,
    value: Any,
) -> None:
    publication = await insert_publication(roles["api"], unit, owner, clip)
    for role in ("api", "superuser"):
        with pytest.raises(Denied):
            await change(roles[role], "publications", publication, **{column: value})


async def test_a_publication_moves_only_along_its_state_machine(
    roles: Roles,  # noqa: F811
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,  # noqa: F811
    owner: uuid.UUID,  # noqa: F811
    clip: uuid.UUID,
) -> None:
    for old, new in itertools.product(STATUSES, STATUSES):
        for role in ("api", "superuser"):
            publication = await insert_publication(
                admin_db, unit, owner, clip, status=old, account_name=f"@{old}-{new}-{role}"
            )
            if (old, new) in MOVES:
                await change(roles[role], "publications", publication, **moved(new, owner))
                continue
            with pytest.raises((Denied, CheckFailed)):
                await change(roles[role], "publications", publication, **moved(new, owner))


async def test_who_approved_it_and_where_it_went_stays(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,  # noqa: F811
    owner: uuid.UUID,  # noqa: F811
    clip: uuid.UUID,
) -> None:
    api = roles["api"]
    publication = await insert_publication(api, unit, owner, clip)
    with pytest.raises(CheckFailed):  # approved by nobody
        await change(api, "publications", publication, status="APPROVED")
    await change(api, "publications", publication, **moved("APPROVED", owner))
    with pytest.raises(CheckFailed):  # published nowhere
        await change(api, "publications", publication, status="PUBLISHED")
    with pytest.raises(CheckFailed):
        await change(
            api,
            "publications",
            publication,
            status="PUBLISHED",
            published_at=DAY,
            post_url="http://tiktok.com/1",
        )
    with pytest.raises(Denied):
        await change(
            api, "publications", publication, **moved("PUBLISHED", owner), approved_at=DAY.replace(year=2025)
        )
    await change(api, "publications", publication, **moved("PUBLISHED", owner))
    with pytest.raises(Denied):
        await change(
            api,
            "publications",
            publication,
            status="REMOVED",
            post_url="https://www.tiktok.com/@kopi/video/2",
        )
    moment = moved("PUBLISHED", owner)
    with pytest.raises(Denied):  # when it went online stays, also when its address is corrected
        await change(api, "publications", publication, **moment | {"published_at": DAY.replace(year=2025)})
    await change(api, "publications", publication, **moment)


async def test_the_history_names_an_address_only_where_one_was_recorded(
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,  # noqa: F811
    owner: uuid.UUID,  # noqa: F811
    clip: uuid.UUID,
) -> None:
    publication = await insert_publication(admin_db, unit, owner, clip, status="PUBLISHED")
    step = {
        "business_unit_id": unit,
        "publication_id": publication,
        "actor_id": owner,
        "created_at": DAY,
    }
    for status, address in (("PUBLISHED", None), ("APPROVED", "https://www.tiktok.com/@kopi/video/1")):
        with pytest.raises(CheckFailed):
            await insert_row(
                admin_db,
                "publication_transitions",
                step | {"id": uuid.uuid4(), "to_status": status, "post_url": address},
            )


async def test_only_a_clean_video_of_the_stock_unit_is_published(
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    unit: uuid.UUID,  # noqa: F811
    owner: uuid.UUID,  # noqa: F811
    clip: uuid.UUID,
) -> None:
    picture = await insert_asset(admin_db, unit, owner, kind="IMAGE")
    with pytest.raises(CheckFailed):
        await insert_publication(admin_db, unit, owner, picture.version_id)
    with pytest.raises(CheckFailed):  # another file than the one named
        await insert_publication(admin_db, unit, owner, clip, file_sha256="e" * 64)
    kopi = business_units["KOPI_RETAIL"]
    theirs = await insert_asset(admin_db, kopi, owner)
    with pytest.raises(CheckFailed):
        await insert_publication(admin_db, kopi, owner, theirs.version_id)
    async with _undone(admin_db):
        await admin_db.execute("SET LOCAL session_replication_role = replica")
        await admin_db.execute("UPDATE app.asset_versions SET scan_status = 'SCANNING' WHERE id = $1", clip)
        await admin_db.execute("SET LOCAL session_replication_role = origin")
        with pytest.raises(CheckFailed):
            await insert_publication(admin_db, unit, owner, clip)


async def test_the_history_is_only_added_to(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,  # noqa: F811
    owner: uuid.UUID,  # noqa: F811
    clip: uuid.UUID,
) -> None:
    publication = await insert_publication(roles["api"], unit, owner, clip)
    await roles["api"].execute(
        "INSERT INTO app.publication_transitions (id, business_unit_id, publication_id, to_status, actor_id, "
        "created_at) VALUES (gen_random_uuid(), $1, $2, 'WAITING', $3, now())",
        unit,
        publication,
        owner,
    )
    for role in ("api", "superuser"):
        for statement in (
            "UPDATE app.publication_transitions SET note = 'lain'",
            "DELETE FROM app.publication_transitions",
        ):
            with pytest.raises(Denied):
                await roles[role].execute(statement)


async def test_the_api_asks_for_a_caption_and_the_agent_worker_writes_it(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,  # noqa: F811
    owner: uuid.UUID,  # noqa: F811
    ready: dict[str, uuid.UUID],  # noqa: F811
) -> None:
    done = {"status": "DONE", "caption": "Es kopi susu", "hashtags": ["kopi"], "finished_at": DAY}
    for role in ("agent", "media", "scheduler"):
        with pytest.raises(Denied):
            await insert_caption(roles[role], unit, owner, ready["version"])
    with pytest.raises(Denied):  # the API answers nothing
        await insert_caption(roles["api"], unit, owner, ready["version"], **done)
    caption = await insert_caption(roles["api"], unit, owner, ready["version"])
    with pytest.raises(Duplicate):  # one at a time
        await insert_caption(roles["api"], unit, owner, ready["version"])
    with pytest.raises(Denied):
        await change(roles["api"], "video_captions", caption, **done)
    with pytest.raises(Denied):
        await change(roles["agent"], "video_captions", caption, platform_key="facebook")
    await change(roles["agent"], "video_captions", caption, **done)
    for role in ("agent", "superuser"):
        with pytest.raises(Denied):
            await change(roles[role], "video_captions", caption, caption="Teks lain")
    await insert_caption(roles["api"], unit, owner, ready["version"])  # and another one


async def test_a_caption_belongs_to_a_finished_video(
    roles: Roles,  # noqa: F811
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,  # noqa: F811
    owner: uuid.UUID,  # noqa: F811
) -> None:
    project = await insert_project(admin_db, unit, owner)
    version = await insert_version(admin_db, unit, project, owner, "WRITING")
    with pytest.raises(CheckFailed):
        await insert_caption(roles["api"], unit, owner, version)


@pytest.mark.parametrize("table", TABLES)
async def test_another_unit_sees_none_of_it(
    test_database: Any,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,  # noqa: F811
    owner: uuid.UUID,  # noqa: F811
    clip: uuid.UUID,
    ready: dict[str, uuid.UUID],  # noqa: F811
    table: str,
) -> None:
    publication = await insert_publication(admin_db, unit, owner, clip)
    await admin_db.execute(
        "INSERT INTO app.publication_transitions (id, business_unit_id, publication_id, to_status, actor_id, "
        "created_at) VALUES (gen_random_uuid(), $1, $2, 'WAITING', $3, now())",
        unit,
        publication,
        owner,
    )
    await insert_caption(admin_db, unit, owner, ready["version"])
    count = f"SELECT count(*) FROM app.{table}"
    async with _connected(test_database.app_url, business_units["KOPI_RETAIL"]) as other:
        assert await other.fetchval(count) == 0
    async with _connected(test_database.app_url) as nobody:
        assert await nobody.fetchval(count) == 0
    async with _connected(test_database.app_url, unit) as own:
        assert await own.fetchval(count) == 1

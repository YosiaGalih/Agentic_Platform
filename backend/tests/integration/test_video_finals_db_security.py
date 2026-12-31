"""Database-level defences of final videos (docs/phase-7/DESIGN.md sections 5.6, 8 and 14), as the real roles.

* The API asks for a final, the media worker says how it went, and nobody else has a part in it. A final that
  ended never changes and is never removed.
* A project is final only when a final of it was made, and only the media worker says so.
* A file "from an automatic video" exists only for such a final, once.
* The file of a version may be removed and drawn again. Nothing else of a finished version ever changes.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest

from tests.conftest import TestDatabase
from tests.integration.test_video_db_security import (
    CheckFailed,
    Denied,
    Duplicate,
    ForeignKeyFailed,
    _connected,
    _stills,
    _undone,
)
from tests.support.creative import insert_asset
from tests.support.video import DAY, HASH, insert_final, insert_project, insert_row, insert_version

PROJECT_STATUSES = ("WORKING", "REVIEW", "FINALIZING", "FINAL")
PROJECT_MOVES = {
    "api": {
        ("WORKING", "REVIEW"),
        ("REVIEW", "WORKING"),
        ("REVIEW", "FINALIZING"),
        ("FINAL", "REVIEW"),
    },
    "agent": {("WORKING", "REVIEW")},
    "media": {("WORKING", "REVIEW"), ("FINALIZING", "REVIEW"), ("FINALIZING", "FINAL")},
}
PROJECT_MOVES["superuser"] = PROJECT_MOVES["api"] | PROJECT_MOVES["agent"] | PROJECT_MOVES["media"]


@pytest.fixture
def unit(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["STOCK_VIDEO"]


@pytest.fixture
async def roles(
    test_database: TestDatabase, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> AsyncIterator[dict[str, asyncpg.Connection]]:
    units = tuple(business_units.values())
    async with (
        _connected(test_database.app_url, *units) as api,
        _connected(test_database.agent_worker_url, *units) as agent,
        _connected(test_database.media_url, *units) as media,
        _connected(test_database.scheduler_url, *units) as scheduler,
    ):
        yield {"api": api, "agent": agent, "media": media, "scheduler": scheduler, "superuser": admin_db}


@pytest.fixture
async def owner(admin_db: asyncpg.Connection) -> uuid.UUID:
    user_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES ($1, 'pemilik@kbt.test', 'Pemilik', 'ACTIVE', 'https://idp', $2, "
        "now(), now())",
        user_id,
        str(user_id),
    )
    return user_id


@pytest.fixture
async def ready(admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID) -> dict[str, uuid.UUID]:
    """A project with a finished version that a person wants to be final."""
    project = await insert_project(admin_db, unit, owner, status="FINALIZING")
    version = await insert_version(admin_db, unit, project, owner, "READY")
    return {"project": project, "version": version}


async def _generated_file(
    conn: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID, final: uuid.UUID | None, **values: Any
) -> uuid.UUID:
    """An asset with the file of an automatic video, as the media worker stores it."""
    asset, version = uuid.uuid4(), uuid.uuid4()
    await insert_row(
        conn,
        "assets",
        {
            "id": asset,
            "business_unit_id": unit,
            "kind": "VIDEO",
            "title": "Es kopi",
            "tags": [],
            "status": "READY",
            "source": "AI_GENERATED",
            "rights_status": "UNCONFIRMED",
            "created_by": owner,
            "created_at": DAY,
            "updated_at": DAY,
        },
    )
    row = {
        "id": version,
        "business_unit_id": unit,
        "asset_id": asset,
        "version_number": 1,
        "provenance": "GENERATED",
        "video_final_id": final,
        "sha256": HASH,
        "size_bytes": 10,
        "mime_type": "video/mp4",
        "extension": "mp4",
        "scan_status": "CLEAN",
        "probe": {},
        "storage_key": f"{unit}/{asset}/{version}/video.mp4",
        "created_at": DAY,
        "updated_at": DAY,
        "processed_at": DAY,
    }
    await insert_row(conn, "asset_versions", row | values)
    return version


# ------------------------------------------------------------------ who asks and who answers
async def test_the_api_asks_for_a_final_and_the_media_worker_answers(
    roles: dict[str, asyncpg.Connection], unit: uuid.UUID, owner: uuid.UUID, ready: dict[str, uuid.UUID]
) -> None:
    for role in ("agent", "media", "scheduler"):
        with pytest.raises(Denied):
            await insert_final(roles[role], unit, ready["project"], ready["version"], owner)
    final = await insert_final(roles["api"], unit, ready["project"], ready["version"], owner)
    done = "UPDATE app.video_finals SET status = 'DONE', finished_at = now() WHERE id = $1"
    for role in ("api", "agent", "scheduler"):
        with pytest.raises(Denied):
            await roles[role].execute(done, final)
    await _generated_file(roles["media"], unit, owner, final)
    await roles["media"].execute(done, final)
    for role in ("media", "superuser"):
        with pytest.raises(Denied):  # it ended
            await roles[role].execute(
                "UPDATE app.video_finals SET status = 'FAILED', failure_code = 'LATE_CHANGE' WHERE id = $1",
                final,
            )
        with pytest.raises(Denied):
            await roles[role].execute("DELETE FROM app.video_finals WHERE id = $1", final)


async def test_the_api_claims_nothing_about_how_a_final_went(
    roles: dict[str, asyncpg.Connection], unit: uuid.UUID, owner: uuid.UUID, ready: dict[str, uuid.UUID]
) -> None:
    for claim in (
        {"status": "DONE", "finished_at": DAY},
        {"status": "FAILED", "finished_at": DAY, "failure_code": "FINAL_FAILED"},
    ):
        with pytest.raises(Denied):
            await insert_final(roles["api"], unit, ready["project"], ready["version"], owner, **claim)


async def test_a_final_is_asked_for_with_every_promise(
    admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID, ready: dict[str, uuid.UUID]
) -> None:
    for promise in ("watched", "nobody_elses", "knows_ai"):
        with pytest.raises(CheckFailed):
            await insert_final(admin_db, unit, ready["project"], ready["version"], owner, **{promise: False})


async def test_a_done_final_has_its_file(
    roles: dict[str, asyncpg.Connection], unit: uuid.UUID, owner: uuid.UUID, ready: dict[str, uuid.UUID]
) -> None:
    final = await insert_final(roles["api"], unit, ready["project"], ready["version"], owner)
    with pytest.raises(Denied):
        await roles["media"].execute(
            "UPDATE app.video_finals SET status = 'DONE', finished_at = now() WHERE id = $1", final
        )


async def test_one_final_is_made_at_a_time_of_a_version_of_the_project(
    admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID, ready: dict[str, uuid.UUID]
) -> None:
    other = await insert_version(admin_db, unit, await insert_project(admin_db, unit, owner), owner, "READY")
    with pytest.raises(ForeignKeyFailed):
        await insert_final(admin_db, unit, ready["project"], other, owner)
    await insert_final(admin_db, unit, ready["project"], ready["version"], owner)
    with pytest.raises(Duplicate):
        await insert_final(admin_db, unit, ready["project"], ready["version"], owner)


@pytest.mark.parametrize("status", ["DRAWING", "FAILED", "CANCELLED"])
async def test_only_a_finished_version_becomes_final(
    roles: dict[str, asyncpg.Connection],
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,
    status: str,
) -> None:
    project = await insert_project(admin_db, unit, owner, status="FINALIZING")
    version = await insert_version(admin_db, unit, project, owner, status)
    with pytest.raises(Denied):
        await insert_final(roles["api"], unit, project, version, owner)


async def test_another_unit_sees_no_final(
    test_database: TestDatabase,
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,
    ready: dict[str, uuid.UUID],
) -> None:
    unit = business_units["STOCK_VIDEO"]
    final = await insert_final(admin_db, unit, ready["project"], ready["version"], owner)
    for url in (test_database.app_url, test_database.media_url):
        async with _connected(url, business_units["CLIENT_SERVICES"]) as conn:
            assert await conn.fetchval("SELECT count(*) FROM app.video_finals") == 0
        async with _connected(url, unit) as conn:
            assert await conn.fetchval("SELECT id FROM app.video_finals") == final


# ------------------------------------------------------------------ the project
@pytest.mark.parametrize("role", ["api", "agent", "media", "superuser"])
async def test_a_project_moves_along_its_machine(
    roles: dict[str, asyncpg.Connection],
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,
    role: str,
) -> None:
    conn, made = roles[role], set()
    for old in PROJECT_STATUSES:
        project = await insert_project(admin_db, unit, owner, status=old)
        version = await insert_version(admin_db, unit, project, owner, "READY")
        await insert_final(admin_db, unit, project, version, owner, status="DONE", finished_at=DAY)
        for new in PROJECT_STATUSES:
            if new == old:
                continue
            async with _undone(conn):
                try:
                    await conn.execute(
                        "UPDATE app.video_projects SET status = $2 WHERE id = $1", project, new
                    )
                except Denied:
                    continue
                made.add((old, new))
    assert made == PROJECT_MOVES[role]


async def test_a_project_is_final_when_a_final_of_it_was_made(
    roles: dict[str, asyncpg.Connection], unit: uuid.UUID, owner: uuid.UUID, ready: dict[str, uuid.UUID]
) -> None:
    final = await insert_final(roles["api"], unit, ready["project"], ready["version"], owner)
    become = "UPDATE app.video_projects SET status = 'FINAL' WHERE id = $1"
    with pytest.raises(Denied):
        await roles["media"].execute(become, ready["project"])
    await _generated_file(roles["media"], unit, owner, final)
    await roles["media"].execute(
        "UPDATE app.video_finals SET status = 'DONE', finished_at = now() WHERE id = $1", final
    )
    await roles["media"].execute(become, ready["project"])


# ------------------------------------------------------------------ the file in the library
async def test_only_the_media_worker_stores_the_file_of_a_final(
    roles: dict[str, asyncpg.Connection], unit: uuid.UUID, owner: uuid.UUID, ready: dict[str, uuid.UUID]
) -> None:
    final = await insert_final(roles["api"], unit, ready["project"], ready["version"], owner)
    for role in ("api", "agent", "scheduler"):
        async with _undone(roles[role]):
            with pytest.raises(Denied):
                await _generated_file(roles[role], unit, owner, final)
    await _generated_file(roles["media"], unit, owner, final)
    with pytest.raises(Duplicate):  # one file for a final
        await _generated_file(roles["media"], unit, owner, final)


async def test_a_file_says_where_it_comes_from(
    admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID, ready: dict[str, uuid.UUID]
) -> None:
    final = await insert_final(admin_db, unit, ready["project"], ready["version"], owner)
    with pytest.raises(CheckFailed):  # no final behind it
        await _generated_file(admin_db, unit, owner, None)
    with pytest.raises(CheckFailed):  # an upload names its upload
        await _generated_file(admin_db, unit, owner, final, provenance="UPLOAD")


# ------------------------------------------------------------------ files that are removed and drawn again
async def test_the_file_of_a_version_can_be_removed_and_nothing_else_of_it(
    roles: dict[str, asyncpg.Connection],
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,
) -> None:
    version = await insert_version(
        admin_db, unit, await insert_project(admin_db, unit, owner, status="REVIEW"), owner, "READY"
    )
    await _stills(admin_db, unit, version)
    remove = "UPDATE app.video_versions SET storage_key = NULL, files_removed_at = now(){} WHERE id = $1"
    with pytest.raises(CheckFailed):  # a finished version has a file, or says when it was removed
        await admin_db.execute("UPDATE app.video_versions SET storage_key = NULL WHERE id = $1", version)
    for role in ("api", "agent"):
        with pytest.raises(Denied):
            await roles[role].execute(remove.format(""), version)
    with pytest.raises(Denied):
        await roles["media"].execute(remove.format(", sha256 = repeat('e', 64)"), version)
    await roles["media"].execute(remove.format(""), version)
    for role in ("api", "agent"):
        with pytest.raises(Denied):
            await roles[role].execute("DELETE FROM app.video_stills WHERE version_id = $1", version)
    await roles["media"].execute("DELETE FROM app.video_stills WHERE version_id = $1", version)


async def test_the_file_behind_a_final_is_never_removed(
    roles: dict[str, asyncpg.Connection],
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,
    ready: dict[str, uuid.UUID],
) -> None:
    await insert_final(
        admin_db, unit, ready["project"], ready["version"], owner, status="DONE", finished_at=DAY
    )
    with pytest.raises(Denied):
        await roles["media"].execute(
            "UPDATE app.video_versions SET storage_key = NULL, files_removed_at = now() WHERE id = $1",
            ready["version"],
        )


async def test_a_version_without_its_file_is_drawn_again_by_a_person(
    roles: dict[str, asyncpg.Connection], admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID
) -> None:
    project = await insert_project(admin_db, unit, owner, status="REVIEW")
    version = await insert_version(
        admin_db, unit, project, owner, "READY", storage_key=None, files_removed_at=DAY
    )
    again = "UPDATE app.video_versions SET status = 'DRAWING', finished_at = NULL WHERE id = $1"
    for role in ("agent", "media"):
        with pytest.raises(Denied):
            await roles[role].execute(again, version)
    await roles["api"].execute(again, version)
    # Stopping it takes nothing away: the version is finished as it was.
    async with _undone(roles["api"]):
        await roles["api"].execute(
            "UPDATE app.video_versions SET status = 'READY', finished_at = now() WHERE id = $1", version
        )
    await roles["media"].execute(
        "UPDATE app.video_versions SET status = 'READY', finished_at = now(), storage_key = 'videos/v.mp4', "
        "files_removed_at = NULL WHERE id = $1",
        version,
    )
    with pytest.raises(Denied):  # the file is there
        await roles["api"].execute(again, version)


async def test_a_version_being_drawn_first_is_not_finished_by_the_api(
    roles: dict[str, asyncpg.Connection], admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID
) -> None:
    version = await insert_version(
        admin_db, unit, await insert_project(admin_db, unit, owner), owner, "DRAWING"
    )
    with pytest.raises((Denied, CheckFailed)):
        await roles["api"].execute(
            "UPDATE app.video_versions SET status = 'READY', finished_at = now() WHERE id = $1", version
        )


# ------------------------------------------------------------------ music
async def test_music_of_a_final_is_a_file_of_the_same_unit(
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,
    ready: dict[str, uuid.UUID],
) -> None:
    unit = business_units["STOCK_VIDEO"]
    foreign = await insert_asset(admin_db, business_units["CLIENT_SERVICES"], owner, kind="AUDIO")
    with pytest.raises(ForeignKeyFailed):
        await insert_final(
            admin_db, unit, ready["project"], ready["version"], owner, music_version_id=foreign.version_id
        )

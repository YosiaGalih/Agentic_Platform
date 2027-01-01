"""Database-level defences of the content calendar (docs/phase-8/DESIGN.md sections 4, 5 and 8), as the real
roles.

* A post belongs to the Stock Video or the Kopi unit and is never removed.
* While a publication of it waits, is approved or went online, its content is frozen for every role; only the
  planned time may still move, until it is online.
* A publication of Kopi names its post and carries the promise about people; its files are one video or up to
  ten photos, each photo as the copy without metadata; they never change.
* The API asks for a copy of a photo, only the media worker says how it went.
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import pytest

from tests.integration.test_publications_db_security import change, moved
from tests.integration.test_video_db_security import (
    CheckFailed,
    Denied,
    Duplicate,
    ForeignKeyFailed,
    _connected,
)
from tests.integration.test_video_finals_db_security import owner, roles  # noqa: F401
from tests.support.creative import insert_asset
from tests.support.marketing import insert_copy, insert_post, insert_post_asset, insert_publication_file
from tests.support.publishing import insert_publication
from tests.support.video import DAY

FROZEN = ("WAITING", "APPROVED", "PUBLISHED", "REMOVED")
ENDED = ("DECLINED", "WITHDRAWN")
TABLES = ("social_posts", "social_post_assets", "photo_copies", "publication_files")

type Roles = dict[str, asyncpg.Connection]


@pytest.fixture
def unit(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["KOPI_RETAIL"]


@pytest.fixture
async def photo(admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID) -> uuid.UUID:  # noqa: F811
    return (await insert_asset(admin_db, unit, owner, kind="IMAGE", rights="CONFIRMED")).version_id


async def requested(
    conn: asyncpg.Connection, unit: uuid.UUID, person: uuid.UUID, file: uuid.UUID, **values: Any
) -> uuid.UUID:
    row = {"platform_key": "instagram", "people_confirmed": True} | values
    return await insert_publication(conn, unit, person, file, **row)


# ---------------------------------------------------------------------- posts
async def test_only_the_api_plans_posts_and_only_where_there_is_marketing(
    roles: Roles,  # noqa: F811
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,  # noqa: F811
    admin_db: asyncpg.Connection,
) -> None:
    for role in ("agent", "media", "scheduler"):
        for table in ("social_posts", "social_post_assets", "publication_files"):
            with pytest.raises(Denied):
                await roles[role].execute(f"SELECT * FROM app.{table}")
    for code in ("STOCK_VIDEO", "KOPI_RETAIL"):
        post = await insert_post(roles["api"], business_units[code], owner)
        for conn in (roles["api"], admin_db):
            with pytest.raises(Denied):
                await conn.execute("DELETE FROM app.social_posts WHERE id = $1", post)
    with pytest.raises(CheckFailed):
        await insert_post(roles["api"], business_units["CLIENT_SERVICES"], owner)


@pytest.mark.parametrize("status", FROZEN)
async def test_a_post_is_frozen_while_its_publication_lives(
    roles: Roles,  # noqa: F811
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
    photo: uuid.UUID,
    status: str,
) -> None:
    post = await insert_post(admin_db, unit, owner)
    await insert_post_asset(admin_db, unit, post, photo)
    await requested(admin_db, unit, owner, photo, status=status, social_post_id=post)
    other = (await insert_asset(admin_db, unit, owner, kind="IMAGE", rights="CONFIRMED")).version_id
    for role in ("api", "superuser"):
        for column, value in (
            ("caption", "Teks lain"),
            ("title", "Lain"),
            ("account_name", "@lain"),
            ("platform_key", "tiktok"),
            ("hashtags", ["lain"]),
            ("visibility", "PRIVATE"),
            ("discarded_at", DAY),
        ):
            with pytest.raises(Denied):
                await change(roles[role], "social_posts", post, **{column: value})
        with pytest.raises(Denied):
            await insert_post_asset(roles[role], unit, post, other, position=2)
        with pytest.raises(Denied):
            await roles[role].execute("DELETE FROM app.social_post_assets WHERE post_id = $1", post)
    # The approval does not cover the time.
    if status in ("WAITING", "APPROVED"):
        await change(roles["api"], "social_posts", post, planned_at=None, version=2)
    else:
        with pytest.raises(Denied):
            await change(roles["api"], "social_posts", post, planned_at=None)


@pytest.mark.parametrize("status", ENDED)
async def test_a_refused_post_is_a_draft_again(
    roles: Roles,  # noqa: F811
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
    photo: uuid.UUID,
    status: str,
) -> None:
    post = await insert_post(admin_db, unit, owner)
    await insert_post_asset(admin_db, unit, post, photo)
    await requested(admin_db, unit, owner, photo, status=status, social_post_id=post)
    await change(roles["api"], "social_posts", post, caption="Teks lain", version=2)
    await roles["api"].execute("DELETE FROM app.social_post_assets WHERE post_id = $1", post)
    await requested(roles["api"], unit, owner, photo, social_post_id=post)


async def test_what_a_post_is_never_changes(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,  # noqa: F811
) -> None:
    post = await insert_post(roles["api"], unit, owner)
    for column, value in (
        ("business_unit_id", business_units["STOCK_VIDEO"]),
        ("created_at", None),
        ("status", "IDEA"),
    ):
        with pytest.raises((Denied, CheckFailed)):
            await change(roles["superuser"], "social_posts", post, **{column: value})
    idea = await insert_post(roles["api"], unit, owner, status="IDEA", caption="", platform_key=None)
    await change(roles["api"], "social_posts", idea, status="DRAFT")


# ---------------------------------------------------------------------- publications of a post
async def test_kopi_publishes_only_from_a_post_and_with_the_promise(
    roles: Roles,  # noqa: F811
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,  # noqa: F811
    photo: uuid.UUID,
) -> None:
    api = roles["api"]
    post = await insert_post(api, unit, owner)
    video = (await insert_asset(admin_db, unit, owner, rights="CONFIRMED")).version_id
    with pytest.raises(CheckFailed):  # without its post
        await requested(api, unit, owner, video)
    with pytest.raises(CheckFailed):  # without the promise
        await requested(api, unit, owner, photo, social_post_id=post, people_confirmed=False)
    stock = business_units["STOCK_VIDEO"]
    picture = (await insert_asset(admin_db, stock, owner, kind="IMAGE", rights="CONFIRMED")).version_id
    with pytest.raises(CheckFailed):  # a photo has no page of its own to be asked from
        await requested(api, stock, owner, picture)
    with pytest.raises(ForeignKeyFailed):  # another unit's post
        await requested(api, stock, owner, picture, social_post_id=post)
    idea = await insert_post(api, unit, owner, status="IDEA", caption="")
    gone = await insert_post(api, unit, owner, discarded_at=DAY)
    for draft in (idea, gone):
        with pytest.raises(CheckFailed):
            await requested(api, unit, owner, photo, social_post_id=draft)

    first = await requested(api, unit, owner, photo, social_post_id=post)
    with pytest.raises(Duplicate):  # one post, one publication that lives
        await requested(api, unit, owner, video, social_post_id=post)
    # The same photo may be planned twice for one account.
    second = await insert_post(api, unit, owner, title="Sore")
    await requested(api, unit, owner, photo, social_post_id=second)
    for column, value in (
        ("social_post_id", second),
        ("people_confirmed", False),
        ("prices", '[{"code": "X"}]'),
    ):
        with pytest.raises(Denied):
            await change(roles["superuser"], "publications", first, **{column: value})


async def test_the_files_of_a_publication_stay(
    roles: Roles,  # noqa: F811
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
    photo: uuid.UUID,
) -> None:
    api = roles["api"]
    post = await insert_post(api, unit, owner)
    publication = await requested(api, unit, owner, photo, social_post_id=post)
    copy = await insert_copy(admin_db, unit, photo)
    with pytest.raises(CheckFailed):  # a photo goes out as its copy
        await insert_publication_file(api, unit, publication, photo)
    with pytest.raises(CheckFailed):  # with the digest of that copy
        await insert_publication_file(api, unit, publication, photo, copy=copy, copy_sha256="e" * 64)
    await insert_publication_file(api, unit, publication, photo, copy=copy)
    video = (await insert_asset(admin_db, unit, owner, rights="CONFIRMED")).version_id
    with pytest.raises(CheckFailed):  # a video goes alone
        await insert_publication_file(api, unit, publication, video, position=2)
    second = (await insert_asset(admin_db, unit, owner, kind="IMAGE", rights="CONFIRMED")).version_id
    waiting = await insert_copy(admin_db, unit, second, "QUEUED")
    with pytest.raises((CheckFailed, asyncpg.CheckViolationError)):  # not made yet
        await insert_publication_file(api, unit, publication, second, 2, copy=waiting)
    for role in ("api", "superuser"):
        with pytest.raises(Denied):
            await roles[role].execute("UPDATE app.publication_files SET position = 5")
        with pytest.raises(Denied):
            await roles[role].execute("DELETE FROM app.publication_files")
    await change(api, "publications", publication, **moved("APPROVED", owner))
    ready = await insert_copy(
        admin_db,
        unit,
        (third := (await insert_asset(admin_db, unit, owner, kind="IMAGE", rights="CONFIRMED")).version_id),
    )
    with pytest.raises(Denied):  # nothing is added to what was approved
        await insert_publication_file(api, unit, publication, third, 2, copy=ready)


# ---------------------------------------------------------------------- copies of photos
async def test_only_the_media_worker_says_how_a_copy_went(
    roles: Roles,  # noqa: F811
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
    photo: uuid.UUID,
) -> None:
    api, media = roles["api"], roles["media"]
    made = {
        "status": "READY",
        "storage_key": "photo-copies/x.jpg",
        "sha256": "a" * 64,
        "size_bytes": 10,
        "width": 1080,
        "height": 1080,
    }
    with pytest.raises(Denied):  # it starts at the beginning
        await insert_copy(api, unit, photo)
    copy = await insert_copy(api, unit, photo, "QUEUED")
    with pytest.raises(Duplicate):  # one live copy of a file
        await insert_copy(api, unit, photo, "QUEUED")
    with pytest.raises(Denied):
        await change(api, "photo_copies", copy, **made)
    await change(media, "photo_copies", copy, **made)
    with pytest.raises(Denied):
        await change(media, "photo_copies", copy, sha256="b" * 64)
    video = (await insert_asset(admin_db, unit, owner)).version_id
    with pytest.raises(CheckFailed):  # a copy is of the kind its file is
        await insert_copy(api, unit, video, "QUEUED", kind="PHOTO")
    film = await insert_copy(api, unit, video, "QUEUED")
    with pytest.raises(asyncpg.CheckViolationError):
        await change(media, "photo_copies", film, **made | {"storage_key": "x", "width": 3841})
    await change(media, "photo_copies", film, **made | {"storage_key": "x", "width": 3840})


async def test_a_video_of_a_post_goes_out_as_its_copy_and_one_of_the_stock_unit_as_it_is(
    roles: Roles,  # noqa: F811
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    api = roles["api"]
    video = (await insert_asset(admin_db, unit, owner, rights="CONFIRMED")).version_id
    copy = await insert_copy(admin_db, unit, video)
    post = await insert_post(api, unit, owner)
    publication = await requested(api, unit, owner, video, social_post_id=post)
    with pytest.raises(CheckFailed):
        await insert_publication_file(api, unit, publication, video)
    with pytest.raises(CheckFailed):  # first and alone
        await insert_publication_file(api, unit, publication, video, 2, copy=copy)
    await insert_publication_file(api, unit, publication, video, copy=copy)
    photo = (await insert_asset(admin_db, unit, owner, kind="IMAGE", rights="CONFIRMED")).version_id
    with pytest.raises(CheckFailed):
        await insert_publication_file(
            api, unit, publication, photo, 2, copy=await insert_copy(admin_db, unit, photo)
        )

    stock = business_units["STOCK_VIDEO"]
    clip = (await insert_asset(admin_db, stock, owner, rights="CONFIRMED")).version_id
    alone = await insert_publication(admin_db, stock, owner, clip, with_file=False)
    with pytest.raises(CheckFailed):
        await insert_publication_file(
            admin_db, stock, alone, clip, copy=await insert_copy(admin_db, stock, clip)
        )
    await insert_publication_file(admin_db, stock, alone, clip)


async def test_the_tables_keep_units_apart(
    test_database: Any,
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
    photo: uuid.UUID,
) -> None:
    post = await insert_post(admin_db, unit, owner)
    await insert_post_asset(admin_db, unit, post, photo)
    publication = await requested(admin_db, unit, owner, photo, social_post_id=post)
    await insert_publication_file(
        admin_db, unit, publication, photo, copy=await insert_copy(admin_db, unit, photo)
    )
    async with _connected(test_database.app_url, business_units["STOCK_VIDEO"]) as elsewhere:
        for table in TABLES:
            assert await elsewhere.fetchval(f"SELECT count(*) FROM app.{table}") == 0, table
        with pytest.raises(Denied):
            await insert_post(elsewhere, unit, owner)
    async with _connected(test_database.app_url, unit) as here:
        for table in TABLES:
            assert await here.fetchval(f"SELECT count(*) FROM app.{table}") == 1, table

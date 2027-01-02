"""Publishing a post of the calendar (docs/phase-8/DESIGN.md sections 4 and 5): photos of the Kopi unit,
prices of its price list, and the same approval by another person as every other publication."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.integration.test_publications import (
    PUBLICATIONS,
    act,
    approve,
    asked,
    blocks_of,
    decide_rights,
    events,
    newer_file,
    told,
)
from tests.support.assets import all_audit_text, error_of, field_errors, last_denial, signed_query
from tests.support.creative import Member, StoredAsset, insert_asset, member
from tests.support.kopi import PRODUCTS, create_product, publish_price
from tests.support.marketing import (
    insert_copy,
    insert_post,
    insert_post_asset,
    insert_publication_file,
)
from tests.support.publishing import insert_publication
from tests.support.video import DAY

ADDRESS = "https://www.instagram.com/p/DAbc123_x/"


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


@pytest.fixture
async def admin(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "admin", "administrator", "KOPI_RETAIL")


@pytest.fixture
async def marketer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "iklan", "marketing_operator", "KOPI_RETAIL")


async def photo(
    conn: asyncpg.Connection, who: Member, *, copy: str | None = "READY", **values: Any
) -> StoredAsset:
    values = {"title": "Foto es kopi", "rights": "CONFIRMED", "duration": None} | values
    stored = await insert_asset(conn, who.unit, who.user.id, kind="IMAGE", **values)
    if copy is not None:
        await insert_copy(conn, who.unit, stored.version_id, copy)
    return stored


async def draft(conn: asyncpg.Connection, who: Member, *files: StoredAsset, **values: Any) -> str:
    post = await insert_post(conn, who.unit, who.user.id, **values)
    for position, file in enumerate(files, start=1):
        await insert_post_asset(conn, who.unit, post, file.version_id, position)
    return str(post)


async def send(who: Member, post: str, key: str | None = None, **sent: Any) -> httpx.Response:
    return await who.client.post(
        f"/api/v1/marketing/posts/{post}/request",
        json={"expected_version": 1, "people_confirmed": True} | sent,
        headers={"Idempotency-Key": key or f"post-{uuid.uuid4().hex}"},
    )


async def sent(who: Member, post: str) -> dict[str, Any]:
    response = await send(who, post)
    assert response.status_code == 201, response.text
    made: dict[str, Any] = response.json()
    return made


async def file_url(
    who: Member, publication: dict[str, Any], purpose: str = "DOWNLOAD", position: int = 1
) -> httpx.Response:
    return await who.client.post(
        f"{PUBLICATIONS}/{publication['id']}/file-url", json={"purpose": purpose, "position": position}
    )


async def copy_key(conn: asyncpg.Connection, file: StoredAsset) -> str:
    key = await conn.fetchval(
        "SELECT storage_key FROM app.photo_copies WHERE asset_version_id = $1", file.version_id
    )
    assert isinstance(key, str)
    return key


# ---------------------------------------------------------------------- the whole way
async def test_two_photos_of_the_kopi_unit_go_online(
    marketer: Member, admin: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    first, second = await photo(admin_db, marketer), await photo(admin_db, marketer, source="AI_GENERATED")
    post = await draft(admin_db, marketer, first, second)

    response = await send(marketer, post, key="post-0001")

    assert response.status_code == 201, response.text
    made = response.json()
    assert (made["status"], made["platform"], made["social_post_id"]) == ("WAITING", "instagram", post)
    assert (made["title"], made["people_confirmed"]) == ("Es kopi susu pagi", True)
    assert [(file["position"], file["kind"], file["asset_id"], file["blocks"]) for file in made["files"]] == [
        (1, "PHOTO", str(first.id), []),
        (2, "PHOTO", str(second.id), []),
    ]
    assert (made["files"][0]["width"], made["files"][0]["height"]) == (1080, 1350)
    assert made["ai_label"] is True  # one of them is enough
    assert (made["blocks"], made["prices"]) == ([], [])
    [(action, actor, recorded)] = await events(admin_db, made["id"])
    assert (action, actor, recorded["social_post_id"]) == ("publication.requested", marketer.user.id, post)
    assert (await told(admin_db))[admin.user.id] == ["Publikasi menunggu persetujuan: Es kopi susu pagi"]
    assert owner.user.id in await told(admin_db)

    replay = await send(marketer, post, key="post-0001")
    assert (replay.status_code, replay.json()["id"]) == (201, made["id"])
    assert replay.headers["Idempotent-Replayed"] == "true"
    reused = await send(marketer, await draft(admin_db, marketer, first), key="post-0001")
    assert error_of(reused) == (409, "IDEMPOTENCY_KEY_REUSED")

    assert error_of(await file_url(marketer, made)) == (409, "NOT_APPROVED")
    assert (await file_url(admin, made, "PLAY", 2)).status_code == 200  # before deciding
    assert error_of(await approve(marketer, made)) == (403, "PERMISSION_DENIED")
    done = await approve(admin, made)
    assert (done.status_code, done.json()["status"]) == (200, "APPROVED")

    for position, file in enumerate((first, second), start=1):
        given = await file_url(marketer, made, position=position)
        assert given.status_code == 200, given.text
        # The copy, never the photo somebody uploaded: that one says where and with what it was taken.
        assert await copy_key(admin_db, file) in given.json()["url"]
        query = signed_query(given.json()["url"])
        assert query["response-content-type"] == "image/jpeg"
        assert given.json()["filename"].endswith(f"_{position}.jpg")
        assert given.json()["filename"] in query["response-content-disposition"]
    assert error_of(await file_url(marketer, made, position=3)) == (404, "NOT_FOUND")
    issued = [data for action, _, data in await events(admin_db, made["id"]) if "file_url" in action]
    assert [(data["purpose"], data["position"]) for data in issued] == [
        ("PLAY", 2),
        ("DOWNLOAD", 1),
        ("DOWNLOAD", 2),
    ]

    online = (await act(marketer, made, "record", outcome="PUBLISHED", post_url=ADDRESS)).json()
    assert (online["status"], online["post_url"], online["needs_takedown"]) == ("PUBLISHED", ADDRESS, False)
    assert "Es kopi susu pagi ini" not in await all_audit_text(admin_db)


async def test_a_video_goes_online_as_its_copy(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    operator = await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")
    boss = await member(harness, seed_user, business_units, "admin2", "administrator", "STOCK_VIDEO")
    clip = await insert_asset(admin_db, operator.unit, operator.user.id, rights="CONFIRMED")
    post = await draft(admin_db, operator, clip, platform_key="tiktok")
    assert blocks_of(await send(operator, post)) == ["COPY_NOT_READY"]
    await insert_copy(admin_db, operator.unit, clip.version_id)
    made = await sent(operator, post)
    assert [(file["kind"], file["width"]) for file in made["files"]] == [("VIDEO", 1080)]
    assert (await approve(boss, made)).status_code == 200
    given = await file_url(operator, made)
    assert await copy_key(admin_db, clip) in given.json()["url"]
    assert given.json()["filename"].endswith(".mp4")
    # The way without a post is the one it was: the clip itself.
    direct = await asked(operator, clip, platform="instagram", account_name="@lain")
    assert (direct["social_post_id"], direct["people_confirmed"], direct["title"]) == (
        None,
        False,
        "Klip kedai",
    )
    assert [file["asset_id"] for file in direct["files"]] == [str(clip.id)]


async def test_a_video_sent_before_videos_had_copies(
    marketer: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    """It may still carry the place: it is not handed out any more, and what is online is not taken down."""
    clip = await insert_asset(admin_db, marketer.unit, marketer.user.id, rights="CONFIRMED")
    post = await draft(admin_db, marketer, clip, platform_key="instagram")
    publication = await insert_publication(
        admin_db,
        marketer.unit,
        marketer.user.id,
        clip.version_id,
        with_file=False,
        social_post_id=uuid.UUID(post),
        platform_key="instagram",
        people_confirmed=True,
        status="APPROVED",
    )
    async with admin_db.transaction():
        await admin_db.execute(
            "ALTER TABLE app.publication_files DISABLE TRIGGER trg_publication_files_guard"
        )
        await insert_publication_file(admin_db, marketer.unit, publication, clip.version_id)
        await admin_db.execute("ALTER TABLE app.publication_files ENABLE TRIGGER trg_publication_files_guard")
    old = {"id": str(publication)}
    shown = (await marketer.client.get(f"{PUBLICATIONS}/{publication}")).json()
    assert shown["files"][0]["blocks"] == ["COPY_NOT_READY"]
    assert blocks_of(await file_url(marketer, old)) == ["COPY_NOT_READY"]
    # Watching hands the file to the browser as well.
    assert blocks_of(await file_url(marketer, old, "PLAY")) == ["COPY_NOT_READY"]

    online = (await act(marketer, shown, "record", outcome="PUBLISHED", post_url=ADDRESS)).json()
    assert (online["status"], online["needs_takedown"]) == ("PUBLISHED", False)
    assert blocks_of(await file_url(marketer, old)) == ["COPY_NOT_READY"]
    plan = (await marketer.client.get(f"/api/v1/marketing/posts/{post}")).json()
    assert [(file["copy_status"], file["blocks"]) for file in plan["files"]] == [(None, [])]


# ---------------------------------------------------------------------- what is refused
async def test_what_a_post_still_lacks_is_named(marketer: Member, admin_db: asyncpg.Connection) -> None:
    empty = await draft(
        admin_db, marketer, platform_key=None, account_name=None, planned_at=None, caption="", hashtags=[]
    )
    assert field_errors(await send(marketer, empty)) == [
        ("platform", "EMPTY"),
        ("account_name", "EMPTY"),
        ("planned_at", "EMPTY"),
        ("caption", "EMPTY"),
        ("files", "EMPTY"),
    ]
    ready = await draft(admin_db, marketer, await photo(admin_db, marketer))
    unpromised = await send(marketer, ready, people_confirmed=False)
    assert field_errors(unpromised) == [("people_confirmed", "MUST_BE_CONFIRMED")]
    assert error_of(await send(marketer, ready, expected_version=2)) == (409, "VERSION_CONFLICT")
    idea = await draft(
        admin_db,
        marketer,
        status="IDEA",
        platform_key=None,
        account_name=None,
        planned_at=None,
        caption="",
        hashtags=[],
    )
    assert error_of(await send(marketer, idea)) == (409, "POST_IS_AN_IDEA")
    gone = await draft(admin_db, marketer, discarded_at=DAY)
    assert error_of(await send(marketer, gone)) == (409, "POST_DISCARDED")
    assert error_of(await send(marketer, str(uuid.uuid4()))) == (404, "NOT_FOUND")


async def test_a_post_is_sent_once_at_a_time(
    marketer: Member, admin: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    post = await draft(admin_db, marketer, await photo(admin_db, marketer))
    answers = await asyncio.gather(*(send(who, post) for who in (marketer, admin, owner)))
    assert sorted(answer.status_code for answer in answers) == [201, 409, 409]
    assert {answer.json().get("code") for answer in answers} == {None, "POST_ALREADY_REQUESTED"}
    [made] = [answer.json() for answer in answers if answer.status_code == 201]
    assert (await act(owner, made, "decline", reason="Fotonya gelap")).status_code == 200
    again = await sent(marketer, post)
    assert again["id"] != made["id"]
    assert (await act(marketer, again, "withdraw")).status_code == 200
    assert (await send(marketer, post)).status_code == 201


async def test_a_photo_without_its_copy_waits(marketer: Member, admin_db: asyncpg.Connection) -> None:
    ready = await photo(admin_db, marketer)
    for state in ("QUEUED", "FAILED", None):
        waiting = await photo(admin_db, marketer, copy=state)
        assert blocks_of(await send(marketer, await draft(admin_db, marketer, ready, waiting))) == [
            "COPY_NOT_READY"
        ]


async def test_why_a_copy_was_not_made_is_said(marketer: Member, admin_db: asyncpg.Connection) -> None:
    clip = await insert_asset(admin_db, marketer.unit, marketer.user.id, rights="CONFIRMED")
    post = await draft(admin_db, marketer, clip)

    async def copies() -> list[tuple[str | None, str | None]]:
        shown = (await marketer.client.get(f"/api/v1/marketing/posts/{post}")).json()
        return [(file["copy_status"], file["copy_error"]) for file in shown["files"]]

    assert await copies() == [(None, None)]
    await insert_copy(admin_db, marketer.unit, clip.version_id, "FAILED", error_code="VIDEO_PLACE_LEFT")
    assert await copies() == [("FAILED", "VIDEO_PLACE_LEFT")]
    later = DAY + timedelta(minutes=5)
    await insert_copy(admin_db, marketer.unit, clip.version_id, "QUEUED", created_at=later)
    assert await copies() == [("QUEUED", None)]


async def test_the_reasons_of_every_photo_count(
    marketer: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    good, bare = await photo(admin_db, marketer), await photo(admin_db, marketer, rights="UNCONFIRMED")
    away = await photo(admin_db, marketer, archived=True)
    post = await draft(admin_db, marketer, good, bare, away)
    assert blocks_of(await send(marketer, post)) == ["ASSET_ARCHIVED", "RIGHTS_NOT_CONFIRMED"]

    other = await photo(admin_db, marketer)
    made = await sent(marketer, await draft(admin_db, marketer, good, other))
    assert (await approve(admin, made)).status_code == 200
    await decide_rights(admin_db, other, admin, "REVOKED")
    # The first is fine, but they go online together.
    assert blocks_of(await file_url(marketer, made, position=1)) == ["RIGHTS_NOT_CONFIRMED"]
    shown = (await marketer.client.get(f"{PUBLICATIONS}/{made['id']}")).json()
    assert [file["blocks"] for file in shown["files"]] == [[], ["RIGHTS_NOT_CONFIRMED"]]
    late = await act(marketer, made, "record", outcome="PUBLISHED", post_url=ADDRESS)
    assert late.json()["needs_takedown"] is True


async def test_the_photo_is_the_one_that_was_chosen(marketer: Member, admin_db: asyncpg.Connection) -> None:
    chosen = await photo(admin_db, marketer)
    post = await draft(admin_db, marketer, chosen)
    await newer_file(admin_db, chosen)
    assert error_of(await send(marketer, post)) == (409, "FILE_CHANGED")


# ---------------------------------------------------------------------- prices
async def test_the_price_in_the_text_is_the_one_of_the_price_list(
    owner: Member, marketer: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    product = await create_product(owner.client, owner.unit, "KOPI_SUSU")
    await publish_price(owner.client, product["id"], "18000")
    shot = await photo(admin_db, marketer)
    text = "Es kopi susu cuma {{harga:KOPI_SUSU}}!"
    post = await draft(admin_db, marketer, shot, caption=text)

    made = await sent(marketer, post)
    assert made["caption"] == "Es kopi susu cuma Rp 18.000!"
    assert made["prices"] == [{"code": "KOPI_SUSU", "amount": "18000"}]

    await publish_price(owner.client, product["id"], "20000")
    assert blocks_of(await approve(admin, made)) == ["PRICE_CHANGED"]
    shown = (await marketer.client.get(f"{PUBLICATIONS}/{made['id']}")).json()
    assert (shown["blocks"], shown["files"][0]["blocks"]) == (["PRICE_CHANGED"], [])
    await act(marketer, made, "withdraw")

    second = await sent(marketer, post)
    assert second["caption"] == "Es kopi susu cuma Rp 20.000!"
    assert (await approve(admin, second)).status_code == 200
    await publish_price(owner.client, product["id"], "21000")
    assert blocks_of(await file_url(marketer, second)) == ["PRICE_CHANGED"]
    # It was uploaded a minute before: the price is history then, and nothing has to be taken down.
    online = await act(marketer, second, "record", outcome="PUBLISHED", post_url=ADDRESS)
    assert (online.json()["blocks"], online.json()["needs_takedown"]) == ([], False)
    assert (await file_url(marketer, second)).status_code == 200


async def test_a_post_that_was_sent_shows_the_text_that_was_sent(
    owner: Member, marketer: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    """Never today's price beside "approved" or "online": nobody approved that text."""
    product = await create_product(owner.client, owner.unit, "KOPI_SUSU")
    await publish_price(owner.client, product["id"], "18000")
    shot = await photo(admin_db, marketer)
    post = await draft(admin_db, marketer, shot, caption="Cuma {{harga:KOPI_SUSU}}!", hashtags=[])
    made = await sent(marketer, post)

    async def shown() -> tuple[Any, ...]:
        page = (await marketer.client.get(f"/api/v1/marketing/posts/{post}")).json()
        return page["text"], page["text_problem"], page["prices"]

    as_sent = ("Cuma Rp 18.000!", None, [{"code": "KOPI_SUSU", "amount": "18000"}])
    await publish_price(owner.client, product["id"], "20000")
    assert await shown() == as_sent
    await act(marketer, made, "withdraw")
    assert (await shown())[0] == "Cuma Rp 20.000!"  # a draft again

    second = await sent(marketer, post)
    await approve(admin, second)
    await act(marketer, second, "record", outcome="PUBLISHED", post_url=ADDRESS)
    await owner.client.patch(
        f"{PRODUCTS}/{product['id']}", json={"expected_version": 1, "status": "ARCHIVED"}
    )
    assert (await shown())[:2] == ("Cuma Rp 20.000!", None)


async def test_the_calendar_says_what_must_not_go_online_or_stay_there(
    owner: Member, marketer: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    product = await create_product(owner.client, owner.unit, "KOPI_SUSU")
    await publish_price(owner.client, product["id"], "18000")
    shot, other = await photo(admin_db, marketer), await photo(admin_db, marketer)
    priced = await draft(admin_db, marketer, other, caption="Cuma {{harga:KOPI_SUSU}}!")
    online = await draft(admin_db, marketer, shot)
    unsent = await draft(admin_db, marketer, shot)
    assert (await approve(admin, await sent(marketer, priced))).status_code == 200
    made = await sent(marketer, online)
    await approve(admin, made)
    await act(marketer, made, "record", outcome="PUBLISHED", post_url=ADDRESS)

    async def marks() -> dict[str, tuple[bool, bool]]:
        day = DAY.date().isoformat()
        week = await marketer.client.get("/api/v1/marketing/calendar", params={"from": day, "to": day})
        listed = await marketer.client.get("/api/v1/marketing/posts")
        found = [
            {row["id"]: (row["blocked"], row["needs_takedown"]) for row in answer.json()["items"]}
            for answer in (week, listed)
        ]
        assert found[0] == found[1]
        return found[0]

    assert await marks() == {priced: (False, False), online: (False, False), unsent: (False, False)}
    await publish_price(owner.client, product["id"], "20000")
    await decide_rights(admin_db, shot, admin, "REVOKED")
    assert await marks() == {priced: (True, False), online: (False, True), unsent: (False, False)}


async def test_an_approver_hears_that_any_of_the_photos_went_out_before(
    marketer: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    first, second, third = [await photo(admin_db, marketer) for _ in range(3)]
    made = await sent(marketer, await draft(admin_db, marketer, first, second))
    assert made["published_before"] is False
    # Not online yet, but on its way to the same account.
    twin = await sent(marketer, await draft(admin_db, marketer, third, second, account_name="kopibukatutup"))
    assert twin["published_before"] is True
    elsewhere = await sent(marketer, await draft(admin_db, marketer, second, account_name="@lain"))
    assert elsewhere["published_before"] is False
    await act(marketer, twin, "withdraw")
    assert (await marketer.client.get(f"{PUBLICATIONS}/{made['id']}")).json()["published_before"] is False


async def test_a_price_nobody_set_is_not_guessed(
    owner: Member, marketer: Member, admin_db: asyncpg.Connection
) -> None:
    shot = await photo(admin_db, marketer)
    unpriced = await create_product(owner.client, owner.unit, "KOPI_BARU")
    for text in ("Cuma {{harga:KOPI_BARU}}", "Cuma {{harga:TIDAK_ADA}}"):
        refused = await send(marketer, await draft(admin_db, marketer, shot, caption=text))
        assert field_errors(refused) == [("caption", "PRICE_UNKNOWN")]
    await publish_price(owner.client, unpriced["id"], "15000")
    post = await draft(admin_db, marketer, shot, caption="Cuma {{harga:KOPI_BARU}}")
    made = await sent(marketer, post)
    archived = await owner.client.patch(
        f"{PRODUCTS}/{unpriced['id']}", json={"expected_version": 1, "status": "ARCHIVED"}
    )
    assert archived.status_code == 200, archived.text
    shown = (await marketer.client.get(f"{PUBLICATIONS}/{made['id']}")).json()
    assert shown["blocks"] == ["PRICE_CHANGED"]
    wrong = await send(marketer, await draft(admin_db, marketer, shot, caption="{{harga:kopi}}"))
    assert field_errors(wrong) == [("caption", "PLACEHOLDER_INVALID")]
    # The price makes the text longer than the placeholder did.
    short = await create_product(owner.client, owner.unit, "AB")
    await publish_price(owner.client, short["id"], "10000000")
    full = await draft(admin_db, marketer, shot, caption="a" * 2188 + "{{harga:AB}}", hashtags=[])
    assert field_errors(await send(marketer, full)) == [("caption", "TOO_LONG")]


# ---------------------------------------------------------------------- who
async def test_another_unit_s_post_is_no_post(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    marketer: Member,
    owner: Member,
    admin: Member,
    admin_db: asyncpg.Connection,
) -> None:
    operator = await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")
    clip = await insert_asset(admin_db, operator.unit, operator.user.id, rights="CONFIRMED")
    theirs = await asked(operator, clip)
    their_post = await draft(admin_db, operator, clip, platform_key="tiktok")
    ours = await sent(marketer, await draft(admin_db, marketer, await photo(admin_db, marketer)))
    our_post = await draft(admin_db, marketer, await photo(admin_db, marketer))
    for who, publication, post in ((marketer, theirs, their_post), (operator, ours, our_post)):
        for answer in (
            await who.client.get(f"{PUBLICATIONS}/{publication['id']}"),
            await act(who, publication, "withdraw"),
            await file_url(who, publication, "PLAY"),
            await send(who, post),
        ):
            assert error_of(answer) == (404, "NOT_FOUND")
        assert publication["id"] not in str((await who.client.get(PUBLICATIONS)).json())
    # A marketing operator of the Stock unit is nobody there: that unit has its own permissions.
    stranger = await member(harness, seed_user, business_units, "iklan2", "marketing_operator", "STOCK_VIDEO")
    assert (await stranger.client.get(PUBLICATIONS)).json()["items"] == []
    assert error_of(await send(stranger, their_post)) == (404, "NOT_FOUND")
    client_side = await member(
        harness, seed_user, business_units, "klien", "marketing_operator", "CLIENT_SERVICES"
    )
    assert error_of(await send(client_side, our_post)) == (404, "NOT_FOUND")

    both = (await owner.client.get(PUBLICATIONS)).json()["items"]
    assert {row["id"] for row in both} == {theirs["id"], ours["id"]}
    one = (await owner.client.get(PUBLICATIONS, params={"business_unit_id": str(marketer.unit)})).json()
    assert [row["id"] for row in one["items"]] == [ours["id"]]
    elsewhere = await marketer.client.get(PUBLICATIONS, params={"business_unit_id": str(operator.unit)})
    assert error_of(elsewhere) == (403, "SCOPE_DENIED")


async def test_reading_the_calendar_is_not_sending_a_post(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    marketer: Member,
    admin_db: asyncpg.Connection,
) -> None:
    post = await draft(admin_db, marketer, await photo(admin_db, marketer))
    made = await sent(marketer, await draft(admin_db, marketer, await photo(admin_db, marketer)))
    for name, role in (("kasir", "sales_cs"), ("auditor", "viewer_auditor")):
        reader = await member(harness, seed_user, business_units, name, role, "KOPI_RETAIL")
        assert (await reader.client.get(f"{PUBLICATIONS}/{made['id']}")).status_code == 200
        refused = await send(reader, post)
        assert error_of(refused) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, reader.user.id) == (
            "permission_denied",
            "marketing.post.request",
            "marketing.edit",
        )
        for purpose in ("PLAY", "DOWNLOAD"):
            assert error_of(await file_url(reader, made, purpose)) == (403, "PERMISSION_DENIED")
        assert error_of(await act(reader, made, "withdraw")) == (403, "PERMISSION_DENIED")
    accountant = await member(harness, seed_user, business_units, "keuangan", "finance", "KOPI_RETAIL")
    assert error_of(await accountant.client.get(f"{PUBLICATIONS}/{made['id']}")) == (403, "PERMISSION_DENIED")
    assert error_of(await send(accountant, post)) == (403, "PERMISSION_DENIED")


async def test_nobody_but_the_owner_approves_their_own_post(
    admin: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    mine = await sent(admin, await draft(admin_db, admin, await photo(admin_db, admin)))
    assert error_of(await approve(admin, mine)) == (409, "SELF_APPROVAL")
    assert (await approve(owner, mine)).status_code == 200


async def test_an_asset_shows_every_post_it_is_in(
    marketer: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    first, second = await photo(admin_db, marketer), await photo(admin_db, marketer)
    made = await sent(marketer, await draft(admin_db, marketer, first, second))
    listed = (await marketer.client.get(PUBLICATIONS, params={"asset_id": str(second.id)})).json()
    assert [row["id"] for row in listed["items"]] == [made["id"]]
    assert listed["items"][0]["title"] == "Es kopi susu pagi"

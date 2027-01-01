"""The content calendar (docs/phase-8/DESIGN.md section 4): writing a post, choosing its files, what is frozen
once it was sent, and who sees which unit's plan."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.integration.test_post_publications import ADDRESS, draft, photo, send, sent
from tests.integration.test_publications import act, approve, newer_file
from tests.support.assets import all_audit_text, error_of, field_errors, last_denial
from tests.support.creative import Member, insert_asset, member
from tests.support.kopi import create_product, publish_price
from tests.support.marketing import insert_post
from tests.support.stock import stock_events

POSTS = "/api/v1/marketing/posts"
CALENDAR = "/api/v1/marketing/calendar"


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


@pytest.fixture
async def admin(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "admin", "administrator", "KOPI_RETAIL")


@pytest.fixture
async def marketer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "iklan", "marketing_operator", "KOPI_RETAIL")


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


async def create(who: Member, **values: Any) -> httpx.Response:
    body = {"business_unit_id": str(who.unit), "title": "Promo Jumat"} | values
    return await who.client.post(POSTS, json=body)


async def created(who: Member, **values: Any) -> dict[str, Any]:
    response = await create(who, **values)
    assert response.status_code == 201, response.text
    made: dict[str, Any] = response.json()
    return made


async def change(who: Member, post: dict[str, Any], **values: Any) -> httpx.Response:
    return await who.client.patch(
        f"{POSTS}/{post['id']}", json={"expected_version": post["version"]} | values
    )


async def move(who: Member, post: dict[str, Any], step: str, **values: Any) -> httpx.Response:
    return await who.client.post(
        f"{POSTS}/{post['id']}/{step}", json={"expected_version": post["version"]} | values
    )


async def get(who: Member, post: str) -> dict[str, Any]:
    response = await who.client.get(f"{POSTS}/{post}")
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


async def listed(who: Member, **params: Any) -> list[str]:
    response = await who.client.get(POSTS, params=params)
    assert response.status_code == 200, response.text
    return [row["id"] for row in response.json()["items"]]


async def written(conn: asyncpg.Connection, post: str) -> list[Any]:
    return await stock_events(conn, "social_post", post, "marketing.post.created", "marketing.post.updated")


async def copies(conn: asyncpg.Connection) -> int:
    count = await conn.fetchval("SELECT count(*) FROM app.media_jobs WHERE kind = 'COPY_PHOTO'")
    assert isinstance(count, int)
    return count


# ---------------------------------------------------------------------- writing
async def test_an_idea_becomes_a_draft_with_photos_a_product_and_a_time(
    owner: Member, marketer: Member, admin_db: asyncpg.Connection
) -> None:
    product = await create_product(owner.client, owner.unit, "KOPI_SUSU")
    await publish_price(owner.client, product["id"], "18000")
    idea = await created(marketer, status="IDEA", note="Tunjukkan esnya mencair")
    assert (idea["state"], idea["title"], idea["note"]) == ("IDEA", "Promo Jumat", "Tunjukkan esnya mencair")
    assert (idea["platform"], idea["planned_at"], idea["files"], idea["version"]) == (None, None, [], 1)

    first, second = await photo(admin_db, marketer, copy=None), await photo(admin_db, marketer, copy=None)
    done = await change(
        marketer,
        idea,
        status="DRAFT",
        platform="instagram",
        account_name=" @kopibukatutup ",
        planned_at="2027-03-05T09:00:00+07:00",
        product_id=product["id"],
        caption="Kopi susu {{harga:KOPI_SUSU}} ☕\r\nHari ini saja",
        hashtags=["#kopi", "Kopi", "esKopi"],
        asset_ids=[str(second.id), str(first.id)],
    )

    assert done.status_code == 200, done.text
    post = done.json()
    assert (post["state"], post["platform"], post["account_name"]) == ("DRAFT", "instagram", "@kopibukatutup")
    assert datetime.fromisoformat(post["planned_at"]) == datetime.fromisoformat("2027-03-05T02:00:00+00:00")
    assert post["product"] == {"id": product["id"], "code": "KOPI_SUSU", "name": product["name"]}
    assert post["hashtags"] == ["kopi", "esKopi"]
    assert [(file["position"], file["asset_id"], file["kind"]) for file in post["files"]] == [
        (1, str(second.id), "PHOTO"),
        (2, str(first.id), "PHOTO"),
    ]
    assert {(file["copy_status"], tuple(file["blocks"])) for file in post["files"]} == {
        ("QUEUED", ("COPY_NOT_READY",))
    }
    assert await copies(admin_db) == 2
    assert post["text"] == "Kopi susu Rp 18.000 ☕\nHari ini saja\n\n#kopi #esKopi"
    assert (post["text_problem"], post["prices"]) == (None, [{"code": "KOPI_SUSU", "amount": "18000"}])
    assert (post["version"], post["publications"]) == (2, [])
    assert await get(marketer, post["id"]) == post

    [(made, _, _), (edited, who, data)] = await written(admin_db, post["id"])
    assert (made, edited, who) == ("marketing.post.created", "marketing.post.updated", marketer.user.id)
    assert data["changed"] == [
        "account_name",
        "asset_ids",
        "caption",
        "hashtags",
        "planned_at",
        "platform",
        "product_id",
        "status",
    ]
    everything = await all_audit_text(admin_db)
    assert "Hari ini saja" not in everything
    assert "@kopibukatutup" not in everything


async def test_the_files_are_one_video_or_up_to_ten_photos(
    marketer: Member, operator: Member, admin_db: asyncpg.Connection
) -> None:
    shot, clip = (
        await photo(admin_db, marketer),
        await insert_asset(admin_db, marketer.unit, marketer.user.id),
    )
    sound = await insert_asset(admin_db, marketer.unit, marketer.user.id, kind="AUDIO")
    away = await photo(admin_db, marketer, archived=True)
    theirs = await insert_asset(admin_db, operator.unit, operator.user.id)
    post = await created(marketer)
    for chosen, code in (
        ([clip.id, shot.id], "MIXED"),
        ([clip.id, clip.id], "DUPLICATE"),
        ([sound.id], "NOT_USABLE"),
        ([away.id], "NOT_USABLE"),
        ([theirs.id], "NOT_FOUND"),  # another unit's file is no file
        ([uuid.uuid4()], "NOT_FOUND"),
    ):
        refused = await change(marketer, post, asset_ids=[str(id_) for id_ in chosen])
        assert field_errors(refused) == [("asset_ids", code)], code
    eleven = [str((await photo(admin_db, marketer)).id) for _ in range(11)]
    assert (await change(marketer, post, asset_ids=eleven)).status_code == 400
    ten = (await change(marketer, post, asset_ids=eleven[:10])).json()
    assert [file["asset_id"] for file in ten["files"]] == eleven[:10]
    one = (await change(marketer, ten, asset_ids=[str(clip.id)])).json()
    assert [(file["kind"], file["copy_status"]) for file in one["files"]] == [("VIDEO", "QUEUED")]
    assert (await change(marketer, one, asset_ids=[])).json()["files"] == []


async def test_choosing_a_photo_again_takes_its_newest_file_and_a_new_copy(
    marketer: Member, admin_db: asyncpg.Connection
) -> None:
    failed, newer = await photo(admin_db, marketer, copy="FAILED"), await photo(admin_db, marketer)
    post = await created(marketer, asset_ids=[str(failed.id), str(newer.id)])
    assert [file["copy_status"] for file in post["files"]] == ["QUEUED", "READY"]
    assert await copies(admin_db) == 1
    fresh = await newer_file(admin_db, newer)
    shown = await get(marketer, post["id"])
    assert [file["outdated"] for file in shown["files"]] == [False, True]
    again = (await change(marketer, post, asset_ids=[str(failed.id), str(newer.id)])).json()
    assert [(file["asset_version_id"], file["outdated"]) for file in again["files"]] == [
        (str(failed.version_id), False),
        (str(fresh.version_id), False),
    ]
    assert await copies(admin_db) == 2
    same = await change(marketer, again, asset_ids=[str(failed.id), str(newer.id)])
    assert (same.json()["version"], await copies(admin_db)) == (again["version"], 2)


async def test_what_the_fields_refuse(owner: Member, marketer: Member, operator: Member) -> None:
    post = await created(marketer)
    for values, code in (
        ({"title": "  "}, ("title", "EMPTY")),
        ({"title": "Promo \u202eJumat"}, ("title", "INVISIBLE_CHARACTER")),
        ({"account_name": "a\nb"}, ("account_name", "INVISIBLE_CHARACTER")),
        ({"hashtags": ["dua kata"]}, ("hashtags", "HASHTAG_INVALID")),
        ({"caption": "a" * 2195, "hashtags": ["kopi"]}, ("caption", "TOO_LONG")),
        ({"product_id": str(uuid.uuid4())}, ("product_id", "NOT_FOUND")),
        ({"planned_at": "2019-01-01T00:00:00Z"}, ("planned_at", "OUT_OF_RANGE")),
        ({"planned_at": "2099-01-01T00:00:00Z"}, ("planned_at", "OUT_OF_RANGE")),
    ):
        assert field_errors(await change(marketer, post, **values)) == [code]
    assert (await change(marketer, post, planned_at="2027-03-05T09:00:00")).status_code == 400  # which zone?
    assert (await change(marketer, post)).status_code == 400
    assert (await change(marketer, post, caption=None)).status_code == 400
    # A product belongs to the Kopi unit; a video post cannot name one.
    product = await create_product(owner.client, owner.unit, "KOPI_SUSU")
    assert field_errors(await create(operator, product_id=product["id"])) == [("product_id", "NOT_FOUND")]
    assert (await get(marketer, post["id"]))["version"] == 1


async def test_a_text_with_a_wrong_price_can_be_saved_and_says_so(marketer: Member) -> None:
    post = await created(marketer, caption="Cuma {{harga:TIDAK_ADA}}")
    assert (post["text"], post["text_problem"]) == (None, "PRICE_UNKNOWN")
    assert post["prices"] == [{"code": "TIDAK_ADA", "amount": None}]
    half = (await change(marketer, post, caption="Cuma {{harga")).json()
    assert (half["text"], half["text_problem"], half["prices"]) == (None, "PLACEHOLDER_INVALID", [])


async def test_two_people_never_overwrite_each_other(marketer: Member, admin: Member) -> None:
    post = await created(marketer)
    answers = await asyncio.gather(
        change(marketer, post, caption="Punya saya"), change(admin, post, caption="Punya admin")
    )
    assert sorted(answer.status_code for answer in answers) == [200, 409]
    late = next(answer for answer in answers if answer.status_code == 409)
    assert error_of(late) == (409, "VERSION_CONFLICT")
    draft_again = await change(marketer, await get(marketer, post["id"]), status="IDEA")
    assert error_of(draft_again) == (409, "POST_IS_A_DRAFT")


# ---------------------------------------------------------------------- once it was sent
async def test_a_sent_post_is_frozen_until_it_comes_back(
    marketer: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    id_ = await draft(admin_db, marketer, await photo(admin_db, marketer))
    made = await sent(marketer, id_)
    post = await get(marketer, id_)
    assert (post["state"], post["publications"][0]["id"]) == ("WAITING", made["id"])
    assert error_of(await change(marketer, post, caption="Lain")) == (409, "POST_IS_FROZEN")
    assert error_of(await change(marketer, post, planned_at=None)) == (409, "POST_IS_FROZEN")
    assert error_of(await move(marketer, post, "discard")) == (409, "POST_IS_FROZEN")
    moved = await change(
        marketer, post, planned_at="2027-04-01T08:00:00+07:00"
    )  # the approval covers no time
    assert (moved.status_code, moved.json()["version"]) == (200, post["version"] + 1)

    assert (await act(admin, made, "decline", reason="Fotonya gelap")).status_code == 200
    back = await get(marketer, id_)
    assert back["state"] == "DRAFT"
    assert [(row["status"], row["note"]) for row in back["publications"]] == [("DECLINED", "Fotonya gelap")]
    changed = await change(marketer, back, caption="Lebih terang")
    assert changed.status_code == 200, changed.text

    again = (await send(marketer, id_, expected_version=changed.json()["version"])).json()
    assert (await approve(admin, again)).status_code == 200
    assert (await get(marketer, id_))["state"] == "APPROVED"
    assert (await act(marketer, again, "record", outcome="PUBLISHED", post_url=ADDRESS)).status_code == 200
    online = await get(marketer, id_)
    assert (online["state"], online["missed"]) == ("PUBLISHED", False)
    assert [row["status"] for row in online["publications"]] == ["PUBLISHED", "DECLINED"]
    assert online["publications"][0]["post_url"] == ADDRESS
    late = await change(marketer, online, planned_at="2027-05-01T08:00:00+07:00")
    assert error_of(late) == (409, "POST_IS_FROZEN")


async def test_a_change_and_a_request_at_the_same_moment(
    marketer: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    for _ in range(4):
        id_ = await draft(admin_db, marketer, await photo(admin_db, marketer))
        post = await get(marketer, id_)
        request, edit = await asyncio.gather(send(marketer, id_), change(admin, post, caption="Lain"))
        assert sorted((request.status_code, edit.status_code)) in ([200, 409], [201, 409])
        now = await get(marketer, id_)
        assert now["caption"] == ("Lain" if edit.status_code == 200 else "Es kopi susu pagi ini ☕")
        if request.status_code == 201:
            assert request.json()["caption"] == "Es kopi susu pagi ini ☕"


# ---------------------------------------------------------------------- copying and discarding
async def test_a_copy_for_another_platform_is_its_own_post(
    marketer: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    shot = await photo(admin_db, marketer)
    id_ = await draft(admin_db, marketer, shot, note="Pagi hari", planned_at=datetime(2027, 3, 5, tzinfo=UTC))
    await sent(marketer, id_)
    original = await get(marketer, id_)
    response = await marketer.client.post(
        f"{POSTS}/{id_}/copy", json={"platform": "tiktok", "account_name": "@kopibukatutup.id"}
    )
    assert response.status_code == 201, response.text
    copy = response.json()
    assert (copy["state"], copy["platform"], copy["account_name"]) == ("DRAFT", "tiktok", "@kopibukatutup.id")
    assert (copy["copied_from_id"], copy["version"], copy["publications"]) == (id_, 1, [])
    for name in ("title", "note", "caption", "hashtags", "planned_at", "visibility"):
        assert copy[name] == original[name]
    assert [file["asset_id"] for file in copy["files"]] == [str(shot.id)]
    [(action, _, data)] = await written(admin_db, copy["id"])
    assert (action, data["copied_from_id"]) == ("marketing.post.created", id_)
    # A photo that was put away meanwhile stays behind.
    await admin_db.execute("UPDATE app.assets SET archived_at = now() WHERE id = $1", shot.id)
    bare = await marketer.client.post(f"{POSTS}/{id_}/copy", json={"platform": "facebook"})
    assert (bare.json()["files"], bare.json()["account_name"]) == ([], None)
    # A time that went by is no plan: the copy would be missed from its first moment.
    old = await draft(admin_db, marketer, planned_at=datetime(2026, 1, 5, tzinfo=UTC))
    again = await marketer.client.post(f"{POSTS}/{old}/copy", json={"platform": "facebook"})
    assert (again.json()["planned_at"], again.json()["missed"]) == (None, False)


async def test_what_nobody_would_type_is_refused_and_not_an_error(marketer: Member) -> None:
    post = await created(marketer)
    assert field_errors(await change(marketer, post, asset_ids=None)) == [("asset_ids", "null_not_allowed")]
    for day in ("0001-01-01", "9999-12-31"):
        far = await marketer.client.get(CALENDAR, params={"from": day, "to": day})
        assert field_errors(far) == [("from", "OUT_OF_RANGE")]


async def test_a_post_is_put_away_and_brought_back(marketer: Member) -> None:
    post = await created(marketer, planned_at="2027-03-05T09:00:00+07:00")
    gone = (await move(marketer, post, "discard")).json()
    assert (gone["state"], gone["missed"]) == ("DISCARDED", False)
    assert error_of(await change(marketer, gone, caption="Lain")) == (409, "POST_DISCARDED")
    assert error_of(await move(marketer, gone, "discard")) == (409, "POST_DISCARDED")
    assert await listed(marketer) == []
    assert await listed(marketer, view="DISCARDED") == [post["id"]]
    back = (await move(marketer, gone, "restore")).json()
    assert (back["state"], await listed(marketer)) == ("DRAFT", [post["id"]])
    assert error_of(await move(marketer, back, "restore")) == (409, "POST_NOT_DISCARDED")
    assert error_of(await move(marketer, post, "discard")) == (409, "VERSION_CONFLICT")


# ---------------------------------------------------------------------- the calendar
async def test_a_week_shows_what_is_planned_in_it(
    harness: Harness, marketer: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    async def planned(at: str, **values: Any) -> str:
        return str(
            await insert_post(
                admin_db, marketer.unit, marketer.user.id, planned_at=datetime.fromisoformat(at), **values
            )
        )

    before = await planned("2027-02-28T23:59:59+07:00")
    late = await planned("2027-03-07T23:59:59+07:00", title="Minggu malam")
    early = await planned("2027-03-01T00:00:00+07:00", title="Senin dini hari")
    after = await planned("2027-03-08T00:00:00+07:00")
    await planned("2027-03-03T10:00:00+07:00", discarded_at=datetime.fromisoformat("2027-03-01T00:00:00Z"))
    week = {"from": "2027-03-01", "to": "2027-03-07"}
    shown = (await marketer.client.get(CALENDAR, params=week)).json()
    assert [(row["id"], row["title"]) for row in shown["items"]] == [
        (early, "Senin dini hari"),
        (late, "Minggu malam"),
    ]
    assert (shown["truncated"], shown["missed"], shown["undated"]) == (False, 0, 0)
    assert {before, after}.isdisjoint(row["id"] for row in shown["items"])
    for wrong in (
        {"from": "2027-03-07", "to": "2027-03-01"},
        {"from": "2027-03-01", "to": "2027-04-12"},
        {"from": "2027-03-01"},
    ):
        assert (await marketer.client.get(CALENDAR, params=wrong)).status_code == 400
    six_weeks = {"from": "2027-03-01", "to": "2027-04-11"}
    assert (await marketer.client.get(CALENDAR, params=six_weeks)).status_code == 200


async def test_what_should_be_online_and_is_not_is_missed(
    harness: Harness, marketer: Member, admin: Member, admin_db: asyncpg.Connection
) -> None:
    now = harness.clock.now()
    yesterday, tomorrow = now - timedelta(days=1), now + timedelta(days=1)
    shot = await photo(admin_db, marketer)
    forgotten = await draft(admin_db, marketer, planned_at=yesterday)
    idea = await draft(admin_db, marketer, planned_at=yesterday - timedelta(hours=1), status="IDEA")
    waiting = await draft(admin_db, marketer, shot, planned_at=yesterday + timedelta(hours=1))
    await sent(marketer, waiting)
    online = await draft(admin_db, marketer, shot, planned_at=yesterday)
    publication = await sent(marketer, online)
    await approve(admin, publication)
    await act(marketer, publication, "record", outcome="PUBLISHED", post_url=ADDRESS)
    await draft(admin_db, marketer, planned_at=yesterday, discarded_at=now)
    ahead = await draft(admin_db, marketer, planned_at=tomorrow)
    undated = await draft(admin_db, marketer, planned_at=None)

    # The longest forgotten first.
    assert await listed(marketer, view="MISSED") == [idea, forgotten, waiting]
    assert await listed(marketer, view="UNDATED") == [undated]
    assert await listed(marketer, view="IDEAS") == [idea]
    assert set(await listed(marketer)) == {forgotten, idea, waiting, online, ahead, undated}
    assert await listed(marketer, view="WAITING") == [waiting]
    assert await listed(marketer, view="ONLINE") == [online]
    day = yesterday.date().isoformat()
    shown = (await marketer.client.get(CALENDAR, params={"from": day, "to": day})).json()
    assert (shown["missed"], shown["undated"]) == (3, 1)
    assert (await get(marketer, forgotten))["missed"] is True
    assert (await get(marketer, online))["missed"] is False
    assert (await get(marketer, ahead))["missed"] is False


async def test_the_list_goes_on_page_by_page(marketer: Member, admin_db: asyncpg.Connection) -> None:
    made = [await draft(admin_db, marketer, title=f"Kiriman {number}") for number in range(5)]
    for view in ("OPEN", "UNDATED", "MISSED"):
        await admin_db.execute(
            "UPDATE app.social_posts SET planned_at = $1",
            None if view == "UNDATED" else datetime.fromisoformat("2025-01-01T00:00:00Z"),
        )
        found: list[str] = []
        cursor = None
        while True:
            params = {"view": view, "limit": 2} | ({} if cursor is None else {"cursor": cursor})
            page = (await marketer.client.get(POSTS, params=params)).json()
            found += [row["id"] for row in page["items"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert sorted(found) == sorted(made), view
    assert (await marketer.client.get(POSTS, params={"cursor": "salah"})).status_code == 400


# ---------------------------------------------------------------------- who
async def test_each_unit_plans_for_itself(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    owner: Member,
    marketer: Member,
    operator: Member,
) -> None:
    ours, theirs = await created(marketer), await created(operator, platform="tiktok")
    stranger = await member(harness, seed_user, business_units, "iklan2", "marketing_operator", "STOCK_VIDEO")
    for who, post in ((marketer, theirs), (operator, ours), (stranger, theirs), (stranger, ours)):
        for answer in (
            await who.client.get(f"{POSTS}/{post['id']}"),
            await change(who, post, caption="Lain"),
            await move(who, post, "discard"),
            await move(who, post, "restore"),
            await who.client.post(f"{POSTS}/{post['id']}/copy", json={"platform": "tiktok"}),
        ):
            assert error_of(answer) == (404, "NOT_FOUND")
    assert await listed(marketer) == [ours["id"]]
    assert await listed(operator) == [theirs["id"]]
    assert await listed(stranger) == []
    assert set(await listed(owner)) == {ours["id"], theirs["id"]}
    assert await listed(owner, business_unit_id=str(operator.unit)) == [theirs["id"]]
    other = {"business_unit_id": str(operator.unit)}
    assert error_of(await marketer.client.get(POSTS, params=other)) == (403, "SCOPE_DENIED")
    week = {"from": "2027-03-01", "to": "2027-03-07"}
    assert error_of(await marketer.client.get(CALENDAR, params=week | other)) == (403, "SCOPE_DENIED")
    # Writing into a unit one may not write in.
    assert error_of(await create(marketer, business_unit_id=str(operator.unit)))[0] == 403
    assert error_of(await create(stranger))[0] == 403
    clients = str(business_units["CLIENT_SERVICES"])
    assert error_of(await create(owner, business_unit_id=clients))[0] in (403, 404)
    assert error_of(await create(owner, business_unit_id=str(uuid.uuid4())))[0] in (403, 404)


async def test_who_only_reads_changes_nothing(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    marketer: Member,
    admin_db: asyncpg.Connection,
) -> None:
    post = await created(marketer)
    for name, role in (("kasir", "sales_cs"), ("auditor", "viewer_auditor")):
        reader = await member(harness, seed_user, business_units, name, role, "KOPI_RETAIL")
        assert (await get(reader, post["id"]))["title"] == "Promo Jumat"
        attempts: tuple[tuple[str, Callable[[], Awaitable[httpx.Response]]], ...] = (
            ("create", partial(create, reader)),
            ("update", partial(change, reader, post, caption="Lain")),
            ("discard", partial(move, reader, post, "discard")),
            ("restore", partial(move, reader, post, "restore")),
            ("copy", partial(reader.client.post, f"{POSTS}/{post['id']}/copy", json={"platform": "tiktok"})),
        )
        for action, attempt in attempts:
            assert error_of(await attempt()) == (403, "PERMISSION_DENIED"), action
            assert await last_denial(admin_db, reader.user.id) == (
                "permission_denied",
                f"marketing.post.{action}",
                "marketing.edit",
            )
    accountant = await member(harness, seed_user, business_units, "keuangan", "finance", "KOPI_RETAIL")
    week = {"from": "2027-03-01", "to": "2027-03-07"}
    for answer in (
        await accountant.client.get(POSTS),
        await accountant.client.get(CALENDAR, params=week),
        await accountant.client.get(f"{POSTS}/{post['id']}"),
        await create(accountant),
    ):
        assert error_of(answer) == (403, "PERMISSION_DENIED")

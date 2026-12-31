"""Publishing by hand (docs/phase-7/DESIGN.md section 5.8): a person asks, another approves exactly that file
and text, whoever uploads it gets both and records where it went. No platform is ever contacted."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser, login
from tests.support.assets import all_audit_text, error_of, field_errors, last_denial, signed_query
from tests.support.creative import (
    PROJECTS,
    Member,
    StoredAsset,
    create_brief,
    create_project,
    insert_asset,
    member,
    video_scene,
)
from tests.support.delivery import approve as approve_render
from tests.support.delivery import approved_project, render_version
from tests.support.media import Factory
from tests.support.publishing import insert_publication
from tests.support.stock import stock_events
from tests.support.video_desk import open_desk

PUBLICATIONS = "/api/v1/publications"
ACTIONS = tuple(
    f"publication.{done}"
    for done in ("requested", "approved", "declined", "withdrawn", "recorded", "file_url_issued")
)
ADDRESS = "https://www.tiktok.com/@kopibukatutup/video/7412345678901234567"


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "STOCK_VIDEO")


@pytest.fixture
async def admin(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "admin", "administrator", "STOCK_VIDEO")


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


@pytest.fixture
async def clip(admin_db: asyncpg.Connection, operator: Member) -> StoredAsset:
    return await insert_asset(admin_db, operator.unit, operator.user.id, rights="CONFIRMED")


def body(clip: StoredAsset, **changes: Any) -> dict[str, Any]:
    return {
        "asset_id": str(clip.id),
        "asset_version_id": str(clip.version_id),
        "platform": "tiktok",
        "account_name": "@kopibukatutup",
        "caption": "Es kopi susu pagi ini \u2615",
        "hashtags": ["#kopi", "pagi"],
        "visibility": "PUBLIC",
        **changes,
    }


async def ask(who: Member, sent: dict[str, Any], key: str | None = None) -> httpx.Response:
    return await who.client.post(
        PUBLICATIONS, json=sent, headers={"Idempotency-Key": key or f"pub-{uuid.uuid4().hex}"}
    )


async def asked(who: Member, clip: StoredAsset, **changes: Any) -> dict[str, Any]:
    response = await ask(who, body(clip, **changes))
    assert response.status_code == 201, response.text
    made: dict[str, Any] = response.json()
    return made


async def act(who: Member, publication: dict[str, Any], action: str, **sent: Any) -> httpx.Response:
    return await who.client.post(f"{PUBLICATIONS}/{publication['id']}/{action}", json=sent)


async def approve(who: Member, publication: dict[str, Any]) -> httpx.Response:
    return await act(who, publication, "approve", payload_hash=publication["payload_hash"])


async def approved(who: Member, clip: StoredAsset, by: Member, **changes: Any) -> dict[str, Any]:
    response = await approve(by, await asked(who, clip, **changes))
    assert response.status_code == 200, response.text
    made: dict[str, Any] = response.json()
    return made


async def decide_rights(conn: asyncpg.Connection, clip: StoredAsset, by: Member, status: str) -> None:
    await conn.execute(
        "UPDATE app.assets SET rights_status = $2, rights_decided_by = $3, rights_decided_at = now() "
        "WHERE id = $1",
        clip.id,
        status,
        by.user.id,
    )


async def newer_file(conn: asyncpg.Connection, clip: StoredAsset) -> StoredAsset:
    """The asset with a second file, now its current one."""
    intent, version = uuid.uuid4(), uuid.uuid4()
    asked = (
        "business_unit_id, kind, status, filename, extension, mime_type, size_bytes, sha256, title, source, "
        "request_fingerprint, asset_id, created_by, created_at, expires_at, completed_at"
    )
    await conn.execute(
        f"INSERT INTO app.upload_intents (id, idempotency_key, {asked}) "
        f"SELECT $2, $3, {asked} FROM app.upload_intents WHERE asset_id = $1",
        clip.id,
        intent,
        f"baru-{intent}",
    )
    kept = (
        "business_unit_id, asset_id, provenance, size_bytes, mime_type, extension, scan_status, probe, "
        "duration_seconds, processed_at, created_at, updated_at"
    )
    await conn.execute(
        f"INSERT INTO app.asset_versions (id, version_number, upload_intent_id, sha256, storage_key, {kept}) "
        f"SELECT $2, 2, $3, $4, $5, {kept} FROM app.asset_versions WHERE id = $1",
        clip.version_id,
        version,
        intent,
        hashlib.sha256(version.bytes).hexdigest(),
        f"baru/{version}/original.mp4",
    )
    await conn.execute("UPDATE app.assets SET current_version_id = $2 WHERE id = $1", clip.id, version)
    return StoredAsset(clip.id, version)


def blocks_of(response: httpx.Response) -> list[str]:
    assert error_of(response) == (409, "PUBLISHING_BLOCKED"), response.text
    return [error["code"] for error in response.json()["field_errors"]]


async def events(conn: asyncpg.Connection, publication: str) -> list[Any]:
    return await stock_events(conn, "publication", publication, *ACTIONS)


async def told(conn: asyncpg.Connection) -> dict[uuid.UUID, list[str]]:
    rows = await conn.fetch(
        "SELECT recipient_user_id, title FROM app.notifications WHERE kind = 'PUBLICATION_UPDATE' "
        "ORDER BY created_at"
    )
    found: dict[uuid.UUID, list[str]] = {}
    for row in rows:
        found.setdefault(row["recipient_user_id"], []).append(row["title"])
    return found


# ---------------------------------------------------------------------- asking
async def test_an_operator_asks_to_publish_a_video(
    operator: Member, owner: Member, admin: Member, clip: StoredAsset, admin_db: asyncpg.Connection
) -> None:
    response = await ask(operator, body(clip), key="publish-0001")

    assert response.status_code == 201, response.text
    made = response.json()
    assert (made["status"], made["platform"], made["account_name"]) == ("WAITING", "tiktok", "@kopibukatutup")
    assert (made["asset_id"], made["asset_version_id"]) == (str(clip.id), str(clip.version_id))
    assert made["asset_title"] == "Klip kedai"
    assert (made["hashtags"], made["post_text"]) == (
        ["kopi", "pagi"],
        "Es kopi susu pagi ini \u2615\n\n#kopi #pagi",
    )
    assert (made["ai_label"], made["blocks"], made["needs_takedown"]) == (False, [], False)
    assert made["requested_by"]["id"] == str(operator.user.id)
    assert (made["approved_by"], made["post_url"], made["published_before"]) == (None, None, False)
    assert [(step["from_status"], step["to_status"]) for step in made["transitions"]] == [(None, "WAITING")]

    [(action, actor, recorded)] = await events(admin_db, made["id"])
    assert (action, actor) == ("publication.requested", operator.user.id)
    assert recorded["payload_hash"] == made["payload_hash"]
    assert "Es kopi" not in str(recorded)
    assert "kopibukatutup" not in str(recorded)
    assert set(await told(admin_db)) == {owner.user.id, admin.user.id}

    replay = await ask(operator, body(clip), key="publish-0001")
    assert (replay.status_code, replay.json()["id"]) == (201, made["id"])
    assert replay.headers["Idempotent-Replayed"] == "true"
    reused = await ask(operator, body(clip, caption="Lain"), key="publish-0001")
    assert error_of(reused) == (409, "IDEMPOTENCY_KEY_REUSED")


async def test_the_same_video_is_asked_for_once_at_a_time(
    operator: Member, admin: Member, clip: StoredAsset
) -> None:
    first = await asked(operator, clip)
    again = await ask(operator, body(clip, account_name="@KopiBukaTutup"))
    assert error_of(again) == (409, "PUBLICATION_OPEN_EXISTS")
    await asked(operator, clip, platform="facebook", account_name="Kopi Buka Tutup")

    assert (await approve(admin, first)).status_code == 200
    assert (await act(operator, first, "record", outcome="PUBLISHED", post_url=ADDRESS)).status_code == 200
    repeated = await asked(operator, clip)
    assert repeated["published_before"] is True


@pytest.mark.parametrize(
    "name", ["kopibukatutup", "@KopiBukaTutup", "@KOP\u0130", "\u039f\u0394\u039f\u03a3"]
)
async def test_an_account_is_the_same_however_it_is_written(
    operator: Member, admin: Member, clip: StoredAsset, name: str
) -> None:
    ready = await approved(operator, clip, admin, account_name="@kopibukatutup" if name.isascii() else name)
    assert error_of(await ask(operator, body(clip, account_name=name))) == (409, "PUBLICATION_OPEN_EXISTS")
    await act(operator, ready, "record", outcome="PUBLISHED", post_url=ADDRESS)
    assert (await asked(operator, clip, account_name=name))["published_before"] is True


async def test_of_two_requests_at_the_same_moment_one_waits(operator: Member, clip: StoredAsset) -> None:
    answers = await asyncio.gather(*(ask(operator, body(clip)) for _ in range(3)))
    assert sorted(answer.status_code for answer in answers) == [201, 409, 409]


@pytest.mark.parametrize(
    ("asset", "block"),
    [
        ({"rights": "UNCONFIRMED"}, "RIGHTS_NOT_CONFIRMED"),
        ({"rights": "REVOKED"}, "RIGHTS_NOT_CONFIRMED"),
        ({"rights": "CONFIRMED", "archived": True}, "ASSET_ARCHIVED"),
        ({"rights": "CONFIRMED", "kind": "IMAGE"}, "NOT_A_VIDEO"),
    ],
)
async def test_what_may_not_be_published_is_not_asked_for(
    operator: Member, admin_db: asyncpg.Connection, asset: dict[str, Any], block: str
) -> None:
    stored = await insert_asset(admin_db, operator.unit, operator.user.id, **asset)
    refused = await ask(operator, body(stored))
    assert blocks_of(refused) == [block]
    checked = await operator.client.get(f"{PUBLICATIONS}/check", params={"asset_id": str(stored.id)})
    assert checked.json()["blocks"] == [block]


async def test_a_video_that_is_still_scanned_is_not_published(
    operator: Member, admin_db: asyncpg.Connection
) -> None:
    stored = await insert_asset(
        admin_db, operator.unit, operator.user.id, status="PROCESSING", rights="CONFIRMED"
    )
    assert error_of(await ask(operator, body(stored))) == (409, "PUBLISHING_BLOCKED")


async def test_the_file_is_the_one_the_person_saw(
    operator: Member, clip: StoredAsset, admin_db: asyncpg.Connection
) -> None:
    newer = await newer_file(admin_db, clip)
    assert error_of(await ask(operator, body(clip))) == (409, "FILE_CHANGED")
    assert (await ask(operator, body(newer))).status_code == 201


async def test_a_client_s_footage_is_not_published_inside_a_render(
    operator: Member, owner: Member, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(operator.client, operator.unit)
    theirs = await insert_asset(
        admin_db,
        operator.unit,
        operator.user.id,
        source="CLIENT_PROVIDED",
        project_id=uuid.UUID(project["id"]),
        rights="CONFIRMED",
    )
    assert blocks_of(await ask(operator, body(theirs))) == ["BOUND_TO_PROJECT"]

    where = f"{PROJECTS}/{project['id']}"
    chosen = await operator.client.post(f"{where}/assets", json={"asset_id": str(theirs.id)})
    assert chosen.status_code == 201, chosen.text
    brief = await create_brief(operator.client, project["id"])
    assert (await owner.client.post(f"{where}/briefs/{brief['id']}/approve")).status_code == 200
    written = await operator.client.post(
        f"{where}/storyboards", json={"profile": "vertical_1080p", "scenes": [video_scene(theirs)]}
    )
    version = await render_version(make_context, operator, project["id"], written.json()["storyboard"]["id"])
    render = StoredAsset(
        await admin_db.fetchval("SELECT asset_id FROM app.asset_versions WHERE id = $1", version), version
    )
    assert blocks_of(await ask(operator, body(render))) == ["BOUND_TO_PROJECT", "VERSION_NOT_APPROVED"]
    await approve_render(owner, project["id"], version)
    assert blocks_of(await ask(operator, body(render))) == ["BOUND_TO_PROJECT"]


async def test_a_render_goes_out_once_it_is_approved(
    operator: Member, owner: Member, admin: Member, make_context: Factory, admin_db: asyncpg.Connection
) -> None:
    _, _, version, _ = await approved_project(make_context, operator, owner, admin_db)
    asset = await admin_db.fetchval("SELECT asset_id FROM app.asset_versions WHERE id = $1", version)
    ready = await approved(operator, StoredAsset(asset, version), admin)
    given = await operator.client.post(f"{PUBLICATIONS}/{ready['id']}/file-url", json={"purpose": "DOWNLOAD"})
    assert given.status_code == 200, given.text


@pytest.mark.parametrize(
    ("changes", "field", "code"),
    [
        ({"caption": "Es\u200bkopi"}, "caption", "INVISIBLE_CHARACTER"),
        ({"caption": "  "}, "caption", "EMPTY"),
        ({"caption": "a" * 2200, "hashtags": ["kopi"]}, "caption", "TOO_LONG"),
        ({"hashtags": ["dua kata"]}, "hashtags", "HASHTAG_INVALID"),
        ({"hashtags": [f"kopi{n}" for n in range(11)]}, "hashtags", "TOO_MANY"),
        ({"account_name": "@kopi\u202e"}, "account_name", "INVISIBLE_CHARACTER"),
        ({"account_name": "   "}, "account_name", "EMPTY"),
    ],
)
async def test_text_that_cannot_be_published_is_named(
    operator: Member, clip: StoredAsset, changes: dict[str, Any], field: str, code: str
) -> None:
    refused = await ask(operator, body(clip, **changes))
    assert field_errors(refused) == [(field, code)]


async def test_who_may_ask(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    clip: StoredAsset,
    owner: Member,
    admin_db: asyncpg.Connection,
) -> None:
    for name, role in (
        ("auditor", "viewer_auditor"),
        ("kreatif", "creative_operator"),
        ("iklan", "marketing_operator"),
    ):
        who = await member(harness, seed_user, business_units, name, role, "STOCK_VIDEO")
        assert error_of(await ask(who, body(clip))) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, who.user.id) == (
            "permission_denied",
            "publication.request",
            "stock.edit",
        )
    outsider = await member(harness, seed_user, business_units, "luar", "stock_operator", "CLIENT_SERVICES")
    assert error_of(await ask(outsider, body(clip))) == (404, "NOT_FOUND")
    theirs = await insert_asset(admin_db, business_units["KOPI_RETAIL"], owner.user.id, rights="CONFIRMED")
    assert error_of(await ask(owner, body(theirs))) == (409, "NOT_A_STOCK_UNIT")


# ---------------------------------------------------------------------- approving
async def test_another_person_approves_exactly_what_was_asked(
    operator: Member, admin: Member, clip: StoredAsset, admin_db: asyncpg.Connection
) -> None:
    waiting = await asked(operator, clip)
    wrong = await act(admin, waiting, "approve", payload_hash="0" * 64)
    assert error_of(wrong) == (409, "PAYLOAD_CHANGED")

    done = (await approve(admin, waiting)).json()

    assert (done["status"], done["approved_by"]["id"]) == ("APPROVED", str(admin.user.id))
    assert done["payload_hash"] == waiting["payload_hash"]
    action, actor, recorded = (await events(admin_db, waiting["id"]))[-1]
    assert (action, actor) == ("publication.approved", admin.user.id)
    assert (recorded["step_up"], recorded["own_request"]) == (True, False)
    assert len((await told(admin_db))[operator.user.id]) == 1
    assert error_of(await approve(admin, waiting)) == (409, "INVALID_PUBLICATION_TRANSITION")


async def test_approving_needs_a_fresh_second_factor(
    harness: Harness, operator: Member, admin: Member, clip: StoredAsset
) -> None:
    waiting = await asked(operator, clip)
    client = harness.client()
    await login(harness, client, admin.user, auth_age_seconds=20 * 60)
    old = Member(admin.user, client, admin.unit)
    assert error_of(await approve(old, waiting)) == (401, "STEP_UP_REQUIRED")


async def test_nobody_but_the_owner_approves_their_own_request(
    operator: Member, admin: Member, owner: Member, clip: StoredAsset, admin_db: asyncpg.Connection
) -> None:
    mine = await asked(admin, clip)
    assert error_of(await approve(admin, mine)) == (409, "SELF_APPROVAL")
    denied = await last_denial(admin_db, admin.user.id)
    assert denied == ("self_approval_forbidden", "publication.approve", None)
    assert error_of(await approve(operator, mine)) == (403, "PERMISSION_DENIED")

    owners = await asked(owner, clip, platform="facebook")
    assert (await approve(owner, owners)).status_code == 200
    assert (await events(admin_db, owners["id"]))[-1][2]["own_request"] is True


async def test_a_right_that_went_stops_the_approval_and_the_file(
    operator: Member, admin: Member, clip: StoredAsset, admin_db: asyncpg.Connection
) -> None:
    waiting = await asked(operator, clip)
    await decide_rights(admin_db, clip, operator, "REVOKED")
    assert error_of(await approve(admin, waiting)) == (409, "PUBLISHING_BLOCKED")
    await decide_rights(admin_db, clip, operator, "CONFIRMED")
    assert (await approve(admin, waiting)).status_code == 200
    await decide_rights(admin_db, clip, operator, "REVOKED")
    refused = await operator.client.post(
        f"{PUBLICATIONS}/{waiting['id']}/file-url", json={"purpose": "DOWNLOAD"}
    )
    assert error_of(refused) == (409, "PUBLISHING_BLOCKED")
    shown = (await operator.client.get(f"{PUBLICATIONS}/{waiting['id']}")).json()
    assert (shown["blocks"], shown["needs_takedown"]) == (["RIGHTS_NOT_CONFIRMED"], False)
    # Someone uploaded the file they already had: that is written down, and it has to come off again.
    late = await act(operator, waiting, "record", outcome="PUBLISHED", post_url=ADDRESS)
    assert late.status_code == 200
    assert late.json()["needs_takedown"] is True


async def test_a_label_that_changed_needs_another_request(
    operator: Member, admin: Member, clip: StoredAsset, admin_db: asyncpg.Connection
) -> None:
    waiting = await asked(operator, clip)
    await admin_db.execute("UPDATE app.assets SET source = 'AI_GENERATED' WHERE id = $1", clip.id)
    assert error_of(await approve(admin, waiting)) == (409, "FACTS_CHANGED")
    assert (await act(admin, waiting, "decline", reason="Label AI berubah")).status_code == 200
    assert (await asked(operator, clip))["ai_label"] is True


# ---------------------------------------------------------------------- saying no
async def test_a_request_is_declined_with_a_reason_or_withdrawn(
    operator: Member, admin: Member, clip: StoredAsset, admin_db: asyncpg.Connection
) -> None:
    waiting = await asked(operator, clip)
    assert field_errors(await act(admin, waiting, "decline", reason=" ")) == [("reason", "EMPTY")]
    assert error_of(await act(operator, waiting, "decline", reason="Tidak")) == (403, "PERMISSION_DENIED")
    declined = (await act(admin, waiting, "decline", reason="Suaranya terlalu pelan")).json()
    assert declined["status"] == "DECLINED"
    assert declined["transitions"][-1]["note"] == "Suaranya terlalu pelan"
    assert "Suaranya" not in str(await events(admin_db, waiting["id"]))
    assert len((await told(admin_db))[operator.user.id]) == 1

    other = await approved(operator, clip, admin)
    before = len((await told(admin_db))[admin.user.id])
    gone = (await act(operator, other, "withdraw")).json()
    titles = (await told(admin_db))[admin.user.id]
    assert (len(titles), titles[-1]) == (before + 1, "Publikasi dibatalkan: Klip kedai")
    assert (gone["status"], gone["approved_by"]["id"]) == ("WITHDRAWN", str(admin.user.id))
    late = await act(operator, other, "record", outcome="PUBLISHED", post_url=ADDRESS)
    assert error_of(late) == (409, "INVALID_PUBLICATION_TRANSITION")


# ---------------------------------------------------------------------- the file, and where it went
async def test_the_approved_file_is_handed_out(
    operator: Member, admin: Member, clip: StoredAsset, admin_db: asyncpg.Connection
) -> None:
    waiting = await asked(operator, clip)
    where = f"{PUBLICATIONS}/{waiting['id']}/file-url"
    early = await operator.client.post(where, json={"purpose": "DOWNLOAD"})
    assert error_of(early) == (409, "NOT_APPROVED")
    watched = await admin.client.post(where, json={"purpose": "PLAY"})  # before deciding
    assert watched.status_code == 200, watched.text

    assert (await approve(admin, waiting)).status_code == 200
    # The asset got another file since: the approved one is what goes out.
    await newer_file(admin_db, clip)
    given = await operator.client.post(where, json={"purpose": "DOWNLOAD"})

    assert given.status_code == 200, given.text
    key = await admin_db.fetchval("SELECT storage_key FROM app.asset_versions WHERE id = $1", clip.version_id)
    assert key in given.json()["url"]
    named = signed_query(given.json()["url"])["response-content-disposition"]
    assert named.startswith("attachment")
    assert given.json()["filename"] in named
    issued = [data for action, _, data in await events(admin_db, waiting["id"]) if "file_url" in action]
    assert [data["purpose"] for data in issued] == ["PLAY", "DOWNLOAD"]
    audit = await all_audit_text(admin_db)
    assert signed_query(given.json()["url"])["X-Amz-Signature"] not in audit


async def test_where_it_went_is_recorded_and_that_it_is_gone(
    operator: Member, admin: Member, clip: StoredAsset, admin_db: asyncpg.Connection
) -> None:
    ready = await approved(operator, clip, admin)
    for address in ("https://www.facebook.com/reel/1", "javascript:alert(1)", "https://www.tiktok.com/"):
        refused = await act(operator, ready, "record", outcome="PUBLISHED", post_url=address)
        assert field_errors(refused) == [("post_url", "POST_URL_INVALID")]
    nowhere = await act(operator, ready, "record", outcome="PUBLISHED")
    assert field_errors(nowhere) == [("post_url", "POST_URL_INVALID")]

    published = (await act(operator, ready, "record", outcome="PUBLISHED", post_url=ADDRESS)).json()
    assert (published["status"], published["post_url"]) == ("PUBLISHED", ADDRESS)
    assert published["published_at"] is not None
    again = await act(operator, ready, "record", outcome="PUBLISHED", post_url=ADDRESS)
    assert (again.status_code, again.json()["version"]) == (200, published["version"])
    # Two people who both uploaded it: the second is told, and nothing is written over.
    moved = await act(operator, ready, "record", outcome="PUBLISHED", post_url=ADDRESS + "1")
    assert error_of(moved) == (409, "INVALID_PUBLICATION_TRANSITION")

    other = await approved(operator, clip, admin, account_name="@cadangan")
    taken = await act(operator, other, "record", outcome="PUBLISHED", post_url=ADDRESS)
    assert error_of(taken) == (409, "POST_URL_TAKEN")

    await decide_rights(admin_db, clip, operator, "REVOKED")
    [listed] = [
        row
        for row in (await operator.client.get(PUBLICATIONS, params={"status": "PUBLISHED"})).json()["items"]
        if row["id"] == ready["id"]
    ]
    assert listed["needs_takedown"] is True
    removed = (await act(operator, ready, "record", outcome="REMOVED", note="Musiknya dicabut")).json()
    assert (removed["status"], removed["needs_takedown"], removed["post_url"]) == ("REMOVED", False, ADDRESS)
    assert [action for action, _, _ in await events(admin_db, ready["id"])][-2:] == [
        "publication.recorded"
    ] * 2


async def test_a_wrong_address_is_corrected_and_both_are_kept(
    operator: Member, admin: Member, clip: StoredAsset, admin_db: asyncpg.Connection
) -> None:
    mine = await approved(operator, clip, admin)
    early = await act(operator, mine, "record", outcome="CORRECTED", post_url=ADDRESS)
    assert error_of(early) == (409, "INVALID_PUBLICATION_TRANSITION")  # nothing to correct yet
    other = await approved(operator, clip, admin, account_name="@cadangan")
    # The address of mine, pasted at the other one.
    assert (await act(operator, other, "record", outcome="PUBLISHED", post_url=ADDRESS)).status_code == 200
    taken = await act(operator, mine, "record", outcome="PUBLISHED", post_url=ADDRESS)
    assert error_of(taken) == (409, "POST_URL_TAKEN")

    right = "https://www.tiktok.com/@cadangan/video/2"
    nowhere = await act(operator, other, "record", outcome="CORRECTED", post_url="https://example.com/1")
    assert field_errors(nowhere) == [("post_url", "POST_URL_INVALID")]
    fixed = (await act(operator, other, "record", outcome="CORRECTED", post_url=right)).json()
    assert (fixed["status"], fixed["post_url"]) == ("PUBLISHED", right)
    assert [step["post_url"] for step in fixed["transitions"]] == [None, None, ADDRESS, right]
    again = await act(operator, other, "record", outcome="CORRECTED", post_url=right)
    assert (again.status_code, again.json()["version"]) == (200, fixed["version"])
    assert (await act(operator, mine, "record", outcome="PUBLISHED", post_url=ADDRESS)).status_code == 200
    corrected = (await events(admin_db, other["id"]))[-1]
    assert (corrected[0], corrected[2]["corrected"]) == ("publication.recorded", True)
    assert ADDRESS not in await all_audit_text(admin_db)


async def test_a_post_that_is_gone_frees_its_address(
    operator: Member, admin: Member, clip: StoredAsset
) -> None:
    wrong = await approved(operator, clip, admin)
    await act(operator, wrong, "record", outcome="PUBLISHED", post_url=ADDRESS)
    await act(operator, wrong, "record", outcome="REMOVED")
    late = await act(operator, wrong, "record", outcome="CORRECTED", post_url=ADDRESS + "1")
    assert error_of(late) == (409, "INVALID_PUBLICATION_TRANSITION")
    right = await approved(operator, clip, admin, account_name="@cadangan")
    done = await act(operator, right, "record", outcome="PUBLISHED", post_url=ADDRESS)
    assert done.status_code == 200, done.text


async def test_putting_the_asset_away_does_not_take_the_post_down(
    operator: Member, admin: Member, clip: StoredAsset, admin_db: asyncpg.Connection
) -> None:
    online = await approved(operator, clip, admin)
    await act(operator, online, "record", outcome="PUBLISHED", post_url=ADDRESS)
    ready = await approved(operator, clip, admin, account_name="@cadangan")
    where = f"/api/v1/assets/{clip.id}/archive"
    assert (await operator.client.post(where, json={"reason": "Beres-beres"})).status_code == 200

    shown = (await operator.client.get(f"{PUBLICATIONS}/{online['id']}")).json()
    assert (shown["blocks"], shown["needs_takedown"]) == (["ASSET_ARCHIVED"], False)
    given = await operator.client.post(f"{PUBLICATIONS}/{ready['id']}/file-url", json={"purpose": "DOWNLOAD"})
    assert blocks_of(given) == ["ASSET_ARCHIVED"]
    await decide_rights(admin_db, clip, operator, "REVOKED")
    shown = (await operator.client.get(f"{PUBLICATIONS}/{online['id']}")).json()
    assert shown["needs_takedown"] is True


# ---------------------------------------------------------------------- reading
async def test_the_list_is_filtered_and_pages(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    operator: Member,
    admin: Member,
    clip: StoredAsset,
    admin_db: asyncpg.Connection,
) -> None:
    made = [await asked(operator, clip, account_name=f"@akun{n}") for n in range(3)]
    other = await insert_asset(admin_db, operator.unit, operator.user.id, rights="CONFIRMED")
    lone = await approved(operator, other, admin)

    async def page(who: Member = operator, **params: Any) -> dict[str, Any]:
        response = await who.client.get(PUBLICATIONS, params=params)
        assert response.status_code == 200, response.text
        found: dict[str, Any] = response.json()
        return found

    assert [row["id"] for row in (await page(status="APPROVED"))["items"]] == [lone["id"]]
    assert {row["id"] for row in (await page(asset_id=str(clip.id)))["items"]} == {row["id"] for row in made}
    first = await page(limit=2)
    second = await page(limit=2, cursor=first["next_cursor"])
    assert second["next_cursor"] is None
    assert len({row["id"] for row in first["items"] + second["items"]}) == 4

    outsider = await member(harness, seed_user, business_units, "luar", "stock_operator", "CLIENT_SERVICES")
    assert (await page(outsider))["items"] == []
    for answer in (
        await outsider.client.get(f"{PUBLICATIONS}/{lone['id']}"),
        await approve(outsider, lone),
        await act(outsider, lone, "withdraw"),
        await outsider.client.get(f"{PUBLICATIONS}/check", params={"asset_id": str(clip.id)}),
    ):
        assert error_of(answer) == (404, "NOT_FOUND")
    viewer = await member(harness, seed_user, business_units, "auditor", "viewer_auditor", "STOCK_VIDEO")
    assert (await viewer.client.get(f"{PUBLICATIONS}/{lone['id']}")).status_code == 200
    assert error_of(await act(viewer, lone, "withdraw")) == (403, "PERMISSION_DENIED")


# ---------------------------------------------------------------------- videos made here
async def test_a_final_of_automatic_video_is_published_with_the_ai_label(
    harness: Harness,
    seed_user: SeedUser,
    operator: Member,
    admin: Member,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    desk = await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])
    made = await desk.finished(purpose="SOCIAL")
    music = await insert_asset(admin_db, operator.unit, operator.user.id, kind="AUDIO", rights="CONFIRMED")
    await desk.finalize(
        made.version_id, watched=True, nobody_elses=True, knows_ai=True, music_asset_id=music.id
    )
    file = await desk.file_final(made.project_id)
    asset = await admin_db.fetchval("SELECT asset_id FROM app.asset_versions WHERE id = $1", file)
    await admin_db.execute(
        "INSERT INTO app.version_inputs (output_version_id, input_version_id, business_unit_id, "
        "input_asset_id, input_kind, source_at_render) VALUES ($1, $2, $3, $4, 'AUDIO', 'OWN') "
        "ON CONFLICT DO NOTHING",
        file,
        music.version_id,
        operator.unit,
        music.id,
    )
    clip = StoredAsset(asset, file)

    async def check() -> dict[str, Any]:
        response = await operator.client.get(f"{PUBLICATIONS}/check", params={"asset_id": str(asset)})
        assert response.status_code == 200, response.text
        found: dict[str, Any] = response.json()
        return found

    first = await check()
    assert (first["blocks"], first["ai_label"]) == (["RIGHTS_NOT_CONFIRMED"], True)
    assert first["caption_version_id"] == str(made.version_id)
    await decide_rights(admin_db, clip, operator, "CONFIRMED")
    assert (await check())["blocks"] == []
    done = await approved(operator, clip, admin)
    assert done["ai_label"] is True

    await decide_rights(admin_db, music, operator, "REVOKED")
    assert (await check())["blocks"] == ["INPUT_RIGHTS_NOT_CONFIRMED"]
    refused = await operator.client.post(
        f"{PUBLICATIONS}/{done['id']}/file-url", json={"purpose": "DOWNLOAD"}
    )
    assert error_of(refused) == (409, "PUBLISHING_BLOCKED")


async def test_a_simulated_video_is_never_published(
    harness: Harness,
    seed_user: SeedUser,
    operator: Member,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    desk = await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])
    desk.director.name = "scripted"
    made = await desk.finished(purpose="SOCIAL")
    await desk.finalize(made.version_id, watched=True, nobody_elses=True, knows_ai=True)
    file = await desk.file_final(made.project_id)
    asset = await admin_db.fetchval("SELECT asset_id FROM app.asset_versions WHERE id = $1", file)
    await decide_rights(admin_db, StoredAsset(asset, file), operator, "CONFIRMED")
    refused = await ask(operator, body(StoredAsset(asset, file)))
    assert blocks_of(refused) == ["SIMULATED_ONLY"]


async def test_what_was_published_there_before_is_said_beforehand(
    operator: Member, clip: StoredAsset, admin_db: asyncpg.Connection
) -> None:
    await insert_publication(admin_db, operator.unit, operator.user.id, clip.version_id, status="PUBLISHED")
    checked = (await operator.client.get(f"{PUBLICATIONS}/check", params={"asset_id": str(clip.id)})).json()
    assert [(row["platform"], row["account_name"]) for row in checked["published"]] == [
        ("tiktok", "@kopibukatutup")
    ]
    assert checked["asset_version_id"] == str(clip.version_id)
    assert checked["caption_version_id"] is None

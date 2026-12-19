"""``/api/v1/creative-projects/{id}/storyboards``: storyboard versions checked against their project
(docs/phase-2/DESIGN.md sections 5.2 and 7; docs/phase-2/IMPLEMENTATION_PLAN.md Task 9). The shape of a
storyboard and the timeline arithmetic are tested without a database (``tests/unit/test_storyboard_spec.py``);
here is what needs the project: its status, the assets selected for it, who may write, the audit, and
writers at the same time. Assets are written straight to the database (``tests/support/creative.py``)."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser, TestDatabase
from tests.support.agents import signed_in
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.creative import (
    PROJECTS,
    Member,
    StoredAsset,
    create_brief,
    create_project,
    finalize,
    insert_asset,
    member,
    project_events,
    released_together,
    request_render,
)

BIDI = chr(0x202E)  # RIGHT-TO-LEFT OVERRIDE; make unicode-scan refuses it written literally
GIB = 1024**3
# Text from the design's FFmpeg spike: drawtext and filtergraph metacharacters, kept as they are.
OVERLAY = "Halo: it's [test] %{pts} ; \\ end"


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES")


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")


@pytest.fixture
async def marketing(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(
        harness, seed_user, business_units, "pemasaran", "marketing_operator", "CLIENT_SERVICES"
    )


@pytest.fixture
async def stock(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """A creative producer of another unit."""
    return await member(harness, seed_user, business_units, "stok", "stock_operator", "STOCK_VIDEO")


def _scene(asset: StoredAsset, **fields: Any) -> dict[str, Any]:
    scene: dict[str, Any] = {
        "asset_version_id": str(asset.version_id),
        "kind": "VIDEO",
        "fit": "FILL",
        "keep_audio": True,
        "audio_volume": 1,
        "transition": "CUT",
        "transition_s": 0.5,
    }
    scene.update(fields)
    return scene


def _still(asset: StoredAsset, duration_s: Any = 3, **fields: Any) -> dict[str, Any]:
    scene = _scene(asset, kind="IMAGE", duration_s=duration_s, keep_audio=False, fit="FIT")
    scene.update(fields)
    return scene


def _music(asset: StoredAsset, **fields: Any) -> dict[str, Any]:
    track: dict[str, Any] = {"asset_version_id": str(asset.version_id), "volume": 0.3, "fade_in_s": 1}
    track["fade_out_s"] = 2
    track.update(fields)
    return track


def _spec(*scenes: dict[str, Any], **fields: Any) -> dict[str, Any]:
    document: dict[str, Any] = {"profile": "vertical_1080p", "scenes": list(scenes)}
    document.update(fields)
    return document


def _canonical_hash(document: Any) -> str:
    """What a client can recompute from the storyboard it was given: SHA-256 of the sorted, compact JSON."""
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


async def _asset(admin_db: asyncpg.Connection, owner_of: Member, **kwargs: Any) -> StoredAsset:
    return await insert_asset(admin_db, owner_of.unit, owner_of.user.id, **kwargs)


async def _get(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    response = await client.get(path)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def _select(creative: Member, project_id: str, *assets: StoredAsset) -> None:
    for asset in assets:
        response = await creative.client.post(
            f"{PROJECTS}/{project_id}/assets", json={"asset_id": str(asset.id)}
        )
        assert response.status_code == 201, response.text


async def _approve_brief(creative: Member, owner: Member, project_id: str) -> dict[str, Any]:
    brief = await create_brief(creative.client, project_id)
    approved = await owner.client.post(f"{PROJECTS}/{project_id}/briefs/{brief['id']}/approve")
    assert approved.status_code == 200, approved.text
    return dict(approved.json()["project"])


async def _planning(creative: Member, owner: Member, *assets: StoredAsset) -> dict[str, Any]:
    """A project with ``assets`` selected and its brief approved by the owner (``BRIEF_APPROVED``)."""
    project = await create_project(creative.client, creative.unit)
    await _select(creative, project["id"], *assets)
    return await _approve_brief(creative, owner, project["id"])


async def _write(client: httpx.AsyncClient, project_id: str, spec: Any) -> httpx.Response:
    return await client.post(f"{PROJECTS}/{project_id}/storyboards", json=spec)


async def _written(client: httpx.AsyncClient, project_id: str, spec: Any) -> dict[str, Any]:
    response = await _write(client, project_id, spec)
    assert response.status_code == 201, response.text
    return dict(response.json())


def _invalid(response: httpx.Response) -> list[tuple[str, str]]:
    """The (field, code) pairs of a 409 ``STORYBOARD_INVALID``."""
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "STORYBOARD_INVALID", response.text
    return [(error["field"], error["code"]) for error in response.json()["field_errors"]]


async def _count(admin_db: asyncpg.Connection) -> int:
    return int(await admin_db.fetchval("SELECT count(*) FROM app.storyboards"))


async def _set_status(admin_db: asyncpg.Connection, project_id: str, status: str) -> None:
    """Stand in for the render and review steps (Tasks 12 to 14)."""
    await admin_db.execute(
        "UPDATE app.creative_projects SET status = $2 WHERE id = $1", uuid.UUID(project_id), status
    )


# ---------------------------------------------------------------------- versions
async def test_the_first_storyboard_plans_the_project_and_is_stored_as_checked(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)  # 12.5 seconds
    photo = await _asset(admin_db, creative, kind="IMAGE", duration=None)
    song = await _asset(admin_db, creative, kind="AUDIO", duration=Decimal("95.2"))
    project = await _planning(creative, owner, clip, photo, song)
    text = {"content": OVERLAY, "position": "BOTTOM", "size": "M"}
    spec = _spec(
        _scene(clip, in_s=1, out_s=6.5),
        _still(photo, 3, transition="CROSSFADE", transition_s=0.5, text=text),
        music=_music(song),
    )

    response = await _write(creative.client, project["id"], spec)

    assert response.status_code == 201, response.text
    storyboard, planned = response.json()["storyboard"], response.json()["project"]
    assert storyboard["version_number"] == 1
    assert storyboard["profile"] == "vertical_1080p"
    assert storyboard["total_duration_seconds"] == 8.0  # 5.5 + 3 - the 0.5 crossfade
    assert storyboard["created_by"] == {
        "id": str(creative.user.id),
        "display_name": creative.user.display_name,
    }
    assert storyboard["created_by_run_id"] is None
    # Every field present, numbers in hundredths, the overlay text as written.
    assert storyboard["spec"] == {
        "profile": "vertical_1080p",
        "scenes": [
            {
                "asset_version_id": str(clip.version_id),
                "kind": "VIDEO",
                "in_s": 1.0,
                "out_s": 6.5,
                "duration_s": None,
                "fit": "FILL",
                "keep_audio": True,
                "audio_volume": 1.0,
                "transition": "CUT",
                "transition_s": 0.5,
                "text": None,
            },
            {
                "asset_version_id": str(photo.version_id),
                "kind": "IMAGE",
                "in_s": None,
                "out_s": None,
                "duration_s": 3.0,
                "fit": "FIT",
                "keep_audio": False,
                "audio_volume": 1.0,
                "transition": "CROSSFADE",
                "transition_s": 0.5,
                "text": text,
            },
        ],
        "music": {
            "asset_version_id": str(song.version_id),
            "volume": 0.3,
            "fade_in_s": 1.0,
            "fade_out_s": 2.0,
        },
    }
    assert storyboard["spec_hash"] == _canonical_hash(storyboard["spec"])
    assert (planned["status"], planned["version"]) == ("PLANNED", project["version"] + 1)
    assert (
        await _get(creative.client, f"{PROJECTS}/{project['id']}/storyboards/{storyboard['id']}")
        == storyboard
    )
    stored = await admin_db.fetchrow(
        "SELECT business_unit_id, spec, spec_hash, profile, total_duration_seconds FROM app.storyboards "
        "WHERE id = $1",
        uuid.UUID(storyboard["id"]),
    )
    assert stored is not None
    assert dict(stored) == {
        "business_unit_id": creative.unit,
        "spec": storyboard["spec"],
        "spec_hash": storyboard["spec_hash"],
        "profile": "vertical_1080p",
        "total_duration_seconds": Decimal("8.00"),
    }
    # Identifiers, counts and statuses only: the overlay text is user text.
    assert await project_events(admin_db, project["id"], "creative.storyboard.created") == [
        (
            "creative.storyboard.created",
            creative.user.id,
            {
                "storyboard_id": storyboard["id"],
                "storyboard_version": 1,
                "spec_hash": storyboard["spec_hash"],
                "scenes": 2,
                "total_duration_s": "8.00",
                "status_from": "BRIEF_APPROVED",
                "status_to": "PLANNED",
                "version": planned["version"],
            },
        )
    ]


async def test_later_versions_keep_the_status_and_are_listed_newest_first(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project = await _planning(creative, owner, clip)
    path = f"{PROJECTS}/{project['id']}/storyboards"

    written = [
        await _written(creative.client, project["id"], _spec(_scene(clip, out_s=n))) for n in (2, 3, 4)
    ]

    assert [item["storyboard"]["version_number"] for item in written] == [1, 2, 3]
    assert [item["project"]["status"] for item in written] == ["PLANNED"] * 3
    assert [item["project"]["version"] for item in written] == [project["version"] + 1] * 3
    page = await _get(creative.client, f"{path}?limit=2")
    rest = await _get(creative.client, f"{path}?limit=2&cursor={page['next_cursor']}")
    assert page["items"] == [written[2]["storyboard"], written[1]["storyboard"]]
    assert rest == {"items": [written[0]["storyboard"]], "next_cursor": None}
    events = await project_events(admin_db, project["id"], "creative.storyboard.created")
    assert [(m["storyboard_version"], m["status_from"], m["status_to"]) for _, _, m in events] == [
        (1, "BRIEF_APPROVED", "PLANNED"),
        (2, "PLANNED", "PLANNED"),
        (3, "PLANNED", "PLANNED"),
    ]


async def test_a_stored_version_that_no_longer_reads_is_listed_without_its_timeline(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    """A version was valid when written. Should the rules tighten later (or the row be damaged), it is still
    listed, with ``spec`` null, and is not rendered; the other versions read as before."""
    clip = await _asset(admin_db, creative)
    project = await _planning(creative, owner, clip)
    first = (await _written(creative.client, project["id"], _spec(_scene(clip, out_s=2))))["storyboard"]
    second = (await _written(creative.client, project["id"], _spec(_scene(clip, out_s=3))))["storyboard"]
    # No role may change a stored version: as superuser, standing in for rules that tightened since.
    await admin_db.execute(
        "UPDATE app.storyboards SET spec = $2 WHERE id = $1",
        uuid.UUID(first["id"]),
        {**first["spec"], "scenes": []},
    )
    path = f"{PROJECTS}/{project['id']}/storyboards"

    page = await _get(creative.client, path)
    single = await _get(creative.client, f"{path}/{first['id']}")
    rendered = await request_render(creative.client, project["id"], first["id"])

    assert page["items"] == [second, {**first, "spec": None}]
    assert single == {**first, "spec": None}
    assert error_of(rendered) == (409, "STORYBOARD_UNREADABLE")
    assert (
        await admin_db.fetchval(
            "SELECT count(*) FROM app.render_jobs WHERE project_id = $1", uuid.UUID(project["id"])
        )
        == 0
    )
    assert (await request_render(creative.client, project["id"], second["id"])).status_code == 202


async def test_the_same_timeline_has_the_same_hash_however_its_json_is_written(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    photo = await _asset(admin_db, creative, kind="IMAGE", duration=None)
    project = await _planning(creative, owner, clip, photo)
    first = _spec(_scene(clip, in_s=1, out_s=4), _still(photo, 2))
    # Keys in another order, other number forms (4.001 is 4.00 in hundredths), optional fields as null.
    reordered = dict(reversed(list(first["scenes"][0].items())))
    same = {
        "music": None,
        "scenes": [
            {**reordered, "in_s": 1.0, "out_s": 4.001, "text": None},
            {**first["scenes"][1], "duration_s": 2.0, "in_s": None, "out_s": None},
        ],
        "profile": "vertical_1080p",
    }
    other = _spec(
        _scene(clip, in_s=1, out_s=4),
        _still(photo, 2, text={"content": "Halo", "position": "TOP", "size": "S"}),
    )

    hashes = [
        (await _written(creative.client, project["id"], spec))["storyboard"]["spec_hash"]
        for spec in (first, same, other)
    ]

    assert hashes[0] == hashes[1]
    assert hashes[2] != hashes[0]


async def test_a_storyboard_needs_an_approved_brief_and_an_open_project(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    spec = _spec(_scene(clip))
    draft = await create_project(creative.client, creative.unit)
    await _select(creative, draft["id"], clip)
    unbriefed = await _write(creative.client, draft["id"], spec)
    await create_brief(creative.client, draft["id"])
    unapproved = await _write(creative.client, draft["id"], spec)
    reserved = await _planning(creative, owner, clip)
    await _set_status(admin_db, reserved["id"], "GENERATING")
    in_review = await _planning(creative, owner, clip)
    await _set_status(admin_db, in_review["id"], "REVIEW")
    approved = await _planning(creative, owner, clip)
    await finalize(admin_db, approved["id"], clip.version_id)

    assert error_of(unbriefed) == (409, "BRIEF_NOT_APPROVED")
    assert error_of(unapproved) == (409, "BRIEF_NOT_APPROVED")
    assert error_of(await _write(creative.client, reserved["id"], spec)) == (
        409,
        "INVALID_PROJECT_TRANSITION",
    )
    assert error_of(await _write(creative.client, approved["id"], spec)) == (409, "PROJECT_FINALIZED")
    # A new plan during review leaves the version under review where it is.
    assert (await _written(creative.client, in_review["id"], spec))["project"]["status"] == "REVIEW"
    assert await _count(admin_db) == 1


async def test_usage_rights_do_not_block_a_storyboard_and_client_material_is_used_in_its_project(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    project = await create_project(creative.client, creative.unit, "Proyek klien")
    revoked = await _asset(admin_db, creative, rights="REVOKED")
    material = await _asset(admin_db, creative, source="CLIENT_PROVIDED", project_id=uuid.UUID(project["id"]))
    await _select(creative, project["id"], revoked, material)
    await _approve_brief(creative, owner, project["id"])

    # Only delivery waits for confirmed rights (DESIGN.md section 5.5).
    written = await _written(creative.client, project["id"], _spec(_scene(revoked), _scene(material)))

    assert written["storyboard"]["total_duration_seconds"] == 25.0


# ---------------------------------------------------------------------- who may read and write
async def test_a_marketing_operator_reads_storyboards_but_does_not_write_them(
    creative: Member, owner: Member, marketing: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project = await _planning(creative, owner, clip)
    written = (await _written(creative.client, project["id"], _spec(_scene(clip))))["storyboard"]
    path = f"{PROJECTS}/{project['id']}/storyboards"

    assert (await _get(marketing.client, path))["items"] == [written]
    assert await _get(marketing.client, f"{path}/{written['id']}") == written
    refused = await _write(marketing.client, project["id"], _spec(_scene(clip, out_s=3)))
    assert error_of(refused) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, marketing.user.id) == (
        "permission_denied",
        "creative.storyboard.create",
        "creative.edit",
    )
    assert await _count(admin_db) == 1


async def test_a_user_without_creative_access_sees_no_storyboard(
    creative: Member, owner: Member, harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project = await _planning(creative, owner, clip)
    written = (await _written(creative.client, project["id"], _spec(_scene(clip))))["storyboard"]
    sales, client = await signed_in(harness, seed_user, "penjualan", ("sales_cs", "CLIENT_SERVICES"))
    path = f"{PROJECTS}/{project['id']}/storyboards"

    attempts: list[tuple[str, Callable[[], Awaitable[httpx.Response]]]] = [
        ("creative.storyboard.list", lambda: client.get(path)),
        ("creative.storyboard.get", lambda: client.get(f"{path}/{written['id']}")),
        ("creative.storyboard.create", lambda: _write(client, project["id"], _spec(_scene(clip)))),
    ]
    for action, attempt in attempts:
        assert error_of(await attempt()) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, sales.id) == ("permission_denied", action, "creative.read")
    assert await _count(admin_db) == 1


async def test_another_units_storyboards_and_another_projects_storyboard_are_not_found(
    creative: Member, owner: Member, stock: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project = await _planning(creative, owner, clip)
    neighbour = await _planning(creative, owner, clip)
    written = (await _written(creative.client, project["id"], _spec(_scene(clip))))["storyboard"]
    path = f"{PROJECTS}/{project['id']}/storyboards"

    for response in (
        await stock.client.get(path),
        await stock.client.get(f"{path}/{written['id']}"),
        await _write(stock.client, project["id"], _spec(_scene(clip))),
        await creative.client.get(f"{PROJECTS}/{neighbour['id']}/storyboards/{written['id']}"),
        await creative.client.get(f"{path}/{uuid.uuid4()}"),
    ):
        assert error_of(response) == (404, "NOT_FOUND")
    assert await _count(admin_db) == 1


# ---------------------------------------------------------------------- the project's assets
async def test_a_storyboard_uses_only_usable_assets_selected_for_its_project(
    creative: Member, owner: Member, stock: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    archived = await _asset(admin_db, creative)
    spoiled = await _asset(admin_db, creative)
    photo = await _asset(admin_db, creative, kind="IMAGE", duration=None)
    project = await _planning(creative, owner, clip, archived, spoiled, photo)
    other = await create_project(creative.client, creative.unit, "Proyek klien lain")
    material = await _asset(admin_db, creative, source="CLIENT_PROVIDED", project_id=uuid.UUID(other["id"]))
    # Selected behind the API's back: the storyboard does not rely on the selection's own checks.
    await admin_db.execute(
        "INSERT INTO app.project_assets (project_id, asset_id, business_unit_id, added_by, added_at) "
        "VALUES ($1, $2, $3, $4, now())",
        uuid.UUID(project["id"]),
        material.id,
        creative.unit,
        creative.user.id,
    )
    archive = await creative.client.post(f"/api/v1/assets/{archived.id}/archive", json={"reason": "Habis"})
    assert archive.status_code == 200, archive.text
    # A later scan found something in a selected clip (stand-in for a rescan).
    await admin_db.execute("UPDATE app.assets SET status = 'QUARANTINED' WHERE id = $1", spoiled.id)
    unselected = await _asset(admin_db, creative)
    theirs = await _asset(admin_db, stock)
    quarantined = await _asset(admin_db, creative, status="QUARANTINED")
    spec = _spec(
        _scene(clip),
        _scene(unselected),
        _scene(theirs),
        _scene(quarantined),  # its version never became current
        _scene(StoredAsset(uuid.uuid4(), uuid.uuid4())),
        _scene(archived),
        _scene(spoiled),
        _scene(material),
        _scene(photo),  # an image used as a video
        music=_music(clip),  # a video used as music
    )

    response = await _write(creative.client, project["id"], spec)

    # Every problem at once. Unknown, another unit's, unselected and not current read the same, and no
    # identifier is echoed.
    assert _invalid(response) == [
        ("scenes.1.asset_version_id", "asset_not_in_project"),
        ("scenes.2.asset_version_id", "asset_not_in_project"),
        ("scenes.3.asset_version_id", "asset_not_in_project"),
        ("scenes.4.asset_version_id", "asset_not_in_project"),
        ("scenes.5.asset_version_id", "asset_archived"),
        ("scenes.6.asset_version_id", "asset_not_ready"),
        ("scenes.7.asset_version_id", "asset_bound_to_other_project"),
        ("scenes.8.kind", "kind_mismatch"),
        ("music.asset_version_id", "kind_mismatch"),
    ]
    assert str(theirs.version_id) not in response.text
    assert await _count(admin_db) == 0
    assert (await _get(creative.client, f"{PROJECTS}/{project['id']}"))["status"] == "BRIEF_APPROVED"
    assert await project_events(admin_db, project["id"], "creative.storyboard.created") == []


async def test_a_timeline_that_does_not_fit_its_clips_or_the_limits_is_refused(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)  # 12.5 seconds
    long_clip = await _asset(admin_db, creative, duration=Decimal("200"))
    photo = await _asset(admin_db, creative, kind="IMAGE", duration=None)
    jingle = await _asset(admin_db, creative, kind="AUDIO", duration=Decimal("2.5"))
    project = await _planning(creative, owner, clip, long_clip, photo, jingle)
    trims = _spec(
        _scene(clip, out_s=13),
        _scene(clip, in_s=13),
        _scene(clip, in_s=12.1),  # 0.4 seconds left
        _scene(clip, in_s=1, out_s=2, transition="CROSSFADE", transition_s=1),
        _scene(clip, out_s=3, transition="CROSSFADE", transition_s=0.5),
    )

    assert _invalid(await _write(creative.client, project["id"], trims)) == [
        ("scenes.0.out_s", "beyond_asset_duration"),
        ("scenes.1.in_s", "beyond_asset_duration"),
        ("scenes.2", "scene_too_short"),
        ("scenes.3", "crossfade_too_long"),
    ]
    assert _invalid(await _write(creative.client, project["id"], _spec(_scene(long_clip)))) == [
        ("scenes", "total_too_long")
    ]
    faded = _spec(_scene(clip, out_s=5), music=_music(jingle, fade_in_s=1, fade_out_s=2))
    assert _invalid(await _write(creative.client, project["id"], faded)) == [("music", "fades_too_long")]
    assert await _count(admin_db) == 0
    # Three minutes exactly is allowed, and so is the shortest scene, played to the end of its clip.
    longest = await _written(creative.client, project["id"], _spec(*[_still(photo, 60)] * 3))
    tail = await _written(creative.client, project["id"], _spec(_scene(clip, in_s=12)))
    assert longest["storyboard"]["total_duration_seconds"] == 180
    assert tail["storyboard"]["total_duration_seconds"] == 0.5


async def test_render_inputs_are_counted_once_per_version_against_the_limit(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    big = await _asset(admin_db, creative, size_bytes=5 * GIB)
    other_big = await _asset(admin_db, creative, size_bytes=5 * GIB)
    project = await _planning(creative, owner, big, other_big)

    too_large = await _write(creative.client, project["id"], _spec(_scene(big), _scene(other_big)))
    repeated = await _write(creative.client, project["id"], _spec(_scene(big), _scene(big, in_s=2)))

    assert _invalid(too_large) == [("scenes", "inputs_too_large")]
    assert repeated.status_code == 201, repeated.text


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            lambda s: s["scenes"][0].update(
                text={"content": f"Promo{BIDI}gratis", "position": "TOP", "size": "S"}
            ),
            [("scenes.0.text.content", "bidi_control_characters")],
        ),
        (lambda s: s["scenes"].extend([s["scenes"][0]] * 30), [("scenes", "too_long")]),
        (lambda s: s.update(output_url="https://example.com/x.mp4"), [("output_url", "extra_forbidden")]),
        (
            lambda s: s["scenes"][0].update(filter="movie=/etc/passwd"),
            [("scenes.0.filter", "extra_forbidden")],
        ),
        (lambda s: s["scenes"][0].update(in_s="1.5"), [("scenes.0.in_s", "decimal_type")]),
        (lambda s: s["scenes"][0].update(keep_audio="true"), [("scenes.0.keep_audio", "bool_type")]),
        (
            lambda s: s["scenes"][0].update(asset_version_id="../original.mp4"),
            [("scenes.0.asset_version_id", "uuid_parsing")],
        ),
        (lambda s: s["scenes"][0].update(transition="CROSSFADE"), [("scenes", "first_scene_crossfade")]),
        (lambda s: s.update(profile="vertical_4k"), [("profile", "enum")]),
    ],
    ids=[
        "bidi",
        "31-scenes",
        "extra-field",
        "extra-scene-field",
        "string-number",
        "string-bool",
        "path",
        "first-crossfade",
        "profile",
    ],
)
async def test_a_malformed_storyboard_is_a_validation_error_and_nothing_is_written(
    change: Callable[[dict[str, Any]], object],
    expected: list[tuple[str, str]],
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
) -> None:
    clip = await _asset(admin_db, creative)
    project = await _planning(creative, owner, clip)
    spec = _spec(_scene(clip))
    change(spec)

    assert field_errors(await _write(creative.client, project["id"], spec)) == expected
    assert await _count(admin_db) == 0


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity", "1e999"])
async def test_a_number_that_is_not_finite_is_a_validation_error(
    literal: str, creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    """Python's JSON reader accepts NaN and Infinity and reads 1e999 as infinity: none of them reaches the
    storyboard (clients that encode strictly, like httpx, cannot even send them)."""
    clip = await _asset(admin_db, creative)
    project = await _planning(creative, owner, clip)
    body = json.dumps(_spec(_scene(clip, audio_volume=0.5)))
    body = body.replace('"audio_volume": 0.5', f'"audio_volume": {literal}')
    assert literal in body

    response = await creative.client.post(
        f"{PROJECTS}/{project['id']}/storyboards", content=body, headers={"content-type": "application/json"}
    )

    assert field_errors(response) == [("scenes.0.audio_volume", "finite_number")]
    assert await _count(admin_db) == 0


async def test_a_storyboard_version_cannot_be_changed_or_deleted(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project = await _planning(creative, owner, clip)
    written = (await _written(creative.client, project["id"], _spec(_scene(clip))))["storyboard"]
    path = f"{PROJECTS}/{project['id']}/storyboards/{written['id']}"

    for response in (
        await creative.client.put(path, json=_spec(_scene(clip, out_s=2))),
        await creative.client.patch(path, json={"profile": "square_1080p"}),
        await creative.client.delete(path),
    ):
        assert error_of(response) == (405, "METHOD_NOT_ALLOWED")
    assert await _get(creative.client, path) == written


# ---------------------------------------------------------------------- writers at the same time
async def test_versions_written_at_once_get_consecutive_numbers_and_plan_the_project_once(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, test_database: TestDatabase
) -> None:
    clip = await _asset(admin_db, creative)
    project = await _planning(creative, owner, clip)

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT 1 FROM app.creative_projects WHERE id = $1 FOR UPDATE",
        [uuid.UUID(project["id"])],
        [_write(creative.client, project["id"], _spec(_scene(clip, out_s=n))) for n in (2, 3, 4)],
    )

    assert [r.status_code for r in responses] == [201] * 3, [r.text for r in responses]
    assert sorted(r.json()["storyboard"]["version_number"] for r in responses) == [1, 2, 3]
    events = await project_events(admin_db, project["id"], "creative.storyboard.created")
    assert [(m["storyboard_version"], m["status_from"]) for _, _, m in events] == [
        (1, "BRIEF_APPROVED"),
        (2, "PLANNED"),
        (3, "PLANNED"),
    ]
    stored = await admin_db.fetchrow(
        "SELECT status, version FROM app.creative_projects WHERE id = $1", uuid.UUID(project["id"])
    )
    assert stored is not None
    assert (stored["status"], stored["version"]) == ("PLANNED", project["version"] + 1)


async def test_an_asset_archived_while_a_storyboard_is_written_is_refused(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, test_database: TestDatabase
) -> None:
    clip = await _asset(admin_db, creative)
    project = await _planning(creative, owner, clip)

    archived, written = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT 1 FROM app.assets WHERE id = $1 FOR UPDATE",
        [clip.id],
        [
            creative.client.post(f"/api/v1/assets/{clip.id}/archive", json={"reason": "Lisensi habis"}),
            _write(creative.client, project["id"], _spec(_scene(clip))),
        ],
    )

    assert archived.status_code == 200, archived.text
    assert _invalid(written) == [("scenes.0.asset_version_id", "asset_archived")]
    assert await _count(admin_db) == 0

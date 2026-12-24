"""``/api/v1/creative-projects/{id}/renders``: render requests checked and queued for the media worker
(docs/phase-2/DESIGN.md sections 5.2, 5.3 and 8; docs/phase-2/IMPLEMENTATION_PLAN.md Task 12). How the worker
renders, checks and records them is tested in ``test_media_render.py``; here the worker's part is written
straight to the database, as are the assets (``tests/support/creative.py``)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest
from app.media_sandbox.qa import QaReport

from tests.conftest import Harness, SeedUser, TestDatabase
from tests.support.agents import signed_in
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.creative import (
    PROJECTS,
    Member,
    StoredAsset,
    finalize,
    insert_asset,
    member,
    planned_project,
    project_events,
    released_together,
    request_render,
    video_scene,
)

# What the worker stores for an output that failed QA (validated by the model the worker uses).
QA_REPORT = QaReport.model_validate(
    {
        "format": {
            "container": "mov,mp4,m4a,3gp,3g2,mj2",
            "video_streams": 1,
            "audio_streams": 1,
            "other_streams": 0,
            "video_codec": "h264",
            "video_profile": "High",
            "pixel_format": "yuv420p",
            "width": 1080,
            "height": 1920,
            "square_pixels": True,
            "frame_rate": "30/1",
            "nominal_frame_rate": "30/1",
            "audio_codec": "aac",
            "sample_rate": 48000,
            "channels": 2,
        },
        "boxes": ["ftyp", "moov", "mdat"],
        "duration_ms": 12500,
        "expected_duration_ms": 12500,
        "still_ms": 0,
        "analysis": {"black_ms": 5000, "frozen_ms": 0, "loudness_lufs": -16.5},
        "failures": ["QA_TOO_MUCH_BLACK"],
        "warnings": [],
    }
).model_dump(mode="json")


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


async def _asset(admin_db: asyncpg.Connection, owner_of: Member, **kwargs: Any) -> StoredAsset:
    return await insert_asset(admin_db, owner_of.unit, owner_of.user.id, **kwargs)


async def _get(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    response = await client.get(path)
    assert response.status_code == 200, response.text
    return dict(response.json())


def _renders(project_id: str) -> str:
    return f"{PROJECTS}/{project_id}/renders"


async def _requested(
    client: httpx.AsyncClient, project_id: str, storyboard_id: str, key: str | None = None
) -> dict[str, Any]:
    response = await request_render(client, project_id, storyboard_id, key)
    assert response.status_code == 202, response.text
    return dict(response.json())


async def _end(
    admin_db: asyncpg.Connection,
    render_id: str,
    status: str,
    *,
    failure_code: str | None = None,
    qa_report: dict[str, Any] | None = None,
) -> None:
    """Stand in for the media worker moving a render on (``app.domains.media.render``)."""
    await admin_db.execute(
        "UPDATE app.render_jobs SET status = $2, failure_code = $3, qa_report = $4::jsonb, "
        "started_at = created_at, updated_at = now(), "
        "finished_at = CASE WHEN $2::varchar IN ('QA_FAILED', 'FAILED') THEN now() END WHERE id = $1",
        uuid.UUID(render_id),
        status,
        failure_code,
        qa_report,
    )


async def _set_status(admin_db: asyncpg.Connection, project_id: str, status: str) -> None:
    await admin_db.execute(
        "UPDATE app.creative_projects SET status = $2 WHERE id = $1", uuid.UUID(project_id), status
    )


async def _count(admin_db: asyncpg.Connection) -> tuple[int, int]:
    """Renders, and render jobs of the media worker."""
    renders = await admin_db.fetchval("SELECT count(*) FROM app.render_jobs")
    jobs = await admin_db.fetchval("SELECT count(*) FROM app.media_jobs WHERE kind = 'RENDER'")
    return int(renders), int(jobs)


async def _project(admin_db: asyncpg.Connection, project_id: str) -> tuple[str, int]:
    row = await admin_db.fetchrow(
        "SELECT status, version FROM app.creative_projects WHERE id = $1", uuid.UUID(project_id)
    )
    assert row is not None
    return row["status"], row["version"]


# ---------------------------------------------------------------------- requesting
async def test_a_render_is_queued_for_the_media_worker_and_the_project_goes_to_editing(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)  # 12.5 seconds, 1000 bytes
    song = await _asset(admin_db, creative, kind="AUDIO", duration=Decimal("95.2"), size_bytes=3000)
    spec = {
        "profile": "square_1080",
        "scenes": [
            video_scene(clip, out_s=6),
            video_scene(clip, in_s=8, transition="CROSSFADE", transition_s=0.5),
        ],
        "music": {"asset_version_id": str(song.version_id), "volume": 0.3, "fade_in_s": 1, "fade_out_s": 2},
    }
    project, storyboard = await planned_project(creative, owner, clip, song, spec=spec)

    response = await request_render(creative.client, project["id"], storyboard["id"], "render-pertama")

    assert response.status_code == 202, response.text
    assert "Idempotent-Replayed" not in response.headers
    render, editing = response.json()["render"], response.json()["project"]
    assert render == {
        "id": render["id"],
        "project_id": project["id"],
        "storyboard_id": storyboard["id"],
        "storyboard_version": 1,
        "profile": "square_1080",  # the storyboard's
        "status": "QUEUED",
        "failure_code": None,
        "qa_report": None,
        "output_version_id": None,
        "output_version_number": None,
        "requested_by": {"id": str(creative.user.id), "display_name": creative.user.display_name},
        "created_at": render["created_at"],
        "started_at": None,
        "finished_at": None,
        "updated_at": render["created_at"],
    }
    assert (editing["status"], editing["version"]) == ("EDITING", project["version"] + 1)
    path = _renders(project["id"])
    assert await _get(creative.client, f"{path}/{render['id']}") == render
    assert await _get(creative.client, path) == {"items": [render], "next_cursor": None}
    job = await admin_db.fetchrow(
        "SELECT business_unit_id, status, attempts, max_attempts FROM app.media_jobs "
        "WHERE kind = 'RENDER' AND target_id = $1",
        uuid.UUID(render["id"]),
    )
    assert job is not None
    assert dict(job) == {
        "business_unit_id": creative.unit,
        "status": "QUEUED",
        "attempts": 0,
        "max_attempts": 3,
    }
    stored = await admin_db.fetchrow(
        "SELECT business_unit_id, idempotency_key, request_fingerprint FROM app.render_jobs WHERE id = $1",
        uuid.UUID(render["id"]),
    )
    assert stored is not None
    assert (stored["business_unit_id"], stored["idempotency_key"]) == (creative.unit, "render-pertama")
    # Identifiers, counts and sizes only. The clip is used twice and counted once.
    assert await project_events(admin_db, project["id"], "creative.render.requested") == [
        (
            "creative.render.requested",
            creative.user.id,
            {
                "render_job_id": render["id"],
                "storyboard_id": storyboard["id"],
                "storyboard_version": 1,
                "profile": "square_1080",
                "total_duration_s": "10.00",  # 6 + 4.5 - the 0.5 crossfade
                "inputs": 2,
                "input_bytes": 4000,
                "status_from": "PLANNED",
                "status_to": "EDITING",
                "version": editing["version"],
            },
        )
    ]


async def test_a_retry_with_the_same_key_returns_the_same_render_whatever_happened_since(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    neighbour, neighbour_storyboard = await planned_project(creative, owner, clip)
    key = "render-ulang-1"
    first = await _requested(creative.client, project["id"], storyboard["id"], key)

    again = await request_render(creative.client, project["id"], storyboard["id"], key)

    assert again.status_code == 202, again.text
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json() == first
    # The worker gave up on it since: the retry says so instead of starting another render.
    await _end(admin_db, first["render"]["id"], "FAILED", failure_code="RENDER_FAILED")
    later = await request_render(creative.client, project["id"], storyboard["id"], key)
    assert later.status_code == 202, later.text
    assert later.headers["Idempotent-Replayed"] == "true"
    assert (later.json()["render"]["id"], later.json()["render"]["status"]) == (
        first["render"]["id"],
        "FAILED",
    )
    assert later.json()["render"]["failure_code"] == "RENDER_FAILED"
    assert await _count(admin_db) == (1, 1)
    assert len(await project_events(admin_db, project["id"], "creative.render.requested")) == 1
    # The same key for another request is a conflict, never a second render...
    second = (
        await creative.client.post(
            f"{PROJECTS}/{project['id']}/storyboards",
            json={"profile": "vertical_1080p", "scenes": [video_scene(clip, out_s=4)]},
        )
    ).json()["storyboard"]
    for response in (
        await request_render(creative.client, project["id"], second["id"], key),
        await request_render(creative.client, neighbour["id"], neighbour_storyboard["id"], key),
    ):
        assert error_of(response) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert await _count(admin_db) == (1, 1)
    # ...and keys are per user: someone else's request with it is a request of its own.
    theirs = await request_render(owner.client, project["id"], storyboard["id"], key)
    assert theirs.status_code == 202, theirs.text
    assert "Idempotent-Replayed" not in theirs.headers
    assert theirs.json()["render"]["id"] != first["render"]["id"]
    assert theirs.json()["render"]["requested_by"]["id"] == str(owner.user.id)


async def test_a_render_request_needs_a_well_formed_idempotency_key(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    cases = {
        None: "missing",
        "short": "string_too_short",
        "x" * 101: "string_too_long",
        "has a space": "invalid",
        "key;DROP TABLE": "invalid",
        "../../render": "invalid",
    }
    for key, code in cases.items():
        headers = {} if key is None else {"Idempotency-Key": key}
        response = await creative.client.post(
            _renders(project["id"]), json={"storyboard_id": storyboard["id"]}, headers=headers
        )
        assert field_errors(response) == [("Idempotency-Key", code)], key
    assert await _count(admin_db) == (0, 0)
    assert await _project(admin_db, project["id"]) == ("PLANNED", project["version"])


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({}, [("storyboard_id", "missing")]),
        ({"storyboard_id": "../storyboards/1"}, [("storyboard_id", "uuid_parsing")]),
        ({"storyboard_id": None}, [("storyboard_id", "uuid_type")]),
        ("STORYBOARD", [("profile", "extra_forbidden")]),
        ("OUTPUT", [("output_key", "extra_forbidden")]),
    ],
    ids=["missing", "path", "null", "profile", "output-key"],
)
async def test_a_render_request_names_a_storyboard_and_nothing_else(
    body: Any,
    expected: list[tuple[str, str]],
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
) -> None:
    """The profile is the storyboard's, and where the output goes is the worker's to decide."""
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    if body == "STORYBOARD":
        body = {"storyboard_id": storyboard["id"], "profile": "landscape_1080p"}
    elif body == "OUTPUT":
        body = {"storyboard_id": storyboard["id"], "output_key": "other-unit/render.mp4"}

    response = await creative.client.post(
        _renders(project["id"]), json=body, headers={"Idempotency-Key": "render-badan-1"}
    )

    assert field_errors(response) == expected
    assert await _count(admin_db) == (0, 0)


# ---------------------------------------------------------------------- one at a time, as the project allows
async def test_a_project_renders_one_storyboard_at_a_time(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    first = await _requested(creative.client, project["id"], storyboard["id"])
    render_id = first["render"]["id"]

    for status, project_status in (("QUEUED", "EDITING"), ("RENDERING", "EDITING"), ("QA", "QA")):
        await _end(admin_db, render_id, status)
        await _set_status(admin_db, project["id"], project_status)
        refused = await request_render(creative.client, project["id"], storyboard["id"])
        assert error_of(refused) == (409, "RENDER_ALREADY_ACTIVE"), status
    assert await _count(admin_db) == (1, 1)

    # Once it has ended (here: QA failed, and the worker sent the project back to editing) the next one may
    # start. EDITING stays EDITING.
    await _end(admin_db, render_id, "QA_FAILED", failure_code="QA_TOO_MUCH_BLACK", qa_report=QA_REPORT)
    await _set_status(admin_db, project["id"], "EDITING")
    version = (await _project(admin_db, project["id"]))[1]
    second = await _requested(creative.client, project["id"], storyboard["id"])
    assert (second["project"]["status"], second["project"]["version"]) == ("EDITING", version)
    assert await _count(admin_db) == (2, 2)
    events = await project_events(admin_db, project["id"], "creative.render.requested")
    assert [(m["status_from"], m["status_to"]) for _, _, m in events] == [
        ("PLANNED", "EDITING"),
        ("EDITING", "EDITING"),
    ]


async def test_requests_at_the_same_time_make_one_render(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, test_database: TestDatabase
) -> None:
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    lock = "SELECT 1 FROM app.creative_projects WHERE id = $1 FOR UPDATE"

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        lock,
        [uuid.UUID(project["id"])],
        [request_render(creative.client, project["id"], storyboard["id"]) for _ in range(3)],
    )

    assert sorted(r.status_code for r in responses) == [202, 409, 409], [r.text for r in responses]
    assert [error_of(r) for r in responses if r.status_code == 409] == [(409, "RENDER_ALREADY_ACTIVE")] * 2
    assert await _count(admin_db) == (1, 1)
    assert len(await project_events(admin_db, project["id"], "creative.render.requested")) == 1
    assert await _project(admin_db, project["id"]) == ("EDITING", project["version"] + 1)


async def test_retries_at_the_same_time_return_one_render(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, test_database: TestDatabase
) -> None:
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT 1 FROM app.creative_projects WHERE id = $1 FOR UPDATE",
        [uuid.UUID(project["id"])],
        [
            request_render(creative.client, project["id"], storyboard["id"], "render-bersamaan")
            for _ in range(2)
        ],
    )

    assert [r.status_code for r in responses] == [202, 202], [r.text for r in responses]
    assert sorted(r.headers.get("Idempotent-Replayed", "") for r in responses) == ["", "true"]
    assert responses[0].json()["render"] == responses[1].json()["render"]
    assert await _count(admin_db) == (1, 1)


async def test_the_storyboard_is_checked_again_against_the_assets_as_they_are_now(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    spoiled = await _asset(admin_db, creative)
    dropped = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip, spoiled, dropped)
    archived = await creative.client.post(
        f"/api/v1/assets/{clip.id}/archive", json={"reason": "Lisensi habis"}
    )
    assert archived.status_code == 200, archived.text
    # A later scan found something in the clip (stand-in for a rescan).
    await admin_db.execute("UPDATE app.assets SET status = 'QUARANTINED' WHERE id = $1", spoiled.id)
    removed = await creative.client.delete(f"{PROJECTS}/{project['id']}/assets/{dropped.id}")
    assert removed.status_code == 204, removed.text

    response = await request_render(creative.client, project["id"], storyboard["id"])

    assert error_of(response) == (409, "STORYBOARD_INVALID")
    assert [(e["field"], e["code"]) for e in response.json()["field_errors"]] == [
        ("scenes.0.asset_version_id", "asset_archived"),
        ("scenes.1.asset_version_id", "asset_not_ready"),
        ("scenes.2.asset_version_id", "asset_not_in_project"),
    ]
    assert await _count(admin_db) == (0, 0)
    assert await _project(admin_db, project["id"]) == ("PLANNED", project["version"])
    assert await project_events(admin_db, project["id"], "creative.render.requested") == []


async def test_a_render_may_be_requested_while_planning_editing_or_in_review(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    await _set_status(admin_db, project["id"], "REVIEW")

    requested = await _requested(creative.client, project["id"], storyboard["id"])

    # A new render of a version under review takes the project back to editing (and is no decision: the
    # revision round is a review decision's to start, Task 14).
    assert (requested["project"]["status"], requested["project"]["version"]) == (
        "EDITING",
        project["version"] + 1,
    )
    events = await project_events(admin_db, project["id"], "creative.render.requested")
    assert [(m["status_from"], m["status_to"]) for _, _, m in events] == [("REVIEW", "EDITING")]


@pytest.mark.parametrize(
    ("status", "code"),
    [
        ("GENERATING", "INVALID_PROJECT_TRANSITION"),
        ("QA", "INVALID_PROJECT_TRANSITION"),  # (QA without an active render: fail closed)
        ("APPROVED", "PROJECT_FINALIZED"),
        ("DELIVERED", "PROJECT_FINALIZED"),
    ],
)
async def test_a_render_is_refused_where_the_project_does_not_allow_one(
    status: str, code: str, creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    if status in ("APPROVED", "DELIVERED"):
        await finalize(admin_db, project["id"], clip.version_id)
    await _set_status(admin_db, project["id"], status)

    response = await request_render(creative.client, project["id"], storyboard["id"])

    assert error_of(response) == (409, code)
    assert await _count(admin_db) == (0, 0)
    assert await _project(admin_db, project["id"]) == (status, project["version"])


# ---------------------------------------------------------------------- who may request and read
async def test_a_marketing_operator_reads_renders_but_does_not_request_them(
    creative: Member, owner: Member, marketing: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    render = (await _requested(creative.client, project["id"], storyboard["id"]))["render"]
    await _end(admin_db, render["id"], "FAILED", failure_code="RENDER_FAILED")
    path = _renders(project["id"])

    listed = await _get(marketing.client, path)
    assert [item["id"] for item in listed["items"]] == [render["id"]]
    assert (await _get(marketing.client, f"{path}/{render['id']}"))["status"] == "FAILED"
    refused = await request_render(marketing.client, project["id"], storyboard["id"])
    assert error_of(refused) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, marketing.user.id) == (
        "permission_denied",
        "creative.render.request",
        "creative.edit",
    )
    assert await _count(admin_db) == (1, 1)


async def test_a_user_without_creative_access_sees_no_render(
    creative: Member, owner: Member, harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    render = (await _requested(creative.client, project["id"], storyboard["id"]))["render"]
    finance, client = await signed_in(harness, seed_user, "keuangan", ("finance", "CLIENT_SERVICES"))
    path = _renders(project["id"])

    attempts: list[tuple[str, Callable[[], Awaitable[httpx.Response]]]] = [
        ("creative.render.list", lambda: client.get(path)),
        ("creative.render.get", lambda: client.get(f"{path}/{render['id']}")),
        ("creative.render.request", lambda: request_render(client, project["id"], storyboard["id"])),
    ]
    for action, attempt in attempts:
        assert error_of(await attempt()) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, finance.id) == ("permission_denied", action, "creative.read")
    assert await _count(admin_db) == (1, 1)


async def test_another_units_renders_and_another_projects_render_are_not_found(
    creative: Member, owner: Member, stock: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    neighbour, neighbour_storyboard = await planned_project(creative, owner, clip)
    render = (await _requested(creative.client, project["id"], storyboard["id"]))["render"]
    path = _renders(project["id"])

    for response in (
        await stock.client.get(path),
        await stock.client.get(f"{path}/{render['id']}"),
        await request_render(stock.client, project["id"], storyboard["id"]),
        await creative.client.get(f"{_renders(neighbour['id'])}/{render['id']}"),
        await creative.client.get(f"{path}/{uuid.uuid4()}"),
        # A storyboard of another project, or none at all, is not this project's to render.
        await request_render(creative.client, neighbour["id"], storyboard["id"]),
        await request_render(creative.client, neighbour["id"], str(uuid.uuid4())),
    ):
        assert error_of(response) == (404, "NOT_FOUND")
    assert await _count(admin_db) == (1, 1)
    assert neighbour_storyboard["id"] != storyboard["id"]


async def test_a_render_cannot_be_changed_or_deleted_through_the_api(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    render = (await _requested(creative.client, project["id"], storyboard["id"]))["render"]
    path = f"{_renders(project['id'])}/{render['id']}"

    for response in (
        await creative.client.put(path, json={"status": "SUCCEEDED"}),
        await creative.client.patch(path, json={"status": "SUCCEEDED"}),
        await creative.client.delete(path),
    ):
        assert error_of(response) == (405, "METHOD_NOT_ALLOWED")
    assert await _get(creative.client, path) == render


# ---------------------------------------------------------------------- reading
async def test_renders_are_listed_newest_first_with_how_each_one_ended(
    creative: Member, owner: Member, admin_db: asyncpg.Connection
) -> None:
    clip = await _asset(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    failed = (await _requested(creative.client, project["id"], storyboard["id"]))["render"]
    await _end(admin_db, failed["id"], "FAILED", failure_code="ASSET_UNAVAILABLE")
    rejected = (await _requested(creative.client, project["id"], storyboard["id"]))["render"]
    await _end(admin_db, rejected["id"], "QA_FAILED", failure_code="QA_TOO_MUCH_BLACK", qa_report=QA_REPORT)
    queued = (await _requested(creative.client, project["id"], storyboard["id"]))["render"]
    path = _renders(project["id"])

    page = await _get(creative.client, f"{path}?limit=2")
    rest = await _get(creative.client, f"{path}?limit=2&cursor={page['next_cursor']}")

    assert [item["id"] for item in page["items"]] == [queued["id"], rejected["id"]]
    assert [item["id"] for item in rest["items"]] == [failed["id"]]
    assert rest["next_cursor"] is None
    assert page["items"][1]["qa_report"] == QA_REPORT
    assert (page["items"][1]["status"], page["items"][1]["failure_code"]) == (
        "QA_FAILED",
        "QA_TOO_MUCH_BLACK",
    )
    assert (rest["items"][0]["status"], rest["items"][0]["failure_code"]) == ("FAILED", "ASSET_UNAVAILABLE")
    assert rest["items"][0]["finished_at"] is not None
    assert error_of(await creative.client.get(f"{path}?cursor=not-a-cursor")) == (400, "VALIDATION_FAILED")

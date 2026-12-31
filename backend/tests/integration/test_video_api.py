"""``/api/v1/stock/videos`` and ``/api/v1/stock/video-versions`` (docs/phase-7/DESIGN.md section 11): what the
screens of automatic video send and are told. The rules themselves are tested in ``test_video_projects``."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.video.director.base import Call, DirectorError, DirectorReply, DirectorRequest

from tests.conftest import Harness, SeedUser
from tests.support.agents import signed_in
from tests.support.video_desk import SCRIPT, VideoDesk, open_desk, simulated

VIDEOS = "/api/v1/stock/videos"
VERSIONS = "/api/v1/stock/video-versions"


@pytest.fixture
async def desk(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> VideoDesk:
    return await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser) -> httpx.AsyncClient:
    _, client = await signed_in(harness, seed_user, "screen", ("stock_operator", "STOCK_VIDEO"))
    return client


def key() -> dict[str, str]:
    return {"Idempotency-Key": f"screen-{uuid.uuid4()}"}


def body(desk: VideoDesk, **fields: Any) -> dict[str, Any]:
    return {
        "business_unit_id": str(desk.unit),
        "script": SCRIPT,
        "purpose": "SOCIAL",
        "format": "vertical",
        "seconds": None,
        **fields,
    }


async def created(client: httpx.AsyncClient, desk: VideoDesk, **fields: Any) -> dict[str, Any]:
    response = await client.post(VIDEOS, json=body(desk, **fields), headers=key())
    assert response.status_code == 201, response.text
    detail: dict[str, Any] = response.json()
    return detail


# ---------------------------------------------------------------- the whole way
async def test_a_video_is_asked_for_watched_and_revised(desk: VideoDesk, operator: httpx.AsyncClient) -> None:
    detail = await created(operator, desk, seconds=12)
    assert (detail["script"], detail["purpose"], detail["format"], detail["seconds"]) == (
        SCRIPT,
        "SOCIAL",
        "vertical",
        12,
    )
    [version] = detail["versions"]
    assert (version["number"], version["status"], version["cost_usd"]) == (1, "QUEUED", "0.00000000")
    assert (version["can_cancel"], version["can_retry"], version["can_revise"]) == (True, False, False)

    await desk.finish(uuid.UUID(version["id"]))
    detail = (await operator.get(f"{VIDEOS}/{detail['id']}")).json()
    [version] = detail["versions"]
    assert (detail["status"], version["status"], version["review"]) == ("REVIEW", "READY", "DONE")
    assert (version["can_cancel"], version["can_retry"], version["can_revise"]) == (False, False, True)
    assert [scene["state"] for scene in version["scenes"]] == ["WRITTEN"] * 3
    assert version["cost_usd"] == "0.30000000"  # as text: a plan, drawings, three scenes and a look
    assert version["requested_by"]["display_name"]

    url = await operator.get(f"{VERSIONS}/{version['id']}/media-url")
    assert url.status_code == 200, url.text
    assert url.json()["expires_in_seconds"] == 300

    revised = await operator.post(
        f"{VIDEOS}/{detail['id']}/versions",
        json={"base_version_id": version["id"], "text": "Gelasnya lebih besar", "scene": 2},
        headers=key(),
    )
    assert revised.status_code == 201, revised.text
    second = revised.json()["versions"][0]
    assert (second["number"], second["base_number"], second["instruction"], second["instruction_scene"]) == (
        2,
        1,
        "Gelasnya lebih besar",
        2,
    )

    page = (await operator.get(VIDEOS, params={"business_unit_id": str(desk.unit)})).json()
    [item] = page["items"]
    assert (item["id"], item["latest"]["number"], item["latest"]["status"]) == (detail["id"], 2, "QUEUED")
    assert page["next_cursor"] is None
    assert "script" not in item


async def test_repeating_a_request_makes_no_second_video(
    desk: VideoDesk, operator: httpx.AsyncClient
) -> None:
    headers = key()
    first = await operator.post(VIDEOS, json=body(desk), headers=headers)
    again = await operator.post(VIDEOS, json=body(desk), headers=headers)
    assert (first.status_code, again.status_code) == (201, 201)
    assert first.json()["id"] == again.json()["id"]
    assert "idempotent-replayed" not in first.headers
    assert again.headers["idempotent-replayed"] == "true"
    other = await operator.post(VIDEOS, json=body(desk, seconds=20), headers=headers)
    assert (other.status_code, other.json()["code"]) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert (await operator.post(VIDEOS, json=body(desk))).status_code == 400


async def test_the_scenes_say_how_far_they_are(desk: VideoDesk, operator: httpx.AsyncClient) -> None:
    detail = await created(operator, desk)
    seen: list[list[str]] = []

    async def look(request: DirectorRequest) -> DirectorReply:
        shown = (await operator.get(f"{VIDEOS}/{detail['id']}")).json()
        seen.append([scene["state"] for scene in shown["versions"][0]["scenes"]])
        return await simulated(request)

    desk.director.will(Call.SCENE, look, look, look)
    await desk.work()
    assert seen == [
        ["WRITING", "WAITING", "WAITING"],
        ["WRITTEN", "WRITING", "WAITING"],
        ["WRITTEN", "WRITTEN", "WRITING"],
    ]


async def test_a_version_that_stopped_says_why_and_goes_on(
    desk: VideoDesk, operator: httpx.AsyncClient
) -> None:
    detail = await created(operator, desk)
    desk.director.will(Call.PLAN, DirectorError("http_400", transient=False, status=400))
    await desk.work()
    [version] = (await operator.get(f"{VIDEOS}/{detail['id']}")).json()["versions"]
    assert (version["status"], version["failure_code"]) == ("FAILED", "MODEL_ERROR")
    assert version["failure_message"].startswith("Layanan AI menolak")
    assert (version["can_cancel"], version["can_retry"], version["can_revise"]) == (False, True, False)

    going = await operator.post(f"{VERSIONS}/{version['id']}/retry")
    assert (going.status_code, going.json()["versions"][0]["status"]) == (200, "PLANNING")
    again = await operator.post(f"{VERSIONS}/{version['id']}/retry")
    assert (again.status_code, again.json()["code"]) == (409, "VERSION_NOT_FAILED")

    stopped = await operator.post(f"{VERSIONS}/{version['id']}/cancel")
    assert (stopped.status_code, stopped.json()["versions"][0]["status"]) == (200, "CANCELLED")
    assert stopped.json()["versions"][0]["can_retry"] is False


async def test_a_paused_ai_is_said_not_hidden(
    desk: VideoDesk, operator: httpx.AsyncClient, admin_db: asyncpg.Connection
) -> None:
    detail = await created(operator, desk)
    assert detail["ai_paused"] is False
    await admin_db.execute("UPDATE app.agent_controls SET all_runs_paused = true, reason = 'uji'")
    assert (await operator.get(f"{VIDEOS}/{detail['id']}")).json()["ai_paused"] is True


async def test_whether_the_ai_looked_at_the_pictures_is_said(
    desk: VideoDesk, operator: httpx.AsyncClient
) -> None:
    ready = await desk.finished()

    async def review_of(text: str, base: uuid.UUID) -> tuple[uuid.UUID, str]:
        revised = await desk.revise(ready.project_id, base, text)
        shown = (await operator.get(f"{VIDEOS}/{ready.project_id}")).json()["versions"][0]
        assert (shown["id"], shown["review"]) == (str(revised.version_id), "PENDING")
        await desk.finish(revised.version_id)
        shown = (await operator.get(f"{VIDEOS}/{ready.project_id}")).json()["versions"][0]
        assert shown["status"] == "READY"
        return revised.version_id, shown["review"]

    recoloured, review = await review_of("Warna latarnya jadi hijau", ready.version_id)
    assert review == "NOT_NEEDED"  # every drawing is as it was
    desk.director.will(Call.REVIEW, DirectorError("http_400", transient=False, status=400))
    _, review = await review_of("Adegan 2 lebih cerah", recoloured)
    assert review == "SKIPPED"


# ---------------------------------------------------------------- the price
SEEN = {"watched": True, "nobody_elses": True, "knows_ai": True}


async def test_a_watched_video_becomes_final_and_opens_again(
    desk: VideoDesk, operator: httpx.AsyncClient
) -> None:
    ready = await desk.finished()
    project, version = f"{VIDEOS}/{ready.project_id}", f"{VERSIONS}/{ready.version_id}"
    [shown] = (await operator.get(project)).json()["versions"]
    assert (shown["can_finalize"], shown["can_redraw"], shown["file_removed"]) == (True, False, False)

    answer = await operator.post(f"{version}/finalize", json=SEEN | {"knows_ai": False})
    assert (answer.status_code, answer.json()["field_errors"]) == (
        400,
        [{"field": "knows_ai", "code": "MUST_BE_CONFIRMED"}],
    )
    answer = await operator.post(f"{version}/finalize", json=SEEN | {"watched": "true"})
    assert (answer.status_code, answer.json()["code"]) == (400, "VALIDATION_FAILED")

    answer = await operator.post(f"{version}/finalize", json=SEEN)
    assert answer.status_code == 200, answer.text
    detail = answer.json()
    assert (detail["status"], detail["can_reopen"]) == ("FINALIZING", False)
    [final] = detail["finals"]
    assert (final["status"], final["version_number"], final["asset_id"]) == ("WORKING", 1, None)
    again = await operator.post(f"{version}/finalize", json=SEEN)
    assert (again.status_code, again.json()["code"]) == (409, "FINAL_IN_PROGRESS")

    file = await desk.file_final(ready.project_id)
    detail = (await operator.get(project)).json()
    assert (detail["status"], detail["can_reopen"]) == ("FINAL", True)
    [final] = detail["finals"]
    assert (final["asset_version_id"], final["rights_status"], final["asset_row_version"]) == (
        str(file),
        "UNCONFIRMED",
        1,
    )
    listed = (await operator.get(VIDEOS, params={"status": "FINAL"})).json()["items"]
    assert [item["id"] for item in listed] == [str(ready.project_id)]

    detail = (await operator.post(f"{project}/reopen")).json()
    assert (detail["status"], [one["status"] for one in detail["finals"]]) == ("REVIEW", ["DONE"])
    again = await operator.post(f"{project}/reopen")
    assert (again.status_code, again.json()["code"]) == (409, "VIDEO_NOT_FINAL")


async def test_a_removed_file_is_asked_for_again(desk: VideoDesk, operator: httpx.AsyncClient) -> None:
    ready = await desk.finished()
    version = f"{VERSIONS}/{ready.version_id}"
    refused = await operator.post(f"{version}/redraw")
    assert (refused.status_code, refused.json()["code"]) == (409, "VERSION_HAS_FILE")
    await desk.admin.execute(
        "UPDATE app.video_versions SET storage_key = NULL, files_removed_at = now() WHERE id = $1",
        ready.version_id,
    )
    refused = await operator.get(f"{version}/media-url")
    assert (refused.status_code, refused.json()["code"]) == (409, "VERSION_FILE_REMOVED")

    detail = (await operator.post(f"{version}/redraw")).json()

    assert (detail["status"], detail["versions"][0]["status"]) == ("WORKING", "DRAWING")


async def test_the_price_is_said_before_it_is_spent(desk: VideoDesk, operator: httpx.AsyncClient) -> None:
    asked = {"business_unit_id": str(desk.unit), "seconds": 45}
    answer = await operator.post(f"{VIDEOS}/estimate", json=asked)
    assert answer.status_code == 200, answer.text
    price = answer.json()
    assert (price["low_usd"], price["high_usd"], price["basis"]) == ("2.50000000", "4.00000000", "TABLE")
    assert (price["version_limit_usd"], price["daily_limit_usd"]) == ("5.00000000", "8.00000000")
    assert price["spent_today_usd"] == "0.00000000"
    ready = await desk.finished()
    revision = {"business_unit_id": str(desk.unit), "base_version_id": str(ready.version_id)}
    price = (await operator.post(f"{VIDEOS}/estimate", json=revision)).json()
    assert (price["low_usd"], price["high_usd"]) == ("0.10000000", "0.60000000")


# ---------------------------------------------------------------- who may
@pytest.mark.parametrize(
    ("role", "unit", "listed", "seen", "made"),
    [
        ("owner", None, 200, 200, 201),
        ("administrator", None, 200, 200, 201),
        ("viewer_auditor", "STOCK_VIDEO", 200, 200, 403),
        ("finance", "STOCK_VIDEO", 403, 403, 403),
        ("marketing_operator", "STOCK_VIDEO", 403, 403, 403),
        ("sales_cs", "CLIENT_SERVICES", 403, 403, 403),
        ("stock_operator", "CLIENT_SERVICES", 403, 404, 403),  # what is not theirs does not exist
    ],
)
async def test_who_may_read_and_who_may_spend(
    desk: VideoDesk,
    harness: Harness,
    seed_user: SeedUser,
    role: str,
    unit: str | None,
    listed: int,
    seen: int,
    made: int,
) -> None:
    ready = await desk.finished()
    project, version = f"{VIDEOS}/{ready.project_id}", f"{VERSIONS}/{ready.version_id}"
    _, client = await signed_in(harness, seed_user, role.replace("_", "-"), (role, unit))

    answer = await client.get(VIDEOS, params={"business_unit_id": str(desk.unit)})
    assert answer.status_code == listed, answer.text
    assert (await client.get(project)).status_code == seen
    assert (await client.get(f"{version}/media-url")).status_code == seen

    answer = await client.post(VIDEOS, json=body(desk), headers=key())
    assert answer.status_code == made, answer.text
    answer = await client.post(f"{VIDEOS}/estimate", json={"business_unit_id": str(desk.unit)})
    assert answer.status_code == (200 if made == 201 else made)
    revision = {"base_version_id": str(ready.version_id), "text": "Lebih cerah"}
    answers = [
        await client.post(f"{version}/cancel"),
        await client.post(f"{version}/retry"),
        await client.post(f"{version}/redraw"),
        await client.post(f"{project}/reopen"),
        await client.post(f"{version}/finalize", json=SEEN),
        await client.post(f"{project}/versions", json=revision, headers=key()),
    ]
    refused = 404 if seen == 404 else 403
    # A finished version that has its file: there is nothing to stop, to go on with or to open. The final
    # file is being made when the revision is asked for.
    expected = [409, 409, 409, 409, 200, 409] if made == 201 else [refused] * 6
    assert [one.status_code for one in answers] == expected


@pytest.mark.parametrize(
    ("fields", "field", "code"),
    [
        ({"script": "pendek"}, "script", "TOO_SHORT"),
        ({"purpose": "STOCK", "format": "square"}, "format", "FORMAT_NOT_FOR_PURPOSE"),
        ({"seconds": 61}, "seconds", "OUT_OF_RANGE"),
    ],
)
async def test_a_request_that_cannot_be_made_names_its_field(
    desk: VideoDesk, operator: httpx.AsyncClient, fields: dict[str, Any], field: str, code: str
) -> None:
    response = await operator.post(VIDEOS, json=body(desk, **fields), headers=key())
    assert (response.status_code, response.json()["code"]) == (400, "VALIDATION_FAILED")
    assert {"field": field, "code": code} in [
        {"field": one["field"], "code": one["code"]} for one in response.json()["field_errors"]
    ]


@pytest.mark.parametrize("fields", [{"purpose": "FILM"}, {"extra": 1}, {"seconds": "20"}, {"script": None}])
async def test_a_request_of_another_shape_is_refused(
    desk: VideoDesk, operator: httpx.AsyncClient, fields: dict[str, Any]
) -> None:
    response = await operator.post(VIDEOS, json=body(desk, **fields), headers=key())
    assert (response.status_code, response.json()["code"]) == (400, "VALIDATION_FAILED")

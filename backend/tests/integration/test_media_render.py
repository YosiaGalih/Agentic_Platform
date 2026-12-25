"""RENDER jobs in the media worker (docs/phase-2/DESIGN.md sections 5.2, 5.3 and 8;
docs/phase-2/IMPLEMENTATION_PLAN.md Task 12): a storyboard requested through the API is rendered by the real
sandbox, scanned by clamd, checked again by the worker and stored as the next version of the project's output,
with its inputs recorded. Failures end the render with a code, the project back to EDITING (to REVIEW when
the render was requested in review and its version is still undecided), and nothing of the render left in
storage.

The successful paths upload real media and run the real sandbox (``make test-services``); failures decided
before the sandbox runs use assets written straight to the database (``tests/support/creative.py``).

The members work in the KOPI_RETAIL unit: a full-resolution download of a Client Services studio project
waits for its client video and payment (Phase 4, ``test_client_gates.py``), not the subject here."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import uuid
from typing import Any

import asyncpg
import pytest
from app.domains.media.context import MediaContext
from app.domains.media.errors import LeaseLost, SpoolFull
from app.domains.media.jobs import MediaJobKind, claim_media_job
from app.domains.media.render import RENDER_NAMESPACE, RenderProcessor
from app.domains.media.spool import SandboxRun, SpoolClient, Workspace
from app.infrastructure.storage import BUCKETS, content_disposition
from app.media_sandbox.protocol import JobEnvelope, QaStep
from app.media_worker import MediaWorker

from tests.conftest import Harness, SeedUser
from tests.support import media_files, sandbox
from tests.support.assets import fetch_signed
from tests.support.creative import (
    PROJECTS,
    Member,
    StoredAsset,
    insert_asset,
    member,
    planned_project,
    request_render,
    video_scene,
)
from tests.support.media import Factory, Uploader, keys_under, read_object
from tests.support.storage import TestStorage
from tests.support.versions import record_version

F = sandbox.FIXTURES
OUTPUT_NAMES = ("output.mp4", "thumb.jpg", "preview.mp4")
Pixel = tuple[int, int, int]


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "KOPI_RETAIL")


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


# ----------------------------------------------------------------------------------------------- helpers
async def ingested(
    worker: MediaWorker,
    uploader: Uploader,
    admin_db: asyncpg.Connection,
    data: bytes,
    filename: str,
    mime: str,
    kind: str,
    **fields: Any,
) -> StoredAsset:
    """Upload a file through the API and let the worker accept it (READY)."""
    upload = await uploader.upload(data, filename, mime, kind, **fields)
    assert await worker.run_once()
    status = await admin_db.fetchval("SELECT status FROM app.assets WHERE id = $1", upload.asset_id)
    assert status == "READY", status
    return StoredAsset(upload.asset_id, upload.version_id)


async def renderable(admin_db: asyncpg.Connection, owner_of: Member, **fields: Any) -> StoredAsset:
    """A READY video written straight to the database, described as the worker describes one; its original
    is not in storage."""
    asset = await insert_asset(admin_db, owner_of.unit, owner_of.user.id, **fields)
    await admin_db.execute(
        "UPDATE app.asset_versions SET display_width = 320, display_height = 240, has_audio = true "
        "WHERE id = $1",
        asset.version_id,
    )
    return asset


async def requested(member_: Member, project: dict[str, Any], storyboard: dict[str, Any]) -> uuid.UUID:
    response = await request_render(member_.client, project["id"], storyboard["id"])
    assert response.status_code == 202, response.text
    return uuid.UUID(response.json()["render"]["id"])


async def render_row(admin_db: asyncpg.Connection, render_id: uuid.UUID) -> asyncpg.Record:
    row = await admin_db.fetchrow("SELECT * FROM app.render_jobs WHERE id = $1", render_id)
    assert row is not None
    return row


async def project_row(admin_db: asyncpg.Connection, project: dict[str, Any]) -> asyncpg.Record:
    row = await admin_db.fetchrow(
        "SELECT * FROM app.creative_projects WHERE id = $1", uuid.UUID(project["id"])
    )
    assert row is not None
    return row


async def render_notifications(
    admin_db: asyncpg.Connection, project: dict[str, Any]
) -> list[tuple[Any, ...]]:
    rows = await admin_db.fetch(
        "SELECT kind, title, body, recipient_user_id FROM app.notifications WHERE link_path = $1 "
        "AND kind LIKE 'RENDER_%' ORDER BY created_at, kind",
        f"/studio/{project['id']}",
    )
    return [tuple(row) for row in rows]


async def render_audit(admin_db: asyncpg.Connection, project: dict[str, Any]) -> list[asyncpg.Record]:
    return list(
        await admin_db.fetch(
            "SELECT action, outcome, reason_code, actor_type, actor_user_id, business_unit_id, safe_metadata "
            "FROM app.audit_logs WHERE resource_type = 'creative_project' AND resource_id = $1 "
            "AND action IN ('creative.render.succeeded', 'creative.render.failed') ORDER BY seq",
            project["id"],
        )
    )


async def job_row(admin_db: asyncpg.Connection, render_id: uuid.UUID) -> asyncpg.Record:
    row = await admin_db.fetchrow(
        "SELECT status, attempts, max_attempts, last_error_code FROM app.media_jobs "
        "WHERE kind = 'RENDER' AND target_id = $1",
        render_id,
    )
    assert row is not None
    return row


def render_prefix(unit: uuid.UUID, project: dict[str, Any], render_id: uuid.UUID) -> str:
    """Where a render's files go: under the project's output asset (made by its first render) and the version
    the render makes, both derived from ids (``RenderTarget``)."""
    asset_id = uuid.uuid5(RENDER_NAMESPACE, f"output-asset/{project['id']}")
    return f"{unit}/{asset_id}/{uuid.uuid5(RENDER_NAMESPACE, f'version/{render_id}')}"


def frame_at(video: bytes, seconds: str, width: int, height: int) -> list[list[Pixel]]:
    """The picture of ``video`` at ``seconds``, scaled down to ``width`` x ``height`` by the sandbox's FFmpeg:
    RGB rows."""
    probe = {"op": "probe", "input": "video.mp4", "demuxer": "mov", "expected_kind": "VIDEO"}
    layout = sandbox.submit({"video.mp4": video}, [probe])
    try:
        sandbox.wait_for_result(layout, timeout_s=120)
        source = f"/spool/{layout.input('video.mp4').relative_to(sandbox.SPOOL_DIR)}"
        target = f"/spool/{layout.output('frame.rgb').relative_to(sandbox.SPOOL_DIR)}"
        decoded = sandbox.docker_exec(
            "/usr/local/bin/ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-ss",
            seconds,
            "-i",
            source,
            "-frames:v",
            "1",
            "-vf",
            f"scale={width}:{height}:flags=area",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            target,
        )
        assert decoded.returncode == 0, decoded.stderr
        data = layout.output("frame.rgb").read_bytes()
    finally:
        sandbox.remove(layout)
    assert len(data) == width * height * 3
    pixels = [(data[i], data[i + 1], data[i + 2]) for i in range(0, len(data), 3)]
    return [pixels[row * width : (row + 1) * width] for row in range(height)]


def colour(pixel: Pixel) -> str:
    red, green, blue = pixel
    if red < 60 and green > 200 and blue > 200:
        return "cyan"
    if red > 200 and green < 60 and blue < 60:
        return "red"
    return "other"


def photo_scene(asset: StoredAsset, **fields: Any) -> dict[str, Any]:
    scene: dict[str, Any] = {
        "asset_version_id": str(asset.version_id),
        "kind": "IMAGE",
        "duration_s": 1.5,
        "fit": "FIT",
        "keep_audio": False,
        "audio_volume": 0,
        "transition": "CUT",
        "transition_s": 0.5,
    }
    scene.update(fields)
    return scene


@dataclasses.dataclass
class SpoolStandIn:
    """The worker's spool with one call replaced: everything else goes to the real spool."""

    real: SpoolClient
    ensure_space_error: Exception | None = None
    forge_qa: bool = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)

    def ensure_space(self, bytes_needed: int) -> None:
        if self.ensure_space_error is not None:
            raise self.ensure_space_error
        self.real.ensure_space(bytes_needed)

    async def run(self, workspace: Workspace, envelope: JobEnvelope, *, wait_s: float) -> SandboxRun:
        run = await self.real.run(workspace, envelope, wait_s=wait_s)
        if not self.forge_qa or not any(isinstance(step, QaStep) for step in envelope.steps):
            return run
        # A compromised sandbox: the video is black from start to end, and the QA step still says it passed.
        steps = list(run.result.steps)
        report = dict(steps[2].report)
        analysis = dict(report["analysis"])  # type: ignore[arg-type]
        analysis["black_ms"] = report["expected_duration_ms"]
        report["analysis"] = analysis
        steps[2] = steps[2].model_copy(update={"report": report})
        return SandboxRun(run.result.model_copy(update={"steps": tuple(steps)}), run.outputs)


def stand_in(ctx: MediaContext, **changes: Any) -> MediaContext:
    return dataclasses.replace(ctx, spool=SpoolStandIn(ctx.spool, **changes))  # type: ignore[arg-type]


# ------------------------------------------------------------------------------------------- success
async def test_a_storyboard_becomes_the_next_version_of_the_projects_output(
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
) -> None:
    worker = MediaWorker(make_context())
    uploader = Uploader(creative.client, creative.user.id, creative.unit, test_storage)
    clip = await ingested(
        worker, uploader, admin_db, (F / "clip_a.mp4").read_bytes(), "kedai.mp4", "video/mp4", "VIDEO"
    )
    photo = await ingested(
        worker, uploader, admin_db, (F / "photo.png").read_bytes(), "menu.png", "image/png", "IMAGE"
    )
    rotated = await ingested(
        worker, uploader, admin_db, (F / "clip_rotated.mp4").read_bytes(), "barista.mp4", "video/mp4", "VIDEO"
    )
    song = await ingested(
        worker,
        uploader,
        admin_db,
        (F / "music.mp3").read_bytes(),
        "lagu.mp3",
        "audio/mpeg",
        "AUDIO",
        license_note="Musik bebas royalti, lisensi #42",
    )
    spec = {
        "profile": "vertical_1080p",
        "scenes": [
            video_scene(clip),
            photo_scene(photo, transition="CROSSFADE"),
            # A phone clip, upright on a vertical video: it fills the frame from 3.0 s to the end.
            video_scene(rotated, transition="CROSSFADE", audio_volume=0.5),
        ],
        "music": {
            "asset_version_id": str(song.version_id),
            "volume": 0.5,
            "fade_in_s": 0.3,
            "fade_out_s": 0.5,
        },
    }
    project, storyboard = await planned_project(creative, owner, clip, photo, rotated, song, spec=spec)
    render_id = await requested(creative, project, storyboard)

    assert await worker.run_once()

    render = await render_row(admin_db, render_id)
    version_id = uuid.uuid5(RENDER_NAMESPACE, f"version/{render_id}")
    asset_id = uuid.uuid5(RENDER_NAMESPACE, f"output-asset/{project['id']}")
    assert (render["status"], render["failure_code"], render["output_version_id"]) == (
        "SUCCEEDED",
        None,
        version_id,
    )
    assert render["started_at"] is not None
    assert render["finished_at"] is not None
    assert render["tool_versions"]["ffmpeg"]
    qa = render["qa_report"]
    # 2 + 1.5 + 2 seconds, two crossfades of half a second; the photo is alone for half a second.
    assert (qa["expected_duration_ms"], qa["still_ms"], qa["failures"]) == (4500, 500, [])
    assert abs(qa["duration_ms"] - 4500) <= 100
    assert set(qa["warnings"]) <= {"QA_LOUDNESS_OUT_OF_RANGE"}
    assert qa["boxes"][:2] == ["ftyp", "moov"]

    stored = await project_row(admin_db, project)
    assert (stored["status"], stored["output_asset_id"]) == ("REVIEW", asset_id)
    output = await admin_db.fetchrow("SELECT * FROM app.assets WHERE id = $1", asset_id)
    assert output is not None
    assert (output["kind"], output["source"], output["status"]) == ("RENDER_OUTPUT", "RENDERED", "READY")
    assert (output["title"], output["created_by"], output["current_version_id"]) == (
        project["title"],
        None,
        version_id,
    )
    assert output["bound_project_id"] is None

    version = await admin_db.fetchrow("SELECT * FROM app.asset_versions WHERE id = $1", version_id)
    assert version is not None
    assert (version["asset_id"], version["version_number"], version["provenance"]) == (asset_id, 1, "RENDER")
    assert (version["render_job_id"], version["upload_intent_id"], version["scan_status"]) == (
        render_id,
        None,
        "CLEAN",
    )
    assert (version["mime_type"], version["extension"]) == ("video/mp4", "mp4")
    assert (version["display_width"], version["display_height"], version["has_audio"]) == (1080, 1920, True)
    assert abs(float(version["duration_seconds"]) - 4.5) <= 0.1
    assert version["scanner_engine"]
    assert version["scanner_signatures"]
    assert version["ffmpeg_version"]
    prefix = f"{creative.unit}/{asset_id}/{version_id}"
    assert (version["storage_key"], version["thumbnail_key"], version["preview_key"]) == (
        f"{prefix}/output.mp4",
        f"{prefix}/thumb.jpg",
        f"{prefix}/preview.mp4",
    )
    video = read_object(test_storage, BUCKETS.media, version["storage_key"])
    assert video is not None
    assert (len(video), hashlib.sha256(video).hexdigest()) == (version["size_bytes"], version["sha256"])
    assert video[4:12] == b"ftypisom"
    assert keys_under(test_storage, BUCKETS.media, prefix) == sorted(
        f"{prefix}/{name}" for name in OUTPUT_NAMES
    )

    # Upright: the rotated clip is cyan at its top and red at its bottom (9 x 16: 120 x 120 pixels each).
    picture = frame_at(video, "4.0", 9, 16)
    assert (colour(picture[0][4]), colour(picture[15][4])) == ("cyan", "red")

    inputs = await admin_db.fetch(
        "SELECT input_version_id, input_asset_id, input_kind, source_at_render, license_note_at_render, "
        "business_unit_id FROM app.version_inputs WHERE output_version_id = $1 "
        "ORDER BY input_kind, input_asset_id",
        version_id,
    )
    expected_inputs = sorted(
        [
            (song.version_id, song.id, "AUDIO", "OWN", "Musik bebas royalti, lisensi #42", creative.unit),
            (photo.version_id, photo.id, "IMAGE", "OWN", None, creative.unit),
            (clip.version_id, clip.id, "VIDEO", "OWN", None, creative.unit),
            (rotated.version_id, rotated.id, "VIDEO", "OWN", None, creative.unit),
        ],
        key=lambda row: (row[2], row[1]),
    )
    assert [tuple(row) for row in inputs] == expected_inputs

    assert await render_notifications(admin_db, project) == [
        ("RENDER_SUCCEEDED", "Render selesai", f"{project['title']} v1", creative.user.id)
    ]
    (event,) = await render_audit(admin_db, project)
    assert (event["action"], event["outcome"], event["reason_code"]) == (
        "creative.render.succeeded",
        "SUCCESS",
        None,
    )
    assert (event["actor_type"], event["actor_user_id"], event["business_unit_id"]) == (
        "SYSTEM",
        None,
        creative.unit,
    )
    metadata = event["safe_metadata"]
    assert (metadata["render_job_id"], metadata["output_version_id"]) == (str(render_id), str(version_id))
    assert (metadata["version_number"], metadata["inputs"], metadata["status_to"]) == (1, 4, "REVIEW")

    # Another render from REVIEW: the next version of the same output, the first one kept.
    second_id = await requested(creative, project, storyboard)
    assert await worker.run_once()

    second = await render_row(admin_db, second_id)
    second_version = uuid.uuid5(RENDER_NAMESPACE, f"version/{second_id}")
    assert (second["status"], second["output_version_id"]) == ("SUCCEEDED", second_version)
    numbers = await admin_db.fetch(
        "SELECT id, version_number FROM app.asset_versions WHERE asset_id = $1 ORDER BY version_number",
        asset_id,
    )
    assert [tuple(row) for row in numbers] == [(version_id, 1), (second_version, 2)]
    after = await admin_db.fetchrow(
        "SELECT current_version_id, version FROM app.assets WHERE id = $1", asset_id
    )
    assert after is not None
    assert (after["current_version_id"], after["version"]) == (second_version, output["version"] + 1)
    assert (await project_row(admin_db, project))["status"] == "REVIEW"
    assert read_object(test_storage, BUCKETS.media, version["storage_key"]) == video
    assert [row[2] for row in await render_notifications(admin_db, project)] == [
        f"{project['title']} v1",
        f"{project['title']} v2",
    ]

    # Read back through the API: newest first; the inputs in the order the storyboard first uses them.
    path = f"{PROJECTS}/{project['id']}/versions"
    listed = (await creative.client.get(path)).json()["items"]
    assert [(item["id"], item["latest"]) for item in listed] == [
        (str(second_version), True),
        (str(version_id), False),
    ]
    detail = (await creative.client.get(f"{path}/{version_id}")).json()
    assert [item["version_id"] for item in detail["inputs"]] == [
        str(asset.version_id) for asset in (clip, photo, rotated, song)
    ]
    assert detail["inputs"][3]["license_note"] == "Musik bebas royalti, lisensi #42"
    assert detail["qa_report"] == qa
    saved = await creative.client.post(f"{path}/{version_id}/media-url", json={"purpose": "DOWNLOAD"})
    assert saved.status_code == 200, saved.text
    fetched = await fetch_signed(test_storage, saved.json()["url"])
    assert (fetched.status_code, fetched.content) == (200, video)
    assert fetched.headers["content-type"] == "video/mp4"
    assert fetched.headers["content-disposition"] == content_disposition(
        "attachment", f"{project['title']} v1.mp4"
    )


async def test_a_render_that_fails_qa_ends_with_its_report_and_no_version(
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
) -> None:
    worker = MediaWorker(make_context())
    uploader = Uploader(creative.client, creative.user.id, creative.unit, test_storage)
    black = await ingested(
        worker, uploader, admin_db, media_files.png(64, 48, level=0), "hitam.png", "image/png", "IMAGE"
    )
    spec = {"profile": "square_1080", "scenes": [photo_scene(black, duration_s=3)]}
    project, storyboard = await planned_project(creative, owner, black, spec=spec)
    render_id = await requested(creative, project, storyboard)

    assert await worker.run_once()

    render = await render_row(admin_db, render_id)
    assert (render["status"], render["failure_code"], render["output_version_id"]) == (
        "QA_FAILED",
        "QA_TOO_MUCH_BLACK",
        None,
    )
    assert render["qa_report"]["failures"] == ["QA_TOO_MUCH_BLACK"]
    assert "error" not in render["qa_report"]
    assert render["tool_versions"]["ffmpeg"]
    stored = await project_row(admin_db, project)
    assert (stored["status"], stored["output_asset_id"]) == ("EDITING", None)
    assert (
        await admin_db.fetchval("SELECT count(*) FROM app.asset_versions WHERE render_job_id = $1", render_id)
        == 0
    )
    assert keys_under(test_storage, BUCKETS.media, render_prefix(creative.unit, project, render_id)) == []
    assert await render_notifications(admin_db, project) == [
        ("RENDER_FAILED", "Render gagal", f"{project['title']} (kode QA_TOO_MUCH_BLACK)", creative.user.id)
    ]
    (event,) = await render_audit(admin_db, project)
    assert (event["action"], event["outcome"], event["reason_code"]) == (
        "creative.render.failed",
        "FAILED",
        "QA_TOO_MUCH_BLACK",
    )
    metadata = event["safe_metadata"]
    assert (metadata["status"], metadata["failures"]) == ("QA_FAILED", ["QA_TOO_MUCH_BLACK"])
    assert (metadata["status_from"], metadata["status_to"]) == ("QA", "EDITING")


# ------------------------------------------------------------------------ a render requested in review
async def _decide(
    reviewer: Member, project: dict[str, Any], version_id: uuid.UUID, decision: str, note: str | None = None
) -> int:
    body: dict[str, Any] = {"decision": decision} | ({} if note is None else {"note": note})
    response = await reviewer.client.post(
        f"{PROJECTS}/{project['id']}/versions/{version_id}/decisions", json=body
    )
    return response.status_code


async def test_a_render_requested_in_review_that_fails_qa_puts_the_project_back_in_review(
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
) -> None:
    """A version waits for review and another render is requested meanwhile (DESIGN section 5.2): when that
    render fails, the version under review is still the latest and still undecided, so the project goes back
    to REVIEW, where a reviewer can decide on it, not to EDITING, where nobody could."""
    worker = MediaWorker(make_context())
    uploader = Uploader(creative.client, creative.user.id, creative.unit, test_storage)
    clip = await renderable(admin_db, creative)
    black = await ingested(
        worker, uploader, admin_db, media_files.png(64, 48, level=0), "hitam.png", "image/png", "IMAGE"
    )
    spec = {"profile": "vertical_1080p", "scenes": [video_scene(clip)]}
    project, storyboard = await planned_project(creative, owner, clip, black, spec=spec)
    first = await record_version(make_context(), await requested(creative, project, storyboard))
    assert (await project_row(admin_db, project))["status"] == "REVIEW"
    written = await creative.client.post(
        f"{PROJECTS}/{project['id']}/storyboards",
        json={"profile": "square_1080", "scenes": [photo_scene(black, duration_s=3)]},
    )
    assert written.status_code == 201, written.text
    render_id = await requested(creative, project, written.json()["storyboard"])
    assert (await project_row(admin_db, project))["status"] == "EDITING"

    assert await worker.run_once()

    render = await render_row(admin_db, render_id)
    assert (render["status"], render["failure_code"]) == ("QA_FAILED", "QA_TOO_MUCH_BLACK")
    stored = await project_row(admin_db, project)
    assert stored["status"] == "REVIEW"
    assert (
        await admin_db.fetchval(
            "SELECT current_version_id FROM app.assets WHERE id = $1", stored["output_asset_id"]
        )
        == first
    )
    failed = (await render_audit(admin_db, project))[-1]
    assert (failed["action"], failed["reason_code"]) == ("creative.render.failed", "QA_TOO_MUCH_BLACK")
    assert (failed["safe_metadata"]["status_from"], failed["safe_metadata"]["status_to"]) == ("QA", "REVIEW")
    assert await _decide(owner, project, first, "APPROVE") == 201
    assert (await project_row(admin_db, project))["approved_version_id"] == first


async def test_a_render_requested_in_review_that_fails_before_qa_puts_the_project_back_in_review(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    """Failed before QA (the project still EDITING): back to REVIEW as well."""
    clip = await renderable(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    first = await record_version(make_context(), await requested(creative, project, storyboard))
    render_id = await requested(creative, project, storyboard)

    assert await MediaWorker(stand_in(make_context(), ensure_space_error=ValueError("a bug"))).run_once()

    assert (await render_row(admin_db, render_id))["failure_code"] == "RENDER_ERROR"
    assert (await project_row(admin_db, project))["status"] == "REVIEW"
    failed = (await render_audit(admin_db, project))[-1]
    assert (failed["safe_metadata"]["status_from"], failed["safe_metadata"]["status_to"]) == (
        "EDITING",
        "REVIEW",
    )
    assert await _decide(owner, project, first, "REQUEST_CHANGES", "Logo kurang besar") == 201
    assert (await project_row(admin_db, project))["status"] == "EDITING"


@pytest.mark.parametrize("decided", ["changes requested", "approved and reopened"])
async def test_a_failed_render_after_a_decision_leaves_the_project_in_editing(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory, decided: str
) -> None:
    """Once a reviewer decided on the latest version, the project waits for a new one in EDITING: a failed
    render does not put a decided version back in front of a reviewer."""
    clip = await renderable(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    first = await record_version(make_context(), await requested(creative, project, storyboard))
    if decided == "changes requested":
        assert await _decide(owner, project, first, "REQUEST_CHANGES", "Logo kurang besar") == 201
    else:
        assert await _decide(owner, project, first, "APPROVE") == 201
        reopened = await owner.client.post(
            f"{PROJECTS}/{project['id']}/reopen", json={"reason": "Klien minta warna logo diganti"}
        )
        assert reopened.status_code == 200, reopened.text
    assert (await project_row(admin_db, project))["status"] == "EDITING"
    render_id = await requested(creative, project, storyboard)

    assert await MediaWorker(stand_in(make_context(), ensure_space_error=ValueError("a bug"))).run_once()

    assert (await render_row(admin_db, render_id))["failure_code"] == "RENDER_ERROR"
    assert (await project_row(admin_db, project))["status"] == "EDITING"
    failed = (await render_audit(admin_db, project))[-1]
    assert (failed["safe_metadata"]["status_from"], failed["safe_metadata"]["status_to"]) == (
        "EDITING",
        "EDITING",
    )


async def test_a_qa_pass_its_measures_contradict_fails_the_render_and_removes_what_was_stored(
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
) -> None:
    ctx = make_context()
    uploader = Uploader(creative.client, creative.user.id, creative.unit, test_storage)
    clip = await ingested(
        MediaWorker(ctx),
        uploader,
        admin_db,
        (F / "clip_a.mp4").read_bytes(),
        "kedai.mp4",
        "video/mp4",
        "VIDEO",
    )
    project, storyboard = await planned_project(creative, owner, clip)
    render_id = await requested(creative, project, storyboard)
    # What an earlier attempt of the render could have stored before the worker stopped.
    prefix = render_prefix(creative.unit, project, render_id)
    for name in OUTPUT_NAMES:
        await asyncio.to_thread(
            test_storage.s3(test_storage.root).put_object,
            Bucket=BUCKETS.media,
            Key=f"{prefix}/{name}",
            Body=b"old",
        )

    assert await MediaWorker(stand_in(ctx, forge_qa=True)).run_once()

    render = await render_row(admin_db, render_id)
    assert (render["status"], render["failure_code"], render["qa_report"]) == (
        "FAILED",
        "SANDBOX_RESULT_INVALID",
        None,
    )
    assert render["tool_versions"]["ffmpeg"]  # the render ran
    assert (await project_row(admin_db, project))["status"] == "EDITING"
    assert await admin_db.fetchval("SELECT count(*) FROM app.assets WHERE kind = 'RENDER_OUTPUT'") == 0
    assert keys_under(test_storage, BUCKETS.media, prefix) == []
    assert [row[0] for row in await render_notifications(admin_db, project)] == ["RENDER_FAILED"]
    (event,) = await render_audit(admin_db, project)
    assert (event["reason_code"], event["safe_metadata"]["status_from"]) == ("SANDBOX_RESULT_INVALID", "QA")


# ------------------------------------------------------------------------- failures before the sandbox
async def test_an_input_archived_after_the_request_fails_the_render(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    clip = await renderable(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    render_id = await requested(creative, project, storyboard)
    await admin_db.execute(
        "UPDATE app.assets SET archived_at = now(), archived_by = $2, archive_reason = 'Ditarik' "
        "WHERE id = $1",
        clip.id,
        creative.user.id,
    )

    assert await MediaWorker(make_context()).run_once()

    render = await render_row(admin_db, render_id)
    assert (render["status"], render["failure_code"]) == ("FAILED", "ASSET_UNAVAILABLE")
    assert render["started_at"] is not None
    assert render["finished_at"] is not None
    assert (await project_row(admin_db, project))["status"] == "EDITING"
    assert (await job_row(admin_db, render_id))["status"] == "DONE"
    assert [row[2] for row in await render_notifications(admin_db, project)] == [
        f"{project['title']} (kode ASSET_UNAVAILABLE)"
    ]
    (event,) = await render_audit(admin_db, project)
    assert (event["outcome"], event["reason_code"], event["actor_type"]) == (
        "FAILED",
        "ASSET_UNAVAILABLE",
        "SYSTEM",
    )
    assert (event["safe_metadata"]["status_from"], event["safe_metadata"]["status_to"]) == (
        "EDITING",
        "EDITING",
    )


@pytest.mark.parametrize(
    ("stored", "code"),
    [
        pytest.param(None, "INPUT_NOT_FOUND", id="the original is gone"),
        pytest.param(b"x" * 1000, "INPUT_INTEGRITY_FAILED", id="storage serves other bytes"),
        pytest.param(b"x" * 999, "INPUT_INTEGRITY_FAILED", id="storage serves fewer bytes"),
    ],
)
async def test_an_original_that_is_not_the_accepted_file_fails_the_render(
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
    stored: bytes | None,
    code: str,
) -> None:
    clip = await renderable(admin_db, creative)
    key = f"{creative.unit}/{clip.id}/{clip.version_id}/original.mp4"
    if stored is not None:
        await asyncio.to_thread(
            test_storage.s3(test_storage.root).put_object, Bucket=BUCKETS.media, Key=key, Body=stored
        )
    project, storyboard = await planned_project(creative, owner, clip)
    render_id = await requested(creative, project, storyboard)

    assert await MediaWorker(make_context()).run_once()

    render = await render_row(admin_db, render_id)
    assert (render["status"], render["failure_code"]) == ("FAILED", code)
    assert (await project_row(admin_db, project))["status"] == "EDITING"


async def test_a_render_that_is_no_longer_active_is_skipped(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    clip = await renderable(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    render_id = await requested(creative, project, storyboard)
    await admin_db.execute(
        "UPDATE app.render_jobs SET status = 'FAILED', failure_code = 'RENDER_UNAVAILABLE', "
        "finished_at = now() WHERE id = $1",
        render_id,
    )

    assert await MediaWorker(make_context()).run_once()

    assert (await job_row(admin_db, render_id))["status"] == "DONE"
    assert (await render_row(admin_db, render_id))["failure_code"] == "RENDER_UNAVAILABLE"
    assert await render_notifications(admin_db, project) == []
    assert await render_audit(admin_db, project) == []


# ------------------------------------------------------------------------------------- dead jobs
async def test_a_render_waits_for_space_and_fails_when_its_attempts_run_out(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    clip = await renderable(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    render_id = await requested(creative, project, storyboard)
    worker = MediaWorker(stand_in(make_context(), ensure_space_error=SpoolFull("SPOOL_FULL")))

    assert await worker.run_once()

    job = await job_row(admin_db, render_id)
    assert (job["status"], job["attempts"], job["last_error_code"]) == ("QUEUED", 1, "SPOOL_FULL")
    assert (await render_row(admin_db, render_id))["status"] == "RENDERING"  # retried later
    await admin_db.execute(
        "UPDATE app.media_jobs SET run_after = now() - interval '1 second', attempts = max_attempts - 1 "
        "WHERE target_id = $1",
        render_id,
    )

    assert await worker.run_once()

    assert (await job_row(admin_db, render_id))["status"] == "DEAD"
    render = await render_row(admin_db, render_id)
    assert (render["status"], render["failure_code"]) == ("FAILED", "RENDER_UNAVAILABLE")
    assert (await project_row(admin_db, project))["status"] == "EDITING"
    assert [row[0] for row in await render_notifications(admin_db, project)] == ["RENDER_FAILED"]


async def test_a_bug_buries_the_job_and_fails_the_render(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    clip = await renderable(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    render_id = await requested(creative, project, storyboard)

    assert await MediaWorker(stand_in(make_context(), ensure_space_error=ValueError("a bug"))).run_once()

    job = await job_row(admin_db, render_id)
    assert (job["status"], job["last_error_code"]) == ("DEAD", "VALUE_ERROR")
    render = await render_row(admin_db, render_id)
    assert (render["status"], render["failure_code"]) == ("FAILED", "RENDER_ERROR")
    assert (await project_row(admin_db, project))["status"] == "EDITING"


async def test_the_reclaim_fails_a_render_no_job_will_finish(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    clip = await renderable(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    render_id = await requested(creative, project, storyboard)
    other_project, other_storyboard = await planned_project(creative, owner, clip)
    waiting = await requested(creative, other_project, other_storyboard)
    # The job died and the failure that should have followed did not happen (the worker stopped).
    await admin_db.execute(
        "UPDATE app.media_jobs SET status = 'DEAD', last_error_code = 'SPOOL_FULL' WHERE target_id = $1",
        render_id,
    )

    await MediaWorker(make_context()).reclaim()

    render = await render_row(admin_db, render_id)
    assert (render["status"], render["failure_code"]) == ("FAILED", "RENDER_UNAVAILABLE")
    assert (await project_row(admin_db, project))["status"] == "EDITING"
    assert (await render_row(admin_db, waiting))["status"] == "QUEUED"  # its job will run it
    assert await RenderProcessor(make_context()).stranded() == []


async def test_a_claim_that_lost_its_lease_writes_nothing(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    clip = await renderable(admin_db, creative)
    project, storyboard = await planned_project(creative, owner, clip)
    render_id = await requested(creative, project, storyboard)
    ctx = make_context()
    async with ctx.database.session() as session:
        job = await claim_media_job(
            session,
            worker_id=ctx.worker_id,
            now=ctx.clock.now(),
            lease_seconds=ctx.settings.media_job_lease_seconds,
            kinds=(MediaJobKind.RENDER,),
        )
        await session.commit()
    assert job is not None
    # Another worker reclaimed the job meanwhile.
    await admin_db.execute("UPDATE app.media_jobs SET lease_token = gen_random_uuid() WHERE id = $1", job.id)

    with pytest.raises(LeaseLost):
        await RenderProcessor(ctx).handle(job)

    assert (await render_row(admin_db, render_id))["status"] == "QUEUED"
    assert await render_notifications(admin_db, project) == []

"""A video from its script to the file, and its revision, as an operator gets it (docs/phase-7/DESIGN.md
section 17, M1): the terminal command, the agent worker with the simulated director, the media worker, the
real sandbox, the virus scanner and storage. Nothing here stands in for anything but the AI.

Needs the test services (``make test-services``)."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from app import video_cli
from app.cli import build_parser
from app.domains.video.director.scripted import ScriptedDirector
from app.domains.video.steps import VideoSteps
from app.media_worker import MediaWorker

from tests.conftest import Harness, SeedUser
from tests.support.agents import make_worker
from tests.support.assets import fetch_signed
from tests.support.media import Factory
from tests.support.storage import TestStorage
from tests.support.video_desk import VideoDesk, open_desk

SCRIPT = (
    "Pagi di Buka Tutup dimulai jam enam. Susu segar dan gula aren bertemu espresso. "
    "Mampir sebelum jam sepuluh, ada harga pagi."
)


@pytest.fixture
async def desk(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> VideoDesk:
    return await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])


async def test_a_script_becomes_a_video_and_a_revision_changes_one_scene(
    harness: Harness,
    desk: VideoDesk,
    make_context: Factory,
    test_storage: TestStorage,
    tmp_path: Path,
) -> None:
    agent = VideoSteps(make_worker(harness, director=ScriptedDirector()).ctx)
    media = MediaWorker(make_context())

    async def command(*args: str) -> dict[str, Any]:
        parsed = build_parser().parse_args(("video", *args, "--as", "stock@kbt.test"))
        code, report = await video_cli.run(parsed, harness.settings)
        assert code == 0, report
        return dict(json.loads(json.dumps(report, default=str)))

    async def workers(version: str) -> asyncpg.Record:
        for _ in range(60):
            worked = await agent.run_once()
            if not (await media.run_once() or worked):
                break
        row = await desk.version(uuid.UUID(version))
        assert row["status"] == "READY", dict(row)
        return row

    async def watched(project: str, number: int, row: Mapping[str, Any]) -> dict[str, Any]:
        """The file behind the address of ``show`` is the one the worker checked."""
        shown = await command("show", project)
        assert shown["watch"]["version"] == number
        answer = await fetch_signed(test_storage, shown["watch"]["url"])
        assert answer.headers["content-type"] == "video/mp4"
        assert hashlib.sha256(answer.content).hexdigest() == row["sha256"]
        assert len(answer.content) == row["size_bytes"]
        newest: dict[str, Any] = shown["versions"][0]
        assert (newest["number"], newest["simulated"], newest["failure_code"]) == (number, True, None)
        assert Decimal(newest["cost_usd"]) == 0
        return newest

    script = tmp_path / "naskah.txt"
    script.write_text(SCRIPT, encoding="utf-8")
    created = await command(
        "create", "--purpose", "social", "--format", "square", "--script-file", str(script)
    )
    project, first = created["project"], created["version"]
    before = await workers(first)
    newest = await watched(project, 1, before)
    assert len(newest["scenes"]) == 3
    assert abs(sum(Decimal(scene["seconds"]) for scene in newest["scenes"]) - before["duration_seconds"]) < 1

    revised = await command("revise", first, "--text", "Latar adegan ini lebih gelap", "--scene", "2")
    second = revised["version"]
    after = await workers(second)
    newest = await watched(project, 2, after)
    assert [scene["action"] for scene in newest["scenes"]] == ["TETAP", "UBAH", "TETAP"]
    assert after["sha256"] != before["sha256"]
    old, new = [
        [scene["data_sha256"] for scene in await desk.scenes(uuid.UUID(version))]
        for version in (first, second)
    ]
    same = [one == other for one, other in zip(old, new, strict=True)]
    assert same == [True, False, True]
    assert len(set(old)) == 3

    kinds = await desk.admin.fetch(
        "SELECT kind, link_path FROM app.notifications WHERE recipient_user_id = $1", desk.person.user_id
    )
    assert [(row["kind"], row["link_path"]) for row in kinds] == [
        ("VIDEO_READY", f"/stock/videos/{project}")
    ] * 2
    assert await desk.media_jobs(uuid.UUID(second)) == []

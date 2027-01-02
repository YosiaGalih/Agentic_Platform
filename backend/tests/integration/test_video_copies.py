"""COPY_VIDEO jobs in the media worker (docs/phase-10/DESIGN.md section 6): what goes out for a video is its
film packed anew by the real sandbox (``make test-services``), the same pictures and sound, without the place,
the phone, the time or a word of the original in it. The original stays as it is."""

from __future__ import annotations

import hashlib
import io
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from app.domains.media.container import names_a_place, require_plain
from app.domains.media.context import unit_context
from app.domains.media.copy_requests import queue_copy
from app.infrastructure.storage import BUCKETS
from app.media_worker import MediaWorker

from tests.conftest import Harness, SeedUser
from tests.support.creative import Member, insert_asset, member
from tests.support.media import Factory, Uploader, keys_under, read_object
from tests.support.storage import TestStorage

MEDIA = Path(__file__).parents[1] / "fixtures" / "media"
PHONE = (MEDIA / "clip_phone.mov").read_bytes()
WORDS = (b"RAHASIA-TEMPAT", b"HP Contoh", b"106.8272", b"x264")


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


async def ask(harness: Harness, unit: uuid.UUID, version: uuid.UUID) -> uuid.UUID | None:
    async with harness.services.database.session(rls=unit_context(unit)) as session:
        copy = await queue_copy(
            session, business_unit_id=unit, asset_version_id=version, is_photo=False, now=harness.clock.now()
        )
        await session.commit()
    return copy


async def row_of(admin_db: asyncpg.Connection, copy: uuid.UUID | None) -> asyncpg.Record:
    row = await admin_db.fetchrow("SELECT * FROM app.photo_copies WHERE id = $1", copy)
    assert row is not None
    return row


async def told(admin_db: asyncpg.Connection, copy: uuid.UUID | None) -> list[tuple[Any, ...]]:
    rows = await admin_db.fetch(
        "SELECT action, outcome, reason_code FROM app.audit_logs WHERE resource_type = 'video_copy' "
        "AND resource_id = $1 ORDER BY occurred_at",
        str(copy),
    )
    return [tuple(row) for row in rows]


async def test_a_phone_video_goes_out_as_it_looks_and_without_its_place(
    harness: Harness,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
) -> None:
    worker = MediaWorker(make_context())
    upload = await Uploader(owner.client, owner.user.id, owner.unit, test_storage).upload(
        PHONE, "barista.mov", "video/quicktime", "VIDEO"
    )
    assert await worker.run_once()  # taken into the library
    copy = await ask(harness, owner.unit, upload.version_id)
    assert await ask(harness, owner.unit, upload.version_id) is None  # one live copy of a file

    assert await worker.run_once()

    row = await row_of(admin_db, copy)
    assert (row["status"], row["error_code"]) == ("READY", None)
    assert (row["kind"], row["width"], row["height"]) == ("VIDEO", 240, 320)  # still standing
    assert row["storage_key"] == f"video-copies/{owner.unit}/{copy}.mov"
    stored = read_object(test_storage, BUCKETS.media, row["storage_key"])
    assert stored is not None
    assert (len(stored), hashlib.sha256(stored).hexdigest()) == (row["size_bytes"], row["sha256"])
    for words in WORDS:
        assert words in PHONE
        assert words not in stored
    require_plain(io.BytesIO(stored))
    assert not names_a_place(io.BytesIO(stored))
    middle = PHONE.index(b"mdat") + 20_000
    assert PHONE[middle : middle + 300] in stored  # the pictures were not compressed again
    assert await told(admin_db, copy) == [("video.copy.ready", "SUCCESS", None)]
    source = await admin_db.fetchval(
        "SELECT storage_key FROM app.asset_versions WHERE id = $1", upload.version_id
    )
    assert read_object(test_storage, BUCKETS.media, source) == PHONE


@pytest.mark.parametrize(
    ("name", "mime", "status", "code"),
    [
        # What was cut away is still in the file, and would go out with it.
        ("clip_trimmed.mp4", "video/mp4", "FAILED", "VIDEO_HIDES_PICTURES"),
        # The second sound is left out, and does not count for the length.
        ("clip_two_sounds.mov", "video/quicktime", "READY", None),
    ],
)
async def test_what_an_editor_left_in_the_file(
    harness: Harness,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
    name: str,
    mime: str,
    status: str,
    code: str | None,
) -> None:
    worker = MediaWorker(make_context())
    upload = await Uploader(owner.client, owner.user.id, owner.unit, test_storage).upload(
        (MEDIA / name).read_bytes(), name, mime, "VIDEO"
    )
    assert await worker.run_once()
    copy = await ask(harness, owner.unit, upload.version_id)
    assert await worker.run_once()
    row = await row_of(admin_db, copy)
    assert (row["status"], row["error_code"]) == (status, code)


async def test_a_video_storage_lost_says_so_and_may_be_asked_for_again(
    harness: Harness,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
) -> None:
    lost = await insert_asset(admin_db, owner.unit, owner.user.id)
    copy = await ask(harness, owner.unit, lost.version_id)
    assert await MediaWorker(make_context()).run_once()
    row = await row_of(admin_db, copy)
    assert (row["status"], row["error_code"], row["storage_key"]) == ("FAILED", "VIDEO_SOURCE_MISSING", None)
    assert await told(admin_db, copy) == [("video.copy.failed", "FAILED", "VIDEO_SOURCE_MISSING")]
    assert keys_under(test_storage, BUCKETS.media, f"video-copies/{owner.unit}/{copy}") == []
    assert await ask(harness, owner.unit, lost.version_id) not in (None, copy)


async def test_a_copy_whose_worker_died_fails(
    harness: Harness, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    lost = await insert_asset(admin_db, owner.unit, owner.user.id)
    copy = await ask(harness, owner.unit, lost.version_id)
    await admin_db.execute("UPDATE app.media_jobs SET status = 'DEAD' WHERE target_id = $1", copy)
    await MediaWorker(make_context()).reclaim()  # nothing will make it any more
    row = await row_of(admin_db, copy)
    assert (row["status"], row["error_code"]) == ("FAILED", "VIDEO_UNAVAILABLE")

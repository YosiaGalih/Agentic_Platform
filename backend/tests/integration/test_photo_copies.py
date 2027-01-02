"""COPY_PHOTO jobs in the media worker (docs/phase-8/DESIGN.md section 8; IMPLEMENTATION_PLAN.md, decision 5):
what goes out for a photo is a copy made by the real sandbox (``make test-services``), upright, at most
2160 px, on white, without the place, the camera or a word of the original in it. The original stays as it
is. A copy that cannot be made says why and may be asked for again."""

from __future__ import annotations

import hashlib
import io
import uuid
from typing import Any

import asyncpg
import pytest
from app.domains.media.context import unit_context
from app.domains.media.copies import CopyOutcome, CopyProcessor
from app.domains.media.copy_requests import queue_copy
from app.domains.media.jobs import MediaJobKind, claim_media_job
from app.domains.media.photo_copy import PHOTO
from app.infrastructure.storage import BUCKETS
from app.media_worker import MediaWorker
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from tests.conftest import Harness, SeedUser
from tests.support.creative import Member, insert_asset, member
from tests.support.media import Factory, Upload, Uploader, keys_under, read_object
from tests.support.storage import TestStorage

SECRET = "RAHASIA-TEMPAT"


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


def phone_photo() -> bytes:
    """Taken with the phone turned: stored lying down, shown standing, with the place and the camera."""
    picture = Image.new("RGB", (600, 400), (200, 30, 30))
    ImageDraw.Draw(picture).rectangle((0, 0, 200, 200), fill=(0, 0, 255))
    exif = Image.Exif()
    exif[0x0112] = 6  # turn it a quarter to the right to show it
    exif[0x010F] = SECRET
    place = exif.get_ifd(0x8825)
    place[1], place[2], place[3], place[4] = "S", (6.0, 10.0, 30.0), "E", (106.0, 49.0, 0.0)
    out = io.BytesIO()
    picture.save(out, "JPEG", exif=exif, quality=95, comment=SECRET.encode())
    return out.getvalue()


def cut_out(size: tuple[int, int] = (300, 200)) -> bytes:
    """A product on nothing, as a designer exports it."""
    picture = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(picture).rectangle(
        (size[0] // 3, size[1] // 4, 2 * size[0] // 3, 3 * size[1] // 4), fill=(0, 128, 0, 255)
    )
    words = PngInfo()
    words.add_text("Location", SECRET)
    out = io.BytesIO()
    picture.save(out, "PNG", pnginfo=words)
    return out.getvalue()


async def ask(harness: Harness, unit: uuid.UUID, version: uuid.UUID) -> uuid.UUID | None:
    async with harness.services.database.session(rls=unit_context(unit)) as session:
        copy = await queue_copy(
            session, business_unit_id=unit, asset_version_id=version, is_photo=True, now=harness.clock.now()
        )
        await session.commit()
    return copy


async def row_of(admin_db: asyncpg.Connection, copy: uuid.UUID | None) -> asyncpg.Record:
    row = await admin_db.fetchrow("SELECT * FROM app.photo_copies WHERE id = $1", copy)
    assert row is not None
    return row


async def job_of(admin_db: asyncpg.Connection, copy: uuid.UUID | None) -> tuple[str, str | None]:
    row = await admin_db.fetchrow(
        "SELECT status, last_error_code FROM app.media_jobs WHERE kind = 'COPY_PHOTO' AND target_id = $1",
        copy,
    )
    assert row is not None
    return row["status"], row["last_error_code"]


async def told(admin_db: asyncpg.Connection, copy: uuid.UUID | None) -> list[tuple[Any, ...]]:
    rows = await admin_db.fetch(
        "SELECT action, outcome, reason_code FROM app.audit_logs WHERE resource_type = 'photo_copy' "
        "AND resource_id = $1 ORDER BY occurred_at",
        str(copy),
    )
    return [tuple(row) for row in rows]


def near(found: Any, wanted: tuple[int, int, int]) -> bool:
    return all(abs(a - b) <= 6 for a, b in zip(found, wanted, strict=True))


async def uploaded(
    owner: Member, storage: TestStorage, worker: MediaWorker, data: bytes, name: str, mime: str
) -> Upload:
    upload = await Uploader(owner.client, owner.user.id, owner.unit, storage).upload(
        data, name, mime, "IMAGE"
    )
    assert await worker.run_once()  # taken into the library
    return upload


async def test_a_phone_photo_goes_out_upright_and_without_its_place(
    harness: Harness,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
) -> None:
    worker = MediaWorker(make_context())
    original = phone_photo()
    upload = await uploaded(owner, test_storage, worker, original, "kedai.jpg", "image/jpeg")
    copy = await ask(harness, owner.unit, upload.version_id)
    assert await ask(harness, owner.unit, upload.version_id) is None  # one live copy of a file

    assert await worker.run_once()

    row = await row_of(admin_db, copy)
    assert (row["status"], row["width"], row["height"], row["error_code"]) == ("READY", 400, 600, None)
    assert row["storage_key"] == f"photo-copies/{owner.unit}/{copy}.jpg"
    stored = read_object(test_storage, BUCKETS.media, row["storage_key"])
    assert stored is not None
    assert (len(stored), hashlib.sha256(stored).hexdigest()) == (row["size_bytes"], row["sha256"])
    assert SECRET.encode() in original
    assert SECRET.encode() not in stored
    with Image.open(io.BytesIO(stored)) as made:
        assert (made.size, dict(made.getexif()), sorted(made.info)) == (
            (400, 600),
            {},
            ["jfif", "jfif_density", "jfif_unit", "jfif_version"],
        )
        assert near(made.getpixel((300, 100)), (0, 0, 255))  # the corner that was top left
        assert near(made.getpixel((50, 100)), (200, 30, 30))
    assert await job_of(admin_db, copy) == ("DONE", None)
    assert await told(admin_db, copy) == [("photo.copy.ready", "SUCCESS", None)]
    source = await admin_db.fetchval(
        "SELECT storage_key FROM app.asset_versions WHERE id = $1", upload.version_id
    )
    assert read_object(test_storage, BUCKETS.media, source) == original


async def test_a_cut_out_stands_on_white_and_a_large_picture_gets_smaller(
    harness: Harness,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
) -> None:
    worker = MediaWorker(make_context())
    upload = await uploaded(owner, test_storage, worker, cut_out((3000, 2000)), "botol.png", "image/png")
    copy = await ask(harness, owner.unit, upload.version_id)
    assert await worker.run_once()
    row = await row_of(admin_db, copy)
    assert (row["status"], row["width"], row["height"]) == ("READY", 2160, 1440)
    stored = read_object(test_storage, BUCKETS.media, row["storage_key"])
    assert stored is not None
    assert SECRET.encode() not in stored
    with Image.open(io.BytesIO(stored)) as made:
        assert made.getpixel((10, 10)) == (255, 255, 255)
        assert near(made.getpixel((1080, 720)), (0, 128, 0))


async def test_a_photo_storage_lost_says_so_and_may_be_asked_for_again(
    harness: Harness,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_storage: TestStorage,
) -> None:
    lost = await insert_asset(admin_db, owner.unit, owner.user.id, kind="IMAGE")
    copy = await ask(harness, owner.unit, lost.version_id)
    assert await MediaWorker(make_context()).run_once()
    row = await row_of(admin_db, copy)
    assert (row["status"], row["error_code"], row["storage_key"]) == ("FAILED", "PHOTO_SOURCE_MISSING", None)
    assert await told(admin_db, copy) == [("photo.copy.failed", "FAILED", "PHOTO_SOURCE_MISSING")]
    assert keys_under(test_storage, BUCKETS.media, f"photo-copies/{owner.unit}/{copy}") == []
    again = await ask(harness, owner.unit, lost.version_id)
    assert again not in (None, copy)


async def test_a_copy_whose_worker_died_fails(
    harness: Harness, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    lost = await insert_asset(admin_db, owner.unit, owner.user.id, kind="IMAGE")
    copy = await ask(harness, owner.unit, lost.version_id)
    await admin_db.execute("UPDATE app.media_jobs SET status = 'DEAD' WHERE target_id = $1", copy)
    await MediaWorker(make_context()).reclaim()  # nothing will make it any more
    row = await row_of(admin_db, copy)
    assert (row["status"], row["error_code"]) == ("FAILED", "PHOTO_UNAVAILABLE")


async def test_a_copy_that_is_there_is_not_made_twice(
    harness: Harness, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    lost = await insert_asset(admin_db, owner.unit, owner.user.id, kind="IMAGE")
    copy = await ask(harness, owner.unit, lost.version_id)
    ctx = make_context()
    async with ctx.database.session() as session:
        job = await claim_media_job(
            session,
            worker_id="w",
            now=ctx.clock.now(),
            lease_seconds=60,
            kinds=(MediaJobKind.COPY_PHOTO,),
        )
        await session.commit()
    assert job is not None
    await admin_db.execute(
        "UPDATE app.photo_copies SET status = 'FAILED', error_code = 'TEST_REASON' WHERE id = $1", copy
    )
    assert await CopyProcessor(ctx, PHOTO).handle(job) is CopyOutcome.SKIPPED
    assert await job_of(admin_db, copy) == ("DONE", None)

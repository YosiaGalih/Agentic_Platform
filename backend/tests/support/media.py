"""The media worker in integration tests: its settings on the test services, uploads made through the real
API (intent, signed PUT, completion), and reading back what the worker wrote (database rows and objects).
Fixtures that use these live in ``tests/integration/conftest.py``."""

from __future__ import annotations

import asyncio
import hashlib
import socket
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import asyncpg
import httpx
from app.core.config import MediaWorkerSettings
from app.domains.media import jobs
from app.domains.media.context import MediaContext
from app.domains.media.jobs import ClaimedMediaJob, MediaJobKind
from app.infrastructure.storage import BUCKETS

from tests.conftest import AUDIT_KEY, NEXT_AUDIT_KEY, TestDatabase
from tests.support.sandbox import SPOOL_DIR
from tests.support.storage import CLAMD_ADDR, MEDIA_CREDENTIALS, S3_URL, TestStorage

URL = "/api/v1/assets/upload-intents"
# Matched anywhere in a file by tests/fixtures/clamav/kbt-test.ndb, which only the test clamd loads.
QUARANTINE_MARKER = b"KBT-TEST-QUARANTINE-MARKER-1c5e9b"
CLAMD_HOST, CLAMD_PORT = CLAMD_ADDR.rsplit(":", 1)
MP4_HEAD = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"

Factory = Callable[..., MediaContext]


def closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def media_settings(database: TestDatabase, **overrides: Any) -> MediaWorkerSettings:
    values: dict[str, Any] = {
        "app_env": "test",
        "database_url": database.media_url,
        "audit_hmac_keys": f"test2026:{AUDIT_KEY},next2027:{NEXT_AUDIT_KEY}",
        "storage_endpoint_url": S3_URL,
        "storage_credentials": MEDIA_CREDENTIALS,
        "clamd_host": CLAMD_HOST,
        "clamd_port": int(CLAMD_PORT),
        "clamd_timeout_seconds": 60,
        "media_spool_dir": str(SPOOL_DIR),
        "media_sandbox_timeout_seconds": 600,
        "media_worker_id": "media-test",
    }
    values.update(overrides)
    return MediaWorkerSettings(**values)


@dataclass(frozen=True)
class Upload:
    intent_id: uuid.UUID
    asset_id: uuid.UUID
    version_id: uuid.UUID
    unit: uuid.UUID
    title: str
    data: bytes

    @property
    def prefix(self) -> str:
        return f"{self.unit}/{self.asset_id}/{self.version_id}"


@dataclass
class Uploader:
    client: httpx.AsyncClient
    user_id: uuid.UUID
    unit: uuid.UUID
    storage: TestStorage

    async def declare(
        self,
        data: bytes,
        filename: str,
        mime: str,
        kind: str,
        *,
        unit: uuid.UUID | None = None,
        store: bool = True,
        stored_instead: bytes | None = None,
        title: str | None = None,
        license_note: str | None = None,
    ) -> dict[str, Any]:
        """Declare an upload and store it as a browser does; returns the intent. ``store=False`` stores
        nothing; ``stored_instead`` replaces the object behind the API's back (storage serving other bytes).
        """
        declared = await self.client.post(
            URL,
            json={
                "business_unit_id": str(unit or self.unit),
                "kind": kind,
                "filename": filename,
                "mime_type": mime,
                "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "title": title or f"Upload {filename}",
                "source": "OWN",
                "license_note": license_note,
            },
            headers={"Idempotency-Key": f"media-test-{uuid.uuid4()}"},
        )
        assert declared.status_code == 201, declared.text
        intent: dict[str, Any] = declared.json()
        if store:
            await self.put(intent, data)
        if stored_instead is not None:
            await asyncio.to_thread(
                self.storage.s3(self.storage.root).put_object,
                Bucket=BUCKETS.incoming,
                Key=intent["id"],
                Body=stored_instead,
                ContentType=mime,
            )
        return intent

    async def put(self, intent: dict[str, Any], data: bytes) -> None:
        """PUT through the intent's upload URL, as a browser does. The URL stays valid for its TTL whatever
        becomes of the intent, so this also stands for a late or repeated PUT."""
        url = urlsplit(intent["upload_url"])
        async with httpx.AsyncClient(trust_env=False, timeout=60.0) as browser:
            stored = await browser.put(
                f"{self.storage.endpoint_url}{url.path}?{url.query}",
                content=data,
                headers={"Host": url.netloc, **intent["headers"]},
            )
        assert stored.status_code == 200, stored.text

    async def complete(self, intent: dict[str, Any], data: bytes, *, unit: uuid.UUID | None = None) -> Upload:
        """Complete a declared upload: a SCANNING version and its INGEST job."""
        completed = await self.client.post(f"{URL}/{intent['id']}/complete")
        assert completed.status_code == 200, completed.text
        asset = completed.json()
        return Upload(
            intent_id=uuid.UUID(intent["id"]),
            asset_id=uuid.UUID(asset["id"]),
            version_id=uuid.UUID(asset["latest_version"]["id"]),
            unit=unit or self.unit,
            title=asset["title"],
            data=data,
        )

    async def upload(
        self,
        data: bytes,
        filename: str,
        mime: str,
        kind: str,
        *,
        unit: uuid.UUID | None = None,
        store: bool = True,
        stored_instead: bytes | None = None,
        title: str | None = None,
        license_note: str | None = None,
    ) -> Upload:
        """Declare, store and complete an upload (see ``declare``): a SCANNING version and its INGEST job."""
        intent = await self.declare(
            data,
            filename,
            mime,
            kind,
            unit=unit,
            store=store,
            stored_instead=stored_instead,
            title=title,
            license_note=license_note,
        )
        return await self.complete(intent, data, unit=unit)


# ---------------------------------------------------------------------------------------- reading back
async def version_of(admin_db: asyncpg.Connection, upload: Upload) -> asyncpg.Record:
    row = await admin_db.fetchrow("SELECT * FROM app.asset_versions WHERE id = $1", upload.version_id)
    assert row is not None
    return row


async def asset_of(admin_db: asyncpg.Connection, upload: Upload) -> tuple[str, uuid.UUID | None]:
    row = await admin_db.fetchrow(
        "SELECT status, current_version_id FROM app.assets WHERE id = $1", upload.asset_id
    )
    assert row is not None
    return row["status"], row["current_version_id"]


async def job_of(admin_db: asyncpg.Connection, upload: Upload) -> asyncpg.Record:
    row = await admin_db.fetchrow(
        "SELECT status, attempts, last_error_code, run_after FROM app.media_jobs WHERE target_id = $1",
        upload.version_id,
    )
    assert row is not None
    return row


async def audit_of(admin_db: asyncpg.Connection, upload: Upload) -> list[tuple[Any, ...]]:
    rows = await admin_db.fetch(
        "SELECT action, outcome, reason_code, actor_type, actor_user_id, business_unit_id, safe_metadata "
        "FROM app.audit_logs WHERE resource_type = 'asset' AND resource_id = $1 "
        "AND action <> 'asset.upload.completed' ORDER BY seq",
        str(upload.asset_id),
    )
    return [tuple(row) for row in rows]


async def notifications_of(admin_db: asyncpg.Connection, upload: Upload) -> list[tuple[Any, ...]]:
    rows = await admin_db.fetch(
        "SELECT kind, title, body, link_path, business_unit_id FROM app.notifications WHERE link_path = $1",
        f"/assets/{upload.asset_id}",
    )
    return [tuple(row) for row in rows]


async def incoming_purged(admin_db: asyncpg.Connection, upload: Upload) -> bool:
    purged = await admin_db.fetchval(
        "SELECT incoming_purged_at FROM app.upload_intents WHERE id = $1", upload.intent_id
    )
    return purged is not None


def read_object(storage: TestStorage, bucket: str, key: str) -> bytes | None:
    client = storage.s3(storage.root)
    try:
        return client.get_object(Bucket=bucket, Key=key)["Body"].read()
    except client.exceptions.NoSuchKey:
        return None


def keys_under(storage: TestStorage, bucket: str, prefix: str) -> list[str]:
    listed = storage.s3(storage.root).list_objects_v2(Bucket=bucket, Prefix=prefix)
    return sorted(item["Key"] for item in listed.get("Contents", []))


def _workspaces() -> set[str]:
    folder = SPOOL_DIR / "jobs"
    return {entry.name for entry in folder.iterdir()} if folder.is_dir() else set()


# What a run that was stopped half-way left behind: no business of the tests of this one.
_LEFT_BEHIND = _workspaces()


def spool_jobs() -> set[str]:
    return _workspaces() - _LEFT_BEHIND


async def claim(ctx: MediaContext, **kwargs: Any) -> ClaimedMediaJob:
    """Claim the next INGEST job directly (without the readiness check of ``MediaWorker.claim``)."""
    async with ctx.database.session() as session:
        job = await jobs.claim_media_job(
            session,
            worker_id=ctx.worker_id,
            now=ctx.clock.now(),
            lease_seconds=ctx.settings.media_job_lease_seconds,
            kinds=(MediaJobKind.INGEST,),
            **kwargs,
        )
        await session.commit()
    assert job is not None
    return job

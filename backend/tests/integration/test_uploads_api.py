"""``/api/v1/assets/upload-intents``: declared uploads, signed PUT URLs, idempotency, quota and completion
(docs/phase-2/DESIGN.md sections 5.1, 5.5 and 10)."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import asyncpg
import httpx
import pytest
from app.core.logging import configure_logging
from app.infrastructure.storage import BUCKETS, ObjectHead

from tests.conftest import APP_ORIGIN, Harness, HarnessFactory, SeedUser, login
from tests.support.agents import signed_in
from tests.support.storage import TestStorage

URL = "/api/v1/assets/upload-intents"
CONTENT = b"\x00\x00\x00\x18ftypmp42 kopi buka tutup"
SHA = hashlib.sha256(CONTENT).hexdigest()


def body(unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "business_unit_id": str(unit),
        "kind": "VIDEO",
        "filename": "Rapat Klien.mp4",
        "mime_type": "video/mp4",
        "size_bytes": len(CONTENT),
        "sha256": SHA,
        "title": "Rekaman rapat klien",
        "source": "OWN",
    }
    values.update(overrides)
    return values


async def create(
    client: httpx.AsyncClient, payload: dict[str, Any], key: str | None = None
) -> httpx.Response:
    return await client.post(URL, json=payload, headers={"Idempotency-Key": key or f"upload-{uuid.uuid4()}"})


async def complete(client: httpx.AsyncClient, intent_id: str) -> httpx.Response:
    return await client.post(f"{URL}/{intent_id}/complete")


def _error(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


async def _denial(admin_db: asyncpg.Connection, user_id: uuid.UUID) -> tuple[str, str]:
    row = await admin_db.fetchrow(
        "SELECT reason_code, safe_metadata->>'attempted_action' AS attempted FROM app.audit_logs "
        "WHERE action = 'authz.denied' AND actor_user_id = $1 ORDER BY seq DESC LIMIT 1",
        user_id,
    )
    assert row is not None, "the denial was not audited"
    return row["reason_code"], row["attempted"]


async def _project(admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID) -> uuid.UUID:
    project = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.creative_projects (id, business_unit_id, title, status, created_by, created_at, "
        "updated_at) VALUES ($1, $2, 'Video profil klien', 'DRAFT', $3, now(), now())",
        project,
        unit,
        owner,
    )
    return project


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser) -> httpx.AsyncClient:
    _, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    return client


# ---------------------------------------------------------------------- create
async def test_creative_operator_gets_a_signed_put_for_exactly_the_declared_file(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    user, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    unit = business_units["CLIENT_SERVICES"]

    response = await create(client, body(unit, filename="..\\..\\Rapat Klien.MP4", mime_type="Video/MP4"))

    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "no-store"  # the body carries a bearer URL
    assert "Idempotent-Replayed" not in response.headers
    intent = response.json()
    assert intent["status"] == "PENDING"
    assert (intent["kind"], intent["filename"], intent["mime_type"]) == (
        "VIDEO",
        "Rapat Klien.MP4",
        "video/mp4",
    )
    assert intent["method"] == "PUT"
    assert intent["headers"] == {"Content-Type": "video/mp4"}
    url = urlsplit(intent["upload_url"])
    assert f"{url.scheme}://{url.netloc}" == APP_ORIGIN  # signed for the public origin (the edge)
    assert url.path == f"/kbt-incoming/{intent['id']}"  # the key is the intent's UUID, never the file name
    query = parse_qs(url.query)
    assert query["X-Amz-Expires"] == ["300"]
    assert query["X-Amz-SignedHeaders"] == ["content-length;content-type;host"]
    created_at = datetime.fromisoformat(intent["created_at"])
    url_lifetime = datetime.fromisoformat(intent["upload_url_expires_at"]) - created_at
    assert timedelta(seconds=300) <= url_lifetime < timedelta(seconds=305)
    assert datetime.fromisoformat(intent["expires_at"]) - created_at == timedelta(days=1)

    row = await admin_db.fetchrow("SELECT * FROM app.upload_intents WHERE id = $1", uuid.UUID(intent["id"]))
    assert row is not None
    assert (row["status"], row["extension"], row["mime_type"], row["size_bytes"], row["sha256"]) == (
        "PENDING",
        "mp4",
        "video/mp4",
        len(CONTENT),
        SHA,
    )
    assert (row["business_unit_id"], row["created_by"], row["source"]) == (unit, user.id, "OWN")
    audit = await admin_db.fetchrow(
        "SELECT business_unit_id, actor_user_id, safe_metadata FROM app.audit_logs "
        "WHERE action = 'asset.upload_intent.created' AND resource_id = $1",
        intent["id"],
    )
    assert audit is not None
    assert (audit["business_unit_id"], audit["actor_user_id"]) == (unit, user.id)
    metadata = audit["safe_metadata"]
    assert "Rapat" not in str(metadata)
    assert "rekaman" not in str(metadata).lower()
    assert "X-Amz" not in str(metadata)


async def test_the_signed_url_stores_only_the_declared_bytes(
    creative: httpx.AsyncClient, business_units: dict[str, uuid.UUID], test_storage: TestStorage
) -> None:
    """End to end with the production grants: the edge forwards to storage with the Host header unchanged."""
    intent = (await create(creative, body(business_units["CLIENT_SERVICES"]))).json()
    url = urlsplit(intent["upload_url"])
    target = f"{test_storage.endpoint_url}{url.path}?{url.query}"
    host = url.netloc
    media = test_storage.storage(test_storage.media)
    async with httpx.AsyncClient(trust_env=False, timeout=30.0) as browser:
        wrong_type = await browser.put(
            target, content=CONTENT, headers={"Host": host, "Content-Type": "text/html"}
        )
        wrong_size = await browser.put(
            target, content=CONTENT + b"!", headers={"Host": host, "Content-Type": "video/mp4"}
        )
        assert (wrong_type.status_code, wrong_size.status_code) == (403, 403)
        assert await media.head(BUCKETS.incoming, intent["id"]) is None

        stored = await browser.put(target, content=CONTENT, headers={"Host": host, **intent["headers"]})
    assert stored.status_code == 200, stored.text
    assert await media.head(BUCKETS.incoming, intent["id"]) == ObjectHead(
        size=len(CONTENT), content_type="video/mp4"
    )


@pytest.mark.parametrize(
    ("role", "unit"),
    [
        ("owner", None),
        ("administrator", None),
        ("stock_operator", "CLIENT_SERVICES"),
        ("marketing_operator", "CLIENT_SERVICES"),
    ],
)
async def test_other_upload_roles_may_create_intents(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], role: str, unit: str | None
) -> None:
    _, client = await signed_in(harness, seed_user, role, (role, unit))
    response = await create(client, body(business_units["CLIENT_SERVICES"]))
    assert response.status_code == 201, response.text


@pytest.mark.parametrize("role", ["viewer_auditor", "sales_cs", "finance"])
async def test_roles_without_assets_upload_are_denied_and_audited(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
    role: str,
) -> None:
    user, client = await signed_in(harness, seed_user, role, (role, "CLIENT_SERVICES"))
    response = await create(client, body(business_units["CLIENT_SERVICES"]))
    assert _error(response) == (403, "PERMISSION_DENIED")
    assert await _denial(admin_db, user.id) == ("permission_denied", "asset.upload_intent.create")
    assert await admin_db.fetchval("SELECT count(*) FROM app.upload_intents") == 0


async def test_another_units_upload_is_scope_denied_and_audited(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    user, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    for other in ("STOCK_VIDEO", "KOPI_RETAIL"):
        response = await create(client, body(business_units[other]))
        assert _error(response) == (403, "SCOPE_DENIED")
        assert await _denial(admin_db, user.id) == ("scope_denied", "asset.upload_intent.create")
    unknown = await create(client, body(uuid.uuid4()))
    assert _error(unknown) == (403, "SCOPE_DENIED")
    assert await admin_db.fetchval("SELECT count(*) FROM app.upload_intents") == 0


async def test_invalid_declarations_report_every_field_and_store_nothing(
    creative: httpx.AsyncClient, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    unit = business_units["CLIENT_SERVICES"]
    response = await create(
        creative,
        body(unit, filename="clip.mp4", mime_type="image/png", size_bytes=2 * 1024**3, sha256="ABC"),
    )
    assert _error(response) == (400, "VALIDATION_FAILED")
    assert {(e["field"], e["code"]) for e in response.json()["field_errors"]} == {
        ("mime_type", "kind_mismatch"),
        ("size_bytes", "too_large"),
        ("sha256", "invalid"),
    }
    hidden = await create(creative, body(unit, filename="invoice" + chr(0x202E) + "4pm.mp4"))
    assert response.json()["field_errors"]
    assert hidden.json()["field_errors"] == [{"field": "filename", "code": "bidi_control_characters"}]
    for bad in (
        body(unit, filename="setup.exe", mime_type="application/x-msdownload"),
        body(unit, kind="DOCUMENT"),
        body(unit, size_bytes="12"),
        body(unit, title=" "),
        body(unit, title="Judul" + chr(0x202E)),
        body(unit, source="RENDERED"),
        body(unit, storage_key="../../etc/passwd"),
        body(unit, status="COMPLETED"),
    ):
        rejected = await create(creative, bad)
        assert _error(rejected) == (400, "VALIDATION_FAILED"), bad
    assert await admin_db.fetchval("SELECT count(*) FROM app.upload_intents") == 0


async def test_create_requires_a_well_formed_idempotency_key(
    creative: httpx.AsyncClient, business_units: dict[str, uuid.UUID]
) -> None:
    payload = body(business_units["CLIENT_SERVICES"])
    cases = {
        None: "missing",
        "short": "string_too_short",
        "x" * 101: "string_too_long",
        "has space!": "invalid",
    }
    for key, code in cases.items():
        headers = {} if key is None else {"Idempotency-Key": key}
        response = await creative.post(URL, json=payload, headers=headers)
        assert _error(response) == (400, "VALIDATION_FAILED"), key
        assert response.json()["field_errors"] == [{"field": "Idempotency-Key", "code": code}], key


# ---------------------------------------------------------------------- client material and projects
async def test_client_material_needs_a_project_of_the_same_unit(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    user, client = await signed_in(
        harness,
        seed_user,
        "creative",
        ("creative_operator", "CLIENT_SERVICES"),
        ("creative_operator", "STOCK_VIDEO"),
    )
    unit = business_units["CLIENT_SERVICES"]
    missing = await create(client, body(unit, source="CLIENT_PROVIDED"))
    assert _error(missing) == (400, "VALIDATION_FAILED")
    assert missing.json()["field_errors"] == [{"field": "project_id", "code": "required"}]

    # The caller can read both units, but a project of another unit (or none at all) is "not found".
    elsewhere = await _project(admin_db, business_units["STOCK_VIDEO"], user.id)
    for project in (elsewhere, uuid.uuid4()):
        response = await create(client, body(unit, source="CLIENT_PROVIDED", project_id=str(project)))
        assert _error(response) == (404, "NOT_FOUND")

    project = await _project(admin_db, unit, user.id)
    created = await create(client, body(unit, source="CLIENT_PROVIDED", project_id=str(project)))
    assert created.status_code == 201, created.text
    asset = (await complete(client, created.json()["id"])).json()
    assert (asset["source"], asset["bound_project_id"]) == ("CLIENT_PROVIDED", str(project))

    # Other sources may name a project, but only client material is bound to it.
    own = await create(client, body(unit, source="OWN", project_id=str(project)))
    assert own.status_code == 201
    assert (await complete(client, own.json()["id"])).json()["bound_project_id"] is None


# ---------------------------------------------------------------------- idempotency
async def test_create_is_idempotent_per_user_and_key(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    _, colleague = await signed_in(harness, seed_user, "colleague", ("creative_operator", "CLIENT_SERVICES"))
    unit = business_units["CLIENT_SERVICES"]

    first = await create(client, body(unit), key="upload-key-0001")
    assert first.status_code == 201
    # The same upload spelled differently (MIME alias, case) is the same request.
    replay = await create(client, body(unit, mime_type="VIDEO/MP4 "), key="upload-key-0001")
    assert (replay.status_code, replay.headers.get("Idempotent-Replayed")) == (201, "true")
    assert replay.json()["id"] == first.json()["id"]
    assert urlsplit(replay.json()["upload_url"]).path == urlsplit(first.json()["upload_url"]).path

    reused = await create(client, body(unit, title="Judul lain"), key="upload-key-0001")
    assert _error(reused) == (409, "IDEMPOTENCY_KEY_REUSED")
    theirs = await create(colleague, body(unit), key="upload-key-0001")
    assert theirs.status_code == 201
    assert "Idempotent-Replayed" not in theirs.headers
    assert theirs.json()["id"] != first.json()["id"]

    assert await admin_db.fetchval("SELECT count(*) FROM app.upload_intents") == 2
    audited = await admin_db.fetchval(
        "SELECT count(*) FROM app.audit_logs "
        "WHERE action = 'asset.upload_intent.created' AND resource_id = $1",
        first.json()["id"],
    )
    assert audited == 1


async def test_concurrent_retries_with_one_key_return_the_same_intent(
    creative: httpx.AsyncClient, business_units: dict[str, uuid.UUID]
) -> None:
    payload = body(business_units["CLIENT_SERVICES"])
    for attempt in range(3):
        key = f"race-upload-{attempt:04d}"
        responses = await asyncio.gather(*(create(creative, payload, key=key) for _ in range(2)))
        assert [r.status_code for r in responses] == [201, 201], [r.text for r in responses]
        assert len({r.json()["id"] for r in responses}) == 1
        replayed = sorted(r.headers.get("Idempotent-Replayed", "false") for r in responses)
        assert replayed == ["false", "true"]


async def test_a_replay_needs_the_permission_still(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    user, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    payload = body(business_units["CLIENT_SERVICES"])
    assert (await create(client, payload, key="upload-key-0002")).status_code == 201
    await admin_db.execute(
        "UPDATE app.user_roles SET role_code = 'viewer_auditor' WHERE user_id = $1", user.id
    )
    replay = await create(client, payload, key="upload-key-0002")
    assert _error(replay) == (403, "PERMISSION_DENIED")  # no fresh URL for someone who lost the right


# ---------------------------------------------------------------------- quota
async def test_new_intents_are_rate_limited_per_user(
    make_harness: HarnessFactory, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    harness = await make_harness(upload_intents_per_user_per_hour=2)
    _, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    _, colleague = await signed_in(harness, seed_user, "colleague", ("creative_operator", "CLIENT_SERVICES"))
    payload = body(business_units["CLIENT_SERVICES"])
    for key in ("quota-key-0001", "quota-key-0002"):
        assert (await create(client, payload, key=key)).status_code == 201

    limited = await create(client, payload, key="quota-key-0003")
    assert _error(limited) == (429, "RATE_LIMITED")
    assert 0 < int(limited.headers["Retry-After"]) <= 3600
    # A replay is not a new upload and is not counted; another user has their own allowance.
    assert (await create(client, payload, key="quota-key-0001")).headers.get("Idempotent-Replayed") == "true"
    assert (await create(colleague, payload, key="quota-key-0003")).status_code == 201


async def test_a_request_refused_for_its_project_does_not_use_the_quota(
    make_harness: HarnessFactory,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    harness = await make_harness(upload_intents_per_user_per_hour=1)
    user, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    unit = business_units["CLIENT_SERVICES"]
    for attempt in range(3):
        missing = body(unit, source="CLIENT_PROVIDED", project_id=str(uuid.uuid4()))
        assert _error(await create(client, missing, key=f"no-project-{attempt:04d}")) == (404, "NOT_FOUND")

    project = await _project(admin_db, unit, user.id)
    found = body(unit, source="CLIENT_PROVIDED", project_id=str(project))
    assert (await create(client, found, key="with-project-0001")).status_code == 201
    assert _error(await create(client, found, key="with-project-0002")) == (429, "RATE_LIMITED")


async def test_no_new_upload_url_is_issued_without_redis(
    make_harness: HarnessFactory,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    healthy = await make_harness()
    user = await seed_user("creative", ("creative_operator", "CLIENT_SERVICES"))
    signed = healthy.client()
    await login(healthy, signed, user)
    degraded = await make_harness(redis_url="redis://127.0.0.1:1/0")
    client = degraded.client(**{"X-CSRF-Token": signed.headers["X-CSRF-Token"]})
    client.cookies.set("__Host-session", signed.cookies["__Host-session"])
    assert (await client.get("/api/v1/me")).status_code == 200  # the session itself still works

    response = await create(client, body(business_units["CLIENT_SERVICES"]))

    assert _error(response) == (503, "SERVICE_UNAVAILABLE")  # the quota fails closed
    assert await admin_db.fetchval("SELECT count(*) FROM app.upload_intents") == 0


# ---------------------------------------------------------------------- complete
async def test_complete_creates_a_scanning_version_and_one_ingest_job(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    user, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    unit = business_units["CLIENT_SERVICES"]
    intent = (await create(client, body(unit, license_note="Rekaman sendiri."), key="upload-key-0003")).json()

    response = await complete(client, intent["id"])

    assert response.status_code == 200, response.text
    asset = response.json()
    assert (asset["status"], asset["kind"], asset["source"], asset["rights_status"]) == (
        "PROCESSING",
        "VIDEO",
        "OWN",
        "UNCONFIRMED",
    )
    assert (asset["title"], asset["original_filename"], asset["license_note"]) == (
        "Rekaman rapat klien",
        "Rapat Klien.mp4",
        "Rekaman sendiri.",
    )
    assert asset["created_by"] == {"id": str(user.id), "display_name": "Creative"}
    version = asset["latest_version"]
    assert (
        version["version_number"],
        version["scan_status"],
        version["mime_type"],
        version["size_bytes"],
    ) == (
        1,
        "SCANNING",
        "video/mp4",
        len(CONTENT),
    )

    asset_id, version_id = uuid.UUID(asset["id"]), uuid.UUID(version["id"])
    row = await admin_db.fetchrow("SELECT * FROM app.asset_versions WHERE id = $1", version_id)
    assert row is not None
    assert (row["provenance"], row["upload_intent_id"], row["sha256"], row["storage_key"]) == (
        "UPLOAD",
        uuid.UUID(intent["id"]),
        SHA,
        None,
    )
    stored = await admin_db.fetchrow(
        "SELECT current_version_id, bound_project_id FROM app.assets WHERE id = $1", asset_id
    )
    assert stored is not None
    assert stored["current_version_id"] is None
    done = await admin_db.fetchrow(
        "SELECT status, asset_id, completed_at FROM app.upload_intents WHERE id = $1", uuid.UUID(intent["id"])
    )
    assert done is not None
    assert (done["status"], done["asset_id"]) == ("COMPLETED", asset_id)
    jobs = await admin_db.fetch("SELECT kind, status, business_unit_id, target_id FROM app.media_jobs")
    assert [tuple(job) for job in jobs] == [("INGEST", "QUEUED", unit, version_id)]
    audit = await admin_db.fetchrow(
        "SELECT business_unit_id, safe_metadata FROM app.audit_logs "
        "WHERE action = 'asset.upload.completed' AND resource_id = $1",
        str(asset_id),
    )
    assert audit is not None
    assert audit["business_unit_id"] == unit
    assert audit["safe_metadata"]["version_id"] == str(version_id)

    # Completing again (a retried request) returns the same asset and enqueues nothing more.
    again = await complete(client, intent["id"])
    assert again.status_code == 200
    assert again.json()["id"] == asset["id"]
    assert await admin_db.fetchval("SELECT count(*) FROM app.media_jobs") == 1
    assert await admin_db.fetchval("SELECT count(*) FROM app.assets") == 1
    # The intent is used up: replaying its creation issues no new upload URL.
    replay = await create(client, body(unit, license_note="Rekaman sendiri."), key="upload-key-0003")
    assert _error(replay) == (409, "UPLOAD_ALREADY_COMPLETED")


async def test_only_the_uploader_can_complete_an_intent(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    _, colleague = await signed_in(harness, seed_user, "colleague", ("creative_operator", "CLIENT_SERVICES"))
    _, owner = await signed_in(harness, seed_user, "owner", ("owner", None))
    intent = (await create(client, body(business_units["CLIENT_SERVICES"]))).json()

    for other in (colleague, owner):
        assert _error(await complete(other, intent["id"])) == (404, "NOT_FOUND")
    assert _error(await complete(client, str(uuid.uuid4()))) == (404, "NOT_FOUND")
    assert (await client.post(f"{URL}/not-a-uuid/complete")).status_code == 400
    assert await admin_db.fetchval("SELECT count(*) FROM app.assets") == 0


async def test_completing_after_losing_the_permission_is_denied_and_audited(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    user, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    intent = (await create(client, body(business_units["CLIENT_SERVICES"]))).json()
    await admin_db.execute(
        "UPDATE app.user_roles SET role_code = 'viewer_auditor' WHERE user_id = $1", user.id
    )

    assert _error(await complete(client, intent["id"])) == (403, "PERMISSION_DENIED")
    assert await _denial(admin_db, user.id) == ("permission_denied", "asset.upload.complete")
    assert await admin_db.fetchval("SELECT count(*) FROM app.media_jobs") == 0


async def test_an_expired_intent_can_neither_complete_nor_replay(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    user, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    payload = body(business_units["CLIENT_SERVICES"])
    intent = (await create(client, payload, key="upload-key-0004")).json()

    harness.clock.advance(timedelta(days=1))
    await login(
        harness, client, user
    )  # the session does not outlive a day; the intent's deadline is what matters

    assert _error(await complete(client, intent["id"])) == (409, "UPLOAD_INTENT_EXPIRED")
    assert _error(await create(client, payload, key="upload-key-0004")) == (409, "UPLOAD_INTENT_EXPIRED")
    assert await admin_db.fetchval("SELECT count(*) FROM app.assets") == 0


# ---------------------------------------------------------------------- secrecy
async def test_signed_urls_never_reach_the_logs_or_the_audit_log(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO", json=True)
    _, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    intent = (await create(client, body(business_units["CLIENT_SERVICES"]))).json()
    await complete(client, intent["id"])
    signature = parse_qs(urlsplit(intent["upload_url"]).query)["X-Amz-Signature"][0]

    logs = capsys.readouterr()
    assert signature not in logs.out + logs.err
    assert "X-Amz-Credential" not in logs.out + logs.err
    leaked = await admin_db.fetchval(
        "SELECT count(*) FROM app.audit_logs WHERE safe_metadata::text LIKE '%' || $1 || '%' "
        "OR safe_metadata::text LIKE '%X-Amz%'",
        signature,
    )
    assert leaked == 0

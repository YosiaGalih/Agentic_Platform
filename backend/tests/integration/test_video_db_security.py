"""Database-level defences of the video tables (docs/phase-7/DESIGN.md section 8), as the real roles.

* Videos live in the stock unit only, and every table shows a unit nothing of another unit. * Each process
writes only its own part: the API what a person asks for, the agent worker what the model wrote, the
  media worker what was drawn. None of them removes anything.
* A version moves along its machine and nowhere else, each move made by the process it belongs to; what a
finished
  version shows (its plan, its scenes, its file) never changes, for any role.
* One version runs per project. A model call is booked on exactly one of a run, an evaluation or a version,
and the
  agents' daily total counts no video.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest

from tests.conftest import TestDatabase

HASH = "d" * 64
SCENE = json.dumps({"background": "ink", "layers": []})
Denied = asyncpg.exceptions.InsufficientPrivilegeError
CheckFailed = asyncpg.exceptions.CheckViolationError
ForeignKeyFailed = asyncpg.exceptions.ForeignKeyViolationError
Duplicate = asyncpg.exceptions.UniqueViolationError
DAY = datetime(2026, 12, 29, tzinfo=UTC)

TABLES = ("video_projects", "video_versions", "video_scenes", "video_steps", "video_stills")
STATUSES = (
    "QUEUED",
    "PLANNING",
    "DESIGNING",
    "WRITING",
    "STILLS",
    "REVIEWING",
    "DRAWING",
    "READY",
    "FAILED",
    "CANCELLED",
)
RUNNING = STATUSES[:7]
# Who moves a version from where to where. FAILED goes back to where it stopped, which is WRITING in these
# rows.
AGENT_MOVES = {
    ("QUEUED", "PLANNING"),
    ("PLANNING", "DESIGNING"),
    ("PLANNING", "WRITING"),
    ("PLANNING", "STILLS"),
    ("DESIGNING", "WRITING"),
    ("DESIGNING", "STILLS"),
    ("WRITING", "STILLS"),
    ("REVIEWING", "WRITING"),
    ("REVIEWING", "DRAWING"),
    *((status, "FAILED") for status in ("QUEUED", "PLANNING", "DESIGNING", "WRITING", "REVIEWING")),
}
MEDIA_MOVES = {
    ("STILLS", "REVIEWING"),
    ("STILLS", "DRAWING"),
    ("DRAWING", "READY"),
    ("STILLS", "FAILED"),
    ("DRAWING", "FAILED"),
}
API_MOVES = {("FAILED", "WRITING"), *((status, "CANCELLED") for status in RUNNING)}


@asynccontextmanager
async def _connected(url: str, *units: uuid.UUID) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(url)
    for json_type in ("json", "jsonb"):
        await conn.set_type_codec(json_type, encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    await conn.execute(
        "SELECT set_config('app.business_unit_ids', $1, false)", "{" + ",".join(map(str, units)) + "}"
    )
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
def unit(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["STOCK_VIDEO"]


@pytest.fixture
async def roles(
    test_database: TestDatabase, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> AsyncIterator[dict[str, asyncpg.Connection]]:
    units = tuple(business_units.values())
    async with (
        _connected(test_database.app_url, *units) as api,
        _connected(test_database.agent_worker_url, *units) as agent,
        _connected(test_database.media_url, *units) as media,
    ):
        yield {"api": api, "agent": agent, "media": media, "superuser": admin_db}


@pytest.fixture
async def owner(admin_db: asyncpg.Connection) -> uuid.UUID:
    user_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES ($1, 'pemilik@kbt.test', 'Pemilik', 'ACTIVE', 'https://idp', $2, "
        "now(), now())",
        user_id,
        f"sub-{user_id}",
    )
    return user_id


async def _insert(conn: asyncpg.Connection, table: str, values: dict[str, Any]) -> None:
    columns = ", ".join(values)
    marks = ", ".join(f"${n}" for n in range(1, len(values) + 1))
    await conn.execute(f"INSERT INTO app.{table} ({columns}) VALUES ({marks})", *values.values())


async def _project(conn: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID, **values: Any) -> uuid.UUID:
    project_id = uuid.uuid4()
    row = {
        "id": project_id,
        "business_unit_id": unit,
        "script": "Es kopi susu dituang pelan-pelan.",
        "purpose": "SOCIAL",
        "format": "vertical",
        "status": "WORKING",
        "created_by": owner,
        "created_at": DAY,
        "updated_at": DAY,
    }
    await _insert(conn, "video_projects", row | values)
    return project_id


def _state(status: str, owner: uuid.UUID) -> dict[str, Any]:
    """What a version in ``status`` must also say."""
    row: dict[str, Any] = {"status": status}
    if status in {"READY", "FAILED", "CANCELLED"}:
        row["finished_at"] = DAY
    if status == "FAILED":
        row |= {"resume_status": "WRITING", "failure_code": "SCENE_INVALID"}
    if status == "CANCELLED":
        row["cancelled_by"] = owner
    if status == "READY":
        row |= {
            "storage_key": "videos/u/p/v/video.mp4",
            "sha256": HASH,
            "size_bytes": 1000,
            "duration_seconds": Decimal("5.0"),
        }
    return row


async def _version(
    conn: asyncpg.Connection,
    unit: uuid.UUID,
    project_id: uuid.UUID,
    owner: uuid.UUID,
    status: str = "QUEUED",
    **values: Any,
) -> uuid.UUID:
    version_id = uuid.uuid4()
    row = {
        "id": version_id,
        "business_unit_id": unit,
        "project_id": project_id,
        "number": 1,
        "requested_by": owner,
        "idempotency_key": f"video-{version_id}",
        "request_fingerprint": HASH,
        "created_at": DAY,
        "updated_at": DAY,
    }
    await _insert(conn, "video_versions", row | _state(status, owner) | values)
    return version_id


async def _scene(
    conn: asyncpg.Connection, unit: uuid.UUID, version_id: uuid.UUID, position: int = 1, **values: Any
) -> uuid.UUID:
    scene_id = uuid.uuid4()
    row = {
        "id": scene_id,
        "business_unit_id": unit,
        "version_id": version_id,
        "position": position,
        "description": "Gelas di meja",
        "seconds": Decimal("5.0"),
        "action": "TAMBAH",
        "created_at": DAY,
        "updated_at": DAY,
    }
    await _insert(conn, "video_scenes", row | values)
    return scene_id


async def _step(
    conn: asyncpg.Connection, unit: uuid.UUID, version_id: uuid.UUID, kind: str = "PLAN", **values: Any
) -> uuid.UUID:
    step_id = uuid.uuid4()
    row = {
        "id": step_id,
        "business_unit_id": unit,
        "version_id": version_id,
        "kind": kind,
        "status": "PENDING",
        "run_after": DAY,
        "created_at": DAY,
        "updated_at": DAY,
    }
    await _insert(conn, "video_steps", row | values)
    return step_id


async def _stills(
    conn: asyncpg.Connection, unit: uuid.UUID, version_id: uuid.UUID, image: bytes = b"\xff\xd8jpeg"
) -> None:
    await _insert(
        conn,
        "video_stills",
        {
            "version_id": version_id,
            "business_unit_id": unit,
            "round": 1,
            "image": image,
            "findings": [],
            "created_at": DAY,
        },
    )


@asynccontextmanager
async def _undone(conn: asyncpg.Connection) -> AsyncIterator[None]:
    """Try something and take it back, so that one row serves every case."""
    transaction = conn.transaction()
    await transaction.start()
    try:
        yield
    finally:
        await transaction.rollback()


@pytest.fixture
async def video(admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID) -> dict[str, uuid.UUID]:
    """A version whose scenes are being written, with a row in every table."""
    project_id = await _project(admin_db, unit, owner)
    version_id = await _version(admin_db, unit, project_id, owner, "WRITING")
    rows = {
        "project": project_id,
        "version": version_id,
        "scene": await _scene(admin_db, unit, version_id),
        "step": await _step(admin_db, unit, version_id, "SCENE", position=1),
    }
    await _stills(admin_db, unit, version_id)
    return rows


# ------------------------------------------------------------------ units
@pytest.mark.parametrize("code", ["CLIENT_SERVICES", "KOPI_RETAIL"])
async def test_videos_live_in_the_stock_unit_only(
    roles: dict[str, asyncpg.Connection], business_units: dict[str, uuid.UUID], owner: uuid.UUID, code: str
) -> None:
    for role in ("api", "superuser"):
        with pytest.raises(CheckFailed):
            await _project(roles[role], business_units[code], owner)
    await _project(roles["api"], business_units["STOCK_VIDEO"], owner)


async def test_another_unit_sees_and_writes_nothing(
    test_database: TestDatabase,
    business_units: dict[str, uuid.UUID],
    unit: uuid.UUID,
    owner: uuid.UUID,
    video: dict[str, uuid.UUID],
) -> None:
    urls = (test_database.app_url, test_database.agent_worker_url, test_database.media_url)
    for url in urls:
        async with _connected(url, unit) as inside, _connected(url, business_units["KOPI_RETAIL"]) as outside:
            for table in TABLES:
                if url == test_database.media_url and table == "video_steps":
                    continue  # it adds steps and reads none
                count = f"SELECT count(*) FROM app.{table}"
                assert await inside.fetchval(count) == 1, (url, table)
                assert await outside.fetchval(count) == 0, (url, table)
    async with _connected(test_database.app_url, business_units["KOPI_RETAIL"]) as outside:
        with pytest.raises(Denied):
            await _project(outside, unit, owner)
        assert await outside.execute("UPDATE app.video_projects SET status = 'REVIEW'") == "UPDATE 0"
    async with _connected(test_database.media_url, business_units["KOPI_RETAIL"]) as outside:
        with pytest.raises(Denied):
            await _step(outside, unit, video["version"], "REVIEW")


# ------------------------------------------------------------------ who writes what
def _refused() -> Iterator[Any]:
    for role, statements in {
        "api": (
            "INSERT INTO app.video_scenes DEFAULT VALUES",
            "UPDATE app.video_scenes SET data = '{}'",
            "INSERT INTO app.video_stills DEFAULT VALUES",
            "UPDATE app.video_stills SET findings = '[]'",
            "UPDATE app.video_versions SET plan = '{}'",
            "UPDATE app.video_versions SET symbols = '{}'",
            "UPDATE app.video_versions SET storage_key = 'x'",
            "UPDATE app.video_versions SET instruction = 'lain'",
            "UPDATE app.video_projects SET script = 'naskah yang lain'",
            "UPDATE app.video_steps SET feedback = '[]', locked_by = 'x'",
        ),
        "agent": (
            "INSERT INTO app.video_projects DEFAULT VALUES",
            "INSERT INTO app.video_versions DEFAULT VALUES",
            "UPDATE app.video_projects SET script = 'naskah yang lain'",
            "UPDATE app.video_versions SET storage_key = 'x'",
            "UPDATE app.video_versions SET sha256 = 'x'",
            "UPDATE app.video_versions SET cancelled_by = requested_by",
            "INSERT INTO app.video_stills DEFAULT VALUES",
            "UPDATE app.video_stills SET findings = '[]'",
            "SELECT count(*) FROM app.media_jobs",
        ),
        "media": (
            "INSERT INTO app.video_projects DEFAULT VALUES",
            "INSERT INTO app.video_versions DEFAULT VALUES",
            "INSERT INTO app.video_scenes DEFAULT VALUES",
            "UPDATE app.video_scenes SET data = '{}'",
            "UPDATE app.video_versions SET plan = '{}'",
            "UPDATE app.video_versions SET symbols = '{}'",
            "UPDATE app.video_versions SET cancelled_by = requested_by",
            "UPDATE app.video_steps SET status = 'DONE'",
            "SELECT count(*) FROM app.video_steps",
        ),
    }.items():
        for statement in (*statements, *(f"DELETE FROM app.{table}" for table in TABLES)):
            yield pytest.param(role, statement, id=f"{role}: {statement}")


@pytest.mark.parametrize(("role", "statement"), list(_refused()))
async def test_a_process_writes_only_its_own_part(
    roles: dict[str, asyncpg.Connection], video: dict[str, uuid.UUID], role: str, statement: str
) -> None:
    with pytest.raises(Denied):
        await roles[role].execute(statement)


async def test_the_scheduler_has_no_part_in_videos(
    test_database: TestDatabase, unit: uuid.UUID, video: dict[str, uuid.UUID]
) -> None:
    async with _connected(test_database.scheduler_url, unit) as scheduler:
        for table in TABLES:
            with pytest.raises(Denied):
                await scheduler.fetchval(f"SELECT count(*) FROM app.{table}")


@pytest.mark.parametrize(
    ("role", "kinds"),
    [("api", {"PLAN", "REVISE"}), ("agent", {"SYMBOLS", "SCENE"}), ("media", {"REVIEW"})],
)
async def test_each_process_queues_its_own_steps(
    roles: dict[str, asyncpg.Connection],
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,
    role: str,
    kinds: set[str],
) -> None:
    version_id = await _version(admin_db, unit, await _project(admin_db, unit, owner), owner)
    for kind in ("PLAN", "REVISE", "SYMBOLS", "SCENE", "REVIEW"):
        position = 1 if kind == "SCENE" else None
        async with _undone(roles[role]):
            if kind not in kinds:
                with pytest.raises(Denied):
                    await _step(roles[role], unit, version_id, kind, position=position)
                continue
            await _step(roles[role], unit, version_id, kind, position=position)
        for forged in (
            {"status": "DONE", "finished_at": DAY},
            {"attempts": 1},
            {"feedback": []},
        ):
            async with _undone(roles[role]):
                with pytest.raises(Denied):
                    await _step(roles[role], unit, version_id, kind, position=position, **forged)


async def test_the_api_starts_a_version_and_claims_nothing_about_it(
    roles: dict[str, asyncpg.Connection], unit: uuid.UUID, owner: uuid.UUID
) -> None:
    api = roles["api"]
    project_id = await _project(api, unit, owner)
    with pytest.raises(Denied):
        await _project(api, unit, owner, status="REVIEW")
    for forged in (
        {"status": "PLANNING"},
        _state("READY", owner),
        {"plan": {"title": "x"}},
        {"provider": "claude"},
        {"review_positions": [1]},
    ):
        with pytest.raises(Denied):
            await _version(api, unit, project_id, owner, **forged)
    await _version(api, unit, project_id, owner)


async def test_the_agent_worker_queues_drawings_and_no_other_media_job(
    roles: dict[str, asyncpg.Connection], unit: uuid.UUID, video: dict[str, uuid.UUID]
) -> None:
    async def queue(kind: str) -> None:
        await _insert(
            roles["agent"],
            "media_jobs",
            {
                "id": uuid.uuid4(),
                "kind": kind,
                "business_unit_id": None if kind == "PURGE" else unit,
                "target_id": None if kind == "PURGE" else video["version"],
                "status": "QUEUED",
                "run_after": DAY,
                "max_attempts": 3,
                "created_at": DAY,
                "updated_at": DAY,
            },
        )

    for kind in ("INGEST", "RENDER", "PURGE", "SCAN_DOCUMENT", "RENDER_PREVIEW"):
        with pytest.raises(Denied):
            await queue(kind)
    await queue("DRAW_STILLS")
    await queue("DRAW_VIDEO")


# ------------------------------------------------------------------ the machine
@pytest.mark.parametrize(
    ("role", "moves"),
    [
        ("api", API_MOVES),
        ("agent", AGENT_MOVES),
        ("media", MEDIA_MOVES),
        ("superuser", API_MOVES | AGENT_MOVES | MEDIA_MOVES),
    ],
)
async def test_a_version_moves_along_its_machine(
    roles: dict[str, asyncpg.Connection],
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,
    role: str,
    moves: set[tuple[str, str]],
) -> None:
    """Every pair of states, as every role. A role names only the columns it may write; the rest of what the
    new state needs is there already."""
    conn, made = roles[role], set()
    for old in STATUSES:
        project_id = await _project(admin_db, unit, owner)
        drawn = {key: value for key, value in _state("READY", owner).items() if key != "status"}
        extra = drawn | {"finished_at": None} if old == "DRAWING" else {}
        version_id = await _version(admin_db, unit, project_id, owner, old, **extra)
        for new in STATUSES:
            if new == old:
                continue
            values: dict[str, Any] = {"status": new}
            if (new in RUNNING) != (old in RUNNING):
                values["finished_at"] = None if new in RUNNING else DAY
            if new == "FAILED":
                values |= {"resume_status": old, "failure_code": "STEP_FAILED"}
            elif old == "FAILED":
                values |= {"resume_status": None, "failure_code": None}
            if (old, new) == ("REVIEWING", "WRITING"):
                values["round"] = 2
            if new == "CANCELLED" and role in {"api", "superuser"}:
                values["cancelled_by"] = owner
            sets = ", ".join(f"{column} = ${n}" for n, column in enumerate(values, 2))
            async with _undone(conn):
                try:
                    await conn.execute(
                        f"UPDATE app.video_versions SET {sets} WHERE id = $1",
                        version_id,
                        *values.values(),
                    )
                except (Denied, CheckFailed):
                    continue
                made.add((old, new))
    assert made == moves


async def test_a_failed_version_resumes_where_it_stopped(
    roles: dict[str, asyncpg.Connection], admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID
) -> None:
    project_id = await _project(admin_db, unit, owner)
    version_id = await _version(admin_db, unit, project_id, owner, "DRAWING")
    fail = "UPDATE app.video_versions SET status = 'FAILED', failure_code = 'X_FAILED', finished_at = now(), "
    with pytest.raises(Denied):
        await roles["media"].execute(fail + "resume_status = 'STILLS' WHERE id = $1", version_id)
    await roles["media"].execute(fail + "resume_status = 'DRAWING' WHERE id = $1", version_id)
    resume = (
        "UPDATE app.video_versions SET status = $2, resume_status = NULL, failure_code = NULL, "
        "finished_at = NULL WHERE id = $1"
    )
    with pytest.raises(Denied):
        await roles["api"].execute(resume, version_id, "STILLS")
    await roles["api"].execute(resume, version_id, "DRAWING")


async def test_one_version_runs_per_project(
    admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID
) -> None:
    project_id = await _project(admin_db, unit, owner)
    await _version(admin_db, unit, project_id, owner, "FAILED")
    await _version(admin_db, unit, project_id, owner, "DRAWING", number=2)
    with pytest.raises(Duplicate):
        await _version(admin_db, unit, project_id, owner, "QUEUED", number=3)
    with pytest.raises(Duplicate):
        await _version(admin_db, unit, project_id, owner, "CANCELLED", number=2)
    await _version(admin_db, unit, await _project(admin_db, unit, owner), owner, "QUEUED")


async def test_a_revision_starts_from_a_version_of_its_own_project(
    admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID
) -> None:
    project_id = await _project(admin_db, unit, owner)
    base = await _version(admin_db, unit, project_id, owner, "READY")
    other = await _version(admin_db, unit, await _project(admin_db, unit, owner), owner, "READY")
    words: dict[str, Any] = {"instruction": "Gelasnya lebih besar"}
    with pytest.raises(ForeignKeyFailed):
        await _version(admin_db, unit, project_id, owner, number=2, base_version_id=other, **words)
    with pytest.raises(CheckFailed):  # the two go together
        await _version(admin_db, unit, project_id, owner, number=2, base_version_id=base)
    with pytest.raises(CheckFailed):
        await _version(admin_db, unit, project_id, owner, number=2, **words)
    await _version(admin_db, unit, project_id, owner, number=2, base_version_id=base, **words)


# ------------------------------------------------------------------ what is finished stays
@pytest.mark.parametrize("status", ["READY", "FAILED", "CANCELLED"])
async def test_the_scenes_of_a_finished_version_never_change(
    roles: dict[str, asyncpg.Connection],
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,
    status: str,
) -> None:
    version_id = await _version(admin_db, unit, await _project(admin_db, unit, owner), owner, status)
    scene_id = await _scene(admin_db, unit, version_id, data=SCENE, data_sha256=HASH)
    for role in ("agent", "superuser"):
        with pytest.raises(Denied):
            await roles[role].execute(
                "UPDATE app.video_scenes SET data = $2, data_sha256 = $3 WHERE id = $1",
                scene_id,
                SCENE,
                "e" * 64,
            )
    with pytest.raises(Denied):
        await _scene(roles["agent"], unit, version_id, 2)
    with pytest.raises(Denied):
        await admin_db.execute("DELETE FROM app.video_scenes WHERE id = $1", scene_id)


async def test_scenes_are_planned_once_and_written_while_the_version_is_written(
    roles: dict[str, asyncpg.Connection], admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID
) -> None:
    agent = roles["agent"]
    version_id = await _version(admin_db, unit, await _project(admin_db, unit, owner), owner, "PLANNING")
    scene_id = await _scene(agent, unit, version_id)
    write = "UPDATE app.video_scenes SET data = $2, data_sha256 = $3 WHERE id = $1"
    with pytest.raises(Denied):
        await agent.execute(write, scene_id, SCENE, HASH)
    await agent.execute("UPDATE app.video_versions SET status = 'WRITING' WHERE id = $1", version_id)
    await agent.execute(write, scene_id, SCENE, HASH)
    with pytest.raises(Denied):
        await _scene(agent, unit, version_id, 2)
    with pytest.raises(Denied):
        await agent.execute("UPDATE app.video_scenes SET description = 'lain' WHERE id = $1", scene_id)
    with pytest.raises(CheckFailed):
        await agent.execute(write, scene_id, SCENE, None)
    with pytest.raises(CheckFailed):
        await agent.execute(write, scene_id, "bukan json", HASH)


@pytest.mark.parametrize("status", ["READY", "CANCELLED"])
async def test_a_finished_version_never_changes(
    roles: dict[str, asyncpg.Connection],
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,
    status: str,
) -> None:
    version_id = await _version(admin_db, unit, await _project(admin_db, unit, owner), owner, status)
    for role, change in (
        ("agent", 'plan = \'{"title": "lain"}\''),
        ("media", "storage_key = 'videos/lain.mp4'"),
        ("superuser", "sha256 = repeat('e', 64)"),
        ("superuser", "review_positions = '{1}'"),
    ):
        with pytest.raises(Denied):
            await roles[role].execute(f"UPDATE app.video_versions SET {change} WHERE id = $1", version_id)
    with pytest.raises(Denied):
        await admin_db.execute("DELETE FROM app.video_versions WHERE id = $1", version_id)


async def test_a_plan_is_settled_before_the_scenes_are_written(
    roles: dict[str, asyncpg.Connection], video: dict[str, uuid.UUID]
) -> None:
    for change in ('plan = \'{"title": "lain"}\'', "symbols = '{}'"):
        with pytest.raises(Denied):
            await roles["agent"].execute(
                f"UPDATE app.video_versions SET {change} WHERE id = $1",
                video["version"],
            )


async def test_a_version_is_rewritten_once(
    roles: dict[str, asyncpg.Connection], admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID
) -> None:
    version_id = await _version(
        admin_db, unit, await _project(admin_db, unit, owner), owner, "REVIEWING", round=1
    )
    agent = roles["agent"]
    with pytest.raises(Denied):
        await agent.execute("UPDATE app.video_versions SET status = 'WRITING' WHERE id = $1", version_id)
    await agent.execute(
        "UPDATE app.video_versions SET status = 'WRITING', round = 2 WHERE id = $1", version_id
    )
    await agent.execute("UPDATE app.video_versions SET status = 'STILLS' WHERE id = $1", version_id)
    with pytest.raises(Denied):
        await roles["media"].execute(
            "UPDATE app.video_versions SET status = 'REVIEWING' WHERE id = $1", version_id
        )


# ------------------------------------------------------------------ steps
async def test_a_step_exists_once_per_round(
    admin_db: asyncpg.Connection, unit: uuid.UUID, video: dict[str, uuid.UUID]
) -> None:
    version_id = video["version"]
    with pytest.raises(Duplicate):
        await _step(admin_db, unit, version_id, "SCENE", position=1)
    await _step(admin_db, unit, version_id, "SCENE", position=2)
    await _step(admin_db, unit, version_id, "SCENE", position=1, round=2)
    await _step(admin_db, unit, version_id, "REVIEW")
    with pytest.raises(Duplicate):
        await _step(admin_db, unit, version_id, "REVIEW")
    for kind, position in (("SCENE", None), ("PLAN", 1)):
        with pytest.raises(CheckFailed):
            await _step(admin_db, unit, version_id, kind, position=position)


async def test_a_finished_step_never_changes_and_only_a_failed_one_is_queued_again(
    roles: dict[str, asyncpg.Connection], admin_db: asyncpg.Connection, video: dict[str, uuid.UUID]
) -> None:
    api, agent, step_id = roles["api"], roles["agent"], video["step"]
    again = (
        "UPDATE app.video_steps SET status = 'PENDING', attempts = 0, feedback = NULL, error_code = NULL, "
        "finished_at = NULL WHERE id = $1"
    )
    run = (
        "UPDATE app.video_steps SET status = 'RUNNING', attempts = 1, locked_by = 'w', locked_until = now(), "
        "lease_token = gen_random_uuid() WHERE id = $1"
    )
    end = "UPDATE app.video_steps SET status = $2, error_code = $3, finished_at = now() WHERE id = $1"
    with pytest.raises(CheckFailed):  # nobody holds it
        await agent.execute("UPDATE app.video_steps SET status = 'RUNNING' WHERE id = $1", step_id)
    await agent.execute(run, step_id)
    with pytest.raises(Denied):
        await api.execute(again, step_id)
    await agent.execute(end, step_id, "FAILED", "SCENE_INVALID")
    await api.execute(again, step_id)
    await agent.execute(run, step_id)
    await agent.execute(end, step_id, "DONE", None)
    for conn in (api, agent, admin_db):
        with pytest.raises(Denied):
            await conn.execute(again, step_id)


# ------------------------------------------------------------------ stills
async def test_a_sheet_of_stills_is_replaced_and_at_most_one_megabyte(
    roles: dict[str, asyncpg.Connection], unit: uuid.UUID, video: dict[str, uuid.UUID]
) -> None:
    replace = "UPDATE app.video_stills SET image = $2, round = 2 WHERE version_id = $1"
    await roles["media"].execute(replace, video["version"], b"\xff\xd8" + bytes(1024 * 1024 - 2))
    with pytest.raises(CheckFailed):
        await roles["media"].execute(replace, video["version"], bytes(1024 * 1024 + 1))
    assert len(await roles["agent"].fetchval("SELECT image FROM app.video_stills")) == 1024 * 1024


# ------------------------------------------------------------------ money
async def _ledger(
    conn: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,
    *,
    video_version_id: uuid.UUID | None = None,
    eval_run_id: uuid.UUID | None = None,
    cost: str | None = "0.10",
    at: datetime = DAY,
) -> None:
    await _insert(
        conn,
        "model_usage_ledger",
        {
            "id": uuid.uuid4(),
            "business_unit_id": unit,
            "video_version_id": video_version_id,
            "eval_run_id": eval_run_id,
            "agent_key": "video.scene",
            "requested_by": owner,
            "model_alias": "video",
            "status": "SETTLED" if cost else "RESERVED",
            "reserved_usd": Decimal(1),
            "cost_usd": Decimal(cost) if cost else None,
            "created_at": at,
            "settled_at": at if cost else None,
        },
    )


async def test_a_video_call_is_booked_on_its_version_alone(
    roles: dict[str, asyncpg.Connection],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    unit: uuid.UUID,
    owner: uuid.UUID,
    video: dict[str, uuid.UUID],
) -> None:
    eval_id = uuid.uuid4()
    await _insert(
        admin_db,
        "agent_eval_runs",
        {
            "id": eval_id,
            "status": "QUEUED",
            "provider": "scripted",
            "model_id": "scripted-planner-v1",
            "effort": "medium",
            "max_cost_usd": Decimal(1),
            "planned_calls": 1,
            "started_by": owner,
            "step_up_at": DAY,
            "idempotency_key": f"eval-{eval_id}",
            "request_fingerprint": HASH,
            "created_at": DAY,
        },
    )
    with pytest.raises(CheckFailed):
        await _ledger(admin_db, unit, owner)
    with pytest.raises(CheckFailed):
        await _ledger(admin_db, unit, owner, video_version_id=video["version"], eval_run_id=eval_id)
    with pytest.raises(ForeignKeyFailed):  # another unit's name on it
        await _ledger(admin_db, business_units["KOPI_RETAIL"], owner, video_version_id=video["version"])
    await _ledger(roles["agent"], unit, owner, video_version_id=video["version"])


async def test_the_totals_keep_videos_and_agents_apart(
    roles: dict[str, asyncpg.Connection],
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,
    video: dict[str, uuid.UUID],
) -> None:
    other = await _version(admin_db, unit, await _project(admin_db, unit, owner), owner, "READY")
    await _ledger(admin_db, unit, owner, video_version_id=video["version"], cost="0.40")
    await _ledger(
        admin_db, unit, owner, video_version_id=video["version"], cost=None
    )  # reserved: counts in full
    await _ledger(admin_db, unit, owner, video_version_id=other, cost="0.25", at=DAY + timedelta(days=1))
    day = (DAY, DAY + timedelta(days=1))
    for role in ("api", "agent"):
        conn = roles[role]
        assert await conn.fetchval("SELECT app.model_usage_total($1, $2)", *day) == 0
        assert await conn.fetchval("SELECT app.eval_usage_total($1, $2)", *day) == 0
        assert await conn.fetchval("SELECT app.video_usage_total($1, $2)", *day) == Decimal("1.40")
        assert await conn.fetchval("SELECT app.video_version_usage($1)", video["version"]) == Decimal("1.40")
        assert await conn.fetchval("SELECT app.video_version_usage($1)", other) == Decimal("0.25")
    media = roles["media"]
    assert await media.fetchval("SELECT app.video_version_usage($1)", other) == Decimal("0.25")
    with pytest.raises(Denied):
        await media.fetchval("SELECT app.video_usage_total($1, $2)", *day)

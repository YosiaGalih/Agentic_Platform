"""What one video may cost (docs/phase-11/DESIGN.md section 3). The setting holds for every version; the Owner
may let one version that stopped go on with more, and whoever makes a video may hold it to less."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.core.errors import Conflict, PermissionDenied, StepUpRequired, ValidationFailed
from app.domains.identity.principal import Principal
from app.domains.video.projects import VideoStarted

from tests.conftest import Harness, SeedUser, TestDatabase
from tests.support.agents import signed_in
from tests.support.video_desk import VideoDesk, open_desk, principal_of

VERSIONS = "/api/v1/stock/video-versions"


@pytest.fixture
async def desk(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> VideoDesk:
    return await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser) -> tuple[Principal, Any]:
    _, client = await signed_in(harness, seed_user, "pemilik", ("owner", None))
    return await principal_of(harness, client), client


async def stopped(desk: VideoDesk, spent: str = "4.90") -> VideoStarted:
    """A version that reached the limit of US$5."""
    started = await desk.create()
    await desk.spend(started.version_id, spent)
    await desk.work()
    assert (await desk.version(started.version_id))["failure_code"] == "VIDEO_BUDGET_EXCEEDED"
    return started


async def test_the_owner_lets_a_stopped_video_go_on(
    desk: VideoDesk, owner: tuple[Principal, Any], admin_db: asyncpg.Connection
) -> None:
    started = await stopped(desk)
    [version] = (await desk.show(started.project_id)).versions
    assert (version.limit_usd, version.may_reach_usd) == (Decimal("5.00"), Decimal("8.00"))

    await desk.retry(started.version_id, owner[0], limit=Decimal("7"))
    await desk.work()
    [version] = (await desk.show(started.project_id)).versions
    assert (version.status, version.limit_usd, version.may_reach_usd) == ("STILLS", Decimal("7.00"), None)
    audit = await admin_db.fetchrow(
        "SELECT actor_user_id, safe_metadata FROM app.audit_logs WHERE action = 'stock.video.retried' "
        "AND resource_id = $1 ORDER BY seq DESC LIMIT 1",
        str(started.project_id),
    )
    assert audit is not None
    assert audit["actor_user_id"] == owner[0].user_id
    assert audit["safe_metadata"]["limit_usd"] == "7.00"


async def test_a_raised_limit_is_a_limit(
    desk: VideoDesk, harness: Harness, owner: tuple[Principal, Any]
) -> None:
    started = await stopped(desk)
    await desk.retry(started.version_id, owner[0], limit=Decimal("5.10"))
    await desk.work()
    version = await desk.version(started.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "VIDEO_BUDGET_EXCEEDED")
    await desk.retry(started.version_id, owner[0], limit=Decimal("7.00"))  # as often as it is needed
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "STILLS"
    harness.clock.advance(timedelta(days=1))
    await stopped(desk)  # the others keep the setting


@pytest.mark.parametrize(
    ("limit", "code"),
    [
        ("8.01", "ABOVE_DAILY_LIMIT"),
        ("4.90", "ALREADY_SPENT"),
        ("0", "OUT_OF_RANGE"),
        ("-1", "OUT_OF_RANGE"),
        ("NaN", "OUT_OF_RANGE"),
        ("6.005", "OUT_OF_RANGE"),
    ],
)
async def test_a_limit_that_makes_no_sense_is_refused(
    desk: VideoDesk, owner: tuple[Principal, Any], limit: str, code: str
) -> None:
    started = await stopped(desk)
    with pytest.raises(ValidationFailed) as refused:
        await desk.retry(started.version_id, owner[0], limit=Decimal(limit))
    assert [(error.field, error.code) for error in refused.value.field_errors] == [("limit_usd", code)]
    assert (await desk.version(started.version_id))["status"] == "FAILED"


@pytest.mark.parametrize("role", [("administrator", None), ("stock_operator", "STOCK_VIDEO")])
async def test_only_the_owner_raises_it(
    desk: VideoDesk,
    harness: Harness,
    seed_user: SeedUser,
    admin_db: asyncpg.Connection,
    role: tuple[str, str | None],
) -> None:
    started = await stopped(desk)
    user, client = await signed_in(harness, seed_user, "bukan-pemilik", role)
    with pytest.raises(PermissionDenied):
        await desk.retry(started.version_id, await principal_of(harness, client), limit=Decimal("6"))
    assert (await desk.version(started.version_id))["status"] == "FAILED"
    assert await admin_db.fetchval("SELECT count(*) FROM app.video_version_limits") == 0
    denied = await admin_db.fetchval(
        "SELECT count(*) FROM app.audit_logs WHERE action = 'authz.denied' AND actor_user_id = $1", user.id
    )
    assert denied == 1


async def test_it_asks_for_the_second_factor_again(
    desk: VideoDesk, harness: Harness, owner: tuple[Principal, Any]
) -> None:
    started = await stopped(desk)
    harness.clock.advance(timedelta(minutes=16))
    with pytest.raises(StepUpRequired):
        await desk.retry(started.version_id, owner[0], limit=Decimal("7"))
    await desk.retry(started.version_id, owner[0])  # going on within the limit needs none
    await desk.work()
    assert (await desk.version(started.version_id))["failure_code"] == "VIDEO_BUDGET_EXCEEDED"


async def test_whoever_makes_a_video_may_hold_it_to_less(
    desk: VideoDesk, owner: tuple[Principal, Any]
) -> None:
    started = await desk.create(limit=Decimal("2.00"))
    await desk.spend(started.version_id, "1.90")
    await desk.work()
    version = await desk.version(started.version_id)
    assert (version["status"], version["failure_code"]) == ("FAILED", "VIDEO_BUDGET_EXCEEDED")
    await desk.retry(started.version_id, limit=Decimal("5.00"))  # up to the setting this is theirs to say
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "STILLS"

    with pytest.raises(PermissionDenied):
        await desk.create(limit=Decimal("5.01"))
    ready = await desk.finished()
    revised = await desk.revise(ready.project_id, ready.version_id, "Hapus adegan 1", limit=Decimal("0.01"))
    await desk.work()
    assert (await desk.version(revised.version_id))["failure_code"] == "VIDEO_BUDGET_EXCEEDED"


async def test_going_on_keeps_a_limit_that_was_set(desk: VideoDesk, owner: tuple[Principal, Any]) -> None:
    started = await stopped(desk)
    await desk.retry(started.version_id, owner[0], limit=Decimal("7"))
    await desk.spend(started.version_id, "2.05")
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "FAILED"
    await desk.retry(started.version_id)
    [version] = (await desk.show(started.project_id)).versions
    assert version.limit_usd == Decimal("7.00")


async def test_what_is_finished_gets_no_other_limit(desk: VideoDesk, owner: tuple[Principal, Any]) -> None:
    ready = await desk.finished()
    with pytest.raises(Conflict) as refused:
        await desk.retry(ready.version_id, owner[0], limit=Decimal("7"))
    assert refused.value.code == "VERSION_NOT_FAILED"
    [version] = (await desk.show(ready.project_id)).versions
    assert version.may_reach_usd is None


async def test_over_the_api(
    desk: VideoDesk, harness: Harness, seed_user: SeedUser, owner: tuple[Principal, Any]
) -> None:
    started = await stopped(desk)
    path = f"{VERSIONS}/{started.version_id}/retry"
    _, operator = await signed_in(harness, seed_user, "operator", ("stock_operator", "STOCK_VIDEO"))
    refused = await operator.post(path, json={"limit_usd": "7.00"})
    assert (refused.status_code, refused.json()["code"]) == (403, "PERMISSION_DENIED")
    assert (await owner[1].post(path, json={"limit_usd": 7.5})).status_code == 400  # money is text
    assert (await owner[1].post(path, json={"limit_usd": "7.00", "model": "x"})).status_code == 400
    answer = await owner[1].post(path, json={"limit_usd": "7.00"})
    assert answer.status_code == 200, answer.text
    [version] = answer.json()["versions"]
    assert version["status"] != "FAILED"
    assert version["may_reach_usd"] is None
    assert Decimal(version["limit_usd"]) == 7
    await desk.work()


# ------------------------------------------------------------------ the table itself
Denied = asyncpg.exceptions.InsufficientPrivilegeError
ADD = (
    "INSERT INTO app.video_version_limits (id, business_unit_id, version_id, limit_usd, set_by, created_at) "
    "VALUES (gen_random_uuid(), $1, $2, $3, $4, now())"
)


async def test_a_limit_is_added_and_never_changed(
    desk: VideoDesk, owner: tuple[Principal, Any], admin_db: asyncpg.Connection
) -> None:
    started = await stopped(desk)
    await desk.retry(started.version_id, owner[0], limit=Decimal("7"))
    for change in (
        "UPDATE app.video_version_limits SET limit_usd = 100",
        "DELETE FROM app.video_version_limits",
    ):
        with pytest.raises(Denied):
            await admin_db.execute(change)


async def test_only_the_api_adds_one_and_only_in_its_unit(
    desk: VideoDesk, test_database: TestDatabase, business_units: dict[str, uuid.UUID]
) -> None:
    started = await stopped(desk)
    row = (desk.unit, started.version_id, Decimal("7"), desk.person.user_id)
    for url, units, allowed in (
        (test_database.agent_worker_url, [desk.unit], False),
        (test_database.media_url, [desk.unit], False),
        (test_database.scheduler_url, [desk.unit], False),
        (test_database.app_url, [business_units["KOPI_RETAIL"]], False),
        (test_database.app_url, [desk.unit], True),
    ):
        conn = await asyncpg.connect(url)
        try:
            await conn.execute(
                "SELECT set_config('app.business_unit_ids', $1, false)",
                "{" + ",".join(map(str, units)) + "}",
            )
            if allowed:
                await conn.execute(ADD, *row)
                assert await conn.fetchval("SELECT count(*) FROM app.video_version_limits") == 1
            else:
                with pytest.raises((Denied, asyncpg.exceptions.CheckViolationError)):
                    await conn.execute(ADD, *row)
        finally:
            await conn.close()


@pytest.mark.parametrize("amount", ["0", "-1", "100.01"])
async def test_the_table_knows_an_amount(desk: VideoDesk, admin_db: asyncpg.Connection, amount: str) -> None:
    started = await stopped(desk)
    with pytest.raises(asyncpg.exceptions.CheckViolationError):
        await admin_db.execute(ADD, desk.unit, started.version_id, Decimal(amount), desk.person.user_id)


async def test_a_version_that_is_being_made_keeps_its_limit(
    desk: VideoDesk, admin_db: asyncpg.Connection
) -> None:
    started = await desk.create()
    await desk.work()
    with pytest.raises(asyncpg.exceptions.CheckViolationError):
        await admin_db.execute(ADD, desk.unit, started.version_id, Decimal("7"), desk.person.user_id)

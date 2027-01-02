"""Kesehatan Sistem (docs/phase-10/DESIGN.md section 5): who may open it, what the office's own processes say
about themselves, what the scheduler tells the Owners and how often, and what is checked at night."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.clients.numbering import JAKARTA
from app.domains.system import facts
from app.domains.system.facts import RecordKind
from app.domains.system.monitor import LOOK_EVERY
from app.domains.system.nightly import night_of
from app.media_worker import MediaWorker

from tests.conftest import Harness, SeededUser, SeedUser
from tests.support.agents import login, make_worker, signed_in
from tests.support.automations import insert, make_monitor, make_scheduler, notices, set_clock, told
from tests.support.creative import Member, member
from tests.support.kopi import kopi_menu, seed_balance
from tests.support.media import Factory
from tests.support.video import insert_project, insert_version

HEALTH = "/api/v1/system/health"
KIND = "SYSTEM_HEALTH"
GOOD = {"scanner": True, "sandbox": True}


@pytest.fixture(autouse=True)
async def days_of_their_own(harness: Harness, admin_db: asyncpg.Connection) -> None:
    """Nobody removes what the audit log holds, and some tests refuse one person many times or work in a later
    year. These tests begin on a day after everything in it, at the same hour."""
    last = await admin_db.fetchval("SELECT max(occurred_at) FROM app.audit_logs")
    if last is not None and last > harness.clock.now() - timedelta(days=1):
        harness.clock.advance(timedelta(days=(last - harness.clock.now()).days + 2))


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser) -> tuple[SeededUser, httpx.AsyncClient]:
    return await signed_in(harness, seed_user, "pemilik", ("owner", None))


async def health(client: httpx.AsyncClient) -> tuple[str, dict[str, dict[str, Any]]]:
    response = await client.get(HEALTH)
    assert response.status_code == 200, response.text
    body = response.json()
    return body["level"], {check["key"]: check for check in body["checks"]}


async def media_says(
    admin_db: asyncpg.Connection, at: datetime, facts: dict[str, Any] | None = None, **more: Any
) -> None:
    await admin_db.execute("DELETE FROM app.service_heartbeats")
    said = (facts or GOOD) | {"virus_list_from": (at - timedelta(days=1)).isoformat()} | more
    await insert(
        admin_db,
        "service_heartbeats",
        service="MEDIA_WORKER",
        instance="media-1",
        version="0.1.0",
        last_seen_at=at,
        facts=said,
    )


async def recorded(admin_db: asyncpg.Connection, *kinds: RecordKind, at: datetime, ok: bool = True) -> None:
    for kind in kinds:
        await insert(admin_db, "system_records", id=uuid.uuid4(), kind=kind.value, ok=ok, finished_at=at)


async def all_well(harness: Harness, admin_db: asyncpg.Connection) -> None:
    now = harness.clock.now()
    await make_worker(harness).heartbeat()
    await make_scheduler(harness).heartbeat()
    await media_says(admin_db, now)
    await recorded(admin_db, *RecordKind, at=now)


# ---------------------------------------------------------------------- the page
async def test_the_owner_and_the_administrator_see_it_and_nobody_else(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], owner: Any
) -> None:
    assert (await owner[1].get(HEALTH)).status_code == 200
    admin = await signed_in(harness, seed_user, "admin", ("administrator", None))
    assert (await admin[1].get(HEALTH)).status_code == 200
    for role, unit in (("finance", None), ("viewer_auditor", None), ("sales_cs", "KOPI_RETAIL")):
        _, client = await signed_in(harness, seed_user, role.replace("_", "-"), (role, unit))
        assert (await client.get(HEALTH)).status_code == 403, role
    assert (await harness.client().get(HEALTH)).status_code == 401


async def test_a_fresh_system_says_what_is_missing(owner: Any) -> None:
    level, checks = await health(owner[1])
    assert level == "GAWAT"
    assert {key: check["level"] for key, check in checks.items()} == {
        "AI_WORKER": "TIDAK_DIPASANG",
        "SCHEDULER": "GAWAT",
        "MEDIA_WORKER": "GAWAT",
        "SCANNER": "GAWAT",
        "SANDBOX": "GAWAT",
        "VIRUS_LIST": "GAWAT",
        "AI_QUEUE": "BAIK",
        "MEDIA_QUEUE": "BAIK",
        "DEAD_JOBS": "BAIK",
        "DISK": "BAIK",
        "BACKUP_DATABASE": "PERHATIAN",
        "BACKUP_STORAGE": "PERHATIAN",
        "AUDIT_CHAIN": "PERHATIAN",
        "KOPI_STOCK": "PERHATIAN",
        "AI_BUDGET": "BAIK",
        "REFUSALS": "BAIK",
        "LOGIN": "PERHATIAN",
    }


async def test_everything_well_but_the_simulated_login(
    harness: Harness, admin_db: asyncpg.Connection, owner: Any
) -> None:
    await all_well(harness, admin_db)
    level, checks = await health(owner[1])
    assert {key for key, check in checks.items() if check["level"] != "BAIK"} == {"LOGIN"}
    assert level == "PERHATIAN"
    harness.clock.advance(timedelta(minutes=4))
    level, checks = await health(owner[1])
    assert level == "GAWAT"
    assert {key for key, check in checks.items() if check["level"] == "GAWAT"} == {
        "AI_WORKER",
        "SCHEDULER",
        "MEDIA_WORKER",
        "SCANNER",
        "SANDBOX",
        "VIRUS_LIST",
    }


async def test_a_disk_that_fills_up_is_said_before_everything_stops(
    monkeypatch: pytest.MonkeyPatch, harness: Harness, admin_db: asyncpg.Connection, owner: Any
) -> None:
    await all_well(harness, admin_db)
    monkeypatch.setattr(facts, "free_disk", lambda: 2_400_000_000)
    level, checks = await health(owner[1])
    assert level == "GAWAT"
    assert checks["DISK"]["summary"] == "Sisa 2,4 GB."
    assert "runbook PRODUCTION" in checks["DISK"]["action"]


async def _media_job(admin_db: asyncpg.Connection, status: str, at: datetime, **more: Any) -> None:
    values = {
        "id": uuid.uuid4(),
        "kind": "PURGE",
        "status": status,
        "run_after": at,
        "max_attempts": 3,
        "created_at": at,
        "updated_at": at,
    }
    await insert(admin_db, "media_jobs", **(values | more))


async def test_a_job_that_waits_and_one_that_died_are_counted(
    harness: Harness, admin_db: asyncpg.Connection, owner: Any
) -> None:
    now = harness.clock.now()
    await _media_job(admin_db, "QUEUED", now + timedelta(hours=1))  # not its time yet
    await _media_job(admin_db, "DEAD", now - timedelta(hours=25))
    _, checks = await health(owner[1])
    assert checks["MEDIA_QUEUE"]["summary"] == "Tidak ada yang menunggu."
    assert checks["DEAD_JOBS"]["level"] == "BAIK"

    await admin_db.execute("DELETE FROM app.media_jobs")
    await _media_job(admin_db, "DEAD", now - timedelta(hours=23))
    # Its worker died: the job waits again since its lease ran out.
    lost = {"locked_by": "gone", "locked_until": now - timedelta(minutes=20), "lease_token": uuid.uuid4()}
    await _media_job(admin_db, "RUNNING", now - timedelta(hours=3), **lost)
    _, checks = await health(owner[1])
    assert checks["MEDIA_QUEUE"]["level"] == "PERHATIAN"
    assert checks["MEDIA_QUEUE"]["summary"].startswith("1 pekerjaan menunggu")
    assert checks["DEAD_JOBS"]["summary"] == "1 media dalam 24 jam terakhir."


async def _video(
    admin_db: asyncpg.Connection, unit: uuid.UUID, by: uuid.UUID, status: str, *steps: str, at: datetime
) -> None:
    """A version of a video with one step in each of these states, due since ``at``."""
    project = await insert_project(admin_db, unit, by)
    version = await insert_version(admin_db, unit, project, by, status, updated_at=at)
    for position, state in enumerate(steps, start=1):
        row = {"id": uuid.uuid4(), "business_unit_id": unit, "version_id": version, "kind": "SCENE"}
        row |= {"position": position, "status": state, "run_after": at, "created_at": at, "updated_at": at}
        if state == "FAILED":
            row |= {"error_code": "SCENE_INVALID", "finished_at": at}
        await insert(admin_db, "video_steps", **row)


async def test_only_steps_of_a_video_that_the_worker_would_take_wait(
    harness: Harness, admin_db: asyncpg.Connection, owner: Any, business_units: dict[str, uuid.UUID]
) -> None:
    """What a cancelled or failed version left behind is never done, and no screen could clear it."""
    unit, by, now = business_units["STOCK_VIDEO"], owner[0].id, harness.clock.now()
    await _video(admin_db, unit, by, "CANCELLED", "PENDING", "PENDING", at=now - timedelta(days=3))
    await _video(admin_db, unit, by, "FAILED", "FAILED", "PENDING", at=now - timedelta(hours=25))
    await _video(admin_db, unit, by, "WRITING", "FAILED", "PENDING", at=now - timedelta(hours=2))  # stopping
    _, checks = await health(owner[1])
    assert checks["AI_QUEUE"]["summary"] == "Tidak ada yang menunggu."
    assert checks["DEAD_JOBS"]["level"] == "BAIK"

    await _video(admin_db, unit, by, "WRITING", "PENDING", at=now - timedelta(hours=2))
    await _video(admin_db, unit, by, "FAILED", "FAILED", "FAILED", "PENDING", at=now - timedelta(hours=3))
    _, checks = await health(owner[1])
    assert checks["AI_QUEUE"]["level"] == "GAWAT"
    assert checks["AI_QUEUE"]["summary"].startswith("1 pekerjaan menunggu")
    assert checks["DEAD_JOBS"]["summary"] == "1 AI dalam 24 jam terakhir."  # one video, not its steps


async def test_one_person_refused_again_and_again_shows(harness: Harness, seed_user: SeedUser) -> None:
    owner = await signed_in(harness, seed_user, "pemilik", ("owner", None))

    async def refused(person: uuid.UUID, times: int) -> None:
        for _ in range(times):
            await harness.services.audit.record_independent(
                AuditEvent(
                    action="test.refused",
                    resource_type="test",
                    resource_id="x",
                    outcome=Outcome.DENIED,
                    actor_type=ActorType.USER,
                    actor_user_id=person,
                )
            )

    one, other = uuid.uuid4(), uuid.uuid4()
    await refused(one, 19)
    await refused(other, 19)
    assert (await health(owner[1]))[1]["REFUSALS"]["level"] == "BAIK"  # two people, not one
    await refused(one, 1)
    _, checks = await health(owner[1])
    assert checks["REFUSALS"]["summary"] == "Satu orang ditolak 20 kali dalam satu jam terakhir."
    harness.clock.advance(timedelta(minutes=61))
    assert (await health(await _again(harness, owner)))[1]["REFUSALS"]["level"] == "BAIK"


async def test_the_page_names_nobody_and_no_machine(
    harness: Harness, admin_db: asyncpg.Connection, owner: Any
) -> None:
    await all_well(harness, admin_db)
    text = (await owner[1].get(HEALTH)).text
    for word in ("media-1", "test-scheduler-1", "@", "postgres", "/spool", "localhost"):
        assert word not in text


# ---------------------------------------------------------------------- the media worker speaks for two
async def test_the_media_worker_says_what_it_reaches(
    harness: Harness, admin_db: asyncpg.Connection, owner: Any, make_context: Factory
) -> None:
    def media_worker(**settings: Any) -> MediaWorker:
        ctx = make_context(**settings)
        ctx.clock.offset = harness.clock.offset  # type: ignore[attr-defined]  # the same day as the page
        return MediaWorker(ctx)

    await media_worker().report()
    said = await admin_db.fetchval("SELECT facts FROM app.service_heartbeats")
    assert (said["scanner"], said["sandbox"]) == (True, True)
    _, checks = await health(owner[1])
    assert {checks[key]["level"] for key in ("MEDIA_WORKER", "SCANNER", "SANDBOX")} == {"BAIK"}

    await media_worker(clamd_port=1).report()  # the same service, another answer
    said = await admin_db.fetchval("SELECT facts FROM app.service_heartbeats")
    assert (said["scanner"], said["virus_list_from"]) == (False, None)
    _, checks = await health(owner[1])
    assert (checks["SCANNER"]["level"], checks["SCANNER"]["follows"]) == ("GAWAT", False)
    assert (checks["VIRUS_LIST"]["level"], checks["VIRUS_LIST"]["follows"]) == ("GAWAT", True)


# ---------------------------------------------------------------------- the notices
async def test_every_owner_is_told_once_a_day_and_again_when_it_gets_worse(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, owner: Any
) -> None:
    partner, _ = await signed_in(harness, seed_user, "mitra", ("owner", None))
    await signed_in(harness, seed_user, "admin", ("administrator", None))
    at = harness.clock.now().astimezone(JAKARTA).replace(hour=9, minute=0, second=0, microsecond=0)
    set_clock(harness, at + timedelta(days=1))
    monitor = make_monitor(harness)
    await all_well(harness, admin_db)
    assert await monitor.look() == 0

    now = harness.clock.now()
    await _media_job(admin_db, "QUEUED", now - timedelta(minutes=20))
    assert await monitor.look() == 1
    assert await monitor.look() == 0
    assert await told(admin_db, KIND) == sorted([owner[0].id, partner.id], key=str)
    first = (await notices(admin_db, KIND))[0]
    assert first["title"] == "Perlu perhatian: Antrean media"
    assert first["body"].startswith("1 pekerjaan menunggu")
    assert first["link_path"] == "/system"

    await admin_db.execute("UPDATE app.media_jobs SET run_after = $1", now - timedelta(minutes=70))
    assert await monitor.look() == 1
    await admin_db.execute("UPDATE app.media_jobs SET run_after = $1", now - timedelta(minutes=20))
    assert await monitor.look() == 0  # better than it was is no news
    titles = [row["title"] for row in await notices(admin_db, KIND)]
    assert titles.count("Gawat: Antrean media") == 2

    harness.clock.advance(timedelta(days=1))
    await all_well(harness, admin_db)
    assert await monitor.look() == 1  # a new day, and it still waits


async def test_what_follows_from_another_trouble_is_not_told_by_itself(
    harness: Harness, admin_db: asyncpg.Connection, owner: Any
) -> None:
    await all_well(harness, admin_db)
    await admin_db.execute("DELETE FROM app.service_heartbeats")
    assert await make_monitor(harness).look() == 1
    assert [row["title"] for row in await notices(admin_db, KIND)] == ["Gawat: Pekerja media"]


async def test_two_schedulers_tell_it_once(
    harness: Harness, admin_db: asyncpg.Connection, owner: Any
) -> None:
    await all_well(harness, admin_db)
    await admin_db.execute("DELETE FROM app.service_heartbeats")
    sent = await asyncio.gather(
        make_monitor(harness).look(), make_monitor(harness, scheduler_id="test-scheduler-2").look()
    )
    assert sorted(sent) == [0, 1]
    assert len(await notices(admin_db, KIND)) == 1


async def test_the_first_look_waits_until_the_other_services_had_time_to_start(
    harness: Harness, admin_db: asyncpg.Connection, owner: Any
) -> None:
    time = [1000.0]
    monitor = make_monitor(harness, monotonic=lambda: time[0])
    assert await monitor.maybe_look() == 0
    time[0] += LOOK_EVERY.total_seconds() - 1
    assert await monitor.maybe_look() == 0
    assert await notices(admin_db, KIND) == []
    time[0] += 1
    assert await monitor.maybe_look() > 0


# ---------------------------------------------------------------------- the night
def test_a_night_begins_at_two() -> None:
    def at(day: int, hour: int, minute: int = 0) -> datetime:
        return datetime(2027, 1, day, hour, minute, tzinfo=JAKARTA)

    assert night_of(at(5, 1, 59)) == at(4, 2)
    assert night_of(at(5, 2)) == at(5, 2)
    assert night_of(at(5, 23)) == at(5, 2)


async def test_the_night_checks_both_once_and_catches_up(
    harness: Harness, admin_db: asyncpg.Connection, owner: Any
) -> None:
    nightly = harness.services.nightly_checks
    both = [RecordKind.AUDIT_CHAIN, RecordKind.KOPI_STOCK]
    made = await asyncio.gather(nightly.catch_up(), nightly.catch_up())
    assert sorted(made[0] + made[1]) == both  # two processes at once: each check is made by one
    assert await nightly.catch_up() == []
    _, checks = await health(owner[1])
    assert "catatan utuh" in checks["AUDIT_CHAIN"]["summary"]
    assert (checks["AUDIT_CHAIN"]["level"], checks["KOPI_STOCK"]["level"]) == ("BAIK", "BAIK")
    harness.clock.advance(timedelta(days=1))
    assert await nightly.catch_up() == both


async def test_a_check_that_cannot_be_made_does_not_hold_up_the_other(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    nightly = harness.services.nightly_checks

    async def broken(session: Any) -> Any:
        raise RuntimeError("broken")

    monkeypatch.setitem(nightly._checks, RecordKind.AUDIT_CHAIN, broken)
    assert await nightly.catch_up() == [RecordKind.KOPI_STOCK]


async def test_the_ai_worker_says_it_lives_during_a_long_call(
    harness: Harness, admin_db: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker, stop = make_worker(harness), asyncio.Event()
    monkeypatch.setattr("app.worker.HEARTBEAT_INTERVAL_SECONDS", 0.05)

    async def long_call() -> bool:
        await stop.wait()
        return False

    monkeypatch.setattr(worker, "run_once", long_call)
    running = asyncio.create_task(worker.run_forever(stop))
    seen = set()
    for _ in range(40):
        harness.clock.advance(timedelta(seconds=1))
        await asyncio.sleep(0.05)
        seen.add(await admin_db.fetchval("SELECT max(last_seen_at) FROM app.worker_heartbeats"))
        if len(seen - {None}) >= 3:
            break
    stop.set()
    await running
    assert len(seen - {None}) >= 3


async def _make(harness: Harness, admin_db: asyncpg.Connection, kind: RecordKind) -> asyncpg.Record:
    harness.clock.advance(timedelta(days=1))
    await harness.services.nightly_checks.catch_up()
    row = await admin_db.fetchrow(
        "SELECT ok, facts->>'checked' AS checked, facts->>'wrong' AS wrong FROM app.system_records "
        "WHERE kind = $1 ORDER BY finished_at DESC LIMIT 1",
        kind.value,
    )
    assert row is not None
    return row


async def test_stock_that_disagrees_with_its_movements_is_found(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    boss: Member = await member(harness, seed_user, business_units, "bos", "owner", "KOPI_RETAIL")
    milk = (await kopi_menu(boss, boss.unit)).items["SUSU_SAPI"]
    await seed_balance(admin_db, milk, "3000", "18")
    good = await _make(harness, admin_db, RecordKind.KOPI_STOCK)
    assert (good["ok"], good["checked"], good["wrong"]) == (True, "6", "0")
    change = "UPDATE app.kopi_stock_balances SET on_hand = on_hand + $2 WHERE item_id = $1"
    await admin_db.execute(change, uuid.UUID(milk), 1)
    bad = await _make(harness, admin_db, RecordKind.KOPI_STOCK)
    assert (bad["ok"], bad["checked"], bad["wrong"]) == (False, "6", "1")


async def test_an_audit_log_cut_short_is_found_and_stays_found(
    harness: Harness, admin_db: asyncpg.Connection, owner: Any
) -> None:
    """The chain of what is left is whole; only its length tells."""
    assert (await _make(harness, admin_db, RecordKind.AUDIT_CHAIN))["ok"]
    longest = "jsonb_build_object('checked', (facts->>'checked')::int + 2, 'wrong', 0)"
    await admin_db.execute(f"UPDATE app.system_records SET facts = {longest} WHERE kind = 'AUDIT_CHAIN'")
    for _ in range(2):
        row = await _make(harness, admin_db, RecordKind.AUDIT_CHAIN)
        assert (row["ok"], row["wrong"]) == (False, "0")
    _, checks = await health(await _again(harness, owner))
    assert checks["AUDIT_CHAIN"]["level"] == "GAWAT"
    assert checks["AUDIT_CHAIN"]["summary"].startswith("Catatan yang terakhir hilang")


async def _again(harness: Harness, owner: tuple[SeededUser, httpx.AsyncClient]) -> httpx.AsyncClient:
    """The Owner signed in again: the clock moved past the session."""
    client = harness.client()
    await login(harness, client, owner[0], mfa=True)
    return client

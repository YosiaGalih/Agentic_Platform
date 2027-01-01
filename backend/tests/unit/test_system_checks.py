"""What the page about the system says, from facts alone (docs/phase-10/DESIGN.md section 5): each limit on
both of its sides, what follows from what, and that nothing unknown is called good."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.domains.system.checks import (
    CheckKey,
    Level,
    MediaFacts,
    QueueFacts,
    RecordFacts,
    SystemFacts,
    all_checks,
    moment,
    worst,
)

NOW = datetime(2027, 1, 5, 3, 0, tzinfo=UTC)  # 10.00 WIB
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
SECOND = timedelta(seconds=1)

GB = 10**9
MEDIA = MediaFacts(seen_at=NOW, scanner=True, sandbox=True, virus_list_from=NOW - DAY)
GOOD = SystemFacts(
    now=NOW,
    ai_worker_seen=NOW,
    ai_paused=False,
    scheduler_seen=NOW,
    media=MEDIA,
    ai_queue=QueueFacts(),
    media_queue=QueueFacts(),
    disk_free=40 * GB,
    backup_database=NOW - HOUR,
    backup_storage=NOW - HOUR,
    restore_drill=NOW - DAY,
    audit_chain=RecordFacts(ok=True, finished_at=NOW - HOUR, checked=542),
    kopi_stock=RecordFacts(ok=True, finished_at=NOW - HOUR, checked=11),
    ai_spent=Decimal("0.10"),
    ai_limit=Decimal("5.00"),
    refusals=0,
    login_simulated=False,
)


def check_of(key: CheckKey, **facts: object):  # type: ignore[no-untyped-def]
    found = {check.key: check for check in all_checks(replace(GOOD, **facts))}
    return found[key]


def test_a_healthy_system_has_nothing_to_do() -> None:
    checks = all_checks(GOOD)
    assert [check.key for check in checks] == list(CheckKey)
    assert {check.level for check in checks} == {Level.BAIK}
    assert [check.action for check in checks] == [None] * len(checks)
    assert worst(checks) is Level.BAIK


@pytest.mark.parametrize(
    ("key", "facts", "level"),
    [
        (CheckKey.AI_WORKER, {"ai_worker_seen": NOW - 3 * MINUTE}, Level.BAIK),
        (CheckKey.AI_WORKER, {"ai_worker_seen": NOW - 3 * MINUTE - SECOND}, Level.GAWAT),
        (CheckKey.AI_WORKER, {"ai_worker_seen": None}, Level.TIDAK_DIPASANG),
        (CheckKey.AI_WORKER, {"ai_worker_seen": NOW - DAY, "ai_paused": True}, Level.TIDAK_DIPASANG),
        (CheckKey.SCHEDULER, {"scheduler_seen": NOW - 4 * MINUTE}, Level.GAWAT),
        (CheckKey.SCHEDULER, {"scheduler_seen": None}, Level.GAWAT),
        (CheckKey.MEDIA_WORKER, {"media": None}, Level.GAWAT),
        (CheckKey.MEDIA_WORKER, {"media": replace(MEDIA, seen_at=NOW - 4 * MINUTE)}, Level.GAWAT),
        (CheckKey.SCANNER, {"media": replace(MEDIA, scanner=False)}, Level.GAWAT),
        (CheckKey.SANDBOX, {"media": replace(MEDIA, sandbox=False)}, Level.GAWAT),
        (CheckKey.VIRUS_LIST, {"media": replace(MEDIA, virus_list_from=NOW - 7 * DAY)}, Level.BAIK),
        (
            CheckKey.VIRUS_LIST,
            {"media": replace(MEDIA, virus_list_from=NOW - 7 * DAY - SECOND)},
            Level.PERHATIAN,
        ),
        (CheckKey.VIRUS_LIST, {"media": replace(MEDIA, virus_list_from=NOW - 30 * DAY)}, Level.PERHATIAN),
        (CheckKey.VIRUS_LIST, {"media": replace(MEDIA, virus_list_from=NOW - 31 * DAY)}, Level.GAWAT),
        (CheckKey.VIRUS_LIST, {"media": replace(MEDIA, virus_list_from=None)}, Level.PERHATIAN),
        (CheckKey.AI_QUEUE, {"ai_queue": QueueFacts(2, NOW - 14 * MINUTE)}, Level.BAIK),
        (CheckKey.AI_QUEUE, {"ai_queue": QueueFacts(2, NOW - 15 * MINUTE)}, Level.PERHATIAN),
        (CheckKey.MEDIA_QUEUE, {"media_queue": QueueFacts(2, NOW - 59 * MINUTE)}, Level.PERHATIAN),
        (CheckKey.MEDIA_QUEUE, {"media_queue": QueueFacts(2, NOW - 60 * MINUTE)}, Level.GAWAT),
        (CheckKey.DEAD_JOBS, {"media_queue": QueueFacts(dead=1)}, Level.PERHATIAN),
        (CheckKey.DISK, {"disk_free": 10 * GB}, Level.BAIK),
        (CheckKey.DISK, {"disk_free": 10 * GB - 1}, Level.PERHATIAN),
        (CheckKey.DISK, {"disk_free": 3 * GB}, Level.PERHATIAN),
        (CheckKey.DISK, {"disk_free": 3 * GB - 1}, Level.GAWAT),
        (CheckKey.BACKUP_DATABASE, {"backup_database": NOW - 36 * HOUR}, Level.BAIK),
        (CheckKey.BACKUP_DATABASE, {"backup_database": NOW - 36 * HOUR - SECOND}, Level.PERHATIAN),
        (CheckKey.BACKUP_STORAGE, {"backup_storage": NOW - 72 * HOUR}, Level.PERHATIAN),
        (CheckKey.BACKUP_STORAGE, {"backup_storage": NOW - 72 * HOUR - SECOND}, Level.GAWAT),
        (CheckKey.BACKUP_STORAGE, {"backup_storage": None}, Level.PERHATIAN),
        (CheckKey.AUDIT_CHAIN, {"audit_chain": None}, Level.PERHATIAN),
        (CheckKey.AUDIT_CHAIN, {"audit_chain": RecordFacts(True, NOW - 48 * HOUR)}, Level.BAIK),
        (CheckKey.AUDIT_CHAIN, {"audit_chain": RecordFacts(True, NOW - 49 * HOUR)}, Level.PERHATIAN),
        (CheckKey.AUDIT_CHAIN, {"audit_chain": RecordFacts(False, NOW, 3, 4)}, Level.GAWAT),
        (CheckKey.KOPI_STOCK, {"kopi_stock": RecordFacts(False, NOW - 90 * HOUR, 11, 2)}, Level.GAWAT),
        (CheckKey.AI_BUDGET, {"ai_spent": Decimal("3.99")}, Level.BAIK),
        (CheckKey.AI_BUDGET, {"ai_spent": Decimal("4.00")}, Level.PERHATIAN),
        (CheckKey.AI_BUDGET, {"ai_spent": Decimal("5.00")}, Level.GAWAT),
        (CheckKey.REFUSALS, {"refusals": 19}, Level.BAIK),
        (CheckKey.REFUSALS, {"refusals": 20}, Level.PERHATIAN),
        (CheckKey.LOGIN, {"login_simulated": True}, Level.PERHATIAN),
    ],
)
def test_the_level_of_a_check(key: CheckKey, facts: dict[str, object], level: Level) -> None:
    check = check_of(key, **facts)
    assert check.level is level
    assert (check.action is None) == (level is Level.BAIK)


def test_what_cannot_be_known_is_not_called_good_and_follows() -> None:
    """The scanner and the sandbox are only known through the media worker."""
    checks = {check.key: check for check in all_checks(replace(GOOD, media=None))}
    behind = [checks[key] for key in (CheckKey.SCANNER, CheckKey.SANDBOX, CheckKey.VIRUS_LIST)]
    assert {check.level for check in behind} == {Level.GAWAT}
    assert all(check.follows for check in behind)
    assert not checks[CheckKey.MEDIA_WORKER].follows
    assert check_of(CheckKey.VIRUS_LIST, media=replace(MEDIA, scanner=False)).follows


def test_a_queue_behind_a_dead_service_follows_and_a_stuck_one_does_not() -> None:
    late = QueueFacts(2, NOW - 2 * HOUR)
    for key, name, causes in (
        (CheckKey.AI_QUEUE, "ai_queue", [{"ai_worker_seen": NOW - HOUR}]),
        (
            CheckKey.MEDIA_QUEUE,
            "media_queue",
            [
                {"media": None},
                {"media": replace(MEDIA, scanner=False)},
                {"media": replace(MEDIA, sandbox=False)},
            ],
        ),
    ):
        stuck = check_of(key, **{name: late})
        assert (stuck.level, stuck.follows) == (Level.GAWAT, False)
        for cause in causes:
            behind = check_of(key, **{name: late}, **cause)
            assert (behind.level, behind.follows) == (Level.GAWAT, True)
    # Nobody is told of a worker that was never installed, so the work that waits for it must be told.
    assert not check_of(CheckKey.AI_QUEUE, ai_queue=late, ai_worker_seen=None).follows


def test_what_waits_while_the_agents_are_paused_is_no_trouble() -> None:
    queue = check_of(CheckKey.AI_QUEUE, ai_queue=QueueFacts(3, NOW - DAY), ai_paused=True)
    assert (queue.level, queue.action) == (Level.BAIK, None)
    assert queue.summary == "Agent sedang dijeda. 3 pekerjaan menunggu sampai jedanya dicabut."


@pytest.mark.parametrize(
    ("drill", "level", "said"),
    [
        (NOW - 10 * DAY, Level.BAIK, "terakhir dicoba 26 Des 2026"),
        (NOW - 10 * DAY - SECOND, Level.PERHATIAN, "terakhir dicoba 26 Des 2026"),
        (NOW - 30 * DAY, Level.PERHATIAN, "terakhir dicoba 6 Des 2026"),
        (NOW - 30 * DAY - SECOND, Level.GAWAT, "terakhir dicoba 6 Des 2026"),
        (None, Level.PERHATIAN, "belum pernah dicoba"),
    ],
)
def test_a_backup_nobody_could_restore_is_not_called_good(
    drill: datetime | None, level: Level, said: str
) -> None:
    """It is rehearsed once a week by itself; when that fails week after week, somebody has to know."""
    database = check_of(CheckKey.BACKUP_DATABASE, restore_drill=drill)
    assert (database.level, said in database.summary) == (level, True)
    assert ("uji pulih" in (database.action or "")) is (level is not Level.BAIK)
    assert check_of(CheckKey.BACKUP_STORAGE, restore_drill=drill).level is Level.BAIK
    # No backup at all is the first thing to do something about.
    late = check_of(CheckKey.BACKUP_DATABASE, restore_drill=drill, backup_database=NOW - 4 * DAY)
    assert late.level is Level.GAWAT
    assert "Jalankan pencadangan sekarang" in (late.action or "")


def test_the_login_is_left_out_where_it_cannot_be_known() -> None:
    assert CheckKey.LOGIN not in {check.key for check in all_checks(replace(GOOD, login_simulated=None))}


def test_the_worst_counts_and_what_is_not_installed_does_not() -> None:
    assert worst(all_checks(replace(GOOD, ai_worker_seen=None))) is Level.BAIK
    assert worst(all_checks(replace(GOOD, refusals=20))) is Level.PERHATIAN
    assert worst(all_checks(replace(GOOD, refusals=20, scheduler_seen=None))) is Level.GAWAT


def test_the_words_hold_the_figures() -> None:
    assert moment(NOW) == "5 Jan 2027 pukul 10.00 WIB"
    queue = check_of(CheckKey.AI_QUEUE, ai_queue=QueueFacts(3, NOW - HOUR))
    assert queue.summary == "3 pekerjaan menunggu, yang tertua sejak 5 Jan 2027 pukul 09.00 WIB."
    dead = check_of(CheckKey.DEAD_JOBS, ai_queue=QueueFacts(dead=1), media_queue=QueueFacts(dead=2))
    assert dead.summary == "1 AI dan 2 media dalam 24 jam terakhir."
    assert "542 catatan utuh" in check_of(CheckKey.AUDIT_CHAIN).summary
    changed = check_of(CheckKey.AUDIT_CHAIN, audit_chain=RecordFacts(False, NOW, 3, 4))
    assert changed.summary.startswith("Catatan nomor 4 tidak cocok")
    cut = check_of(CheckKey.AUDIT_CHAIN, audit_chain=RecordFacts(False, NOW, 3, 0))
    assert cut.summary.startswith("Catatan yang terakhir hilang")
    assert check_of(CheckKey.AI_BUDGET).summary == "Terpakai US$0.10 dari US$5.00."

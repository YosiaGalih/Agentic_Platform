"""``python -m app.cli video ...``: the video service from a terminal (docs/phase-7/DESIGN.md section 17, M1).
Whoever runs it names the person it is for, and gets what that person may do without a second factor: no
Owner or Administrator powers from a terminal."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import asyncpg
import httpx
import pytest
from app import video_cli
from app.cli import build_parser
from app.core.config import Settings

from tests.conftest import Harness, SeedUser, TestDatabase, cli_env, make_settings
from tests.support import storage as test_s3
from tests.support.cli import CliResult, run_cli
from tests.support.video_desk import SCRIPT, VideoDesk, open_desk

PERSON = "stock@kbt.test"


@pytest.fixture
async def desk(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> VideoDesk:
    return await open_desk(harness, seed_user, admin_db, business_units["STOCK_VIDEO"])


@dataclass
class Terminal:
    """The command without a new process for each: ``test_the_command_itself`` starts one."""

    settings: Settings
    folder: Path

    async def __call__(self, *args: str) -> CliResult:
        code, report = await video_cli.run(build_parser().parse_args(("video", *args)), self.settings)
        printed = json.dumps(report, default=str)
        return CliResult(code, json.loads(printed), printed)

    async def create(self, person: str = PERSON, script: str | bytes = SCRIPT, *more: str) -> CliResult:
        path = self.folder / "naskah.txt"
        path.write_bytes(script if isinstance(script, bytes) else script.encode())
        values = ("--purpose", "social", "--format", "vertical", *more)
        return await self("create", "--as", person, *values, "--script-file", str(path))


@pytest.fixture
def terminal(test_database: TestDatabase, tmp_path: Path) -> Terminal:
    return Terminal(make_settings(test_database), tmp_path)


async def _videos(admin: asyncpg.Connection) -> int:
    count = await admin.fetchval("SELECT count(*) FROM app.video_projects")
    assert isinstance(count, int)
    return count


async def _events(desk: VideoDesk, resource: uuid.UUID, action: str) -> list[asyncpg.Record]:
    return list(
        await desk.admin.fetch(
            "SELECT * FROM app.audit_logs WHERE resource_id = $1 AND action = $2 ORDER BY seq",
            str(resource),
            action,
        )
    )


# ---------------------------------------------------------------- what it does
async def test_the_command_itself(desk: VideoDesk, test_database: TestDatabase) -> None:
    """Through ``python -m app.cli``, as an operator runs it, with the script on standard input."""
    env = cli_env(
        test_database, STORAGE_ENDPOINT_URL=test_s3.S3_URL, STORAGE_CREDENTIALS=test_s3.API_CREDENTIALS
    )
    script = "Kopi “susu” gula aren — café ☕\r\nDatang sebelum jam sepuluh.\n"
    options = "--as Stock@KBT.test --purpose social --format vertical --seconds 20 --script-file -"
    result = await run_cli("video", "create", *options.split(), env=env, stdin=script)
    assert result.code == 0, result.output
    assert "gula aren" not in result.output  # the script stays in the database
    project = uuid.UUID(result.report["project"])
    row = await desk.admin.fetchrow("SELECT * FROM app.video_projects WHERE id = $1", project)
    assert row is not None
    assert row["script"] == "Kopi “susu” gula aren — café ☕\nDatang sebelum jam sepuluh."
    assert (row["purpose"], row["format"], row["requested_seconds"]) == ("SOCIAL", "vertical", 20)
    assert (row["created_by"], row["business_unit_id"]) == (desk.person.user_id, desk.unit)
    assert (await desk.version(uuid.UUID(result.report["version"])))["status"] == "QUEUED"

    refused = await run_cli("video", "cancel", str(uuid.uuid4()), "--as", PERSON, env=env)
    assert (refused.code, refused.report["reason"]) == (1, "NOT_FOUND")


async def test_the_whole_life_of_a_video(desk: VideoDesk, terminal: Terminal) -> None:
    created = (await terminal.create()).report
    project, first = created["project"], created["version"]
    waiting = (await terminal("show", project, "--as", PERSON)).report
    assert waiting["versions"][0]["status"] == "QUEUED"
    assert waiting["watch"] is None

    await desk.finish(uuid.UUID(first))
    ready = (await terminal("show", project, "--as", PERSON)).report
    assert ready["versions"][0]["status"] == "READY"
    assert len(ready["versions"][0]["scenes"]) == 3
    assert "script" not in ready

    change = "Buat latarnya lebih gelap"
    revised = await terminal("revise", first, "--as", PERSON, "--text", change, "--scene", "2")
    assert (revised.code, revised.report["project"]) == (0, project)
    second = revised.report["version"]
    row = await desk.version(uuid.UUID(second))
    assert (row["instruction"], row["instruction_position"]) == (change, 2)

    cancelled = await terminal("cancel", second, "--as", PERSON)
    assert (cancelled.code, cancelled.report["ok"]) == (0, True)
    assert (await desk.version(uuid.UUID(second)))["status"] == "CANCELLED"

    refused = await terminal("retry", second, "--as", PERSON)
    assert (refused.code, refused.report["reason"]) == (1, "VERSION_NOT_FAILED")


async def test_a_ready_video_can_be_watched_for_five_minutes(desk: VideoDesk, terminal: Terminal) -> None:
    started = await desk.finished()
    watch = (await terminal("show", str(started.project_id), "--as", PERSON)).report["watch"]
    url = httpx.URL(watch["url"])
    key = (await desk.version(started.version_id))["storage_key"]
    assert url.path.endswith(key)
    assert (watch["version"], watch["expires_in_seconds"]) == (1, 300)
    assert url.params["X-Amz-Expires"] == "300"
    assert url.params["response-content-type"] == "video/mp4"
    assert url.params["response-content-disposition"].startswith("inline")
    (event,) = await _events(desk, started.project_id, "stock.video.watch_url_issued")
    assert event["actor_user_id"] == desk.person.user_id
    assert key not in str(dict(event))


async def test_what_the_terminal_did_is_in_the_audit(desk: VideoDesk, terminal: Terminal) -> None:
    created = (await terminal.create()).report
    (acted,) = await _events(desk, desk.person.user_id, "system.acted_as_user")
    (requested,) = await _events(desk, uuid.UUID(created["project"]), "stock.video.requested")
    assert (acted["actor_type"], acted["actor_user_id"], acted["outcome"]) == ("SYSTEM", None, "SUCCESS")
    assert "video create" in str(dict(acted))
    assert (requested["actor_type"], requested["actor_user_id"]) == ("USER", desk.person.user_id)
    assert acted["request_id"] == requested["request_id"]
    assert acted["request_id"].startswith("cli-")


# ---------------------------------------------------------------- what it refuses
@pytest.mark.parametrize(
    ("name", "roles", "status", "reason"),
    [
        ("client", (("creative_operator", "CLIENT_SERVICES"),), "ACTIVE", "PERMISSION_DENIED"),
        ("viewer", (("viewer_auditor", None),), "ACTIVE", "PERMISSION_DENIED"),
        ("owner", (("owner", None),), "ACTIVE", "PERMISSION_DENIED"),  # needs a second factor: use the app
        ("nobody", (), "ACTIVE", "PERMISSION_DENIED"),
        ("gone", (("stock_operator", "STOCK_VIDEO"),), "SUSPENDED", "USER_NOT_ACTIVE"),
        ("invited", (("stock_operator", "STOCK_VIDEO"),), "INVITED", "USER_NOT_ACTIVE"),
    ],
)
async def test_people_who_may_not_make_videos(
    desk: VideoDesk,
    terminal: Terminal,
    seed_user: SeedUser,
    name: str,
    roles: tuple[tuple[str, str | None], ...],
    status: str,
    reason: str,
) -> None:
    user = await seed_user(name, *roles, status=status)
    result = await terminal.create(user.email)
    assert (result.code, result.report["ok"], result.report["reason"]) == (1, False, reason)
    assert await _videos(desk.admin) == 0
    denied = await desk.admin.fetchval(
        "SELECT count(*) FROM app.audit_logs WHERE outcome = 'DENIED' "
        "AND (resource_id = $1::text OR actor_user_id = $1::uuid)",
        str(user.id),
    )
    assert denied == 1


async def test_an_unknown_person(desk: VideoDesk, terminal: Terminal) -> None:
    result = await terminal.create("who@kbt.test")
    assert (result.code, result.report["reason"]) == (1, "USER_NOT_ACTIVE")
    assert await _videos(desk.admin) == 0


async def test_another_unit_never_learns_that_a_video_exists(
    desk: VideoDesk, terminal: Terminal, seed_user: SeedUser
) -> None:
    started = await desk.finished()
    await seed_user("client", ("creative_operator", "CLIENT_SERVICES"))
    for command, real, *more in (
        ("show", started.project_id),
        ("revise", started.version_id, "--text", "Lebih gelap"),
        ("cancel", started.version_id),
        ("retry", started.version_id),
    ):
        answers = [
            await terminal(command, str(id_), *map(str, more), "--as", "client@kbt.test")
            for id_ in (real, uuid.uuid4())
        ]
        assert [answer.code for answer in answers] == [1, 1]
        assert answers[0].report == answers[1].report, command


async def test_a_reader_may_watch_but_not_change(
    desk: VideoDesk, terminal: Terminal, seed_user: SeedUser
) -> None:
    started = await desk.finished()
    await seed_user("viewer", ("viewer_auditor", None))
    shown = await terminal("show", str(started.project_id), "--as", "viewer@kbt.test")
    assert shown.report["watch"]["version"] == 1
    for command, *more in (("cancel",), ("retry",), ("revise", "--text", "Lebih gelap")):
        result = await terminal(command, str(started.version_id), *more, "--as", "viewer@kbt.test")
        assert (result.code, result.report["reason"]) == (1, "PERMISSION_DENIED"), command


async def test_a_limit_from_the_terminal_only_goes_down(
    desk: VideoDesk, terminal: Terminal, capsys: pytest.CaptureFixture[str]
) -> None:
    """The quality test gives a video what is left of its money; more than the setting is the Owner's word."""
    made = await terminal.create(PERSON, SCRIPT, "--limit-usd", "3.50")
    assert made.code == 0
    shown = (await terminal("show", made.report["project"], "--as", PERSON)).report
    assert Decimal(shown["versions"][0]["limit_usd"]) == Decimal("3.50")
    assert await desk.admin.fetchval("SELECT limit_usd FROM app.video_version_limits") == Decimal("3.50")
    more = await terminal.create(PERSON, SCRIPT, "--limit-usd", "7.00")
    assert (more.code, more.report["reason"]) == (1, "PERMISSION_DENIED")
    nothing = await terminal.create(PERSON, SCRIPT, "--limit-usd", "0")
    assert nothing.report["fields"] == {"limit_usd": "OUT_OF_RANGE"}
    with pytest.raises(SystemExit):
        await terminal.create(PERSON, SCRIPT, "--limit-usd", "tiga")
    assert "--limit-usd" in capsys.readouterr().err
    assert await _videos(desk.admin) == 1


async def test_what_was_typed_wrong_is_named(
    desk: VideoDesk, terminal: Terminal, capsys: pytest.CaptureFixture[str]
) -> None:
    short = await terminal.create(script="Kopi")
    assert (short.code, short.report["reason"]) == (1, "VALIDATION_FAILED")
    assert short.report["fields"] == {"script": "TOO_SHORT"}
    long = await terminal.create(script="Kopi ☕ " * 200_000)
    assert long.report["fields"] == {"script": "TOO_LONG"}
    word = await terminal.create(script=b"PK\x03\x04\xff\xfe\x00")  # a Word document
    assert (word.code, word.report["reason"]) == (1, "SCRIPT_UNREADABLE")
    options = ["create", "--purpose", "stock", "--format", "square", "--script-file"]
    square = await terminal(*options, str(terminal.folder / "naskah.txt"), "--as", PERSON)
    assert square.report["reason"] == "SCRIPT_UNREADABLE"
    (terminal.folder / "naskah.txt").write_text(SCRIPT, encoding="utf-8")
    square = await terminal(*options, str(terminal.folder / "naskah.txt"), "--as", PERSON)
    assert square.report["fields"] == {"format": "FORMAT_NOT_FOR_PURPOSE"}
    missing = await terminal(*options, str(terminal.folder / "tidak-ada.txt"), "--as", PERSON)
    assert (missing.code, missing.report["reason"]) == (1, "SCRIPT_UNREADABLE")
    with pytest.raises(SystemExit) as typo:
        await terminal("show", "bukan-id", "--as", PERSON)
    assert typo.value.code == 2
    assert "invalid UUID value: 'bukan-id'" in capsys.readouterr().err
    assert await _videos(desk.admin) == 0

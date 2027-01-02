"""``scripts/uji-video.sh``, the command of the paid quality test (docs/phase-7/DESIGN.md section 17): it must
never start a version that could take the test past US$15, and never pay for what the simulator should do.

``docker`` is replaced by a program that answers like the containers, so nothing here calls a model."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "uji-video.sh"

# docker compose logs ... worker, docker compose exec -T worker printenv AGENT_PROVIDER, or
# docker compose exec -T api python, with -c CODE ... or -m app.cli video ...
FAKE_DOCKER = """#!{python}
import json, os, sys
from pathlib import Path
world = Path(os.environ["WORLD"])
arguments = sys.argv[5:]
if sys.argv[2] == "logs":
    print((world / "log").read_text() if (world / "log").exists() else "")
elif sys.argv[4] == "worker":
    print((world / "provider").read_text())
elif sys.argv[4] == "postgres":
    print("1|SYMBOLS|1|FAILED|SCENE_INVALID|1|-")
elif arguments[0] == "printenv":
    print((world / "limit").read_text())
elif "-c" in arguments:
    os.execv(sys.executable, [sys.executable, *arguments[1:]])
else:
    action = arguments[arguments.index("video") + 1]
    with (world / "calls").open("a") as calls:
        calls.write(json.dumps(arguments[arguments.index("video") + 1:]) + "\\n")
    if action == "show":
        shown = world / arguments[arguments.index("show") + 1]
        looks = (world / "calls").read_text().count(f'["show", "{shown.name}"')
        if looks > 2 and (world / f"later-{shown.name}").exists():
            (world / f"later-{shown.name}").rename(shown)
        print(shown.read_text() if shown.exists() else json.dumps(dict(ok=False, reason="NOT_FOUND")))
        sys.exit(0 if shown.exists() else 1)
    if (world / "refusal").exists():
        print(json.dumps(dict(ok=False, reason=(world / "refusal").read_text())))
        sys.exit(1)
    then = world / f"then-{action}"
    if then.exists():  # what the video looks like once this was asked
        what = json.loads(then.read_text())
        (world / what["project"]).write_text(what["shown"])
    print(json.dumps(dict(ok=True, project="new", version="v-new")))
"""


def version(number: int, status: str = "READY", cost: str = "1.00", **extra: Any) -> dict[str, Any]:
    return {
        "id": f"v{number}",
        "number": number,
        "status": status,
        "cost_usd": cost,
        "failure_code": None,
        "instruction": None,
        "notes": [],
        "scenes": [{}],
        "duration_seconds": "12.0",
        "created_at": "2026-12-29T08:00:00+00:00",
        "finished_at": "2026-12-29T08:09:00+00:00",
        **extra,
    }


class World:
    """The videos made so far, and what the script asked of the application."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.provider("anthropic")
        self.limit("5.00")
        self.video("new", version(1))

    def provider(self, name: str) -> None:
        (self.folder / "provider").write_text(name)

    def limit(self, amount: str) -> None:
        """What the application lets one version cost."""
        (self.folder / "limit").write_text(amount)

    def then(self, action: str, project: str, *versions: dict[str, Any]) -> None:
        shown = json.dumps({"ok": True, "versions": list(versions), "watch": None})
        (self.folder / f"then-{action}").write_text(json.dumps({"project": project, "shown": shown}))

    def later(self, project: str, *versions: dict[str, Any]) -> None:
        """What is there from the third look on."""
        shown = json.dumps({"ok": True, "versions": list(versions), "watch": None})
        (self.folder / f"later-{project}").write_text(shown)

    def video(self, project: str, *versions: dict[str, Any], watch: dict[str, Any] | None = None) -> None:
        """Newest version first, as the command prints them."""
        shown = {"ok": True, "versions": list(versions), "watch": watch}
        (self.folder / project).write_text(json.dumps(shown))

    def made(self, script: int, *versions: dict[str, Any]) -> None:
        self.video(f"p{script}", *versions)
        notes = self.folder / "notes" / "asli"
        notes.mkdir(parents=True, exist_ok=True)
        (notes / str(script)).write_text(f"p{script}\n")

    def started(self) -> list[list[str]]:
        """What costs money: everything but looking."""
        calls = self.folder / "calls"
        lines = calls.read_text().splitlines() if calls.exists() else []
        return [call for call in map(json.loads, lines) if call[0] != "show"]


type Run = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


@pytest.fixture
def run(tmp_path: Path) -> Run:
    programs = tmp_path / "bin"
    programs.mkdir()
    (programs / "docker").write_text(FAKE_DOCKER.replace("{python}", sys.executable))
    (programs / "docker").chmod(0o755)

    def run(*arguments: str, **environment: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - the script of this repository, with a stand-in for docker
            [str(SCRIPT), *arguments],
            env={
                "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}",
                "WORLD": str(tmp_path),
                "UJI_CATATAN": str(tmp_path / "notes"),
                "UJI_JEDA": "0",
                **environment,
            },
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    return run


class Storage:
    """The store behind the signed address of a finished video."""

    def __init__(self, address: str) -> None:
        self.url = f"{address}/video.mp4?response-content-type=video%2Fmp4&X-Amz-Signature=secret"
        self.asked: list[str] = []
        self.status = 200


@pytest.fixture
def storage() -> Iterator[Storage]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            there.asked.append(self.path)
            self.send_response(there.status)
            self.end_headers()
            self.wfile.write(b"the video" if there.status == 200 else b"<Error/>")

        def log_message(self, *_: object) -> None: ...

    server = HTTPServer(("127.0.0.1", 0), Handler)
    there = Storage(f"http://127.0.0.1:{server.server_port}")
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    yield there
    server.shutdown()
    thread.join()
    server.server_close()


def test_a_finished_video_is_kept_as_a_file(world: World, run: Run, storage: Storage) -> None:
    """Its address does not play: the edge makes every stored file inert when it is opened as a page."""
    world.video("new", version(2), version(1), watch={"version": 2, "url": storage.url})
    done = run("buat", "3")
    assert done.returncode == 0, done.stderr
    kept = world.folder / "notes" / "asli" / "naskah-3-versi-2.mp4"
    assert kept.read_bytes() == b"the video"
    assert str(kept) in done.stdout
    assert "Signature" not in done.stdout + done.stderr
    assert storage.asked == ["/video.mp4?response-content-type=video%2Fmp4&X-Amz-Signature=secret"]
    assert str(kept) in run("lihat", "3").stdout
    assert len(storage.asked) == 1  # a finished version never changes


def test_an_answer_that_is_not_the_video_is_not_kept(world: World, run: Run, storage: Storage) -> None:
    world.video("p3", version(1), watch={"version": 1, "url": storage.url})
    notes = world.folder / "notes" / "asli"
    notes.mkdir(parents=True)
    (notes / "3").write_text("p3\n")
    storage.status = 403
    refused = run("lihat", "3")
    assert refused.returncode == 1
    assert "versi 1: READY" in refused.stdout
    assert "scripts/uji-video.sh lihat 3" in refused.stderr
    assert "Signature" not in refused.stdout + refused.stderr
    assert [path.name for path in notes.iterdir()] == ["3"]
    storage.status = 200
    assert run("lihat", "3").returncode == 0


def test_a_video_is_made_followed_and_remembered(world: World, run: Run) -> None:
    done = run("buat", "3")
    assert done.returncode == 0, done.stderr
    assert "READY  US$1.00" in done.stdout
    [call] = world.started()
    assert call[:5] == ["create", "--purpose", "social", "--format", "vertical"]
    assert call[-2:] == ["--as", "stock@kbt.test"]
    again = run("buat", "3")
    assert again.returncode == 1
    assert "sudah dibuat" in again.stderr
    assert len(world.started()) == 1


def limit_of(call: list[str]) -> str:
    return call[call.index("--limit-usd") + 1]


@pytest.mark.parametrize(
    ("cost", "limit"),
    [
        ("4.00", "5.00"),  # the most one version may cost in this test
        ("5.00000001", "4.99"),  # never a cent more than what is left
        ("7.50", "2.50"),
        ("7.51", None),  # too little to finish a video with
    ],
)
def test_the_application_is_told_what_is_left(world: World, run: Run, cost: str, limit: str | None) -> None:
    world.made(1, version(2, cost="4.00"), version(1, cost="1.00"))
    world.made(2, version(1, cost=cost))
    world.limit("8.00")
    done = run("buat", "3")
    if limit is None:
        assert done.returncode == 1
        assert "sisa uang uji tidak cukup" in done.stderr
        assert world.started() == []
    else:
        assert done.returncode == 0, done.stderr
        assert [limit_of(call) for call in world.started()] == [limit]


def test_a_lower_limit_of_the_application_holds(world: World, run: Run) -> None:
    world.limit("3.50")
    run("buat", "3")
    assert [limit_of(call) for call in world.started()] == ["3.50"]


def test_a_version_that_goes_on_brings_what_it_cost_already(world: World, run: Run) -> None:
    world.made(1, version(1, cost="9.00"))
    world.made(2, version(1, "FAILED", cost="4.00", failure_code="SCENE_INVALID"))
    # 13.00 is spent. A new version does not fit; the failed one may still cost 2.00 more.
    world.limit("8.00")
    assert run("buat", "3").returncode == 1
    assert world.started() == []
    run("lanjut", "2")
    assert world.started() == [["retry", "v1", "--limit-usd", "6.00", "--as", "stock@kbt.test"]]


def test_going_on_needs_room_below_the_limit_of_the_application(world: World, run: Run) -> None:
    world.made(4, version(1, "FAILED", cost="4.60", failure_code="VIDEO_BUDGET_EXCEEDED"))
    done = run("lanjut", "4")
    assert done.returncode == 1
    assert world.started() == []
    assert "VIDEO_VERSION_BUDGET_USD=8.00 make up-anthropic" in done.stderr


# ------------------------------------------------------------------ the rest of the test in one command
WAITED = {"failure_code": "VIDEO_DAILY_BUDGET_EXCEEDED"}


def as_it_stands(world: World) -> None:
    """2026-12-31: script 3 is usable and not revised yet, script 4 waits for another day, 1 is missing."""
    world.made(3, version(1, cost="1.70"))
    world.made(4, version(1, "FAILED", cost="3.77", **WAITED))
    world.limit("8.00")


def test_one_command_does_what_is_left_in_order(world: World, run: Run) -> None:
    as_it_stands(world)
    world.then("retry", "p4", version(1, cost="6.10"))
    world.then("revise", "p3", version(2, cost="0.90"), version(1, cost="1.70"))
    done = run("selesaikan")
    assert done.returncode == 0, done.stderr
    first, second, third = world.started()
    assert (first[:2], limit_of(first)) == (["retry", "v1"], "8.00")
    assert (second[:2], limit_of(second)) == (["revise", "v1"], "3.00")
    assert "adegan penutup" in second[second.index("--text") + 1]
    assert (third[:3], limit_of(third)) == (["create", "--purpose", "stock"], "5.00")
    for line in ("Naskah 1", "Naskah 3", "Naskah 4", "Terpakai seluruhnya: US$9.70 dari US$15.00"):
        assert line in done.stdout
    assert "SYMBOLS|1|FAILED|SCENE_INVALID" in done.stdout  # what tells why, without asking again
    assert "layak" in done.stdout
    again = run("selesaikan")
    assert again.returncode == 0
    assert len(world.started()) == 3  # nothing is left to pay for


def test_it_stops_for_the_day_and_goes_on_with_the_same_command(world: World, run: Run) -> None:
    as_it_stands(world)
    world.then("retry", "p4", version(1, "FAILED", cost="5.90", **WAITED))
    done = run("selesaikan")
    assert done.returncode == 0
    assert [call[0] for call in world.started()] == ["retry"]
    assert "besok" in done.stdout
    assert "scripts/uji-video.sh selesaikan" in done.stdout
    assert "lanjut 4" not in done.stdout
    world.then("retry", "p4", version(1, cost="6.60"))
    world.then("revise", "p3", version(2, cost="0.90"), version(1, cost="1.70"))
    assert run("selesaikan").returncode == 0
    assert [call[0] for call in world.started()] == ["retry", "retry", "revise", "create"]


def test_a_failure_nobody_has_looked_at_is_not_paid_for_again(world: World, run: Run) -> None:
    as_it_stands(world)
    world.made(4, version(1, "FAILED", cost="3.77", failure_code="SCENE_INVALID"))
    done = run("selesaikan")
    assert done.returncode == 1
    assert world.started() == []
    assert "SCENE_INVALID" in done.stdout
    assert "percakapan" in done.stderr


def test_a_video_that_is_being_made_is_followed_first(world: World, run: Run) -> None:
    """After Ctrl+C, or when the terminal was closed."""
    as_it_stands(world)
    world.made(4, version(1, "WRITING", cost="5.20"))
    world.later("p4", version(1, cost="6.10"))
    world.then("revise", "p3", version(2, cost="0.90"), version(1, cost="1.70"))
    done = run("selesaikan")
    assert done.returncode == 0, done.stderr
    assert "WRITING" in done.stdout
    assert [call[0] for call in world.started()] == ["revise", "create"]


def test_it_says_which_limit_the_application_needs(world: World, run: Run) -> None:
    as_it_stands(world)
    world.made(4, version(1, "FAILED", cost="4.60", failure_code="VIDEO_BUDGET_EXCEEDED"))
    world.limit("5.00")
    done = run("selesaikan")
    assert done.returncode == 1
    assert world.started() == []
    assert "VIDEO_VERSION_BUDGET_USD=8.00 make up-anthropic" in done.stderr


GIVEN_UP = (
    '{"kind": "SYMBOLS", "code": "SCENE_INVALID", "problems": ["ANSWER_CUT"], "event": "video_step_given_up"}'
)


def test_a_failure_says_what_is_known_before_anything_is_paid_again(world: World, run: Run) -> None:
    (world.folder / "log").write_text(f'{{"event": "worker_started"}}\n{GIVEN_UP}\n')
    world.video("new", version(1, "FAILED", cost="1.78", failure_code="SCENE_INVALID"))
    done = run("buat", "4")
    assert GIVEN_UP in done.stdout
    assert "worker_started" not in done.stdout
    assert "sebelum mencoba lagi" in done.stdout
    assert "besok" not in done.stdout


def test_an_empty_day_is_only_a_reason_to_wait(world: World, run: Run) -> None:
    world.video("new", version(1, "FAILED", failure_code="VIDEO_DAILY_BUDGET_EXCEEDED"))
    done = run("buat", "4")
    assert "besok" in done.stdout
    assert "scripts/uji-video.sh lanjut 4" in done.stdout


def test_starting_over_is_a_new_video_and_the_old_one_still_counts(world: World, run: Run) -> None:
    """A version has its own limit: what a failure cost could stop it again just before the end."""
    world.made(3, version(1, cost="1.70"))
    world.made(4, version(1, "FAILED", cost="1.78", failure_code="SCENE_INVALID"))
    done = run("ulang", "4")
    assert done.returncode == 0, done.stderr
    [call] = world.started()
    assert call[:5] == ["create", "--purpose", "social", "--format", "vertical"]
    assert (world.folder / "notes" / "asli" / "4").read_text().split() == ["p4", "new"]
    summary = run("hasil").stdout
    assert summary.count("Naskah 4") == 1
    assert summary.count("Percobaan") == 2  # script 3 was made once and needs no such line
    assert "US$1.78" in summary
    assert "Terpakai seluruhnya: US$4.48 dari US$15.00" in summary.splitlines()
    assert run("perbaiki", "4", "lebih terang").returncode == 0
    assert world.started()[-1][:2] == ["revise", "v1"]


@pytest.mark.parametrize(
    "versions", [[version(1)], [version(2, "FAILED"), version(1)], [version(1, "WRITING", finished_at=None)]]
)
def test_only_a_video_that_never_became_ready_starts_over(
    world: World, run: Run, versions: list[dict[str, Any]]
) -> None:
    world.made(4, *versions)
    assert run("ulang", "4").returncode == 1
    assert run("ulang", "3").returncode == 1  # never made
    assert world.started() == []


def test_starting_over_must_fit_like_any_other_version(world: World, run: Run) -> None:
    world.made(3, version(1, cost="9.00"))
    world.made(4, version(1, "FAILED", cost="3.51"))
    done = run("ulang", "4")
    assert "sisa uang uji tidak cukup" in done.stderr
    assert world.started() == []


def test_what_cannot_be_read_counts_as_a_reason_to_stop(world: World, run: Run) -> None:
    """A database that was emptied no longer knows what was spent."""
    world.made(1, version(1))
    (world.folder / "p1").unlink()
    done = run("buat", "2")
    assert done.returncode == 1
    assert "naskah 1 tidak ada di database ini" in done.stderr
    assert "Jangan mulai yang baru" in done.stderr
    assert world.started() == []


def test_one_video_at_a_time(world: World, run: Run) -> None:
    world.made(1, version(1, "WRITING", cost="0.40", finished_at=None))
    done = run("buat", "2")
    assert done.returncode == 1
    assert "masih ada video" in done.stderr
    assert world.started() == []


@pytest.mark.parametrize(
    ("reason", "told"),
    [("USER_NOT_ACTIVE", "masuk sekali, lalu ulangi"), ("AGENTS_PAUSED", "AGENTS_PAUSED")],
)
def test_a_refusal_says_what_to_do_and_the_command_can_be_repeated(
    world: World, run: Run, reason: str, told: str
) -> None:
    """A demo account is only invited until its person signs in: every new installation starts here."""
    (world.folder / "refusal").write_text(reason)
    refused = run("buat", "3")
    assert refused.returncode == 1
    assert told in refused.stderr
    (world.folder / "refusal").unlink()
    assert run("buat", "3").returncode == 0


def test_two_revisions_and_no_more(world: World, run: Run) -> None:
    world.made(1, version(2), version(1))
    assert run("perbaiki", "1", "gelasnya lebih besar; $(touch /tmp/x)").returncode == 0
    [call] = world.started()
    assert call == [
        "revise",
        "v2",
        "--text",
        "gelasnya lebih besar; $(touch /tmp/x)",
        "--limit-usd",
        "3.00",
        "--as",
        "stock@kbt.test",
    ]
    world.made(1, version(3), version(2), version(1))
    done = run("perbaiki", "1", "lebih terang")
    assert done.returncode == 1
    assert "sudah diperbaiki dua kali" in done.stderr
    assert len(world.started()) == 1


def test_the_rehearsal_never_uses_the_paid_model(world: World, run: Run) -> None:
    assert run("buat", "1", UJI_SIMULASI="1").returncode == 1
    world.provider("scripted")
    assert run("buat", "1").returncode == 1
    assert world.started() == []
    assert run("buat", "1", UJI_SIMULASI="1").returncode == 0
    # A rehearsal is not one of the four videos of the test.
    world.provider("anthropic")
    assert run("buat", "1").returncode == 0


def test_the_summary_adds_up_what_was_spent(world: World, run: Run) -> None:
    world.made(1, version(2, cost="0.25", instruction="gelasnya lebih besar"), version(1, cost="1.50"))
    world.made(4, version(1, "FAILED", cost="2.00", failure_code="SCENE_INVALID"))
    done = run("hasil")
    assert done.returncode == 0, done.stderr
    assert "perbaikan: gelasnya lebih besar" in done.stdout
    assert "FAILED (SCENE_INVALID)" in done.stdout
    assert "Terpakai seluruhnya: US$3.75 dari US$15.00" in done.stdout.splitlines()


@pytest.mark.parametrize("arguments", [(), ("buat",), ("buat", "5"), ("hapus", "1"), ("perbaiki", "1")])
def test_an_incomplete_command_starts_nothing(world: World, run: Run, arguments: tuple[str, ...]) -> None:
    world.made(1, version(1))
    assert run(*arguments).returncode == 1
    assert world.started() == []

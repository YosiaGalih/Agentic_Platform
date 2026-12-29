"""The drawing program as the sandbox starts it: a scene file in, one picture or one video out, one line of
JSON."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import skia
from app.media_sandbox import commands
from app.media_sandbox.scene import program
from app.media_sandbox.scene.model import canonical_json

from tests.unit.scene.conftest import SKIA_FOLDER
from tests.unit.scene.samples import document, layer, rect, text

BACKEND = Path(__file__).resolve().parents[3]
SQUARE = ("--profile", "square_1080")
MOVE = {"anim": {"x": [[0, 0], [2, 600, "linear"]]}}


def write(folder: Path, *scenes: dict[str, Any], **extra: Any) -> Path:
    path = folder / "scene.json"
    path.write_bytes(canonical_json(document(*scenes, **{"seconds": 5, **extra})))
    return path


def moving(**extra: Any) -> dict[str, Any]:
    return {"background": "cream", "layers": [layer(rect(), **MOVE)], **extra}


def run(*arguments: str, stdout: int = subprocess.PIPE) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 - the test's own interpreter
        [sys.executable, "-m", "app.media_sandbox.scene.program", *arguments],
        cwd=BACKEND,
        env={"PYTHONPATH": f"{SKIA_FOLDER}{os.pathsep}{BACKEND}"},
        stdout=stdout,
        stderr=subprocess.PIPE,
        check=False,
        timeout=120,
    )


# ---------------------------------------------------------------- stills
def test_stills_are_one_picture_with_three_moments_of_each_scene(tmp_path: Path) -> None:
    empty = {"background": "sun", "layers": [layer(rect(fill="sun"))]}
    source, target = write(tmp_path, moving(), empty, seconds=3), tmp_path / "stills.jpg"
    completed = run("stills", "--scene", str(source), "--out", str(target))
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert (report["renderer"], report["frames"], report["seconds"]) == ("scene-1", 180, 6)
    assert [scene["index"] for scene in report["scenes"]] == [0, 1]
    assert report["scenes"][0]["findings"] == []
    assert report["scenes"][1]["findings"] == [
        {"code": "SCENE_EMPTY", "where": "", "detail": "only the background is visible"}
    ]
    assert all(scene["frame_ms"] >= 0 for scene in report["scenes"])
    assert target.read_bytes()[:3] == b"\xff\xd8\xff"
    sheet = skia.Image.MakeFromEncoded(skia.Data.MakeWithCopy(target.read_bytes()))
    assert max(sheet.width(), sheet.height()) <= program.SHEET_SIDE


@pytest.mark.parametrize("kind", ["vertical", "landscape", "square"])
@pytest.mark.parametrize("scenes", [1, 2, 5, 12])
def test_the_sheet_uses_the_room_it_has(kind: str, scenes: int) -> None:
    layout = program.sheet_layout(document(format=kind), scenes)
    assert layout.columns * layout.rows >= scenes
    assert layout.width <= program.SHEET_SIDE
    assert layout.height <= program.SHEET_SIDE
    assert min(layout.cell) >= 150  # small, but a face or a hand can still be judged


def test_a_sheet_stays_under_the_size_the_database_takes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = write(tmp_path, moving())
    program.main(["stills", "--scene", str(source), "--out", str(tmp_path / "a.jpg")])
    monkeypatch.setattr(program, "MAX_STILLS_BYTES", (tmp_path / "a.jpg").stat().st_size - 1)
    program.main(["stills", "--scene", str(source), "--out", str(tmp_path / "b.jpg")])
    assert (tmp_path / "b.jpg").stat().st_size < (tmp_path / "a.jpg").stat().st_size


# ---------------------------------------------------------------- frames and the video
def test_two_programs_draw_every_second_frame_each(tmp_path: Path) -> None:
    source = write(tmp_path, moving(), format="square")
    parts = [run("frames", "--scene", str(source), "--part", str(part), "--of", "2") for part in (0, 1)]
    size = 1080 * 1080 * 4
    assert [len(part.stdout) for part in parts] == [75 * size, 75 * size]
    painter = program.load(source)
    assert parts[0].stdout[size : 2 * size] == painter.frame(2)
    assert parts[1].stdout[size : 2 * size] == painter.frame(3)


@pytest.fixture
def ffmpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Stands in for FFmpeg: writes the size of what it got, and a few bytes of every frame, in the order they
    came."""
    path = tmp_path / "ffmpeg"
    path.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "size = 1080 * 1080 * 4\n"
        "marks = []\n"
        "while frame := sys.stdin.buffer.read(size):\n"
        "    marks.append(frame[(150 * 1080 + 0) * 4 : (150 * 1080 + 1080) * 4].hex())\n"
        "json.dump({'argv': sys.argv[1:], 'marks': marks}, open(sys.argv[-1].removeprefix('file:'), 'w'))\n"
    )
    path.chmod(0o755)
    monkeypatch.setattr(commands, "FFMPEG", str(path))
    monkeypatch.setenv("PYTHONPATH", f"{SKIA_FOLDER}{os.pathsep}{BACKEND}")
    return path


def test_a_video_gets_every_frame_once_and_in_order(
    ffmpeg: Path, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    source, target = write(tmp_path, moving(), format="square"), tmp_path / "out.json"
    assert program.main(["video", *SQUARE, "--scene", str(source), "--out", str(target)]) == 0
    assert json.loads(capfd.readouterr().out) == {"renderer": "scene-1", "frames": 150, "seconds": 5}
    got = json.loads(target.read_text())
    painter = program.load(source)
    row = slice(150 * 1080 * 4, 151 * 1080 * 4)
    assert len(got["marks"]) == 150
    assert [bytes.fromhex(got["marks"][index]) for index in (0, 1, 2, 31, 62)] == [
        painter.frame(index)[row] for index in (0, 1, 2, 31, 62)
    ]
    argv = got["argv"]
    assert argv[argv.index("-i") + 1] == "pipe:0"
    assert argv[argv.index("-protocol_whitelist") + 1] == "pipe"
    assert argv[argv.index("-video_size") + 1] == "1080x1080"
    assert "-an" in argv
    assert "concat" not in " ".join(argv)


@pytest.mark.usefixtures("ffmpeg")
def test_a_drawing_that_breaks_off_is_a_failure_and_leaves_no_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    source = write(tmp_path, moving(), format="square")
    monkeypatch.setattr(program, "_drawer", lambda *_: [sys.executable, "-c", "print('three bytes')"])
    assert program.main(["video", *SQUARE, "--scene", str(source), "--out", str(tmp_path / "out")]) == 1
    assert json.loads(capfd.readouterr().out) == {"error": "SCENE_FAILED"}
    with pytest.raises(ChildProcessError):
        os.waitpid(-1, os.WNOHANG)


def test_an_encoder_that_fails_is_a_failure(
    ffmpeg: Path, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    ffmpeg.write_text("#!/bin/sh\necho broken >&2\nexit 3\n")
    source = write(tmp_path, moving(), format="square")
    assert program.main(["video", *SQUARE, "--scene", str(source), "--out", str(tmp_path / "out")]) == 1
    captured = capfd.readouterr()
    assert json.loads(captured.out) == {"error": "SCENE_FAILED"}
    assert "broken" in captured.err


# ---------------------------------------------------------------- refusals
@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not json",
        b'{"version": 1}',
        b'{"version": 1, "secret": "Nomor kartu 4111"}',
        canonical_json(document({"background": "cream", "layers": [layer(text(fill="nobody"))]}, seconds=5)),
    ],
)
def test_data_that_breaks_a_rule_is_refused_without_repeating_it(tmp_path: Path, content: bytes) -> None:
    source = tmp_path / "scene.json"
    source.write_bytes(content)
    completed = run("stills", "--scene", str(source), "--out", str(tmp_path / "out.jpg"))
    assert completed.returncode == 1
    assert json.loads(completed.stdout) == {"error": "SCENE_DATA_INVALID"}
    assert b"4111" not in completed.stderr
    assert b"nobody" not in completed.stderr
    assert not (tmp_path / "out.jpg").exists()


def test_a_file_over_the_size_cap_is_refused(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "scene.json"
    source.write_bytes(canonical_json(document()) + b" " * program.MAX_SCENE_DOCUMENT_BYTES)
    assert program.main(["stills", "--scene", str(source), "--out", str(tmp_path / "out.jpg")]) == 1
    assert json.loads(capfd.readouterr().out) == {"error": "SCENE_DATA_INVALID"}


def test_too_little_memory_is_reported_as_too_complex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    def full(*_: object) -> None:
        raise MemoryError

    monkeypatch.setattr(program, "stills", full)
    source = write(tmp_path)
    assert program.main(["stills", "--scene", str(source), "--out", str(tmp_path / "out.jpg")]) == 1
    assert json.loads(capfd.readouterr().out) == {"error": "SCENE_TOO_COMPLEX"}


# ---------------------------------------------------------------- how the sandbox uses it
def test_a_video_of_another_size_than_the_job_asks_for_is_not_drawn(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    source, target = write(tmp_path, moving()), tmp_path / "render.mp4"
    arguments = ["video", "--profile", "landscape_1080p", "--scene", str(source), "--out", str(target)]
    assert program.main(arguments) == 1
    assert json.loads(capfd.readouterr().out) == {"error": "SCENE_DATA_INVALID"}
    assert not target.exists()


def test_a_file_that_is_already_there_is_never_written_over(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    source, target, other = write(tmp_path, moving()), tmp_path / "stills.jpg", tmp_path / "other"
    other.write_bytes(b"mine")
    target.symlink_to(other)
    assert program.main(["stills", "--scene", str(source), "--out", str(target)]) == 1
    assert json.loads(capfd.readouterr().out) == {"error": "SCENE_FAILED"}
    assert other.read_bytes() == b"mine"
    argv = program.encoder_argv((1080, 1920), target)
    assert argv[-2:] == ["-n", f"file:{target}"]

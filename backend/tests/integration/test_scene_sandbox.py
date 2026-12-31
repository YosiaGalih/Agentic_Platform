"""Scene documents in the media sandbox container (docs/phase-7/DESIGN.md section 5): data goes in, one sheet
of stills and one video that passes QA come out, drawn without a network, a graphics driver or a font of the
system.

Needs the test services (``make test-services``): the ``kbt-test-sandbox`` container and its spool."""

from __future__ import annotations

import io
import json
import math
import struct
import time
import wave
from collections.abc import Iterator
from typing import Any

import pytest
from app.media_sandbox.protocol import MAX_SCENE_DOCUMENT_BYTES, JobLayout, JobResult
from app.media_sandbox.scene.model import canonical_json

from tests.support import sandbox
from tests.unit.scene.references import REFERENCES
from tests.unit.scene.samples import document, layer, rect, text

MOVE = {"anim": {"x": [[0, 0], [2, 500, "linear"]]}}


@pytest.fixture
def jobs() -> Iterator[list[JobLayout]]:
    submitted: list[JobLayout] = []
    yield submitted
    for layout in submitted:
        sandbox.remove(layout)


def submit(jobs: list[JobLayout], content: bytes, *steps: dict[str, Any]) -> JobLayout:
    layout = sandbox.submit({"scene.json": content}, list(steps))
    jobs.append(layout)
    return layout


def run(jobs: list[JobLayout], content: bytes, *steps: dict[str, Any]) -> tuple[JobResult, JobLayout]:
    layout = submit(jobs, content, *steps)
    return sandbox.wait_for_result(layout, timeout_s=300), layout


def stills(**extra: Any) -> dict[str, Any]:
    return {"op": "scene_stills", "input": "scene.json", "timeout_s": 120, **extra}


def video(**extra: Any) -> dict[str, Any]:
    step = {"op": "scene_video", "input": "scene.json", "profile": "square_1080", "timeout_s": 300}
    return {**step, **extra}


def qa(milliseconds: int, **extra: Any) -> list[dict[str, Any]]:
    common = {"input": "render.mp4", "demuxer": "mov"}
    judged = {"profile": "square_1080", "expected_duration_ms": milliseconds, "timeout_s": 120}
    return [
        {"op": "probe", **common, "expected_kind": "VIDEO"},
        {"op": "decode", **common, "kind": "VIDEO", "timeout_s": 120},
        {"op": "qa", **common, **judged, **extra},
    ]


def small_video() -> bytes:
    """Two moving scenes, five seconds together."""
    first = {"background": "cream", "layers": [layer(rect(), **MOVE), layer(text())]}
    second = {
        "background": "sun",
        "layers": [layer(rect(fill="ink"), **MOVE)],
        "transition": {"kind": "fade", "seconds": 0.4},
    }
    return canonical_json(document(first, second, seconds=2.5, format="square"))


def tone(seconds: float) -> bytes:
    """A quiet stereo tone as a WAV file: far below the loudness a video should have."""
    frames = int(seconds * 48_000)
    level = [round(900 * math.sin(2 * math.pi * 330 * n / 48_000)) for n in range(frames)]
    file = io.BytesIO()
    with wave.open(file, "wb") as sound:
        sound.setnchannels(2)
        sound.setsampwidth(2)
        sound.setframerate(48_000)
        sound.writeframes(b"".join(struct.pack("<hh", value, value) for value in level))
    return file.getvalue()


def pictures(layout: JobLayout, name: str) -> str:
    """The checksum of the video stream's packets: the same when they were copied, not encoded again."""
    path = f"/spool/jobs/{layout.directory.name}/{name}"
    copied = ("-map", "0:v", "-c", "copy", "-f", "md5", "-")
    done = sandbox.docker_exec("/usr/local/bin/ffmpeg", "-v", "error", "-i", path, *copied)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_a_scene_document_becomes_stills_and_a_video_that_passes_qa(jobs: list[JobLayout]) -> None:
    content = small_video()

    drawn, layout = run(jobs, content, stills())
    assert drawn.steps[0].code == "OK", drawn.steps[0].report
    scenes = drawn.steps[0].report["scenes"]
    assert isinstance(scenes, list)
    assert [scene["findings"] for scene in scenes if isinstance(scene, dict)] == [[], []]
    assert layout.output("stills.jpg").read_bytes()[:3] == b"\xff\xd8\xff"

    drawn, layout = run(jobs, content, video())
    (step,) = drawn.steps
    assert (step.code, step.report) == ("OK", {"renderer": "scene-1", "frames": 150, "seconds": 5.0})
    rendered = layout.output("render.mp4").read_bytes()
    assert step.outputs[0].size == len(rendered)

    checked = sandbox.submit({"render.mp4": rendered}, qa(5000, audio=False))
    jobs.append(checked)
    judged = sandbox.wait_for_result(checked, timeout_s=120)
    assert [step.code for step in judged.steps] == ["OK", "OK", "OK"], judged.steps[-1].report
    assert judged.steps[-1].report["warnings"] == []


def test_a_video_with_a_sound_stream_fails_qa_when_none_is_expected(jobs: list[JobLayout]) -> None:
    layout = sandbox.submit({"render.mp4": sandbox.FIXTURES / "clip_a.mp4"}, qa(2000, audio=False))
    jobs.append(layout)
    judged = sandbox.wait_for_result(layout, timeout_s=120)
    failures = judged.steps[-1].report["failures"]
    assert isinstance(failures, list)
    assert "QA_AUDIO_INVALID" in failures


def test_the_reference_scenes_draw_in_the_container_as_they_do_in_the_tests(jobs: list[JobLayout]) -> None:
    content = json.loads((REFERENCES / "social.json").read_bytes())
    drawn, _ = run(jobs, json.dumps(content).encode(), stills())
    step = drawn.steps[0]
    assert step.code == "OK", step.report
    scenes = step.report["scenes"]
    assert isinstance(scenes, list)
    assert len(scenes) == len(content["scenes"])


@pytest.mark.parametrize(
    "content",
    [
        b"not json",
        b"{}",
        small_video().replace(b'"#20150F"', b'"url(http://192.0.2.1/x)"'),
        small_video().replace(b'"Halo"', b'"Halo\\u202e"'),
        small_video()
        .replace(b'"fill":"sun"', b'"fill":"nosuch"')
        .replace(b'"fill":"ink"', b'"fill":"nosuch"'),
        small_video() + b" " * MAX_SCENE_DOCUMENT_BYTES,
    ],
    ids=["not json", "empty", "an address", "a hidden character", "an unknown colour", "over the size cap"],
)
def test_a_document_that_breaks_a_rule_is_refused_before_drawing(
    jobs: list[JobLayout], content: bytes
) -> None:
    drawn, layout = run(jobs, content, stills())
    step = drawn.steps[0]
    assert (step.code, step.outputs) == ("SCENE_DATA_INVALID", ())
    assert step.report == {"error": ""}  # nothing of the data comes back
    assert list(layout.output_dir.iterdir()) == []


def drawing_processes() -> int:
    code = (
        "import pathlib\n"
        "found = 0\n"
        "for path in pathlib.Path('/proc').glob('[0-9]*/cmdline'):\n"
        "    try:\n"
        "        found += b'media_sandbox.scene.' + b'program' in path.read_bytes()\n"
        "    except OSError:\n"
        "        pass\n"
        "print(found)"
    )
    completed = sandbox.docker_exec("python", "-c", code)
    assert completed.returncode == 0, completed.stderr
    return int(completed.stdout)


def wait_until(count: range, timeout_s: float = 30) -> int:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        found = drawing_processes()
        if found in count:
            return found
        time.sleep(0.5)
    raise AssertionError(f"{drawing_processes()} drawing processes, not {count}")


def test_an_abandoned_drawing_stops_with_its_children(jobs: list[JobLayout]) -> None:
    layout = submit(jobs, (REFERENCES / "social.json").read_bytes(), video(profile="vertical_1080p"))
    # The program and its two drawing processes.
    wait_until(range(3, 4))
    sandbox.remove(layout)
    wait_until(range(1))
    # And the sandbox is free again.
    drawn, _ = run(jobs, small_video(), stills())
    assert drawn.steps[0].code == "OK"


@pytest.mark.parametrize("music", ["music.mp3", "music.wav"])
def test_music_goes_under_a_drawn_video_and_the_pictures_stay_as_they_are(
    jobs: list[JobLayout], music: str
) -> None:
    """The fixture lasts three seconds, the video five: it is played again, and the result passes QA."""
    drawn, layout = run(jobs, small_video(), video())
    silent = layout.output("render.mp4").read_bytes()
    track = (sandbox.FIXTURES / "music.mp3").read_bytes() if music.endswith("mp3") else tone(1.5)

    mixed = sandbox.submit(
        {"video.mp4": silent, music: track},
        [
            {
                "op": "soundtrack",
                "input": "video.mp4",
                "duration_ms": 5000,
                "music": music,
                "music_demuxer": music.rpartition(".")[2],
                "music_ms": 3000 if music.endswith("mp3") else 1500,
                "fade_out_ms": 1500,
                "timeout_s": 120,
            }
        ],
    )
    jobs.append(mixed)
    (step,) = sandbox.wait_for_result(mixed, timeout_s=120).steps
    assert step.code == "OK", step.report
    finished = mixed.output("render.mp4").read_bytes()
    assert step.outputs[0].size == len(finished)
    assert pictures(mixed, "out/render.mp4") == pictures(mixed, "in/video.mp4")

    checked = sandbox.submit({"render.mp4": finished}, qa(5000, audio=True))
    jobs.append(checked)
    judged = sandbox.wait_for_result(checked, timeout_s=120)
    assert [step.code for step in judged.steps] == ["OK", "OK", "OK"], judged.steps[-1].report
    assert judged.steps[-1].report["warnings"] == []  # the loudness is within what the platforms play

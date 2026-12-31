"""Music under a finished video in the sandbox (docs/phase-7/DESIGN.md section 5.7), with a fake in place of
FFmpeg: the pictures are copied, the sound is exactly as long as the video, and everything that reaches FFmpeg
is a fixed token, a number or a path of ours. ``tests/integration/test_sandbox_container.py`` mixes a real one."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from app.media_sandbox import runner, soundtrack
from app.media_sandbox.limits import CompletedRun, ProcessLimits
from app.media_sandbox.protocol import JobEnvelope, JobResult, SandboxLimits, SoundtrackStep
from pydantic import ValidationError

JOB = "0d9b1f43-8f6e-4a43-9d38-6a3bb2a6c004"
PATHS = soundtrack.SoundtrackPaths(
    video=Path(f"/spool/jobs/{JOB}/in/video.mp4"),
    music=Path(f"/spool/jobs/{JOB}/in/music.mp3"),
    output=Path(f"/spool/jobs/{JOB}/out/render.mp4"),
)


def a_step(**values: Any) -> SoundtrackStep:
    fields: dict[str, Any] = {
        "op": "soundtrack",
        "input": "video.mp4",
        "duration_ms": 12_000,
        "music": "music.mp3",
        "music_demuxer": "mp3",
        "music_ms": 60_000,
        "fade_out_ms": 1_500,
        "timeout_s": 120,
    }
    return SoundtrackStep.model_validate(fields | values)


def after(argv: Sequence[str], option: str, nth: int = 0) -> str:
    places = [n for n, token in enumerate(argv) if token == option]
    return argv[places[nth] + 1]


# ------------------------------------------------------------------ the command
def test_the_pictures_are_copied_and_only_the_sound_is_made() -> None:
    argv = soundtrack.soundtrack_argv(a_step(), PATHS, SandboxLimits())
    assert after(argv, "-c:v") == "copy"
    assert (after(argv, "-c:a"), after(argv, "-ac"), after(argv, "-ar")) == ("aac", "2", "48000")
    assert [after(argv, "-map", n) for n in range(2)] == ["0:v:0", "[a]"]
    assert after(argv, "-map_metadata") == "-1"
    assert [after(argv, "-i", n) for n in range(2)] == [f"file:{PATHS.video}", f"file:{PATHS.music}"]
    assert after(argv, "-f", 1) == "mp3"  # the demuxer the file was accepted with


def test_the_sound_is_exactly_as_long_as_the_video_and_fades_out_at_its_end() -> None:
    graph = soundtrack.sound_graph(a_step(duration_ms=12_345, fade_out_ms=1_500))
    samples = 12_345 * 48
    assert graph.count(f"atrim=end_sample={samples}") == 2
    assert f"afade=t=out:ss={samples - 72_000}:ns=72000" in graph
    assert "loudnorm=I=-14" in graph
    assert "afade" not in soundtrack.sound_graph(a_step(fade_out_ms=0))


@pytest.mark.parametrize(
    ("video", "music", "repeats"),
    [(12_000, 60_000, 0), (12_000, 12_000, 0), (12_000, 11_999, 1), (60_000, 1_000, 59), (60_000, 7_000, 8)],
)
def test_music_that_is_too_short_is_repeated(video: int, music: int, repeats: int) -> None:
    argv = soundtrack.soundtrack_argv(a_step(duration_ms=video, music_ms=music), PATHS, SandboxLimits())
    assert after(argv, "-stream_loop") == str(repeats)
    assert argv.index("-stream_loop") > argv.index(f"file:{PATHS.video}")  # the music, never the video


def test_nothing_but_numbers_and_our_paths_varies() -> None:
    def shape(step: SoundtrackStep) -> list[str]:
        argv = soundtrack.soundtrack_argv(step, PATHS, SandboxLimits())
        return [re.sub(r"\d+", "#", token) for token in argv]

    assert shape(a_step()) == shape(a_step(duration_ms=5_000, music_ms=3_000, fade_out_ms=900, timeout_s=60))


# ------------------------------------------------------------------ the job
@pytest.mark.parametrize(
    "values",
    [
        {"music": "video.mp4"},
        {"music": "../music.mp3"},
        {"music_demuxer": "png_pipe"},
        {"music_ms": 999},
        {"music_ms": 900_001},
        {"fade_out_ms": 5_001},
        {"duration_ms": 1_000, "fade_out_ms": 1_001},
        {"duration_ms": 180_001},
        {"volume": 50},
    ],
)
def test_a_soundtrack_outside_its_limits_is_refused(values: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        a_step(**values)


def test_a_soundtrack_is_a_job_of_its_own() -> None:
    step = a_step().model_dump()
    probe = {"op": "probe", "input": "video.mp4", "demuxer": "mov", "expected_kind": "VIDEO"}
    base: dict[str, Any] = {"version": 1, "job_id": uuid.UUID(JOB), "limits": SandboxLimits()}
    JobEnvelope.model_validate(base | {"steps": (step,)})
    with pytest.raises(ValidationError):
        JobEnvelope.model_validate(base | {"steps": (probe, step)})


# ------------------------------------------------------------------ running it
def _run(tmp_path: Path, *, inputs: Sequence[str], exit_code: int = 0, writes: bytes = b"mp4") -> JobResult:
    directory = tmp_path / "jobs" / JOB
    for name in ("in", "out"):
        (directory / name).mkdir(parents=True)
    for name in inputs:
        (directory / "in" / name).write_bytes(b"x")
    job = JobEnvelope.model_validate(
        {"version": 1, "job_id": uuid.UUID(JOB), "steps": (a_step(),), "limits": SandboxLimits()}
    )
    (directory / "job.json").write_text(job.model_dump_json())

    def execute(argv: Sequence[str], limits: ProcessLimits) -> CompletedRun:
        assert limits.timeout_s == 120
        if exit_code == 0:
            (directory / "out" / "render.mp4").write_bytes(writes)
        return CompletedRun(exit_code, b"", b"broken" if exit_code else b"")

    return runner.process_job_dir(directory, execute=execute, scratch_root=tmp_path)


def test_the_runner_answers_with_the_file(tmp_path: Path) -> None:
    [step] = _run(tmp_path, inputs=("video.mp4", "music.mp3")).steps
    assert (step.op, step.ok, step.code) == ("soundtrack", True, "OK")
    assert [output.name for output in step.outputs] == ["render.mp4"]


@pytest.mark.parametrize("missing", ["video.mp4", "music.mp3"])
def test_both_files_must_be_there(tmp_path: Path, missing: str) -> None:
    present = {"video.mp4", "music.mp3"} - {missing}
    [step] = _run(tmp_path, inputs=sorted(present)).steps
    assert step.code == "INPUT_MISSING"


def test_a_mix_that_fails_leaves_no_video(tmp_path: Path) -> None:
    [step] = _run(tmp_path, inputs=("video.mp4", "music.mp3"), exit_code=1).steps
    assert (step.ok, step.code, step.outputs) == (False, "SOUNDTRACK_FAILED", ())

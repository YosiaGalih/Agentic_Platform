"""The scene steps of the sandbox with a fake drawing program: how the program is started, and what becomes of
its answer. ``tests/integration/test_scene_sandbox.py`` runs the real one in the container."""

from __future__ import annotations

import json
import signal
import sys
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from app.media_sandbox import runner
from app.media_sandbox.limits import MIB, CompletedRun, ProcessLimits
from app.media_sandbox.protocol import MAX_STILLS_BYTES, JobLayout, StepResult
from app.media_sandbox.render import OUTPUT_LIMIT_BYTES

STILLS = {"op": "scene_stills", "input": "scene.json", "timeout_s": 300}
VIDEO = {"op": "scene_video", "input": "scene.json", "profile": "vertical_1080p", "timeout_s": 900}
FINDING = {"code": "SCENE_STATIC", "where": "", "detail": "the three stills are the same"}
STILLS_REPORT = {
    "renderer": "scene-1",
    "frames": 150,
    "seconds": 5.0,
    "scenes": [{"index": 0, "frame_ms": 120, "findings": [FINDING]}],
}
VIDEO_REPORT = {"renderer": "scene-1", "frames": 150, "seconds": 5.0}


class FakeProgram:
    """Answers like the drawing program and writes its file."""

    def __init__(
        self,
        answer: dict[str, Any] | CompletedRun,
        write: Callable[[Path], object] = lambda target: target.write_bytes(b"picture"),
    ) -> None:
        self.answer = answer
        self.write = write
        self.calls: list[tuple[list[str], ProcessLimits]] = []

    def __call__(self, argv: Sequence[str], limits: ProcessLimits) -> CompletedRun:
        self.calls.append((list(argv), limits))
        if isinstance(self.answer, CompletedRun):
            return self.answer
        self.write(Path(argv[-1]))
        return CompletedRun(0, json.dumps(self.answer).encode() + b"\n", b"")


def run(folder: Path, step: dict[str, Any], program: FakeProgram) -> tuple[StepResult, JobLayout]:
    job_id = uuid.uuid4()
    layout = JobLayout.of(folder, job_id)
    layout.input_dir.mkdir(parents=True)
    layout.output_dir.mkdir()
    layout.input("scene.json").write_bytes(b"{}")
    envelope = {"version": 1, "job_id": str(job_id), "steps": [step], "limits": {}}
    layout.job_file.write_text(json.dumps(envelope))
    result = runner.process_job_dir(layout.directory, execute=program)
    assert result.code == "OK"
    return result.steps[0], layout


def test_the_stills_of_a_scene_document(tmp_path: Path) -> None:
    program = FakeProgram(STILLS_REPORT)
    step, layout = run(tmp_path, STILLS, program)
    assert (step.op, step.ok, step.code) == ("scene_stills", True, "OK")
    assert step.report == STILLS_REPORT
    assert [output.model_dump() for output in step.outputs] == [{"name": "stills.jpg", "size": 7}]
    ((argv, limits),) = program.calls
    assert argv == [
        sys.executable,
        "-m",
        "app.media_sandbox.scene.program",
        "stills",
        "--scene",
        str(layout.input("scene.json")),
        "--out",
        str(layout.output("stills.jpg")),
    ]
    backend = str(Path(runner.__file__).parents[2])
    # Where the program finds itself, and never a module from the folder it runs in.
    assert dict(limits.env) == {"PYTHONPATH": backend, "PYTHONSAFEPATH": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    assert (limits.timeout_s, limits.cpu_seconds, limits.file_size_bytes) == (300, 660, MAX_STILLS_BYTES)


def test_the_video_of_a_scene_document(tmp_path: Path) -> None:
    program = FakeProgram(VIDEO_REPORT)
    step, layout = run(tmp_path, VIDEO, program)
    assert (step.op, step.ok, step.code, step.report) == ("scene_video", True, "OK", VIDEO_REPORT)
    assert [output.name for output in step.outputs] == ["render.mp4"]
    ((argv, limits),) = program.calls
    assert argv[3:] == [
        "video",
        "--profile",
        "vertical_1080p",
        "--scene",
        str(layout.input("scene.json")),
        "--out",
        str(layout.output("render.mp4")),
    ]
    assert (limits.timeout_s, limits.file_size_bytes) == (900, OUTPUT_LIMIT_BYTES)


def answered(error: str, returncode: int = 1) -> CompletedRun:
    return CompletedRun(returncode, json.dumps({"error": error}).encode(), b"")


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (answered("SCENE_DATA_INVALID"), "SCENE_DATA_INVALID"),
        (answered("SCENE_TOO_COMPLEX"), "SCENE_TOO_COMPLEX"),
        (answered("SCENE_FAILED"), "SCENE_FAILED"),
        (answered("SOMETHING_ELSE"), "SCENE_FAILED"),  # only the codes of this step are passed on
        (CompletedRun(None, b"", b"", timed_out=True), "SCENE_TIMEOUT"),
        (CompletedRun(None, b"", b"", stdout_overflow=True), "SCENE_FAILED"),
        (CompletedRun(-signal.SIGKILL, b"", b""), "SCENE_TOO_COMPLEX"),  # the memory of the sandbox ran out
        (CompletedRun(-signal.SIGXCPU, b"", b""), "SCENE_TOO_COMPLEX"),
        (CompletedRun(-signal.SIGSEGV, b"", b""), "SCENE_FAILED"),
        (CompletedRun(1, b"", b"Traceback (most recent call last):\n"), "SCENE_FAILED"),
        (CompletedRun(0, b"", b""), "SCENE_FAILED"),  # it says nothing about what it drew
        (CompletedRun(0, b"not json", b""), "SCENE_FAILED"),
        (CompletedRun(0, b'["scene-1"]', b""), "SCENE_FAILED"),
    ],
)
@pytest.mark.parametrize("asked", [STILLS, VIDEO], ids=["stills", "video"])
def test_a_drawing_that_fails_says_why(
    tmp_path: Path, asked: dict[str, Any], answer: CompletedRun, code: str
) -> None:
    step, _ = run(tmp_path, asked, FakeProgram(answer))
    assert (step.op, step.ok, step.code, step.outputs) == (asked["op"], False, code, ())


@pytest.mark.parametrize(
    "changes",
    [
        {"frames": -1},
        {"renderer": "scene 1\n"},
        {"note": "one more field"},
        {"scenes": [{"index": 0, "frame_ms": 120, "findings": [{**FINDING, "code": "not a code"}]}]},
        {"scenes": [{"index": 0, "frame_ms": 120, "findings": [FINDING] * 31}]},
        {"scenes": []},
    ],
)
def test_a_report_that_is_not_one_is_a_failure(tmp_path: Path, changes: dict[str, Any]) -> None:
    step, _ = run(tmp_path, STILLS, FakeProgram({**STILLS_REPORT, **changes}))
    assert (step.code, step.report) == ("SCENE_FAILED", {"error": "the drawing program gave no report"})


def _link(target: Path) -> None:
    target.symlink_to("/etc/passwd")


@pytest.mark.parametrize("write", [_link, lambda target: None, lambda target: target.write_bytes(b"")])
def test_a_file_that_is_not_its_own_is_not_passed_on(tmp_path: Path, write: Callable[[Path], object]) -> None:
    step, _ = run(tmp_path, STILLS, FakeProgram(STILLS_REPORT, write))
    assert (step.code, step.outputs) == ("OUTPUT_INVALID", ())


def test_stills_that_are_too_large_are_not_passed_on(tmp_path: Path) -> None:
    program = FakeProgram(STILLS_REPORT, lambda target: target.write_bytes(b"x" * (MIB + 1)))
    step, _ = run(tmp_path, STILLS, program)
    assert (step.code, step.outputs) == ("SCENE_FAILED", ())

"""Rendering in the sandbox runner (docs/phase-2/DESIGN.md sections 7 and 8) with a fake in place of FFmpeg.

What a render writes and removes, what is checked of each process's output, the time limit, abandoned jobs,
leftovers in the job directory, files swapped in the spool, and the QA job (probe, decode, QA) of a render.
``tests/integration/test_render_sandbox.py`` runs the real FFmpeg in the real container."""

from __future__ import annotations

import json
import os
import stat
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from app.media_sandbox import render, runner
from app.media_sandbox.limits import GIB, MIB, CompletedRun, ProcessLimits
from app.media_sandbox.protocol import JobLayout, JobResult, SandboxLimits
from app.media_sandbox.render import RenderPaths, build_render

from tests.support.render_steps import (
    crossfade,
    music,
    qa,
    render_step,
    scene,
    song,
    text,
)
from tests.support.render_steps import render as render_document

PCM = render.PCM_BYTES_PER_FRAME
# A clip (2 s) crossfading into a photo (2 s) over 500 ms with a text and music: 3.5 s, 105 frames in three
# segments (the clip alone, the crossfade, the photo alone).
DOCUMENT = render_document(
    inputs=[*render_document()["inputs"], song("song.mp3")],
    scenes=[scene(text=text("Halo: 100% [ok]\nbaris 2")), crossfade("photo.png", keep_audio=False)],
    music=music("song.mp3"),
)
SEGMENT_FRAMES = [45, 15, 45]


class FakeFfmpeg:
    """Writes what each command of a render writes: a segment's raw H.264, its PCM (6400 bytes a frame) and
    its last ``-progress`` report, then the MP4 of the mux. Every call is recorded, with what the scratch
    directory held while the segment ran and what the mux was given to read.

    ``reported``: frames a segment reports instead of its own; ``pcm_extra``: bytes added to a segment's
    PCM; ``results``: what a command (``segment_001``, ``mux``) returns instead of running; ``swap``: replaces
    a file the command wrote (called with its path)."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], ProcessLimits]] = []
        self.scratch: dict[str, tuple[int, str]] = {}
        self.scratch_dirs: set[Path] = set()
        self.joined: tuple[bytes, int] | None = None
        self.reported: dict[int, int | None] = {}
        self.pcm_extra: dict[int, int] = {}
        self.results: dict[str, CompletedRun] = {}
        self.swap: dict[str, Callable[[Path], None]] = {}

    def __call__(self, argv: Sequence[str], limits: ProcessLimits) -> CompletedRun:
        command = list(argv)
        self.calls.append((command, limits))
        outputs = [
            Path(command[i + 1].removeprefix("file:")) for i, item in enumerate(command) if item == "-n"
        ]
        name = outputs[0].stem if outputs[0].suffix == ".h264" else "mux"
        if name in self.results:
            return self.results[name]
        if name == "mux":
            inputs = [
                Path(command[i + 1].removeprefix("file:")) for i, item in enumerate(command) if item == "-i"
            ]
            self.joined = (inputs[0].read_bytes(), inputs[1].stat().st_size)
            outputs[0].write_bytes(b"mp4!" * 100)
            self._swap(name, outputs[0])
            return CompletedRun(0, b"", b"")
        self._look_at_scratch(Path(command[command.index("-/filter_complex") + 1]).parent)
        number = int(name.removeprefix("segment_"))
        outputs[0].write_bytes(f"h264 of segment {number};".encode())
        outputs[1].write_bytes(b"\x01" * (SEGMENT_FRAMES[number] * PCM + self.pcm_extra.get(number, 0)))
        self._swap(name, outputs[0])
        self._swap(f"{name}.pcm", outputs[1])
        frames = self.reported.get(number, SEGMENT_FRAMES[number])
        progress = b"frame=0\nprogress=continue\n" + (b"" if frames is None else f"frame={frames}\n".encode())
        return CompletedRun(0, progress + (b"progress=end\n" if frames is not None else b""), b"")

    def _look_at_scratch(self, scratch: Path) -> None:
        self.scratch_dirs.add(scratch)
        self.scratch["."] = (stat.S_IMODE(scratch.stat().st_mode), "")
        for path in scratch.iterdir():
            self.scratch[path.name] = (stat.S_IMODE(path.lstat().st_mode), path.read_text(encoding="utf-8"))

    def _swap(self, name: str, path: Path) -> None:
        if name in self.swap:
            self.swap[name](path)

    def segment_calls(self) -> list[list[str]]:
        return [argv for argv, _ in self.calls if argv[-1].endswith(".pcm")]


def make_render_job(spool: Path, document: dict[str, Any] = DOCUMENT) -> JobLayout:
    job_id = uuid.uuid4()
    layout = JobLayout.of(spool, job_id)
    layout.input_dir.mkdir(parents=True)
    layout.output_dir.mkdir()
    for item in document["inputs"]:
        layout.input(item["name"]).write_bytes(b"media")
    envelope = {"version": 1, "job_id": str(job_id), "steps": [document], "limits": {}}
    layout.job_file.write_text(json.dumps(envelope))
    return layout


@pytest.fixture
def scratch_root(tmp_path: Path) -> Path:
    root = tmp_path / "scratch"
    root.mkdir()
    return root


def run_job(
    layout: JobLayout, ffmpeg: FakeFfmpeg, scratch_root: Path, check: Callable[[], None] | None = None
) -> JobResult:
    return runner.process_job_dir(
        layout.directory, execute=ffmpeg, scratch_root=scratch_root, check=check or (lambda: None)
    )


def leftovers(layout: JobLayout, scratch_root: Path) -> tuple[list[str], list[str], list[str]]:
    """The job directory, out/ and the scratch root after a render."""
    return (
        sorted(path.name for path in layout.directory.iterdir()),
        sorted(path.name for path in layout.output_dir.iterdir()),
        sorted(path.name for path in scratch_root.iterdir()),
    )


def test_the_segments_are_rendered_one_by_one_then_put_together(tmp_path: Path, scratch_root: Path) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()

    result = run_job(layout, ffmpeg, scratch_root)

    assert result.code == "OK"
    (step,) = result.steps
    assert (step.op, step.ok, step.code) == ("render", True, "OK")
    assert step.report == {"frames": 105, "segments": 3}
    assert [output.model_dump() for output in step.outputs] == [{"name": "render.mp4", "size": 400}]
    assert len(ffmpeg.segment_calls()) == 3
    assert len(ffmpeg.calls) == 4
    # The mux read the segments appended in order, and all of their samples.
    assert ffmpeg.joined == (b"h264 of segment 0;h264 of segment 1;h264 of segment 2;", 105 * PCM)
    # Nothing is left but the output: work/ and the scratch directory are removed.
    assert leftovers(layout, scratch_root) == (["in", "job.json", "out"], ["render.mp4"], [])


def test_the_command_lines_are_those_of_the_plan(tmp_path: Path, scratch_root: Path) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()

    run_job(layout, ffmpeg, scratch_root)

    (scratch,) = ffmpeg.scratch_dirs
    paths = RenderPaths(layout.input_dir, layout.directory / "work", scratch, layout.output("render.mp4"))
    plan = build_render(render_step(DOCUMENT), paths, SandboxLimits())
    assert [argv for argv, _ in ffmpeg.calls] == [*[list(s.argv) for s in plan.segments], list(plan.mux)]
    assert scratch.parent == scratch_root
    assert scratch.name.startswith("render-")


def test_texts_and_filtergraphs_are_private_files_of_the_sandbox(tmp_path: Path, scratch_root: Path) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()

    run_job(layout, ffmpeg, scratch_root)

    modes = {name: mode for name, (mode, _) in ffmpeg.scratch.items()}
    assert modes == {
        ".": 0o700,
        "text_0.txt": 0o600,
        "segment_000.txt": 0o600,
        "segment_001.txt": 0o600,
        "segment_002.txt": 0o600,
        "music.txt": 0o600,
    }
    assert ffmpeg.scratch["text_0.txt"][1] == "Halo: 100% [ok]\nbaris 2"
    assert all("Halo" not in content for name, (_, content) in ffmpeg.scratch.items() if name != "text_0.txt")


def test_every_process_gets_what_is_left_of_the_step_time(tmp_path: Path, scratch_root: Path) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()
    times = iter([0.0, 10.0, 20.0, 30.0, 40.0])

    result = render.run_render(
        render_step(DOCUMENT),
        layout,
        SandboxLimits(),
        ffmpeg,
        lambda: None,
        scratch_root=scratch_root,
        clock=lambda: next(times),
    )

    assert result.code == "OK"
    limits = [limits for _, limits in ffmpeg.calls]
    assert [item.timeout_s for item in limits] == [590.0, 580.0, 570.0, 560.0]
    assert [item.cpu_seconds for item in limits] == [1240, 1220, 1200, 1180]
    assert {item.file_size_bytes for item in limits} == {1 * GIB + 64 * MIB}


def test_a_render_stops_when_its_time_is_up(tmp_path: Path, scratch_root: Path) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()
    times = iter([0.0, 10.0, 599.5])

    result = render.run_render(
        render_step(DOCUMENT),
        layout,
        SandboxLimits(),
        ffmpeg,
        lambda: None,
        scratch_root=scratch_root,
        clock=lambda: next(times),
    )

    assert (result.ok, result.code) == (False, "RENDER_TIMEOUT")
    assert len(ffmpeg.calls) == 1
    assert leftovers(layout, scratch_root) == (["in", "job.json", "out"], [], [])


@pytest.mark.parametrize(
    ("reported", "error"),
    [(14, "14 frames, not 15"), (16, "16 frames, not 15"), (None, "no final progress report, not 15")],
)
def test_a_segment_that_did_not_make_its_frames_fails_the_render(
    tmp_path: Path, scratch_root: Path, reported: int | None, error: str
) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()
    ffmpeg.reported[1] = reported

    (step,) = run_job(layout, ffmpeg, scratch_root).steps

    assert (step.ok, step.code) == (False, "RENDER_FAILED")
    assert step.report == {"segment": 1, "error": error}
    assert len(ffmpeg.calls) == 2  # no mux
    assert leftovers(layout, scratch_root) == (["in", "job.json", "out"], [], [])


@pytest.mark.parametrize("extra", [-2, 2, -(45 * PCM)])
def test_a_segment_with_other_samples_than_its_frames_fails_the_render(
    tmp_path: Path, scratch_root: Path, extra: int
) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()
    ffmpeg.pcm_extra[2] = extra

    (step,) = run_job(layout, ffmpeg, scratch_root).steps

    assert (step.ok, step.code) == (False, "RENDER_FAILED")
    if extra == -(45 * PCM):
        assert step.report == {"error": "segment_002.pcm is not a file of its own"}  # empty
    else:
        assert step.report == {"error": f"segment_002.pcm has {45 * PCM + extra} bytes, not {45 * PCM}"}
    assert leftovers(layout, scratch_root) == (["in", "job.json", "out"], [], [])


@pytest.mark.parametrize(
    ("failing", "run", "code", "report"),
    [
        (
            "segment_001",
            CompletedRun(1, b"", b"[libx264 @ 0x55d0a1] broken\n"),
            "RENDER_FAILED",
            {"segment": 1, "error": "[libx264] broken"},
        ),
        (
            "segment_000",
            CompletedRun(None, b"", b"", timed_out=True),
            "RENDER_TIMEOUT",
            {"segment": 0, "error": ""},
        ),
        (
            "mux",
            CompletedRun(1, b"", b"[aac @ 0x1] Too many\n"),
            "RENDER_FAILED",
            {"segment": "mux", "error": "[aac] Too many"},
        ),
        (
            "mux",
            CompletedRun(None, b"", b"", stdout_overflow=True),
            "RENDER_OUTPUT_TOO_LARGE",
            {"segment": "mux", "error": ""},
        ),
    ],
)
def test_a_process_that_fails_fails_the_render_and_names_itself(
    tmp_path: Path, scratch_root: Path, failing: str, run: CompletedRun, code: str, report: dict[str, Any]
) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()
    ffmpeg.results[failing] = run

    (step,) = run_job(layout, ffmpeg, scratch_root).steps

    assert (step.ok, step.code, step.report) == (False, code, report)
    assert leftovers(layout, scratch_root) == (["in", "job.json", "out"], [], [])


def test_an_abandoned_render_stops_and_leaves_nothing_behind(tmp_path: Path, scratch_root: Path) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()
    checks = []

    def check() -> None:
        checks.append(len(ffmpeg.calls))
        if len(checks) == 3:  # the job loop, segment 0, then before segment 1
            raise runner.JobAbandoned()

    with pytest.raises(runner.JobAbandoned):
        run_job(layout, ffmpeg, scratch_root, check)

    assert checks == [0, 0, 1]
    assert len(ffmpeg.calls) == 1
    assert leftovers(layout, scratch_root) == (["in", "job.json", "out"], [], [])


def test_the_render_checks_the_job_between_every_process(tmp_path: Path, scratch_root: Path) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()
    checks: list[int] = []

    run_job(layout, ffmpeg, scratch_root, lambda: checks.append(len(ffmpeg.calls)))

    assert checks == [0, 0, 1, 2, 3]  # the job loop, three segments, the mux


def test_a_render_output_left_from_an_earlier_run_is_refused(tmp_path: Path, scratch_root: Path) -> None:
    layout = make_render_job(tmp_path / "spool")
    layout.output("render.mp4").write_bytes(b"earlier")
    ffmpeg = FakeFfmpeg()

    (step,) = run_job(layout, ffmpeg, scratch_root).steps

    assert (step.ok, step.code, step.report) == (
        False,
        "OUTPUT_INVALID",
        {"error": "render.mp4 already exists"},
    )
    assert ffmpeg.calls == []
    assert layout.output("render.mp4").read_bytes() == b"earlier"


def test_a_work_directory_left_in_the_job_is_refused_and_left_alone(
    tmp_path: Path, scratch_root: Path
) -> None:
    layout = make_render_job(tmp_path / "spool")
    work = layout.directory / "work"
    work.mkdir()
    (work / "segment_000.h264").write_bytes(b"planted")
    ffmpeg = FakeFfmpeg()

    (step,) = run_job(layout, ffmpeg, scratch_root).steps

    assert (step.ok, step.code, step.report) == (
        False,
        "OUTPUT_INVALID",
        {"error": "work/ cannot be created"},
    )
    assert ffmpeg.calls == []
    assert (work / "segment_000.h264").read_bytes() == b"planted"
    assert list(scratch_root.iterdir()) == []


@pytest.mark.parametrize("change", ["missing", "link", "directory"])
def test_inputs_that_are_not_regular_files_of_the_job_are_refused(
    tmp_path: Path, scratch_root: Path, change: str
) -> None:
    layout = make_render_job(tmp_path / "spool")
    photo = layout.input("photo.png")
    photo.unlink()
    if change == "link":
        elsewhere = tmp_path / "elsewhere.png"
        elsewhere.write_bytes(b"media")
        photo.symlink_to(elsewhere)
    elif change == "directory":
        photo.mkdir()
    ffmpeg = FakeFfmpeg()

    (step,) = run_job(layout, ffmpeg, scratch_root).steps

    assert (step.ok, step.code, step.report) == (False, "INPUT_MISSING", {"inputs": ["photo.png"]})
    assert ffmpeg.calls == []


def _link_to_copy(path: Path) -> None:
    copy = path.with_name(path.name + ".copy")
    path.rename(copy)
    path.symlink_to(copy)


def _fifo(path: Path) -> None:
    path.unlink()
    os.mkfifo(path)


def _hard_link(path: Path) -> None:
    os.link(path, path.with_name(path.name + ".second"))


@pytest.mark.parametrize(
    ("swapped", "swap", "error"),
    [
        ("segment_000.pcm", _link_to_copy, "segment_000.pcm cannot be opened"),
        ("segment_001", _link_to_copy, "segment_001.h264 cannot be opened"),
        # Opened without blocking, then refused: nobody writes to the FIFO.
        ("segment_000.pcm", _fifo, "segment_000.pcm is not a file of its own"),
        ("segment_001", _hard_link, "segment_001.h264 is not a file of its own"),
    ],
)
def test_segment_files_swapped_in_the_spool_are_refused(
    tmp_path: Path, scratch_root: Path, swapped: str, swap: Callable[[Path], None], error: str
) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()
    ffmpeg.swap[swapped] = swap

    (step,) = run_job(layout, ffmpeg, scratch_root).steps

    assert (step.ok, step.code, step.report) == (False, "RENDER_FAILED", {"error": error})
    assert leftovers(layout, scratch_root) == (["in", "job.json", "out"], [], [])


@pytest.mark.parametrize("swap", [_link_to_copy, _hard_link])
def test_a_render_output_that_is_not_a_file_of_its_own_is_refused(
    tmp_path: Path, scratch_root: Path, swap: Callable[[Path], None]
) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()
    ffmpeg.swap["mux"] = swap

    (step,) = run_job(layout, ffmpeg, scratch_root).steps

    assert (step.ok, step.code) == (False, "OUTPUT_INVALID")
    assert step.report == {"error": "render.mp4 is not a regular file of its own"}
    assert step.outputs == ()


def test_a_render_whose_files_cannot_be_written_fails_with_the_reason(tmp_path: Path) -> None:
    layout = make_render_job(tmp_path / "spool")
    ffmpeg = FakeFfmpeg()

    (step,) = run_job(layout, ffmpeg, tmp_path / "no-such-scratch").steps

    assert (step.ok, step.code, step.report) == (False, "RENDER_FAILED", {"error": "ENOENT"})
    assert ffmpeg.calls == []
    assert sorted(path.name for path in layout.directory.iterdir()) == ["in", "job.json", "out"]


# --------------------------------------------------------------------------------- QA of a render
def box(kind: bytes, payload: bytes = b"") -> bytes:
    return (8 + len(payload)).to_bytes(4, "big") + kind + payload


FASTSTART = box(b"ftyp", b"isom" + bytes(4)) + box(b"moov", bytes(32)) + box(b"mdat", bytes(64))
STREAMS: list[dict[str, Any]] = [
    {
        "index": 0,
        "codec_type": "video",
        "codec_name": "h264",
        "profile": "High",
        "pix_fmt": "yuv420p",
        "width": 1920,
        "height": 1080,
        "sample_aspect_ratio": "1:1",
        "avg_frame_rate": "30/1",
        "r_frame_rate": "30/1",
        "duration": "3.5",
        "disposition": {"attached_pic": 0},
    },
    {
        "index": 1,
        "codec_type": "audio",
        "codec_name": "aac",
        "channels": 2,
        "sample_rate": "48000",
        "duration": "3.5",
        "disposition": {"attached_pic": 0},
    },
]
PROBED = {
    "streams": STREAMS,
    "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "3.5", "nb_streams": 2},
}
ANALYSIS = (
    b"[Parsed_ebur128_2 @ 0x55d0a1] [info] Summary:\n\n  Integrated loudness:\n"
    b"    I:         -16.0 LUFS\n    Threshold: -26.0 LUFS\n"
)


class FakeTools:
    """ffprobe and FFmpeg for the QA job of a render: the probe, the QA probe, the decode, the analysis."""

    def __init__(self, decode: CompletedRun | None = None) -> None:
        self.decode = decode or CompletedRun(0, b"frame=105\nout_time_us=3500000\nprogress=end\n", b"")
        self.calls: list[str] = []

    def __call__(self, argv: Sequence[str], limits: ProcessLimits) -> CompletedRun:
        if argv[0].endswith("ffprobe"):
            qa_probe = "pix_fmt" in argv[list(argv).index("-show_entries") + 1]
            self.calls.append("qa probe" if qa_probe else "probe")
            return CompletedRun(0, json.dumps(PROBED).encode(), b"")
        if "-xerror" in argv:
            self.calls.append("decode")
            return self.decode
        self.calls.append("analysis")
        return CompletedRun(0, b"", ANALYSIS)


def make_qa_job(spool: Path) -> JobLayout:
    job_id = uuid.uuid4()
    layout = JobLayout.of(spool, job_id)
    layout.input_dir.mkdir(parents=True)
    layout.output_dir.mkdir()
    layout.input("render.mp4").write_bytes(FASTSTART)
    steps = [
        {"op": "probe", "input": "render.mp4", "demuxer": "mov", "expected_kind": "VIDEO"},
        {"op": "decode", "input": "render.mp4", "demuxer": "mov", "kind": "VIDEO", "timeout_s": 120},
        qa(still_ms=1500),
    ]
    layout.job_file.write_text(
        json.dumps({"version": 1, "job_id": str(job_id), "steps": steps, "limits": {}})
    )
    return layout


def test_the_qa_job_of_a_render_probes_decodes_then_checks_it(tmp_path: Path, scratch_root: Path) -> None:
    layout = make_qa_job(tmp_path / "spool")
    tools = FakeTools()

    result = runner.process_job_dir(layout.directory, execute=tools, scratch_root=scratch_root)

    assert [(step.op, step.code) for step in result.steps] == [
        ("probe", "OK"),
        ("decode", "OK"),
        ("qa", "OK"),
    ]
    assert tools.calls == ["probe", "decode", "qa probe", "analysis"]
    report = result.steps[2].report
    assert (report["duration_ms"], report["expected_duration_ms"], report["still_ms"]) == (3500, 3500, 1500)
    assert report["analysis"] == {"black_ms": 0, "frozen_ms": 0, "loudness_lufs": -16.0}
    assert report["boxes"] == ["ftyp", "moov", "mdat"]
    assert list(scratch_root.iterdir()) == []


def test_qa_is_skipped_when_the_decode_of_the_render_fails(tmp_path: Path, scratch_root: Path) -> None:
    layout = make_qa_job(tmp_path / "spool")
    tools = FakeTools(decode=CompletedRun(1, b"", b"[h264 @ 0x1] corrupt\n"))

    result = runner.process_job_dir(layout.directory, execute=tools, scratch_root=scratch_root)

    assert [(step.op, step.code) for step in result.steps] == [
        ("probe", "OK"),
        ("decode", "DECODE_FAILED"),
        ("qa", "SKIPPED"),
    ]
    assert tools.calls == ["probe", "decode"]

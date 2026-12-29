"""The sandbox runner (docs/phase-2/DESIGN.md section 4): the spool protocol, the commands it builds, how it
treats links and leftovers in a job directory, and the limits ``run_process`` puts on every tool process.

The runner tests use a fake in place of ffprobe and FFmpeg; the ``run_process`` tests start real (Python)
processes. ``tests/integration/test_sandbox_container.py`` runs the real tools in the real container."""

from __future__ import annotations

import copy
import errno
import json
import os
import resource
import shutil
import signal
import stat
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from app.media_sandbox import commands, derivatives, limits, runner
from app.media_sandbox.derivatives import preview_argv, preview_size, thumbnail_argv, thumbnail_size
from app.media_sandbox.limits import (
    DERIVATIVE_LIMITS,
    GIB,
    MIB,
    PROBE_LIMITS,
    VERSION_LIMITS,
    CompletedRun,
    Execute,
    ProcessLimits,
    decode_limits,
    run_process,
)
from app.media_sandbox.probe import ProbeReport, parse_probe
from app.media_sandbox.protocol import (
    MAX_RESULT_FILE_BYTES,
    DecodeStep,
    JobLayout,
    JobResult,
    SandboxLimits,
    StepResult,
)

OK = CompletedRun(0, b"", b"")
VIDEO_BUDGET = 3840 * (2160 + 64)  # the -max_pixels of a video under the default limits
IMAGE_BUDGET = 40_000_000 + 64 * 8192


def progress(frames: int | None, seconds: float | None, *, end: bool = True) -> bytes:
    """What ``-progress pipe:1`` writes: an early report, then the last one (``progress=end``)."""
    lines = ["frame=0", "out_time_us=N/A", "progress=continue"]
    lines += [] if frames is None else [f"frame={frames}"]
    lines += ["fps=0.00", "stream_0_0_q=-0.0", "bitrate=N/A", "total_size=N/A"]
    lines += [f"out_time_us={'N/A' if seconds is None else round(seconds * 1_000_000)}"]
    lines += ["out_time=00:00:12.000000", "dup_frames=0", "drop_frames=0", "speed=  12x"]
    lines += [f"progress={'end' if end else 'continue'}"]
    return ("\n".join(lines) + "\n").encode()


DECODED = CompletedRun(0, progress(360, 12.0), b"")  # the 12 s of CLIP at 30 fps

CLIP: dict[str, Any] = {
    "streams": [
        {
            "index": 0,
            "codec_type": "video",
            "codec_name": "h264",
            "width": 1920,
            "height": 1080,
            "sample_aspect_ratio": "1:1",
            "avg_frame_rate": "30/1",
            "r_frame_rate": "30/1",
            "duration": "12.0",
            "disposition": {"attached_pic": 0},
        },
        {
            "index": 1,
            "codec_type": "audio",
            "codec_name": "aac",
            "channels": 2,
            "sample_rate": "48000",
            "duration": "12.0",
            "disposition": {"attached_pic": 0},
        },
    ],
    "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "12.0", "nb_streams": 2},
}
PHOTO: dict[str, Any] = {
    "streams": [
        {
            "index": 0,
            "codec_type": "video",
            "codec_name": "png",
            "width": 1200,
            "height": 800,
            "sample_aspect_ratio": "1:1",
            "avg_frame_rate": "25/1",
            "r_frame_rate": "25/1",
        }
    ],
    "format": {"format_name": "png_pipe", "nb_streams": 1},
}
SONG: dict[str, Any] = {
    "streams": [
        {"index": 0, "codec_type": "audio", "codec_name": "mp3", "channels": 2, "sample_rate": "44100"},
    ],
    "format": {"format_name": "mp3", "duration": "180.0", "nb_streams": 1},
}


def steps(kind: str = "VIDEO", demuxer: str = "mov", source: str = "original") -> list[dict[str, Any]]:
    probe = {"op": "probe", "input": source, "demuxer": demuxer, "expected_kind": kind}
    decode = {"op": "decode", "input": source, "demuxer": demuxer, "kind": kind, "timeout_s": 300}
    derive = {"op": "derivatives", "input": source, "demuxer": demuxer, "kind": kind}
    return [probe, decode, derive]


def make_job(
    spool: Path,
    job_steps: list[dict[str, Any]] | None = None,
    *,
    source: str = "original",
    limits: dict[str, int] | None = None,
) -> JobLayout:
    job_id = uuid.uuid4()
    layout = JobLayout.of(spool, job_id)
    layout.input_dir.mkdir(parents=True)
    layout.output_dir.mkdir()
    layout.input(source).write_bytes(b"media")
    envelope = {"version": 1, "job_id": str(job_id), "steps": job_steps or steps(), "limits": limits or {}}
    layout.job_file.write_text(json.dumps(envelope))
    return layout


Writer = Callable[[Path], CompletedRun]


def writes(data: bytes = b"x" * 1000) -> Writer:
    def write(target: Path) -> CompletedRun:
        target.write_bytes(data)
        return OK

    return write


class FakeTools:
    """Stands in for ffprobe and FFmpeg: records every call and answers from a script. FFmpeg's output file
    is created by the writer registered for its name, as the real tool would."""

    def __init__(
        self,
        probe: dict[str, Any] | CompletedRun | None = None,
        decode: CompletedRun = DECODED,
        writers: dict[str, Writer] | None = None,
    ) -> None:
        self.probe = CLIP if probe is None else probe
        self.decode = decode
        self.writers = writers or {}
        self.calls: list[tuple[list[str], ProcessLimits]] = []

    def __call__(self, argv: Sequence[str], limits: ProcessLimits) -> CompletedRun:
        command = list(argv)
        self.calls.append((command, limits))
        if command[0] == commands.FFPROBE:
            if isinstance(self.probe, CompletedRun):
                return self.probe
            return CompletedRun(0, json.dumps(self.probe).encode(), b"")
        if command[-3:] == ["-f", "null", "-"]:
            return self.decode
        target = Path(command[-1].removeprefix("file:"))
        return self.writers.get(target.name, writes())(target)


def without_ticks(tools: Execute) -> runner.Executor:
    """An executor whose tools never tick: the job's check runs only between steps."""
    return lambda check: tools


def codes(result: JobResult) -> list[tuple[str, str, bool]]:
    return [(step.op, step.code, step.ok) for step in result.steps]


def run_job(layout: JobLayout, tools: FakeTools | None = None) -> tuple[JobResult, FakeTools]:
    tools = tools or FakeTools()
    return runner.process_job_dir(layout.directory, execute=tools), tools


# The runner with a fake tool -------------------------------------------------------------------------------


def test_a_video_job_is_probed_decoded_and_gets_a_thumbnail_and_a_preview(tmp_path: Path) -> None:
    layout = make_job(tmp_path)
    tools = FakeTools()
    versions = {"ffmpeg": "9.1", "ffprobe": "9.1"}
    result = runner.process_job_dir(layout.directory, execute=tools, tool_versions=versions)
    assert result.code == "OK"
    assert result.job_id == runner.job_id_of(layout.directory)
    assert result.tool_versions == versions
    assert codes(result) == [("probe", "OK", True), ("decode", "OK", True), ("derivatives", "OK", True)]
    probe = result.steps[0].report
    assert (probe["display_width"], probe["display_height"], probe["duration_s"]) == (1920, 1080, 12.0)
    assert (probe["reasons"], probe["warnings"]) == ([], [])
    assert result.steps[1].report == {"duration_s": 12.0, "frames": 360, "reasons": []}
    assert [(o.name, o.size) for o in result.steps[2].outputs] == [("thumb.jpg", 1000), ("preview.mp4", 1000)]
    assert [limits for _, limits in tools.calls] == [
        PROBE_LIMITS,
        decode_limits(60),  # a 12 s clip: three times its duration is below the one-minute floor
        DERIVATIVE_LIMITS,
        DERIVATIVE_LIMITS,
    ]


def test_every_command_is_a_pinned_tool_with_the_mandatory_options(tmp_path: Path) -> None:
    layout = make_job(tmp_path, steps(source="clip-01.mp4"), source="clip-01.mp4")
    _, tools = run_job(layout)
    assert len(tools.calls) == 4
    for argv, _ in tools.calls:
        assert argv[0] in (commands.FFPROBE, commands.FFMPEG)  # absolute paths of the pinned binaries
        assert argv.count("-i") == 1
        assert argv[argv.index("-i") + 1] == f"file:{layout.input('clip-01.mp4')}"
        before_input = argv[: argv.index("-i")]
        for option, value in (
            ("-v", "error"),
            ("-max_alloc", "268435456"),
            ("-protocol_whitelist", "file"),
            ("-f", "mov"),  # the demuxer is forced, never guessed from the content
            ("-enable_drefs", "0"),
            ("-use_absolute_path", "0"),
        ):
            assert before_input[before_input.index(option) + 1] == value, option
        assert "-hide_banner" in before_input
        assert "-threads" in before_input
        if argv[0] == commands.FFMPEG:
            assert "-nostdin" in before_input
            # Every picture FFmpeg decodes, wherever it is in the file, fits the limits of a video.
            assert before_input[before_input.index("-max_pixels") + 1] == str(VIDEO_BUDGET)
        else:
            assert "-nostdin" not in argv  # ffprobe has no such option; its stdin is /dev/null
            assert "-max_pixels" not in argv  # it reads the first picture, whose size the limits check
    assert [argv[-2:] for argv, _ in tools.calls[2:]] == [
        ["-n", f"file:{layout.output('thumb.jpg')}"],  # never overwrites
        ["-n", f"file:{layout.output('preview.mp4')}"],
    ]


def test_the_limits_in_the_job_apply(tmp_path: Path) -> None:
    result, tools = run_job(make_job(tmp_path, limits={"video_max_seconds": 10}))
    assert codes(result) == [
        ("probe", "TOO_LONG", False),
        ("decode", "SKIPPED", False),
        ("derivatives", "SKIPPED", False),
    ]
    assert len(tools.calls) == 1


@pytest.mark.parametrize(
    "case", ["missing", "not json", "extra field", "other job", "too large", "directory", "link", "fifo"]
)
def test_a_job_file_that_is_not_a_valid_job_gives_job_invalid(tmp_path: Path, case: str) -> None:
    layout = make_job(tmp_path / "spool")
    valid = layout.job_file.read_text()
    envelope = json.loads(valid)
    job_file = layout.job_file
    if case == "missing":
        job_file.unlink()
    elif case == "not json":
        job_file.write_text("{")
    elif case == "extra field":
        job_file.write_text(json.dumps({**envelope, "command": "rm -rf /"}))
    elif case == "other job":
        job_file.write_text(json.dumps({**envelope, "job_id": str(uuid.uuid4())}))
    elif case == "too large":
        job_file.write_text(valid + " " * 65536)
    elif case == "directory":
        job_file.unlink()
        job_file.mkdir()
    elif case == "link":
        elsewhere = tmp_path / "elsewhere.json"
        elsewhere.write_text(valid)
        job_file.unlink()
        job_file.symlink_to(elsewhere)
    else:
        job_file.unlink()
        os.mkfifo(job_file)  # opening it must not wait for a writer
    result, tools = run_job(layout)
    assert result.code == "JOB_INVALID"
    assert result.steps == ()
    assert tools.calls == []


def test_a_job_directory_is_named_after_its_job_id(tmp_path: Path) -> None:
    job_id = uuid.uuid4()
    assert runner.job_id_of(tmp_path / str(job_id)) == job_id
    assert runner.job_id_of(tmp_path / str(job_id).upper()) is None
    assert runner.job_id_of(tmp_path / job_id.hex) is None
    assert runner.job_id_of(tmp_path / "jobs") is None
    with pytest.raises(ValueError, match="job id"):
        runner.process_job_dir(tmp_path / "not-a-job", execute=FakeTools())


@pytest.mark.parametrize("case", ["missing", "link", "directory", "input folder is a link"])
def test_the_input_must_be_a_regular_file_inside_in(tmp_path: Path, case: str) -> None:
    layout = make_job(tmp_path / "spool")
    source = layout.input("original")
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"media")
    source.unlink()
    if case == "link":
        source.symlink_to(outside)
    elif case == "directory":
        source.mkdir()
    elif case == "input folder is a link":
        other = tmp_path / "other"
        other.mkdir()
        (other / "original").write_bytes(b"media")
        shutil.rmtree(layout.input_dir)
        layout.input_dir.symlink_to(other)
    result, tools = run_job(layout)
    assert codes(result) == [
        ("probe", "INPUT_MISSING", False),
        ("decode", "SKIPPED", False),
        ("derivatives", "SKIPPED", False),
    ]
    assert tools.calls == []


@pytest.mark.parametrize(
    ("run", "code"),
    [
        (
            CompletedRun(1, b"", b"[mov,mp4,m4a,3gp,3g2,mj2 @ 0x55d0c0ffee00] moov atom not found\n"),
            "PROBE_FAILED",
        ),
        (CompletedRun(None, b"", b"", timed_out=True), "PROBE_TIMEOUT"),
        (CompletedRun(None, b"{", b"", stdout_overflow=True), "PROBE_OUTPUT_TOO_LARGE"),
        (CompletedRun(0, b"not json", b""), "PROBE_FAILED"),
        (CompletedRun(0, b"[1, 2]", b""), "PROBE_FAILED"),
    ],
)
def test_a_failed_probe_stops_the_job(tmp_path: Path, run: CompletedRun, code: str) -> None:
    result, tools = run_job(make_job(tmp_path), FakeTools(probe=run))
    assert codes(result) == [
        ("probe", code, False),
        ("decode", "SKIPPED", False),
        ("derivatives", "SKIPPED", False),
    ]
    assert len(tools.calls) == 1
    if run.returncode == 1:
        assert result.steps[0].report == {"error": "[mov,mp4,m4a,3gp,3g2,mj2] moov atom not found"}


def test_a_refused_file_reports_every_reason_and_stops_the_job(tmp_path: Path) -> None:
    clip = copy.deepcopy(CLIP)
    clip["streams"][0].update(codec_name="vp9", avg_frame_rate="120/1", r_frame_rate="120/1")
    result, tools = run_job(make_job(tmp_path), FakeTools(probe=clip))
    assert codes(result)[0] == ("probe", "CODEC_NOT_ALLOWED", False)
    assert result.steps[0].report["reasons"] == ["CODEC_NOT_ALLOWED", "FPS_TOO_HIGH"]
    assert [step.code for step in result.steps[1:]] == ["SKIPPED", "SKIPPED"]
    assert len(tools.calls) == 1


@pytest.mark.parametrize(
    ("run", "code"),
    [
        (
            CompletedRun(0, b"", b"[h264 @ 0x5581d2a0c0c0] Invalid NAL unit size (802 > 73).\n"),
            "DECODE_FAILED",
        ),
        (CompletedRun(1, b"", b""), "DECODE_FAILED"),
        (CompletedRun(None, b"", b"", timed_out=True), "DECODE_TIMEOUT"),
        (CompletedRun(0, progress(360, 12.0), b"\n  \n"), "OK"),
        (CompletedRun(0, b"", b""), "DECODE_FAILED"),  # no report of what was decoded
        (CompletedRun(0, progress(360, 12.0, end=False), b""), "DECODE_FAILED"),
    ],
)
def test_a_decode_passes_only_without_any_error(tmp_path: Path, run: CompletedRun, code: str) -> None:
    result, _ = run_job(make_job(tmp_path), FakeTools(decode=run))
    assert result.steps[1].code == code
    if code != "OK":
        assert result.steps[2].code == "SKIPPED"
    if run.stderr.startswith(b"[h264"):
        assert result.steps[1].report == {"error": "[h264] Invalid NAL unit size (802 > 73)."}


@pytest.mark.parametrize(
    ("decoded", "limits", "code"),
    [
        (progress(360, 12.0), {}, "OK"),
        (progress(27_000, 900.0), {}, "TOO_LONG"),  # the headers said 12 s
        (progress(372, 12.4), {"video_max_seconds": 12}, "OK"),  # the last frame and audio padding
        (progress(378, 12.6), {"video_max_seconds": 12}, "TOO_LONG"),
        (progress(360, None), {}, "DURATION_UNKNOWN"),
        (progress(0, 12.0), {}, "DECODE_FAILED"),  # not a single frame
    ],
)
def test_what_the_decode_reveals_is_checked_against_the_limits(
    tmp_path: Path, decoded: bytes, limits: dict[str, int], code: str
) -> None:
    tools = FakeTools(decode=CompletedRun(0, decoded, b""))
    result, _ = run_job(make_job(tmp_path, limits=limits), tools)
    assert result.steps[1].code == code
    assert result.steps[1].report["reasons"] == ([] if code == "OK" else [code])
    if code != "OK":
        assert result.steps[2].code == "SKIPPED"
        assert len(tools.calls) == 2


def test_the_derivatives_of_a_clip_follow_its_decoded_duration(tmp_path: Path) -> None:
    # The headers claim 12 s; the file plays 1.2 s: the thumbnail is taken from the middle of what plays.
    decoded = CompletedRun(0, progress(36, 1.2), b"")
    result, tools = run_job(make_job(tmp_path), FakeTools(decode=decoded))
    assert codes(result)[2] == ("derivatives", "OK", True)
    thumbnail = tools.calls[2][0]
    assert thumbnail[thumbnail.index("-ss") + 1] == "0.600"


@pytest.mark.parametrize(
    ("demuxer", "frames", "code"),
    [
        ("png_pipe", 1, "OK"),
        ("png_pipe", 2, "MULTIPLE_IMAGES"),  # two PNG files glued together
        ("jpeg_pipe", 2, "OK"),  # a camera preview or an Ultra HDR gain map after the photo
        ("jpeg_pipe", 0, "DECODE_FAILED"),
    ],
)
def test_an_image_is_one_picture(tmp_path: Path, demuxer: str, frames: int, code: str) -> None:
    photo = copy.deepcopy(PHOTO)
    photo["streams"][0]["codec_name"] = "png" if demuxer == "png_pipe" else "mjpeg"
    decoded = CompletedRun(0, progress(frames, frames * 0.04), b"")
    tools = FakeTools(probe=photo, decode=decoded)
    result, _ = run_job(make_job(tmp_path, steps("IMAGE", demuxer)), tools)
    assert result.steps[1].code == code
    decode = tools.calls[1][0]
    assert decode[decode.index("-max_pixels") + 1] == str(IMAGE_BUDGET)
    if code == "OK":
        assert result.steps[2].code == "OK"
        assert "-ss" not in tools.calls[2][0]  # an image keeps no duration, decoded or not


def test_a_derivative_above_its_ceiling_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(derivatives, "MAX_OUTPUT_BYTES", {"thumb.jpg": 1000, "preview.mp4": 999})
    result, _ = run_job(make_job(tmp_path))
    step = result.steps[2]
    assert (step.code, step.ok, step.outputs) == ("DERIVATIVE_TOO_LARGE", False, ())
    assert step.report == {"output": "preview.mp4", "size": 1000}


def test_error_excerpts_are_one_short_line_of_printable_ascii() -> None:
    noisy = "\n\n[mov @ 0xdeadbeef] bad atom " + chr(0x202E) + "\x1b[31m" + "x" * 500 + "\nsecond line"
    excerpt = limits.stderr_excerpt(noisy.encode())
    assert excerpt.startswith("[mov] bad atom ????[31mxxx")
    assert len(excerpt) == 200
    assert all(" " <= character <= "~" for character in excerpt)
    assert limits.stderr_excerpt(b"") == ""
    assert limits.stderr_excerpt(b"\n \n") == ""


def _link_to(destination: Path) -> Writer:
    def write(target: Path) -> CompletedRun:
        target.symlink_to(destination)
        return OK

    return write


def _hard_link_to(destination: Path) -> Writer:
    def write(target: Path) -> CompletedRun:
        os.link(destination, target)
        return OK

    return write


def _nothing(target: Path) -> CompletedRun:
    return OK


@pytest.mark.parametrize(
    "case",
    [
        "output exists",
        "output is a link",
        "output folder is a link",
        "output folder missing",
        "tool leaves a link",
        "tool leaves a hard link",
        "tool writes nothing",
        "tool writes an empty file",
    ],
)
def test_outputs_are_new_regular_files_or_nothing_is_reported(tmp_path: Path, case: str) -> None:
    layout = make_job(tmp_path / "spool")
    secret = tmp_path / "secret"
    secret.write_bytes(b"not for the library")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    thumb = layout.output("thumb.jpg")
    writers: dict[str, Writer] = {}
    if case == "output exists":
        thumb.write_bytes(b"left over")
    elif case == "output is a link":
        thumb.symlink_to(secret)
    elif case == "output folder is a link":
        layout.output_dir.rmdir()
        layout.output_dir.symlink_to(elsewhere)
    elif case == "output folder missing":
        layout.output_dir.rmdir()
    elif case == "tool leaves a link":
        writers["thumb.jpg"] = _link_to(secret)
    elif case == "tool leaves a hard link":
        writers["thumb.jpg"] = _hard_link_to(secret)
    elif case == "tool writes nothing":
        writers["thumb.jpg"] = _nothing
    else:
        writers["thumb.jpg"] = writes(b"")
    result, tools = run_job(layout, FakeTools(writers=writers))
    derivatives = result.steps[2]
    assert (derivatives.code, derivatives.ok, derivatives.outputs) == ("OUTPUT_INVALID", False, ())
    if case.startswith("output"):
        assert len(tools.calls) == 2  # the tool never ran
    assert list(elsewhere.iterdir()) == []
    assert secret.read_bytes() == b"not for the library"


@pytest.mark.parametrize(
    ("run", "code"),
    [
        (CompletedRun(1, b"", b"[libx264 @ 0x1] broken\n"), "DERIVATIVE_FAILED"),
        (CompletedRun(None, b"", b"", True), "DERIVATIVE_TIMEOUT"),
    ],
)
def test_a_failed_derivative_reports_no_output(tmp_path: Path, run: CompletedRun, code: str) -> None:
    result, _ = run_job(make_job(tmp_path), FakeTools(writers={"preview.mp4": lambda target: run}))
    derivatives = result.steps[2]
    assert (derivatives.code, derivatives.outputs) == (code, ())  # the thumbnail made before is not reported
    assert derivatives.report["output"] == "preview.mp4"


def test_an_image_gets_a_thumbnail_only(tmp_path: Path) -> None:
    image_steps = [steps("IMAGE", "png_pipe")[0], steps("IMAGE", "png_pipe")[2]]
    result, tools = run_job(make_job(tmp_path, image_steps), FakeTools(probe=PHOTO))
    assert codes(result) == [("probe", "OK", True), ("derivatives", "OK", True)]
    assert [o.name for o in result.steps[1].outputs] == ["thumb.jpg"]
    thumbnail = tools.calls[1][0]
    assert "-ss" not in thumbnail
    assert "-enable_drefs" not in thumbnail
    assert thumbnail[thumbnail.index("-f") + 1] == "png_pipe"


def test_audio_has_no_derivatives(tmp_path: Path) -> None:
    audio_steps = [steps("AUDIO", "mp3")[0], steps("AUDIO", "mp3")[2]]
    result, tools = run_job(make_job(tmp_path, audio_steps), FakeTools(probe=SONG))
    assert codes(result) == [("probe", "OK", True), ("derivatives", "OK", True)]
    assert result.steps[1].outputs == ()
    assert len(tools.calls) == 1


# Derivative commands -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("size", "thumbnail", "preview"),
    [
        ((1920, 1080), (640, 360), (854, 480)),
        ((1080, 1920), (360, 640), (480, 854)),
        ((3840, 2160), (640, 360), (854, 480)),
        ((1279, 719), (640, 360), (854, 480)),
        ((320, 240), (320, 240), (320, 240)),  # never upscaled
        ((2, 2), (2, 2), (2, 2)),
    ],
)
def test_derivative_sizes(
    size: tuple[int, int], thumbnail: tuple[int, int], preview: tuple[int, int]
) -> None:
    assert thumbnail_size(*size) == thumbnail
    assert preview_size(*size) == preview


def _report(duration: str | None = "12.0", rotation: int | None = None) -> ProbeReport:
    clip = copy.deepcopy(CLIP)
    clip["format"]["duration"] = duration
    for stream in clip["streams"]:
        stream["duration"] = duration
    if rotation is not None:
        clip["streams"][0]["side_data_list"] = [{"rotation": rotation}]
    return parse_probe(clip, "VIDEO")


def test_derivative_commands_follow_the_display_orientation_and_strip_metadata() -> None:
    source, target = Path("/spool/jobs/j/in/original"), Path("/spool/jobs/j/out/thumb.jpg")
    portrait = _report(rotation=90)
    thumbnail = thumbnail_argv(source, target, "mov", portrait, VIDEO_BUDGET)
    assert thumbnail[thumbnail.index("-vf") + 1] == "scale=360:640:flags=bicubic,setsar=1"
    assert thumbnail[thumbnail.index("-ss") + 1] == "1.000"
    assert thumbnail.index("-ss") < thumbnail.index("-i")
    assert thumbnail[thumbnail.index("-frames:v") + 1] == "1"
    assert thumbnail[thumbnail.index("-map") + 1] == "0:V:0"  # never cover art
    preview = preview_argv(source, target.with_name("preview.mp4"), "mov", portrait, VIDEO_BUDGET)
    assert preview[preview.index("-vf") + 1] == "scale=480:854:flags=bicubic,setsar=1,format=yuv420p"
    for option, value in (
        ("-t", "30"),
        ("-fpsmax", "30"),
        ("-c:v", "libx264"),
        ("-movflags", "+faststart"),
        # Whatever the picture, the preview stays far below its ceiling.
        ("-maxrate", "4M"),
        ("-bufsize", "8M"),
        ("-fs", str(48 * 1024 * 1024)),
    ):
        assert preview[preview.index(option) + 1] == value
    assert int(preview[preview.index("-fs") + 1]) < derivatives.MAX_OUTPUT_BYTES["preview.mp4"]
    assert "0:a:0?" in preview
    for argv in (thumbnail, preview):
        assert {"-sn", "-dn"} <= set(argv)
        assert argv[argv.index("-map_metadata") + 1] == "-1"
        assert argv[argv.index("-map_chapters") + 1] == "-1"
        assert argv[-2] == "-n"
        assert argv.index("-max_pixels") < argv.index("-i")
        assert argv[argv.index("-max_pixels") + 1] == str(VIDEO_BUDGET)
    short = thumbnail_argv(source, target, "mov", _report(duration="1.2"), VIDEO_BUDGET)
    assert short[short.index("-ss") + 1] == "0.600"


def test_the_pixel_budget_lets_every_accepted_picture_through_in_either_orientation() -> None:
    limits = SandboxLimits()
    assert commands.max_pixels("VIDEO", limits) == VIDEO_BUDGET
    assert commands.max_pixels("IMAGE", limits) == commands.max_pixels("AUDIO", limits) == IMAGE_BUDGET

    def checked(width: int, height: int) -> int:  # what libavcodec compares with the budget
        return -(-width // commands.DECODER_ALIGNMENT) * commands.DECODER_ALIGNMENT * height

    for width, height in ((3840, 2160), (2160, 3840), (3839, 2159), (2159, 3839)):
        assert checked(width, height) <= VIDEO_BUDGET
    for width, height in ((8192, 4882), (4883, 8191), (6325, 6324), (8191, 4883)):
        assert width * height <= limits.image_max_pixels
        assert checked(width, height) <= IMAGE_BUDGET
    small = SandboxLimits(video_max_long_side=320, video_max_short_side=240)
    assert checked(240, 320) <= commands.max_pixels("VIDEO", small) < 640 * 480
    # What a hostile file hides beyond the first picture does not fit.
    assert VIDEO_BUDGET < 7680 * 4320  # an H.264 stream that switches to 8K mid-way
    assert IMAGE_BUDGET < 12000 * 8000  # a second, larger PNG glued to the first


def test_derivatives_need_the_display_size() -> None:
    clip = copy.deepcopy(CLIP)
    clip["streams"][0]["width"] = None
    report = parse_probe(clip, "VIDEO")
    with pytest.raises(ValueError, match="display size"):
        thumbnail_argv(Path("/in"), Path("/out"), "mov", report, VIDEO_BUDGET)


# Spool handling ------------------------------------------------------------------------------------------


def _result(layout: JobLayout, *step_results: StepResult) -> JobResult:
    job_id = runner.job_id_of(layout.directory)
    assert job_id is not None
    return JobResult(version=1, job_id=job_id, code="OK", steps=step_results)


def test_results_are_written_atomically_without_access_for_others(tmp_path: Path) -> None:
    layout = make_job(tmp_path)
    result = _result(layout, StepResult(op="decode", ok=True, code="OK"))
    victim = tmp_path / "victim"
    victim.write_text("keep")
    layout.result_file.symlink_to(victim)  # a planted link is replaced, never followed
    runner.write_result(layout, result)
    assert JobResult.model_validate_json(layout.result_file.read_bytes()) == result
    assert not layout.result_file.is_symlink()
    assert victim.read_text() == "keep"
    assert stat.S_IMODE(layout.result_file.stat().st_mode) & 0o007 == 0
    assert sorted(p.name for p in layout.directory.iterdir()) == ["in", "job.json", "out", "result.json"]


def test_an_oversized_result_keeps_its_codes_and_drops_its_reports(tmp_path: Path) -> None:
    layout = make_job(tmp_path)
    big = StepResult(op="probe", ok=True, code="OK", report={"note": "x" * (300 * 1024)})
    runner.write_result(layout, _result(layout, big))
    written = JobResult.model_validate_json(layout.result_file.read_bytes())
    assert (written.steps[0].code, written.steps[0].report) == ("OK", {})
    assert layout.result_file.stat().st_size <= MAX_RESULT_FILE_BYTES


def test_a_job_is_claimed_once(tmp_path: Path) -> None:
    layout = make_job(tmp_path)
    assert runner.claim(layout) is True
    assert runner.claim(layout) is False
    assert layout.claim_file.read_text().split()[0] == str(os.getpid())


def test_pending_jobs_are_unclaimed_job_directories_oldest_first(tmp_path: Path) -> None:
    spool = tmp_path / "spool"
    newer, older = make_job(spool), make_job(spool)
    runner.claim(make_job(spool))
    make_job(spool).result_file.write_text("{}")
    JobLayout.of(spool, uuid.uuid4()).directory.mkdir()  # no job file
    (spool / "jobs" / "not-a-job").mkdir()
    upper = spool / "jobs" / str(uuid.uuid4()).upper()
    upper.mkdir()
    (upper / "job.json").write_text("{}")
    elsewhere = make_job(tmp_path / "elsewhere")
    (spool / "jobs" / str(uuid.uuid4())).symlink_to(elsewhere.directory)
    linked = make_job(spool)
    linked.job_file.unlink()
    linked.job_file.symlink_to(elsewhere.job_file)
    os.utime(older.directory, (1_000, 1_000))
    os.utime(newer.directory, (2_000, 2_000))
    assert runner.pending_jobs(spool) == [older, newer]
    assert runner.pending_jobs(tmp_path / "nowhere") == []
    linked_spool = tmp_path / "linked-spool"
    linked_spool.mkdir()
    (linked_spool / "jobs").symlink_to(spool / "jobs")
    assert runner.pending_jobs(linked_spool) == []


def test_run_once_claims_runs_and_answers_one_job(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    layout = make_job(tmp_path)
    job_id = runner.run_once(tmp_path, executor=without_ticks(FakeTools()), tool_versions={"ffmpeg": "9.1"})
    assert job_id == runner.job_id_of(layout.directory)
    assert layout.claim_file.exists()
    result = JobResult.model_validate_json(layout.result_file.read_bytes())
    assert (result.code, result.tool_versions) == ("OK", {"ffmpeg": "9.1"})
    assert runner.run_once(tmp_path, executor=without_ticks(FakeTools()), tool_versions={}) is None
    done = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert (done["event"], done["job_id"], done["code"]) == ("sandbox.job_done", str(job_id), "OK")
    assert done["steps"] == ["probe:OK", "decode:OK", "derivatives:OK"]


def test_an_invalid_or_failing_job_still_gets_a_result(tmp_path: Path) -> None:
    invalid = make_job(tmp_path)
    invalid.job_file.write_text("[]")
    runner.run_once(tmp_path, executor=without_ticks(FakeTools()), tool_versions={})
    assert JobResult.model_validate_json(invalid.result_file.read_bytes()).code == "JOB_INVALID"

    failing = make_job(tmp_path)

    def broken(argv: Sequence[str], limits: ProcessLimits) -> CompletedRun:
        raise OSError("the tool vanished")

    runner.run_once(tmp_path, executor=without_ticks(broken), tool_versions={})
    result = JobResult.model_validate_json(failing.result_file.read_bytes())
    assert (result.code, result.steps) == ("SANDBOX_ERROR", ())


# Jobs the dispatcher abandons, and a spool that changes underneath ------------------------------------------
#
# The dispatcher removes a job's directory whenever it stops waiting for the job: its own timeout, a lost
# lease, a restart (``wipe_stale`` at start). Before review M1 the sandbox went on with such a job until its
# step's limit (up to 45 minutes for a decode) while its heartbeat stayed fresh, so every upload claimed
# meanwhile timed out waiting for a claim; and writing the result then raised and stopped the runner.


def _last_event(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    event: dict[str, Any] = json.loads(capsys.readouterr().out.splitlines()[-1])
    return event


def _removing(layout: JobLayout, tools: FakeTools, *, tick: bool) -> runner.Executor:
    """Tools that remove ``layout``'s job directory during their first call (the probe), as the dispatcher
    does when it stops waiting; with ``tick``, the tool then ticks as ``run_process`` does every second."""

    def executor(check: Callable[[], None]) -> Execute:
        def execute(argv: Sequence[str], limits: ProcessLimits) -> CompletedRun:
            run = tools(argv, limits)
            if len(tools.calls) == 1:
                shutil.rmtree(layout.directory)
                if tick:
                    check()
            return run

        return execute

    return executor


@pytest.mark.parametrize("tick", [True, False], ids=["while-a-tool-runs", "between-steps"])
def test_a_job_removed_by_the_dispatcher_is_dropped_without_a_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], tick: bool
) -> None:
    layout = make_job(tmp_path)
    tools = FakeTools()
    job_id = runner.run_once(tmp_path, executor=_removing(layout, tools, tick=tick), tool_versions={})
    assert job_id == runner.job_id_of(layout.directory)
    assert [Path(argv[0]).name for argv, _ in tools.calls] == ["ffprobe"]  # no decode, no derivatives
    assert not layout.directory.exists()
    event = _last_event(capsys)
    assert (event["event"], event["job_id"]) == ("sandbox.job_abandoned", str(job_id))


def test_the_sandbox_takes_the_next_job_after_dropping_one(tmp_path: Path) -> None:
    abandoned, waiting = make_job(tmp_path), make_job(tmp_path)
    os.utime(abandoned.directory, (1_000, 1_000))
    os.utime(waiting.directory, (2_000, 2_000))
    runner.run_once(tmp_path, executor=_removing(abandoned, FakeTools(), tick=True), tool_versions={})
    assert runner.run_once(tmp_path, executor=without_ticks(FakeTools()), tool_versions={}) == (
        runner.job_id_of(waiting.directory)
    )
    assert JobResult.model_validate_json(waiting.result_file.read_bytes()).code == "OK"


def test_a_job_watch_sees_its_job_abandoned(tmp_path: Path) -> None:
    removed, emptied, replaced = make_job(tmp_path), make_job(tmp_path), make_job(tmp_path)
    with (
        runner.JobWatch(removed.directory) as gone,
        runner.JobWatch(emptied.directory) as empty,
        runner.JobWatch(replaced.directory) as other,
    ):
        for watch in (gone, empty, other):
            assert not watch.abandoned()
            watch.check()  # wanted: nothing raised
        shutil.rmtree(removed.directory)
        emptied.job_file.unlink()  # the dispatcher empties a directory before it removes it
        replaced.directory.rename(tmp_path / "moved")
        replaced.directory.mkdir()
        (replaced.directory / "job.json").write_text("{}")  # another directory under the same name
        for watch in (gone, empty, other):
            assert watch.abandoned()
            with pytest.raises(runner.JobAbandoned):
                watch.check()


def test_a_job_that_vanishes_right_after_its_claim_is_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    layout = make_job(tmp_path)
    claim = runner.claim

    def claim_then_vanish(job: JobLayout) -> bool:
        claimed = claim(job)
        shutil.rmtree(job.directory)
        return claimed

    monkeypatch.setattr(runner, "claim", claim_then_vanish)
    tools = FakeTools()
    job_id = runner.run_once(tmp_path, executor=without_ticks(tools), tool_versions={})
    assert job_id == runner.job_id_of(layout.directory)
    assert tools.calls == []
    assert _last_event(capsys)["event"] == "sandbox.job_abandoned"


def test_a_job_removed_after_it_was_listed_is_not_claimed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    layout = make_job(tmp_path)
    listed = runner.pending_jobs(tmp_path)
    shutil.rmtree(layout.directory)
    monkeypatch.setattr(runner, "pending_jobs", lambda spool: listed)
    tools = FakeTools()
    assert runner.run_once(tmp_path, executor=without_ticks(tools), tool_versions={}) is None
    assert tools.calls == []
    event = _last_event(capsys)
    assert (event["event"], event["error"]) == ("sandbox.claim_failed", "ENOENT")


def test_a_claim_whose_note_cannot_be_written_still_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = make_job(tmp_path)

    def full(descriptor: int, data: bytes) -> int:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(runner.os, "write", full)
    assert runner.claim(layout) is True
    monkeypatch.undo()
    assert layout.claim_file.exists()
    assert runner.claim(layout) is False


def test_a_result_that_cannot_be_written_is_logged_and_the_sandbox_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    layout = make_job(tmp_path)

    def full(job: JobLayout, result: JobResult) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(runner, "write_result", full)
    job_id = runner.run_once(tmp_path, executor=without_ticks(FakeTools()), tool_versions={})
    assert job_id == runner.job_id_of(layout.directory)
    event = _last_event(capsys)
    assert (event["event"], event["job_id"], event["error"]) == (
        "sandbox.result_not_written",
        str(job_id),
        "ENOSPC",
    )


class _VanishingEntry:
    """A directory entry whose directory is removed between the listing and its ``stat``."""

    def __init__(self, entry: os.DirEntry[str]) -> None:
        self.path, self.name = entry.path, entry.name
        self._entry = entry

    def is_dir(self, *, follow_symlinks: bool = True) -> bool:
        return self._entry.is_dir(follow_symlinks=follow_symlinks)

    def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
        raise FileNotFoundError(errno.ENOENT, "No such file or directory", self.path)


def test_pending_jobs_skip_entries_removed_while_they_are_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept, vanishing = make_job(tmp_path), make_job(tmp_path)
    scandir = os.scandir

    def racing_scandir(path: Path) -> list[Any]:
        with scandir(path) as entries:
            return [_VanishingEntry(e) if e.name == vanishing.directory.name else e for e in entries]

    monkeypatch.setattr(runner.os, "scandir", racing_scandir)
    assert runner.pending_jobs(tmp_path) == [kept]

    def unreadable(path: Path) -> list[Any]:
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(runner.os, "scandir", unreadable)
    assert runner.pending_jobs(tmp_path) == []


def _versions(argv: Sequence[str], limits: ProcessLimits) -> CompletedRun:
    assert limits == VERSION_LIMITS
    assert list(argv[1:]) == ["-hide_banner", "-version"]
    name = Path(argv[0]).name
    return CompletedRun(
        0, f"{name} version 9.1 Copyright (c) 2000-2026 the FFmpeg developers\n".encode(), b""
    )


def test_tool_versions_come_from_the_binaries() -> None:
    assert runner.detect_tool_versions(_versions) == {"ffmpeg": "9.1", "ffprobe": "9.1"}


@pytest.mark.parametrize(
    "run",
    [
        CompletedRun(1, b"ffmpeg version 9.1\n", b""),
        CompletedRun(0, b"", b""),
        CompletedRun(0, b"something else\n", b""),
        CompletedRun(0, b"ffmpeg version 9.1<b>\n", b""),
    ],
)
def test_a_tool_without_a_version_stops_the_sandbox(run: CompletedRun) -> None:
    with pytest.raises(RuntimeError, match="version"):
        runner.detect_tool_versions(lambda argv, limits: run)


def test_the_heartbeat_is_touched_at_most_every_few_seconds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: clock.now))
    path = tmp_path / "heartbeat"
    beat = runner._Heartbeat(str(path))
    beat()
    assert path.exists()
    path.unlink()
    clock.now += 1
    beat()
    assert not path.exists()
    clock.now += runner.HEARTBEAT_INTERVAL_SECONDS
    beat()
    assert path.exists()
    runner._Heartbeat(None)()  # no heartbeat file configured


def _main_until_idle(spool: Path, monkeypatch: pytest.MonkeyPatch, tools: Execute) -> tuple[int, set[int]]:
    """Run ``runner.main`` with ``tools`` in place of the real ones until it first has nothing to do (its
    first sleep stops it, as SIGTERM would). Every tool ticks once. Returns main's umask and the signals it
    handles."""
    handlers: dict[int, Any] = {}

    def fake_run_process(
        argv: Sequence[str], limits: ProcessLimits, *, on_tick: Callable[[], None] | None = None
    ) -> CompletedRun:
        assert on_tick is not None
        run = _versions(argv, limits) if argv[-1] == "-version" else tools(argv, limits)
        on_tick()
        return run

    def stop_instead_of_sleeping(seconds: float) -> None:
        handlers[signal.SIGTERM](signal.SIGTERM, None)

    monkeypatch.setenv("MEDIA_SPOOL_DIR", str(spool))
    monkeypatch.setenv("SANDBOX_HEARTBEAT_FILE", str(spool / "heartbeat"))
    monkeypatch.setattr(runner, "run_process", fake_run_process)
    monkeypatch.setattr(
        runner, "time", SimpleNamespace(monotonic=time.monotonic, sleep=stop_instead_of_sleeping)
    )
    monkeypatch.setattr(
        runner,
        "signal",
        SimpleNamespace(signal=handlers.__setitem__, SIGTERM=signal.SIGTERM, SIGINT=signal.SIGINT),
    )
    previous = os.umask(0o022)
    try:
        assert runner.main() == 0
        umask = os.umask(previous)
    finally:
        os.umask(previous)
    return umask, set(handlers)


def test_main_answers_jobs_until_it_is_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    layout = make_job(tmp_path)
    umask, handled = _main_until_idle(tmp_path, monkeypatch, FakeTools())
    assert umask == 0o007
    assert handled == {signal.SIGTERM, signal.SIGINT}
    assert JobResult.model_validate_json(layout.result_file.read_bytes()).code == "OK"
    assert (tmp_path / "heartbeat").exists()
    events = [json.loads(line)["event"] for line in capsys.readouterr().out.splitlines()]
    assert events == ["sandbox.started", "sandbox.job_done", "sandbox.stopped"]


def test_main_stops_the_tool_of_an_abandoned_job_and_answers_the_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    abandoned, waiting = make_job(tmp_path), make_job(tmp_path)
    os.utime(abandoned.directory, (1_000, 1_000))
    os.utime(waiting.directory, (2_000, 2_000))
    tools = FakeTools()

    def dispatcher_gives_up(argv: Sequence[str], limits: ProcessLimits) -> CompletedRun:
        run = tools(argv, limits)
        if any(str(abandoned.directory) in arg for arg in argv):
            shutil.rmtree(abandoned.directory, ignore_errors=True)  # the tool then ticks
        return run

    _main_until_idle(tmp_path, monkeypatch, dispatcher_gives_up)
    probes_of_the_abandoned_job = [
        argv for argv, _ in tools.calls if any(str(abandoned.directory) in arg for arg in argv)
    ]
    assert len(probes_of_the_abandoned_job) == 1
    assert JobResult.model_validate_json(waiting.result_file.read_bytes()).code == "OK"
    events = [json.loads(line)["event"] for line in capsys.readouterr().out.splitlines()]
    assert events == ["sandbox.started", "sandbox.job_abandoned", "sandbox.job_done", "sandbox.stopped"]


# run_process with real processes -------------------------------------------------------------------------

QUICK = ProcessLimits(timeout_s=20, cpu_seconds=20)


def python(code: str, *arguments: str) -> list[str]:
    return [sys.executable, "-I", "-c", code, *arguments]


def _gone(pid: int, wait_s: float = 5.0) -> bool:
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            return True
        if state in ("Z", "X"):  # killed, waiting for its new parent to reap it
            return True
        time.sleep(0.05)
    return False


@pytest.mark.parametrize("argv", [[], ["python3", "-c", "pass"], ["./ffmpeg"]])
def test_the_executable_must_be_an_absolute_path(argv: list[str]) -> None:
    with pytest.raises(ValueError, match="absolute"):
        run_process(argv, QUICK)


def test_arguments_reach_the_tool_verbatim_without_a_shell() -> None:
    run = run_process(python("import sys; print(sys.argv[1:])", "a; touch x", "$(id)", "*"), QUICK)
    assert run.succeeded
    assert run.stdout.decode().strip() == "['a; touch x', '$(id)', '*']"


REPORT = """
import json, os, resource
names = ["RLIMIT_CORE", "RLIMIT_CPU", "RLIMIT_AS", "RLIMIT_FSIZE", "RLIMIT_NPROC", "RLIMIT_NOFILE"]
with open("/proc/self/environ", "rb") as environ:
    initial_environment = environ.read().decode()
print(json.dumps({
    "limits": {name: list(resource.getrlimit(getattr(resource, name))) for name in names},
    "environ": initial_environment,
    "stdin_is_devnull": os.path.samestat(os.fstat(0), os.stat("/dev/null")),
    "cwd": os.getcwd(),
    "own_session": os.getsid(0) == os.getpid() == os.getpgid(0),
    "fds": sorted(int(fd) for fd in os.listdir("/proc/self/fd")),
}))
"""


def test_the_tool_gets_limits_an_empty_environment_and_no_input() -> None:
    limits = ProcessLimits(
        timeout_s=20,
        cpu_seconds=17,
        address_space_bytes=3 * GIB,
        file_size_bytes=5 * MIB,
        max_processes=48,
        max_open_files=200,
    )
    run = run_process(python(REPORT), limits)
    assert run.succeeded, run.stderr
    child = json.loads(run.stdout)

    def lowered(name: str, soft: int, hard: int | None = None) -> list[int]:
        _, ceiling = resource.getrlimit(getattr(resource, name))
        if ceiling == resource.RLIM_INFINITY:
            ceiling = sys.maxsize
        return [min(soft, ceiling), min(soft if hard is None else hard, ceiling)]

    assert child["limits"] == {
        "RLIMIT_CORE": lowered("RLIMIT_CORE", 0),
        "RLIMIT_CPU": lowered("RLIMIT_CPU", 17, 22),
        "RLIMIT_AS": lowered("RLIMIT_AS", 3 * GIB),
        "RLIMIT_FSIZE": lowered("RLIMIT_FSIZE", 5 * MIB),
        "RLIMIT_NPROC": lowered("RLIMIT_NPROC", 48),
        "RLIMIT_NOFILE": lowered("RLIMIT_NOFILE", 200),
    }
    assert child["environ"] == ""
    assert child["stdin_is_devnull"] is True
    assert child["cwd"] == "/"
    assert child["own_session"] is True
    assert set(child["fds"]) <= {0, 1, 2, 3}  # 3 is the listing itself; nothing is inherited


def test_a_program_of_the_sandbox_itself_gets_only_the_variables_it_is_given() -> None:
    limits = ProcessLimits(timeout_s=20, cpu_seconds=17, env={"PYTHONPATH": "/app"})
    run = run_process(python(REPORT), limits)
    assert run.succeeded, run.stderr
    assert json.loads(run.stdout)["environ"] == "PYTHONPATH=/app\x00"


SPAWN_AND_HANG = """
import subprocess, sys, time
grandchild = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)"])
print(grandchild.pid, flush=True)
time.sleep(60)
"""


def test_a_timeout_kills_the_tool_and_everything_it_started() -> None:
    started = time.monotonic()
    run = run_process(
        python(SPAWN_AND_HANG), ProcessLimits(timeout_s=2, cpu_seconds=20, max_processes=100_000)
    )
    assert time.monotonic() - started < 10
    assert (run.timed_out, run.returncode, run.succeeded) == (True, None, False)
    assert _gone(int(run.stdout.split()[0]))


def test_stdout_beyond_its_limit_stops_the_tool() -> None:
    limits = ProcessLimits(timeout_s=20, cpu_seconds=20, max_stdout_bytes=64 * 1024)
    code = "import sys, time\nsys.stdout.write('x' * 1_000_000)\nsys.stdout.flush()\ntime.sleep(60)"
    started = time.monotonic()
    run = run_process(python(code), limits)
    assert time.monotonic() - started < 10
    assert (run.stdout_overflow, run.timed_out, run.returncode) == (True, False, None)
    assert len(run.stdout) <= 64 * 1024


def test_only_the_tail_of_stderr_is_kept() -> None:
    limits = ProcessLimits(timeout_s=20, cpu_seconds=20, max_stderr_bytes=1024)
    run = run_process(python("import sys\nsys.stderr.write('a' * 100_000 + 'THE END')\nsys.exit(3)"), limits)
    assert (run.returncode, run.succeeded) == (3, False)
    assert len(run.stderr) == 1024
    assert run.stderr.endswith(b"THE END")


def test_the_cpu_limit_stops_a_busy_tool() -> None:
    run = run_process(python("while True:\n    pass"), ProcessLimits(timeout_s=30, cpu_seconds=1))
    assert run.returncode == -signal.SIGXCPU


def test_the_file_size_limit_stops_a_growing_file(tmp_path: Path) -> None:
    code = (
        "import errno, sys\n"
        "try:\n"
        "    with open(sys.argv[1], 'wb') as f:\n"
        "        f.write(b'x' * 2_000_000)\n"
        "except OSError as e:\n"
        "    print(errno.errorcode[e.errno])\n"
        "    sys.exit(5)\n"
    )
    run = run_process(python(code, str(tmp_path / "big")), ProcessLimits(20, 20, file_size_bytes=1_000_000))
    assert (run.returncode, run.stdout.strip()) == (5, b"EFBIG")
    assert (tmp_path / "big").stat().st_size <= 1_000_000


def test_the_address_space_limit_refuses_large_allocations() -> None:
    code = "import sys\ntry:\n    bytearray(1024 ** 3)\nexcept MemoryError:\n    sys.exit(7)"
    run = run_process(python(code), ProcessLimits(20, 20, address_space_bytes=512 * MIB))
    assert run.returncode == 7


def test_on_tick_runs_while_the_tool_runs() -> None:
    ticks: list[float] = []
    run = run_process(python("import time; time.sleep(1.5)"), QUICK, on_tick=lambda: ticks.append(1.0))
    assert run.succeeded
    assert ticks


SPAWN_RECORD_AND_HANG = """
import os, subprocess, sys, time
grandchild = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)"])
with open(sys.argv[1] + ".tmp", "w") as record:
    record.write(f"{os.getpid()} {grandchild.pid}")
os.replace(sys.argv[1] + ".tmp", sys.argv[1])
time.sleep(60)
"""


def test_a_raising_tick_stops_the_tool_and_everything_it_started(tmp_path: Path) -> None:
    """How the tool of an abandoned job stops: the job's check raises in the tick, and ``run_process`` kills
    the tool's process group on the way out, within about a second instead of at the step's limit."""
    record = tmp_path / "pids"

    def tick() -> None:
        if record.exists():
            raise runner.JobAbandoned()

    limits = ProcessLimits(timeout_s=60, cpu_seconds=60, max_processes=100_000)
    started = time.monotonic()
    with pytest.raises(runner.JobAbandoned):
        run_process(python(SPAWN_RECORD_AND_HANG, str(record)), limits, on_tick=tick)
    assert time.monotonic() - started < 10
    child, grandchild = (int(pid) for pid in record.read_text().split())
    assert _gone(child)
    assert _gone(grandchild)


def test_decode_limits_follow_the_timeout() -> None:
    assert decode_limits(300) == ProcessLimits(timeout_s=300, cpu_seconds=660)


def _decode_step(timeout_s: int) -> DecodeStep:
    return DecodeStep(op="decode", input="original", demuxer="mov", kind="VIDEO", timeout_s=timeout_s)


@pytest.mark.parametrize(
    ("duration", "cap", "expected"),
    [
        (12.0, 1800, 60),  # the floor: a short clip still gets a minute
        (100.0, 1800, 300),  # three times the duration
        (100.4, 1800, 302),  # rounded up
        (600.0, 1800, 1800),  # the longest video: exactly the cap
        (900.0, 2700, 2700),  # the longest audio: exactly its cap
        (700.0, 1800, 1800),  # never above the job's cap, whatever the file claims
        (12.0, 30, 30),  # nor above a cap below the floor
    ],
)
def test_a_decode_gets_three_times_the_probed_duration_within_the_cap(
    duration: float, cap: int, expected: int
) -> None:
    report = parse_probe(copy.deepcopy(CLIP), "VIDEO").model_copy(update={"duration_s": duration})
    assert runner.decode_timeout(_decode_step(cap), report) == expected


def test_a_decode_without_a_probed_duration_gets_the_cap() -> None:
    photo = parse_probe(copy.deepcopy(PHOTO), "IMAGE")
    assert photo.duration_s is None
    assert runner.decode_timeout(_decode_step(60), photo) == 60
    assert runner.decode_timeout(_decode_step(300), None) == 300  # no probe of this input


def test_the_decode_of_a_long_song_is_limited_by_its_duration(tmp_path: Path) -> None:
    song_steps = steps("AUDIO", "mp3")[:2]
    song_steps[1]["timeout_s"] = 2700
    _, tools = run_job(make_job(tmp_path, song_steps), FakeTools(probe=SONG))
    assert [limits for _, limits in tools.calls] == [PROBE_LIMITS, decode_limits(540)]  # 3 x 180 s


def test_a_decode_without_an_earlier_probe_gets_the_cap(tmp_path: Path) -> None:
    decode_only = [steps()[1]]
    result, tools = run_job(make_job(tmp_path, decode_only))
    assert codes(result) == [("decode", "OK", True)]
    assert [limits for _, limits in tools.calls] == [decode_limits(300)]

"""Watermarked 720p client previews in the sandbox (docs/phase-4/DESIGN.md section 5.11), with a fake in
place of FFmpeg: the size of each profile, the watermark texts (only ever in files the sandbox writes), the
encoding, the job shape, and what the step checks of its source and of its own output.

The argv and the filtergraph of a preview are made of fixed tokens, numbers and paths this package chose; the
video code reaches FFmpeg only through a text file (ADR-014). ``tests/integration/test_sandbox_container.py``
renders a real preview in the real container."""

from __future__ import annotations

import json
import random
import re
import string
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from app.media_sandbox import commands, preview, runner
from app.media_sandbox.limits import CompletedRun, ProcessLimits
from app.media_sandbox.protocol import (
    PREVIEW_SIZES,
    JobEnvelope,
    JobLayout,
    JobResult,
    PreviewStep,
    SandboxLimits,
)
from pydantic import ValidationError

SEED = 20261221
CASES = 500
JOB = "0d9b1f43-8f6e-4a43-9d38-6a3bb2a6c004"
PATHS = preview.PreviewPaths(
    source=Path(f"/spool/jobs/{JOB}/in/version.mp4"),
    output=Path(f"/spool/jobs/{JOB}/out/client-preview.mp4"),
    scratch=Path("/scratch/preview-k2j4x9"),
    font=Path("/app/app/media_sandbox/fonts/NotoSans-Bold.ttf"),
)
LABEL = "PNW-2026-0001-V01"
# Every token of a preview argv that is not a number, a path of PATHS or the -max_pixels budget.
FIXED_TOKENS = frozenset(
    {
        commands.FFMPEG,
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-v",
        "error",
        "-max_alloc",
        "-filter_threads",
        "-filter_complex_threads",
        "-threads",
        "-protocol_whitelist",
        "file",
        "-f",
        "mov",
        "-enable_drefs",
        "-use_absolute_path",
        "-max_pixels",
        "-i",
        "-/filter_complex",
        "-map",
        "[v]",
        "0:a:0?",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-profile:v",
        "high",
        "-b:v",
        "1500k",
        "-maxrate",
        "2000k",
        "-bufsize",
        "3000k",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ac",
        "-ar",
        "-sn",
        "-dn",
        "-map_metadata",
        "-map_chapters",
        "-1",
        "-movflags",
        "+faststart",
        "-fs",
        "mp4",
        "-n",
    }
)
NUMBER = re.compile(r"[0-9]+")
SAFE_GRAPH = re.compile(r"[A-Za-z0-9_.:/=,()@\-\[\]\n]+")


def step(profile: str = "landscape_1080p", label: str = LABEL, **extra: Any) -> PreviewStep:
    values = {"op": "preview", "input": "version.mp4", "demuxer": "mov", "profile": profile, "label": label}
    return PreviewStep.model_validate({**values, "timeout_s": 600, **extra})


def plan(profile: str = "landscape_1080p", label: str = LABEL) -> preview.PreviewPlan:
    return preview.build_preview(step(profile, label), PATHS, SandboxLimits())


def graph_of(built: preview.PreviewPlan) -> str:
    return built.files[preview.GRAPH_FILE]


# ------------------------------------------------------------------------------------------- sizes
@pytest.mark.parametrize(
    ("profile", "size"),
    [("landscape_1080p", (1280, 720)), ("vertical_1080p", (720, 1280)), ("square_1080", (720, 720))],
)
def test_each_profile_previews_at_its_size_with_a_short_side_of_720(
    profile: str, size: tuple[int, int]
) -> None:
    assert PREVIEW_SIZES[profile] == size
    width, height = size
    assert graph_of(plan(profile)).startswith(f"[0:V:0]scale={width}:{height}:flags=bicubic,setsar=1,")


def test_the_watermarks_are_sized_from_the_short_side_and_fit_the_width() -> None:
    # 720 / 6 and 720 / 30 in every profile: a vertical preview is not given a watermark wider than itself.
    for profile in PREVIEW_SIZES:
        assert preview.font_sizes(profile, LABEL) == (120, 24)
    # A label of 40 characters: the bottom line ("PREVIEW · " + 40) is made smaller to fit 720 px.
    center, bottom = preview.font_sizes("vertical_1080p", "A" * 40)
    assert center == 120
    assert bottom < 24
    assert bottom * 62 * (len(preview.label_text("A" * 40))) <= 720 * 90


# --------------------------------------------------------------------------------- watermark texts
def test_the_video_code_is_only_in_the_text_files_the_sandbox_writes() -> None:
    built = plan(label=LABEL)
    assert built.files[preview.CENTER_FILE] == "PREVIEW"
    assert built.files[preview.LABEL_FILE] == "PREVIEW \u00b7 " + LABEL
    assert all(LABEL not in token for token in built.argv)
    assert LABEL not in graph_of(built)
    graph = graph_of(built)
    assert f"textfile={PATHS.scratch / preview.CENTER_FILE}" in graph
    assert f"textfile={PATHS.scratch / preview.LABEL_FILE}" in graph
    assert graph.count("expansion=none") == 2


def test_the_watermarks_are_semi_transparent_in_the_centre_and_at_the_bottom() -> None:
    graph = graph_of(plan())
    center, bottom = graph.split("drawtext=")[1:]
    assert "fontsize=120" in center
    assert "fontcolor=white@0.35" in center
    assert "y=(h-text_h)/2" in center
    assert "fontsize=24" in bottom
    assert "fontcolor=white@0.6" in bottom
    assert "y=h-text_h-28" in bottom  # 4 % of 720 below the line
    assert graph.endswith("[v]\n")


@pytest.mark.parametrize(
    "label",
    [
        "A;B",
        "pnw-2026-0001-v01",
        "",
        "A" * 41,
        "A B",
        "A\nB",
        "A:B",
        "A'B",
        "A\\B",
        "A%{B}",
        "PNW\u00b7V01",
        "\u0410",  # a Cyrillic capital that looks like A
    ],
)
def test_a_label_that_is_not_upper_case_letters_digits_and_dashes_is_refused(label: str) -> None:
    with pytest.raises(ValidationError):
        step(label=label)


# -------------------------------------------------------------------------------------- encoding
def test_the_preview_is_h264_at_a_capped_bit_rate_with_aac_and_its_index_first() -> None:
    argv = list(plan().argv)
    pairs = {argv[i]: argv[i + 1] for i in range(len(argv) - 1)}
    assert pairs["-c:v"] == "libx264"
    assert (pairs["-b:v"], pairs["-maxrate"], pairs["-bufsize"]) == ("1500k", "2000k", "3000k")
    assert (pairs["-c:a"], pairs["-b:a"], pairs["-ac"], pairs["-ar"]) == ("aac", "128k", "2", "48000")
    assert pairs["-movflags"] == "+faststart"
    assert pairs["-fs"] == str(preview.OUTPUT_LIMIT_BYTES)
    assert pairs["-/filter_complex"] == str(PATHS.scratch / preview.GRAPH_FILE)
    assert argv[argv.index("-i") + 1] == f"file:{PATHS.source}"
    assert argv[-3:] == ["mp4", "-n", f"file:{PATHS.output}"]
    assert argv[argv.index("-map") : argv.index("-map") + 4] == ["-map", "[v]", "-map", "0:a:0?"]


def test_for_any_profile_and_label_the_argv_holds_only_fixed_tokens_numbers_and_its_paths() -> None:
    generator = random.Random(SEED)
    alphabet = string.ascii_uppercase + string.digits + "-"
    paths = {f"file:{PATHS.source}", f"file:{PATHS.output}", str(PATHS.scratch / preview.GRAPH_FILE)}
    for _ in range(CASES):
        profile = generator.choice(sorted(PREVIEW_SIZES))
        label = "".join(generator.choice(alphabet) for _ in range(generator.randint(1, 40)))
        built = plan(profile, label)
        for token in built.argv:
            assert token in FIXED_TOKENS or NUMBER.fullmatch(token) or token in paths, token
        graph = graph_of(built)
        assert SAFE_GRAPH.fullmatch(graph), graph
        # The label changes nothing but its text file: another label of its length gives the same commands.
        same_length = plan(profile, "0" * len(label))
        assert (built.argv, graph) == (same_length.argv, graph_of(same_length))
        assert built.files[preview.LABEL_FILE] == "PREVIEW \u00b7 " + label


# --------------------------------------------------------------------------------------- the job
def _envelope(steps: list[dict[str, Any]]) -> JobEnvelope:
    document = {"version": 1, "job_id": str(uuid.uuid4()), "steps": steps, "limits": {}}
    return JobEnvelope.model_validate_json(json.dumps(document))  # as the runner reads a job file


PROBE = {"op": "probe", "input": "version.mp4", "demuxer": "mov", "expected_kind": "VIDEO"}
PREVIEW = {
    "op": "preview",
    "input": "version.mp4",
    "demuxer": "mov",
    "profile": "vertical_1080p",
    "label": LABEL,
    "timeout_s": 600,
}


def test_a_preview_job_is_a_probe_of_the_version_then_the_preview() -> None:
    assert len(_envelope([PROBE, PREVIEW]).steps) == 2


@pytest.mark.parametrize(
    "steps",
    [
        [PREVIEW],
        [PREVIEW, PROBE],
        [{**PROBE, "input": "other.mp4"}, PREVIEW],
        [{**PROBE, "expected_kind": "AUDIO"}, PREVIEW],
        [PROBE, PREVIEW, {"op": "derivatives", "input": "version.mp4", "demuxer": "mov", "kind": "VIDEO"}],
        [PROBE, PREVIEW, PREVIEW],
    ],
)
def test_any_other_shape_of_a_preview_job_is_refused(steps: list[dict[str, Any]]) -> None:
    with pytest.raises(ValidationError):
        _envelope(steps)


# ------------------------------------------------------------------------------- in the runner
def _video(width: int, height: int, seconds: float, *, rotation: int = 0) -> dict[str, Any]:
    side_data = [{"side_data_type": "Display Matrix", "rotation": rotation}] if rotation else []
    return {
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "h264",
                "width": width,
                "height": height,
                "sample_aspect_ratio": "1:1",
                "avg_frame_rate": "30/1",
                "r_frame_rate": "30/1",
                "duration": str(seconds),
                "disposition": {"attached_pic": 0},
                "side_data_list": side_data,
            },
            {
                "index": 1,
                "codec_type": "audio",
                "codec_name": "aac",
                "channels": 2,
                "sample_rate": "48000",
                "duration": str(seconds),
                "disposition": {"attached_pic": 0},
            },
        ],
        "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": str(seconds), "nb_streams": 2},
    }


class FakeTools:
    """ffprobe answers the source's probe, then the preview's; FFmpeg writes the preview and records what the
    scratch directory held while it ran."""

    def __init__(
        self, source: dict[str, Any], output: dict[str, Any], ffmpeg: CompletedRun | None = None
    ) -> None:
        self.probes = [source, output]
        self.ffmpeg = ffmpeg
        self.calls: list[tuple[list[str], ProcessLimits]] = []
        self.scratch: dict[str, str] = {}

    def __call__(self, argv: Sequence[str], limits: ProcessLimits) -> CompletedRun:
        command = list(argv)
        self.calls.append((command, limits))
        if command[0] == commands.FFPROBE:
            return CompletedRun(0, json.dumps(self.probes.pop(0)).encode(), b"")
        graph = Path(command[command.index("-/filter_complex") + 1])
        self.scratch = {path.name: path.read_text(encoding="utf-8") for path in graph.parent.iterdir()}
        if self.ffmpeg is not None:
            return self.ffmpeg
        Path(command[-1].removeprefix("file:")).write_bytes(b"mp4!" * 100)
        return CompletedRun(0, b"", b"")


def make_preview_job(spool: Path, profile: str = "vertical_1080p") -> JobLayout:
    job_id = uuid.uuid4()
    layout = JobLayout.of(spool, job_id)
    layout.input_dir.mkdir(parents=True)
    layout.output_dir.mkdir()
    layout.input("version.mp4").write_bytes(b"media")
    envelope = {
        "version": 1,
        "job_id": str(job_id),
        "steps": [PROBE, {**PREVIEW, "profile": profile}],
        "limits": {},
    }
    layout.job_file.write_text(json.dumps(envelope))
    return layout


def run(layout: JobLayout, tools: FakeTools, scratch_root: Path) -> JobResult:
    return runner.process_job_dir(layout.directory, execute=tools, scratch_root=scratch_root)


@pytest.fixture
def scratch_root(tmp_path: Path) -> Path:
    root = tmp_path / "scratch"
    root.mkdir()
    return root


def test_a_vertical_version_gets_a_vertical_preview_reported_with_its_probe(
    tmp_path: Path, scratch_root: Path
) -> None:
    layout = make_preview_job(tmp_path)
    tools = FakeTools(_video(1080, 1920, 180.0), _video(720, 1280, 180.04))
    result = run(layout, tools, scratch_root)
    assert [(s.op, s.code) for s in result.steps] == [("probe", "OK"), ("preview", "OK")]
    done = result.steps[1]
    assert [output.name for output in done.outputs] == ["client-preview.mp4"]
    output = done.report["output"]
    assert isinstance(output, dict)
    assert (output["display_width"], output["display_height"]) == (720, 1280)
    assert tools.scratch[preview.LABEL_FILE] == "PREVIEW \u00b7 " + LABEL
    assert list(scratch_root.iterdir()) == []  # the scratch directory goes with the step
    ffmpeg, probe = tools.calls[1][0], tools.calls[2][0]
    assert ffmpeg[0] == commands.FFMPEG
    assert probe[0] == commands.FFPROBE
    assert probe[-1] == f"file:{layout.output('client-preview.mp4')}"


@pytest.mark.parametrize(
    ("source", "code"),
    [
        (_video(1920, 1080, 4.0), "PREVIEW_SOURCE_MISMATCH"),  # a landscape file for a vertical profile
        (_video(1080, 1920, 4.0, rotation=90), "PREVIEW_SOURCE_MISMATCH"),
    ],
)
def test_a_version_that_is_not_of_its_profile_is_not_previewed(
    tmp_path: Path, scratch_root: Path, source: dict[str, Any], code: str
) -> None:
    tools = FakeTools(source, _video(720, 1280, 4.0))
    result = run(make_preview_job(tmp_path), tools, scratch_root)
    assert (result.steps[1].code, result.steps[1].ok) == (code, False)
    assert len(tools.calls) == 1  # no FFmpeg ran


@pytest.mark.parametrize(
    ("output", "code"),
    [
        (_video(1280, 720, 4.0), "PREVIEW_SIZE_MISMATCH"),
        (_video(720, 1280, 3.85), "PREVIEW_DURATION_MISMATCH"),
    ],
)
def test_a_preview_that_is_not_what_was_asked_fails(
    tmp_path: Path, scratch_root: Path, output: dict[str, Any], code: str
) -> None:
    result = run(make_preview_job(tmp_path), FakeTools(_video(1080, 1920, 4.0), output), scratch_root)
    assert (result.steps[1].code, result.steps[1].ok) == (code, False)


def test_a_failed_encode_names_its_reason_and_leaves_no_scratch_files(
    tmp_path: Path, scratch_root: Path
) -> None:
    tools = FakeTools(
        _video(1080, 1920, 4.0), _video(720, 1280, 4.0), ffmpeg=CompletedRun(1, b"", b"broken pipe")
    )
    result = run(make_preview_job(tmp_path), tools, scratch_root)
    assert result.steps[1].code == "PREVIEW_FAILED"
    assert list(scratch_root.iterdir()) == []


def test_the_encode_gets_the_step_time_limit(tmp_path: Path, scratch_root: Path) -> None:
    tools = FakeTools(_video(1080, 1920, 4.0), _video(720, 1280, 4.0))
    run(make_preview_job(tmp_path), tools, scratch_root)
    limits = tools.calls[1][1]
    assert limits.timeout_s == 600
    assert limits.file_size_bytes > preview.OUTPUT_LIMIT_BYTES

"""Renders in the media sandbox container with the real FFmpeg 9.1 (docs/phase-2/DESIGN.md sections 7 and 8),
driven through the spool like the media worker drives it: a storyboard goes in and an MP4 that passes QA comes
out, its pictures are where the plan puts them, and a render of black pictures fails QA. A render's client
preview (docs/phase-4/DESIGN.md section 5.11) is a 720p copy as long as the render, with the watermark drawn
over its middle.

Needs the test services (``make test-services``): the ``kbt-test-sandbox`` container and its spool."""

from __future__ import annotations

import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from app.domains.media.preview import PREVIEW_INPUT, judged_preview, preview_steps
from app.media_sandbox.protocol import PREVIEW_OUTPUT, JobLayout, JobResult

from tests.support import media_files, sandbox
from tests.support.render_steps import clip, crossfade, music, photo, scene, song, text

F = sandbox.FIXTURES
# Drawtext, filtergraph and shell syntax: drawn as written, never read as syntax (section 7).
TEXT = "Halo: it's [test] %{pts} ; \\ end\n2nd, line = 100%"
SMALL = {"display_width": 320, "display_height": 240, "duration_ms": 2000}
ROTATED = {"display_width": 240, "display_height": 320, "duration_ms": 2000}

Pixel = tuple[int, int, int]


@pytest.fixture
def jobs() -> Iterator[list[JobLayout]]:
    submitted: list[JobLayout] = []
    yield submitted
    for layout in submitted:
        sandbox.remove(layout)


def run(jobs: list[JobLayout], inputs: dict[str, bytes | Path], steps: list[dict[str, Any]]) -> JobLayout:
    layout = sandbox.submit(inputs, steps)
    jobs.append(layout)
    return layout


def result_of(layout: JobLayout) -> JobResult:
    return sandbox.wait_for_result(layout, timeout_s=300)


def render(
    profile: str, inputs: list[dict[str, Any]], scenes: list[dict[str, Any]], **extra: Any
) -> dict[str, Any]:
    return {"op": "render", "profile": profile, "inputs": inputs, "scenes": scenes, "timeout_s": 300, **extra}


def qa_steps(profile: str, expected_duration_ms: int, still_ms: int) -> list[dict[str, Any]]:
    """The QA job of a render: a probe and a decode of the file, then QA against the plan."""
    common = {"input": "render.mp4", "demuxer": "mov"}
    return [
        {"op": "probe", **common, "expected_kind": "VIDEO"},
        {"op": "decode", **common, "kind": "VIDEO", "timeout_s": 120},
        {
            "op": "qa",
            **common,
            "profile": profile,
            "expected_duration_ms": expected_duration_ms,
            "still_ms": still_ms,
            "timeout_s": 300,
        },
    ]


def frame(
    layout: JobLayout, seconds: str, width: int, height: int, *, name: str = "render.mp4"
) -> list[list[Pixel]]:
    """The picture of the job's output ``name`` at ``seconds``, scaled down to ``width`` x ``height``: RGB
    rows, decoded in the sandbox into the job's out/ and read here."""
    inside = f"/spool/{layout.output_dir.relative_to(sandbox.SPOOL_DIR)}"
    picture = f"frame_{name}_{seconds}.rgb"
    decoded = sandbox.docker_exec(
        "/usr/local/bin/ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-ss",
        seconds,
        "-i",
        f"{inside}/{name}",
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:{height}:flags=area",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        f"{inside}/{picture}",
    )
    assert decoded.returncode == 0, decoded.stderr
    data = layout.output(picture).read_bytes()
    assert len(data) == width * height * 3
    pixels = [(data[i], data[i + 1], data[i + 2]) for i in range(0, len(data), 3)]
    return [pixels[row * width : (row + 1) * width] for row in range(height)]


def colour(pixel: Pixel) -> str:
    red, green, blue = pixel
    if max(pixel) < 30:
        return "black"
    if red < 60 and green > 200 and blue > 200:
        return "cyan"
    if red > 200 and green < 60 and blue < 60:
        return "red"
    return "other"


def test_a_storyboard_renders_into_an_mp4_that_passes_qa(jobs: list[JobLayout]) -> None:
    inputs = [
        clip("clip_a.mp4", **SMALL),
        clip("clip_b.mp4", **SMALL),
        photo("photo.png", display_width=64, display_height=48),
        clip("clip_rotated.mp4", **ROTATED),
        song("music.mp3", duration_ms=2000),
    ]
    scenes = [
        scene("clip_a.mp4", length_ms=1300, audio_volume_pct=80, text=text(TEXT, "TOP", "M")),
        crossfade("clip_b.mp4", 500, start_ms=200, length_ms=1500, fit="FIT"),
        scene("photo.png", keep_audio=False, audio_volume_pct=0, text=text("Kopi Buka Tutup", "BOTTOM", "L")),
        crossfade("clip_rotated.mp4", 400, length_ms=1800, fit="FIT", audio_volume_pct=50),
    ]
    step = render(
        "landscape_1080p", inputs, scenes, music=music("music.mp3", fade_in_ms=300, fade_out_ms=500)
    )

    layout = run(jobs, {item["name"]: F / item["name"] for item in inputs}, [step])
    result = result_of(layout)

    assert result.code == "OK"
    (rendered,) = result.steps
    assert (rendered.code, rendered.report) == ("OK", {"frames": 171, "segments": 6}), rendered.report
    (output,) = rendered.outputs
    info = layout.output("render.mp4").lstat()
    assert output.name == "render.mp4"
    assert stat.S_ISREG(info.st_mode)
    assert info.st_size == output.size > 0
    assert stat.S_IMODE(info.st_mode) & 0o007 == 0
    assert "work" not in {path.name for path in layout.directory.iterdir()}

    # 5.7 s; the photo is alone on screen from 2.3 s to 3.9 s (the clip after it crossfades in).
    checked = result_of(
        run(jobs, {"render.mp4": layout.output("render.mp4")}, qa_steps("landscape_1080p", 5700, 1600))
    )
    assert [(step.op, step.code) for step in checked.steps] == [
        ("probe", "OK"),
        ("decode", "OK"),
        ("qa", "OK"),
    ]
    report = checked.steps[2].report
    assert report["format"]["width"] == 1920
    assert report["format"]["frame_rate"] == "30/1"
    assert report["boxes"][:2] == ["ftyp", "moov"]
    assert report["duration_ms"] == 5700
    assert report["failures"] == []
    assert set(report["warnings"]) <= {"QA_LOUDNESS_OUT_OF_RANGE"}
    assert report["analysis"]["black_ms"] == 0


def test_pictures_are_upright_and_placed_as_the_plan_says(jobs: list[JobLayout]) -> None:
    # A phone clip shown upright (240x320) on the vertical profile: filling the frame for a second, then
    # fitted into it. Upright, the clip is cyan at its top and red at its bottom.
    scenes = [
        scene("clip_rotated.mp4", length_ms=1000, fit="FILL"),
        scene("clip_rotated.mp4", start_ms=1000, length_ms=1000, fit="FIT"),
    ]
    step = render("vertical_1080p", [clip("clip_rotated.mp4", **ROTATED)], scenes)

    layout = run(jobs, {"clip_rotated.mp4": F / "clip_rotated.mp4"}, [step])
    result = result_of(layout)
    assert result.steps[0].code == "OK", result.steps[0].report

    # 9 x 16: a pixel is 120 x 120 of the 1080 x 1920 picture.
    filled = frame(layout, "0.5", 9, 16)
    assert (colour(filled[0][4]), colour(filled[15][4])) == ("cyan", "red")
    assert all(colour(pixel) != "black" for pixel in filled[0] + filled[15])
    fitted = frame(layout, "1.5", 9, 16)
    # Fitted: 1080 x 1440 in the middle, black bands of 240 (two rows) above and below.
    assert all(colour(pixel) == "black" for row in (0, 1, 14, 15) for pixel in fitted[row])
    assert (colour(fitted[2][4]), colour(fitted[13][4])) == ("cyan", "red")


def test_a_render_of_black_pictures_fails_qa(jobs: list[JobLayout]) -> None:
    black = media_files.png(64, 48, level=0)
    step = render(
        "square_1080",
        [photo("black.png", display_width=64, display_height=48)],
        [scene("black.png", length_ms=3000, keep_audio=False, audio_volume_pct=0)],
    )

    layout = run(jobs, {"black.png": black}, [step])
    assert result_of(layout).steps[0].code == "OK"
    checked = result_of(
        run(jobs, {"render.mp4": layout.output("render.mp4")}, qa_steps("square_1080", 3000, 3000))
    )

    qa_result = checked.steps[2]
    assert (qa_result.ok, qa_result.code) == (False, "QA_TOO_MUCH_BLACK")
    # The whole timeline is a still: frozen, as it should be, and not a failure. No sound: silence.
    assert qa_result.report["failures"] == ["QA_TOO_MUCH_BLACK"]
    assert qa_result.report["warnings"] == ["QA_LOUDNESS_OUT_OF_RANGE"]
    analysis = qa_result.report["analysis"]
    assert (analysis["frozen_ms"], analysis["loudness_lufs"]) == (3000, -70.0)
    # blackdetect ends a black interval still open at the end of the file at the start of the last picture
    # (a FIXME in FFmpeg's own source): one frame short.
    assert analysis["black_ms"] == 2967


def mean_difference(first: list[list[Pixel]], second: list[list[Pixel]], rows: range) -> float:
    """The mean absolute difference of the colour values of two pictures of one size, over ``rows``."""
    values = [
        abs(one - other)
        for row in rows
        for left, right in zip(first[row], second[row], strict=True)
        for one, other in zip(left, right, strict=True)
    ]
    return sum(values) / len(values)


# Recorded on the test sandbox (FFmpeg 9.1) for this render at 72 x 128, twice: the watermark band differs
# from the render by 14.0 (of 255) on average, the top band (no watermark: only the scaling and the lower
# bitrate) by 0.1. The thresholds leave room on both sides.
WATERMARK_MIN = 7.0
NOISE_MAX = 2.0


def test_a_render_gets_a_watermarked_720p_preview_as_long_as_itself(jobs: list[JobLayout]) -> None:
    inputs = [clip("clip_a.mp4", **SMALL), clip("clip_b.mp4", **SMALL)]
    scenes = [scene("clip_a.mp4", length_ms=2000), scene("clip_b.mp4", length_ms=2000)]
    rendered = run(
        jobs, {item["name"]: F / item["name"] for item in inputs}, [render("vertical_1080p", inputs, scenes)]
    )
    assert result_of(rendered).steps[0].code == "OK"

    steps = preview_steps("vertical_1080p", "PNW-2026-0001-0001-V01", duration_ms=4000)
    layout = run(
        jobs, {PREVIEW_INPUT: rendered.output("render.mp4")}, [step.model_dump(mode="json") for step in steps]
    )
    result = result_of(layout)

    assert [(step.op, step.code) for step in result.steps] == [("probe", "OK"), ("preview", "OK")]
    report = result.steps[1].report
    assert (report["source"]["width"], report["source"]["height"], report["source"]["rotation"]) == (
        1080,
        1920,
        0,
    )
    output = report["output"]
    assert (output["display_width"], output["display_height"], output["rotation"]) == (720, 1280, 0)
    assert abs(round(output["duration_s"] * 1000) - 4000) <= 100
    assert [stream["codec_name"] for stream in output["streams"]] == ["h264", "aac"]
    # The worker's own check of the answer passes.
    judged = judged_preview(result, profile="vertical_1080p", version_duration_ms=4000)
    assert (judged.display_width, judged.display_height) == (720, 1280)
    (made,) = result.steps[1].outputs
    assert made.name == PREVIEW_OUTPUT
    assert layout.output(PREVIEW_OUTPUT).stat().st_size == made.size > 0

    # The middle picture: the big "PREVIEW" lies over rows 56-72 of 128; the top rows carry no watermark.
    source = frame(rendered, "2.5", 72, 128)
    preview = frame(layout, "2.5", 72, 128, name=PREVIEW_OUTPUT)
    watermark = mean_difference(source, preview, range(56, 72))
    unmarked = mean_difference(source, preview, range(0, 16))
    assert watermark > WATERMARK_MIN, (watermark, unmarked)
    assert unmarked < NOISE_MAX, (watermark, unmarked)
    assert watermark > 3 * unmarked, (watermark, unmarked)

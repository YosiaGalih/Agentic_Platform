"""The media sandbox container with the real FFmpeg 9.1 (docs/phase-2/DESIGN.md sections 4 and 6), driven
through its spool like the media worker drives it. Derivatives are checked by probing them in the sandbox
again.

Needs the test services (``make test-services``): the ``kbt-test-sandbox`` container and its spool."""

from __future__ import annotations

import json
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from app.media_sandbox.protocol import JobLayout, JobResult

from tests.support import sandbox


@pytest.fixture
def jobs() -> Iterator[list[JobLayout]]:
    submitted: list[JobLayout] = []
    yield submitted
    for layout in submitted:
        sandbox.remove(layout)


def run(
    jobs: list[JobLayout],
    inputs: dict[str, bytes | Path],
    steps: list[dict[str, Any]],
    **options: Any,
) -> tuple[JobResult, JobLayout]:
    layout = sandbox.submit(inputs, steps, **options)
    jobs.append(layout)
    return sandbox.wait_for_result(layout), layout


def pipeline(kind: str, demuxer: str, *, decode: bool = True) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = [
        {"op": "probe", "input": "original", "demuxer": demuxer, "expected_kind": kind}
    ]
    if decode:
        steps.append({"op": "decode", "input": "original", "demuxer": demuxer, "timeout_s": 120})
    steps.append({"op": "derivatives", "input": "original", "demuxer": demuxer, "kind": kind})
    return steps


def probe_only(kind: str, demuxer: str) -> list[dict[str, Any]]:
    return [{"op": "probe", "input": "original", "demuxer": demuxer, "expected_kind": kind}]


def codes(result: JobResult) -> list[tuple[str, str]]:
    return [(step.op, step.code) for step in result.steps]


def probed(jobs: list[JobLayout], content: Path, kind: str, demuxer: str) -> dict[str, Any]:
    """The probe report of a file, from a probe-only job in the sandbox."""
    result, _ = run(jobs, {"original": content}, probe_only(kind, demuxer))
    assert codes(result) == [("probe", "OK")], result.steps[0].report
    return result.steps[0].report


def test_a_clip_is_probed_decoded_and_gets_a_thumbnail_and_a_preview(jobs: list[JobLayout]) -> None:
    result, layout = run(jobs, {"original": sandbox.FIXTURES / "clip_a.mp4"}, pipeline("VIDEO", "mov"))
    assert result.code == "OK"
    assert result.tool_versions == {"ffmpeg": "9.1", "ffprobe": "9.1"}
    assert codes(result) == [("probe", "OK"), ("decode", "OK"), ("derivatives", "OK")]
    report = result.steps[0].report
    assert (report["display_width"], report["display_height"], report["rotation"]) == (320, 240, 0)
    assert report["fps"] == 30.0
    assert report["duration_s"] == pytest.approx(2.0, abs=0.1)
    assert (report["has_audio"], report["hdr"], report["reasons"]) == (True, False, [])
    outputs = {output.name: output.size for output in result.steps[2].outputs}
    assert set(outputs) == {"thumb.jpg", "preview.mp4"}
    spool_group = sandbox.SPOOL_DIR.stat().st_gid
    for name, size in outputs.items():
        info = layout.output(name).lstat()
        assert stat.S_ISREG(info.st_mode)
        assert info.st_size == size > 0
        assert stat.S_IMODE(info.st_mode) & 0o007 == 0  # nobody outside the spool group
        assert info.st_gid == spool_group

    thumbnail = probed(jobs, layout.output("thumb.jpg"), "IMAGE", "jpeg_pipe")
    assert (thumbnail["display_width"], thumbnail["display_height"]) == (320, 240)  # never upscaled
    preview = probed(jobs, layout.output("preview.mp4"), "VIDEO", "mov")
    assert (preview["display_width"], preview["display_height"]) == (320, 240)
    assert [s["codec_name"] for s in preview["streams"]] == ["h264", "aac"]
    assert preview["fps"] <= 30
    assert preview["duration_s"] == pytest.approx(2.0, abs=0.1)


def test_a_rotated_clip_gives_upright_derivatives(jobs: list[JobLayout]) -> None:
    result, layout = run(jobs, {"original": sandbox.FIXTURES / "clip_rotated.mp4"}, pipeline("VIDEO", "mov"))
    assert codes(result) == [("probe", "OK"), ("decode", "OK"), ("derivatives", "OK")]
    report = result.steps[0].report
    assert (report["display_width"], report["display_height"], report["rotation"]) == (240, 320, 90)
    for name, kind, demuxer in (("thumb.jpg", "IMAGE", "jpeg_pipe"), ("preview.mp4", "VIDEO", "mov")):
        derivative = probed(jobs, layout.output(name), kind, demuxer)
        # The frames themselves are portrait: no display matrix left for a player to honour or ignore.
        assert (derivative["display_width"], derivative["display_height"], derivative["rotation"]) == (
            240,
            320,
            0,
        )


def test_photos_follow_their_exif_orientation(jobs: list[JobLayout]) -> None:
    result, layout = run(
        jobs,
        {"original": sandbox.FIXTURES / "photo_rotated.jpg"},
        pipeline("IMAGE", "jpeg_pipe", decode=False),
    )
    assert codes(result) == [("probe", "OK"), ("derivatives", "OK")]
    report = result.steps[0].report
    assert (report["display_width"], report["display_height"], report["rotation"]) == (40, 80, 270)
    assert [output.name for output in result.steps[1].outputs] == ["thumb.jpg"]
    thumbnail = probed(jobs, layout.output("thumb.jpg"), "IMAGE", "jpeg_pipe")
    assert (thumbnail["display_width"], thumbnail["display_height"], thumbnail["rotation"]) == (40, 80, 0)


def test_a_png_and_an_mp3(jobs: list[JobLayout]) -> None:
    image, layout = run(
        jobs, {"original": sandbox.FIXTURES / "photo.png"}, pipeline("IMAGE", "png_pipe", decode=False)
    )
    assert codes(image) == [("probe", "OK"), ("derivatives", "OK")]
    assert (image.steps[0].report["display_width"], image.steps[0].report["display_height"]) == (64, 48)
    assert probed(jobs, layout.output("thumb.jpg"), "IMAGE", "jpeg_pipe")["display_width"] == 64

    audio, _ = run(jobs, {"original": sandbox.FIXTURES / "music.mp3"}, pipeline("AUDIO", "mp3"))
    assert codes(audio) == [("probe", "OK"), ("decode", "OK"), ("derivatives", "OK")]
    assert audio.steps[0].report["duration_s"] == pytest.approx(2.0, abs=0.1)
    assert audio.steps[2].outputs == ()  # no derivatives for audio


HLS_PLAYLIST = b"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n"
CONCAT_LIST = b"ffconcat version 1.0\nfile '/etc/passwd'\n"


@pytest.mark.parametrize(
    "content",
    [HLS_PLAYLIST, CONCAT_LIST, (sandbox.FIXTURES / "photo.png").read_bytes(), b""],
    ids=["hls playlist", "concat list", "png", "empty"],
)
def test_a_file_the_forced_demuxer_cannot_read_is_refused(jobs: list[JobLayout], content: bytes) -> None:
    result, layout = run(jobs, {"original": content}, pipeline("VIDEO", "mov"))
    assert codes(result) == [("probe", "PROBE_FAILED"), ("decode", "SKIPPED"), ("derivatives", "SKIPPED")]
    assert list(layout.output_dir.iterdir()) == []


def test_a_truncated_clip_fails_its_decode(jobs: list[JobLayout]) -> None:
    clip = (sandbox.FIXTURES / "clip_a.mp4").read_bytes()
    result, layout = run(jobs, {"original": clip[: len(clip) * 2 // 3]}, pipeline("VIDEO", "mov"))
    # The index is intact (moov comes first), so the probe passes; the frames are not all there.
    assert codes(result) == [("probe", "OK"), ("decode", "DECODE_FAILED"), ("derivatives", "SKIPPED")]
    assert result.steps[1].report["error"]
    assert list(layout.output_dir.iterdir()) == []


def test_the_limits_of_the_job_apply(jobs: list[JobLayout]) -> None:
    result, _ = run(
        jobs,
        {"original": sandbox.FIXTURES / "clip_a.mp4"},
        pipeline("VIDEO", "mov"),
        limits={"video_max_long_side": 300},
    )
    assert codes(result) == [
        ("probe", "RESOLUTION_TOO_HIGH"),
        ("decode", "SKIPPED"),
        ("derivatives", "SKIPPED"),
    ]


def test_an_invalid_job_file_gets_an_answer(jobs: list[JobLayout]) -> None:
    layout = sandbox.submit(
        {"original": b"x"}, [], envelope={"version": 1, "job_id": "not-this-job", "steps": [], "limits": {}}
    )
    jobs.append(layout)
    result = sandbox.wait_for_result(layout)
    assert (result.code, result.steps) == ("JOB_INVALID", ())


def test_the_sandbox_has_no_network_no_secrets_and_no_privileges() -> None:
    completed = sandbox.docker_exec("python", "-m", "app.media_sandbox.selfcheck")
    report = json.loads(completed.stdout)
    assert report == {
        "passed": True,
        "checks": {
            "no_secrets": True,
            "only_loopback": True,
            "outbound_blocked": True,
            "read_only_root": True,
            "unprivileged": True,
        },
    }
    assert completed.returncode == 0


def test_the_sandbox_image_holds_no_application_dependencies() -> None:
    modules = ("pydantic", "sqlalchemy", "asyncpg", "boto3", "anthropic", "httpx", "redis", "app.core")
    code = (
        "import importlib.util, json, sys; "
        "print(json.dumps({m: importlib.util.find_spec(m) is not None for m in sys.argv[1:]}))"
    )
    completed = sandbox.docker_exec("python", "-c", code, *modules)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {
        "pydantic": True,
        "sqlalchemy": False,
        "asyncpg": False,
        "boto3": False,
        "anthropic": False,
        "httpx": False,
        "redis": False,
        "app.core": False,
    }

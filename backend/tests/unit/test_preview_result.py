"""The media worker's side of a client preview job (docs/phase-4/DESIGN.md section 5.11;
IMPLEMENTATION_PLAN.md Task 9): the steps it sends, the time it allows, where the preview is stored and how it
reads the sandbox's answer. A failed step is a rejection with the step's code; a report that contradicts its
job is a sandbox fault (``SANDBOX_RESULT_INVALID``), never a preview."""

from __future__ import annotations

import copy
import json
import uuid
from typing import Any

import pytest
from app.domains.media.errors import MediaRejected, SandboxResultInvalid
from app.domains.media.preview import (
    PREVIEW_INPUT,
    judged_preview,
    preview_key,
    preview_steps,
    preview_timeout,
)
from app.media_sandbox.protocol import (
    PROTOCOL_VERSION,
    JobEnvelope,
    JobResult,
    PreviewStep,
    ProbeStep,
    SandboxLimits,
)

OUTPUT: dict[str, Any] = {
    "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
    "duration_s": 4.0,
    "stream_count": 2,
    "streams": [
        {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 720, "height": 1280, "fps": 30.0},
        {"index": 1, "codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": 48000},
    ],
    "display_width": 720,
    "display_height": 1280,
    "rotation": 0,
    "fps": 30.0,
    "has_audio": True,
    "hdr": False,
}
SOURCE: dict[str, Any] = {"width": 1080, "height": 1920, "rotation": 0, "duration_ms": 4000}


def result(
    *,
    probe: str = "OK",
    preview: str = "OK",
    report: dict[str, Any] | None = None,
) -> JobResult:
    made: dict[str, Any] = {"op": "preview", "ok": preview == "OK", "code": preview, "report": {}}
    if preview == "OK":
        made["report"] = report if report is not None else {"source": SOURCE, "output": OUTPUT}
        made["outputs"] = [{"name": "client-preview.mp4", "size": 654_321}]
    document = {
        "version": PROTOCOL_VERSION,
        "job_id": str(uuid.uuid4()),
        "code": "OK",
        "steps": [{"op": "probe", "ok": probe == "OK", "code": probe, "report": {}}, made],
    }
    return JobResult.model_validate_json(json.dumps(document))


def changed(path: tuple[str | int, ...], value: Any) -> dict[str, Any]:
    """The passing report with one value replaced (``path`` from the report's root)."""
    report: dict[str, Any] = {"source": copy.deepcopy(SOURCE), "output": copy.deepcopy(OUTPUT)}
    node: Any = report
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return report


# ----------------------------------------------------------------------------------- the job sent
def test_the_job_is_a_probe_of_the_version_then_its_preview() -> None:
    steps = preview_steps("vertical_1080p", "PNW-2026-0001-V01", duration_ms=4000)

    assert steps == (
        ProbeStep(op="probe", input=PREVIEW_INPUT, demuxer="mov", expected_kind="VIDEO"),
        PreviewStep(
            op="preview",
            input=PREVIEW_INPUT,
            demuxer="mov",
            profile="vertical_1080p",
            label="PNW-2026-0001-V01",
            timeout_s=preview_timeout(4000),
        ),
    )
    envelope = JobEnvelope(version=PROTOCOL_VERSION, job_id=uuid.uuid4(), steps=steps, limits=SandboxLimits())
    assert envelope.steps == steps  # the sandbox accepts the job as sent


@pytest.mark.parametrize(
    ("duration_ms", "seconds"),
    [(0, 120), (4000, 120), (20_000, 120), (21_000, 123), (180_000, 600), (10**9, 7200)],
)
def test_the_time_allowed_grows_with_the_version(duration_ms: int, seconds: int) -> None:
    assert preview_timeout(duration_ms) == seconds


def test_a_preview_is_stored_under_its_unit_and_its_id() -> None:
    unit, preview = uuid.uuid4(), uuid.uuid4()
    assert preview_key(unit, preview) == f"client-previews/{unit}/{preview}.mp4"


# ---------------------------------------------------------------------------- reading the answer
def test_a_preview_that_passed_gives_its_probe() -> None:
    report = judged_preview(result(), profile="vertical_1080p", version_duration_ms=4000)

    assert (report.display_width, report.display_height, report.rotation) == (720, 1280, 0)
    assert report.duration_s == 4.0


def test_a_silent_preview_passes() -> None:
    silent = changed(("output", "streams"), [OUTPUT["streams"][0]])
    silent["output"].update(stream_count=1, has_audio=False)

    judged_preview(result(report=silent), profile="vertical_1080p", version_duration_ms=4000)


@pytest.mark.parametrize(
    ("probe", "preview", "code"),
    [
        ("PROBE_FAILED", "SKIPPED", "PROBE_FAILED"),
        ("OK", "PREVIEW_SOURCE_MISMATCH", "PREVIEW_SOURCE_MISMATCH"),
        ("OK", "PREVIEW_DURATION_MISMATCH", "PREVIEW_DURATION_MISMATCH"),
        ("OK", "PREVIEW_TIMEOUT", "PREVIEW_TIMEOUT"),
    ],
)
def test_a_failed_step_rejects_the_preview_with_its_code(probe: str, preview: str, code: str) -> None:
    with pytest.raises(MediaRejected) as raised:
        judged_preview(
            result(probe=probe, preview=preview), profile="vertical_1080p", version_duration_ms=4000
        )
    assert raised.value.code == code
    assert not isinstance(raised.value, SandboxResultInvalid)


@pytest.mark.parametrize(("version_ms", "passes"), [(4000, True), (3900, True), (4100, True), (4101, False)])
def test_a_preview_lasts_as_long_as_the_recorded_version(version_ms: int, passes: bool) -> None:
    """The sandbox compares the preview with its probe of the version; the worker with the duration it
    recorded when it accepted the version (decoded, the more exact of the two)."""
    if passes:
        judged_preview(result(), profile="vertical_1080p", version_duration_ms=version_ms)
        return
    with pytest.raises(MediaRejected) as raised:
        judged_preview(result(), profile="vertical_1080p", version_duration_ms=version_ms)
    assert raised.value.code == "PREVIEW_DURATION_MISMATCH"
    assert not isinstance(raised.value, SandboxResultInvalid)


@pytest.mark.parametrize(
    "report",
    [
        pytest.param({"output": OUTPUT}, id="no source"),
        pytest.param({"source": SOURCE}, id="no output"),
        pytest.param({"source": SOURCE, "output": "client-preview.mp4"}, id="output not a report"),
        pytest.param(changed(("output", "display_width"), "wide"), id="output not a probe"),
        pytest.param(changed(("output", "display_width"), 1280), id="output of another size"),
        pytest.param(changed(("output", "display_height"), 1281), id="output one pixel taller"),
        pytest.param(changed(("output", "rotation"), 90), id="output rotated"),
        pytest.param(changed(("output", "duration_s"), None), id="output of no duration"),
        pytest.param(changed(("output", "duration_s"), 4.2), id="output longer than its source"),
        pytest.param(changed(("output", "streams", 0, "codec_name"), "hevc"), id="video not h264"),
        pytest.param(changed(("output", "streams", 1, "codec_name"), "mp3"), id="audio not aac"),
        pytest.param(
            changed(("output", "streams", 1, "codec_type"), "subtitle"), id="a third kind of stream"
        ),
        pytest.param(changed(("output", "stream_count"), 99), id="over the stream limit"),
        pytest.param(changed(("source", "width"), 1920), id="source of another profile"),
        pytest.param(changed(("source", "rotation"), 90), id="source rotated"),
        pytest.param(changed(("source", "duration_ms"), None), id="source of no duration"),
    ],
)
def test_a_report_that_contradicts_its_job_is_a_sandbox_fault(report: dict[str, Any]) -> None:
    with pytest.raises(SandboxResultInvalid):
        judged_preview(result(report=report), profile="vertical_1080p", version_duration_ms=4000)


def test_each_profile_has_its_preview_size() -> None:
    landscape = changed(("source", "width"), 1920)
    landscape["source"]["height"] = 1080
    landscape["output"].update(display_width=1280, display_height=720)
    judged_preview(result(report=landscape), profile="landscape_1080p", version_duration_ms=4000)
    with pytest.raises(SandboxResultInvalid):
        judged_preview(result(report=landscape), profile="square_1080", version_duration_ms=4000)

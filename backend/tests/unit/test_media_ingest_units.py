"""The pure parts of the media worker: the sandbox job built for each upload format, how long the worker waits
for it, how it checks the sandbox's reports again, and how an unexpected exception becomes a stored error
code."""

from __future__ import annotations

import hashlib
import io
import json
import re
import uuid

import pytest
from app.domains.media import magic
from app.domains.media.declarations import FORMATS, MediaKind
from app.domains.media.errors import MediaRejected, SandboxResultInvalid
from app.domains.media.ingest import (
    IngestProcessor,
    Target,
    _digest_and_head,
    _text,
    decode_cap,
    ingest_steps,
    media_prefix,
    sandbox_limits,
    wait_seconds,
)
from app.domains.media.limits import MediaLimits
from app.domains.media.spool import SandboxRun
from app.media_sandbox.limits import DERIVATIVE_LIMITS, PROBE_LIMITS
from app.media_sandbox.probe import ProbeReport
from app.media_sandbox.protocol import (
    DecodeStep,
    DerivativesStep,
    JobEnvelope,
    JobResult,
    ProbeStep,
    SandboxLimits,
    StepResult,
)
from app.media_worker import error_code

CODE = re.compile(r"\A[A-Z][A-Z0-9_]{0,59}\Z")  # media_jobs.last_error_code and the error classes


# ---------------------------------------------------------------------------------------------- limits
def test_the_default_limits_are_the_sandbox_ceilings() -> None:
    assert sandbox_limits(MediaLimits()) == SandboxLimits()


def test_lowered_limits_reach_the_sandbox() -> None:
    limits = sandbox_limits(MediaLimits(video_max_seconds=30, image_max_side=1024, audio_max_seconds=60))
    assert limits.video_max_seconds == 30
    assert limits.image_max_side == 1024
    assert limits.audio_max_seconds == 60


@pytest.mark.parametrize(
    ("kind", "limits", "expected"),
    [
        (MediaKind.VIDEO, MediaLimits(), 1800),  # three times 10 minutes
        (MediaKind.AUDIO, MediaLimits(), 2700),  # three times 15 minutes
        (MediaKind.IMAGE, MediaLimits(), 60),
        (MediaKind.VIDEO, MediaLimits(video_max_seconds=5), 60),  # never under a minute
        (MediaKind.AUDIO, MediaLimits(audio_max_seconds=100), 300),
    ],
)
def test_the_decode_cap_is_three_times_the_longest_accepted_duration(
    kind: MediaKind, limits: MediaLimits, expected: int
) -> None:
    assert decode_cap(kind, limits) == expected


# ---------------------------------------------------------------------------------------------- the job
@pytest.mark.parametrize("extension", sorted(FORMATS))
def test_every_upload_format_makes_a_job_the_sandbox_accepts(extension: str) -> None:
    spec = FORMATS[extension]
    steps = ingest_steps(spec.kind, spec.demuxer, f"original.{extension}", MediaLimits())
    envelope = JobEnvelope(version=1, job_id=uuid.uuid4(), steps=tuple(steps), limits=SandboxLimits())

    reread = JobEnvelope.model_validate_json(envelope.model_dump_json())  # what the sandbox will read
    assert reread == envelope
    assert all(step.input == f"original.{extension}" and step.demuxer == spec.demuxer for step in steps)
    expected_ops = ["probe", "decode"] if spec.kind is MediaKind.AUDIO else ["probe", "decode", "derivatives"]
    assert [step.op for step in steps] == expected_ops


def test_a_video_job_probes_decodes_and_makes_derivatives_of_its_kind() -> None:
    probe, decode, derivatives = ingest_steps(MediaKind.VIDEO, "mov", "original.mp4", MediaLimits())
    assert isinstance(probe, ProbeStep)
    assert probe.expected_kind == "VIDEO"
    assert isinstance(decode, DecodeStep)
    assert (decode.kind, decode.timeout_s) == ("VIDEO", 1800)
    assert isinstance(derivatives, DerivativesStep)
    assert derivatives.kind == "VIDEO"


# ------------------------------------------------------------------------------- the sandbox's reports
CLIP_REPORT = {
    "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
    "duration_s": 12.0,  # what the headers claim
    "stream_count": 2,
    "streams": [
        {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080, "fps": 30.0},
        {"index": 1, "codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": 48000},
    ],
    "display_width": 1920,
    "display_height": 1080,
    "rotation": 0,
    "fps": 30.0,
    "has_audio": True,
    "hdr": False,
    "reasons": [],
    "warnings": [],
}


def sandbox_run(probe: dict[str, object], decode: dict[str, object]) -> SandboxRun:
    steps = (
        StepResult(op="probe", ok=True, code="OK", report=probe),
        StepResult(op="decode", ok=True, code="OK", report={**decode, "reasons": []}),
    )
    return SandboxRun(JobResult(version=1, job_id=uuid.uuid4(), code="OK", steps=steps), {})


def accepted(run: SandboxRun, kind: MediaKind = MediaKind.VIDEO, demuxer: str = "mov") -> ProbeReport:
    return IngestProcessor._accepted_reports(run, kind, demuxer, MediaLimits())


def test_the_stored_duration_is_the_decoded_one() -> None:
    report = accepted(sandbox_run(CLIP_REPORT, {"duration_s": 11.96, "frames": 359}))
    assert (report.duration_s, report.display_width, report.display_height) == (11.96, 1920, 1080)


def test_an_image_keeps_no_duration() -> None:
    photo = {
        **CLIP_REPORT,
        "format_name": "png_pipe",
        "duration_s": None,
        "stream_count": 1,
        "streams": [{"index": 0, "codec_type": "video", "codec_name": "png", "width": 1920, "height": 1080}],
        "fps": None,
        "has_audio": False,
    }
    report = accepted(sandbox_run(photo, {"duration_s": 0.04, "frames": 1}), MediaKind.IMAGE, "png_pipe")
    assert report.duration_s is None
    with pytest.raises(MediaRejected) as raised:
        accepted(sandbox_run(photo, {"duration_s": 0.08, "frames": 2}), MediaKind.IMAGE, "png_pipe")
    assert raised.value.code == "MULTIPLE_IMAGES"


@pytest.mark.parametrize(
    ("probe", "decode", "code"),
    [
        ({}, {"duration_s": 900.0, "frames": 27_000}, "TOO_LONG"),  # the sandbox said OK
        ({}, {"duration_s": None, "frames": 360}, "DURATION_UNKNOWN"),
        ({"display_width": 7680}, {"duration_s": 12.0, "frames": 360}, "RESOLUTION_TOO_HIGH"),
    ],
)
def test_the_limits_are_checked_again_on_this_side(
    probe: dict[str, object], decode: dict[str, object], code: str
) -> None:
    with pytest.raises(MediaRejected) as raised:
        accepted(sandbox_run({**CLIP_REPORT, **probe}, decode))
    assert raised.value.code == code


@pytest.mark.parametrize(
    ("probe", "decode"),
    [
        ({}, {"duration_s": float("nan"), "frames": 360}),
        ({}, {"duration_s": -12.0, "frames": 360}),
        ({}, {"duration_s": 12.0, "frames": 360, "command": "rm"}),
        ({"duration_s": float("nan")}, {"duration_s": 12.0, "frames": 360}),
        ({"fps": float("inf")}, {"duration_s": 12.0, "frames": 360}),
        ({"display_width": -1}, {"duration_s": 12.0, "frames": 360}),
        ({"format_name": "<img src=x>"}, {"duration_s": 12.0, "frames": 360}),
    ],
)
def test_a_report_that_breaks_the_protocol_is_a_broken_sandbox(
    probe: dict[str, object], decode: dict[str, object]
) -> None:
    with pytest.raises(SandboxResultInvalid):
        accepted(sandbox_run({**CLIP_REPORT, **probe}, decode))


def test_a_job_never_contains_a_path_or_a_command() -> None:
    steps = ingest_steps(MediaKind.IMAGE, "png_pipe", "original.png", MediaLimits())
    document = json.dumps([step.model_dump() for step in steps])
    assert "/" not in document
    assert "ffmpeg" not in document


def test_a_job_refuses_an_input_name_with_a_path() -> None:
    with pytest.raises(ValueError, match="input"):
        ingest_steps(MediaKind.VIDEO, "mov", "../original.mp4", MediaLimits())


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        (MediaKind.VIDEO, PROBE_LIMITS.timeout_s + 1800 + 2 * DERIVATIVE_LIMITS.timeout_s + 60),
        (MediaKind.IMAGE, PROBE_LIMITS.timeout_s + 60 + DERIVATIVE_LIMITS.timeout_s + 60),
        (MediaKind.AUDIO, PROBE_LIMITS.timeout_s + 2700 + 60),
    ],
)
def test_the_worker_waits_for_every_step_at_its_own_limit(kind: MediaKind, expected: int) -> None:
    assert wait_seconds(kind, MediaLimits()) == expected


@pytest.mark.parametrize("kind", list(MediaKind))
def test_the_longest_wait_fits_the_default_sandbox_timeout(kind: MediaKind) -> None:
    assert wait_seconds(kind, MediaLimits()) <= 3600  # MEDIA_SANDBOX_TIMEOUT_SECONDS


# ---------------------------------------------------------------------------------------------- helpers
def test_the_media_prefix_is_unit_asset_version() -> None:
    unit, asset, version = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    target = Target(
        version_id=version,
        asset_id=asset,
        business_unit_id=unit,
        upload_intent_id=None,
        kind="VIDEO",
        title="Sunrise",
        extension="mp4",
        size_bytes=1,
        sha256="0" * 64,
        scan_status="SCANNING",
        created_by=None,
    )
    assert media_prefix(target) == f"{unit}/{asset}/{version}"


def test_the_digest_covers_the_whole_file_and_the_head_its_first_bytes() -> None:
    data = bytes(range(256)) * 9000  # more than one hashing chunk
    handle = io.BytesIO(data)
    handle.seek(17)

    digest, head = _digest_and_head(handle)

    assert digest == hashlib.sha256(data).hexdigest()
    assert head == data[: magic.RESOURCE_HEADER_BYTES]
    assert handle.tell() == 0


def test_a_short_file_has_a_short_head() -> None:
    digest, head = _digest_and_head(io.BytesIO(b"tiny"))
    assert head == b"tiny"
    assert digest == hashlib.sha256(b"tiny").hexdigest()


@pytest.mark.parametrize(("value", "expected"), [(None, None), ("", None), ("ClamAV 1.5.5", "ClamAV 1.5.5")])
def test_text_columns_keep_short_values(value: str | None, expected: str | None) -> None:
    assert _text(value) == expected


def test_text_columns_cut_long_values() -> None:
    assert _text("x" * 500) == "x" * 60


# ---------------------------------------------------------------------------------------------- error codes
class CustomFailure(Exception):
    pass


class HTTPError(Exception):
    pass


class _PrivateFailure(Exception):
    pass


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (ValueError("x"), "VALUE_ERROR"),
        (OSError("x"), "OSERROR"),  # an acronym stays one word
        (TimeoutError(), "TIMEOUT_ERROR"),
        (KeyError("x"), "KEY_ERROR"),
        (CustomFailure(), "CUSTOM_FAILURE"),
        (HTTPError(), "HTTPERROR"),
        (_PrivateFailure(), "WORKER_ERROR"),  # a code starts with a letter
    ],
)
def test_an_exception_becomes_a_stored_error_code(exc: BaseException, expected: str) -> None:
    assert error_code(exc) == expected


def test_an_error_code_is_always_a_valid_code() -> None:
    long_name = type("Very" + "Long" * 40 + "Failure", (Exception,), {})
    accented = type("Fehler" + chr(0xC4) + "rger", (Exception,), {})  # a non-ASCII class name
    digits = type("Error2Fix", (Exception,), {})
    for exc_type in (long_name, accented, digits):
        code = error_code(exc_type())
        assert CODE.match(code), code
    assert error_code(accented()) == "FEHLER_RGER"
    assert error_code(digits()) == "ERROR2_FIX"

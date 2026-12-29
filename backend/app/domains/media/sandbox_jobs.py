"""What the media worker does with the sandbox whatever it is for: hand over a job, check a finished video,
and judge the answers again on this side. The sandbox runs native code on untrusted data, so nothing it says
is taken on trust."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from typing import BinaryIO

from pydantic import ValidationError

from app.domains.media import magic
from app.domains.media.context import MediaContext
from app.domains.media.errors import MediaRejected, SandboxResultInvalid, SandboxUnavailable
from app.domains.media.spool import SandboxRun, Workspace
from app.media_sandbox.decode import DecodeReport, check_decode
from app.media_sandbox.limits import DERIVATIVE_LIMITS, PROBE_LIMITS
from app.media_sandbox.probe import ProbeReport, check_probe
from app.media_sandbox.protocol import (
    PROFILE_SIZES,
    PROTOCOL_VERSION,
    RENDER_OUTPUT,
    DecodeStep,
    DerivativesStep,
    JobEnvelope,
    ProbeStep,
    QaStep,
    QaThresholds,
    RenderProfileName,
    SandboxLimits,
    Step,
    StepResult,
)
from app.media_sandbox.qa import (
    Boxes,
    QaReport,
    box_failures,
    duration_failures,
    format_failures,
    qa_verdict,
)
from app.media_sandbox.runner import DECODE_MIN_TIMEOUT_SECONDS, DECODE_TIME_FACTOR

# The QA step probes the video and analyses it in one more pass (black, frozen pictures, loudness).
QA_MIN_TIMEOUT_SECONDS = 120
QA_TIME_FACTOR = 3
MAX_STEP_SECONDS = 7200
RESULT_SLACK_SECONDS = 60
_HASH_CHUNK = 1024 * 1024


class QaFailed(MediaRejected):
    """A finished video failed QA: its probe, its decode or the checks of docs/phase-2/DESIGN.md section 8."""

    def __init__(self, code: str, report: QaReport | None = None) -> None:
        super().__init__(code)
        self.report = report


# ---------------------------------------------------------------------------------- running a job
async def run_steps(
    ctx: MediaContext, workspace: Workspace, steps: tuple[Step, ...], *, wait_s: float
) -> SandboxRun:
    envelope = JobEnvelope(
        version=PROTOCOL_VERSION, job_id=workspace.job_id, steps=steps, limits=SandboxLimits()
    )
    run = await ctx.spool.run(workspace, envelope, wait_s=wait_s)
    result = run.result
    if result.code == "JOB_INVALID":
        raise RuntimeError("the sandbox refused a job of the worker")  # a bug on one side: bury
    if result.code != "OK":
        raise SandboxUnavailable(result.code)  # SANDBOX_ERROR: an internal error of the sandbox
    if any(step.code == "INPUT_MISSING" for step in result.steps):
        raise SandboxUnavailable("INPUT_MISSING")  # the spool, not what the job is about
    return run


# ---------------------------------------------------------------------------------- a finished video
def check_steps(
    profile: RenderProfileName,
    duration_ms: int,
    *,
    still_ms: int = 0,
    audio: bool = True,
    thresholds: QaThresholds | None = None,
) -> tuple[ProbeStep, DecodeStep, QaStep]:
    """Probe, decode and QA of ``in/render.mp4``."""
    seconds = math.ceil(duration_ms / 1000)
    return (
        ProbeStep(op="probe", input=RENDER_OUTPUT, demuxer="mov", expected_kind="VIDEO"),
        DecodeStep(
            op="decode",
            input=RENDER_OUTPUT,
            demuxer="mov",
            kind="VIDEO",
            timeout_s=min(MAX_STEP_SECONDS, max(DECODE_MIN_TIMEOUT_SECONDS, DECODE_TIME_FACTOR * seconds)),
        ),
        QaStep(
            op="qa",
            input=RENDER_OUTPUT,
            demuxer="mov",
            profile=profile,
            expected_duration_ms=duration_ms,
            still_ms=still_ms,
            audio=audio,
            thresholds=thresholds or QaThresholds(),
            timeout_s=min(MAX_STEP_SECONDS, max(QA_MIN_TIMEOUT_SECONDS, 60 + QA_TIME_FACTOR * seconds)),
        ),
    )


def qa_wait_seconds(steps: Sequence[Step]) -> float:
    """How long the QA job may take at most: every step at its own limit, plus a minute."""
    total = 0.0
    for step in steps:
        if isinstance(step, ProbeStep):
            total += PROBE_LIMITS.timeout_s
        elif isinstance(step, DecodeStep | QaStep):
            total += step.timeout_s
        elif isinstance(step, DerivativesStep):
            total += 2 * DERIVATIVE_LIMITS.timeout_s  # a thumbnail and a preview
    return total + RESULT_SLACK_SECONDS


def _qa_report(step: StepResult) -> QaReport:
    details = dict(step.report)
    details.pop("error", None)  # the excerpt of an error: diagnosis only, never stored
    try:
        return QaReport.model_validate(details)
    except ValidationError:
        raise SandboxResultInvalid("the QA report does not follow the protocol") from None


def judged_video(results: Sequence[StepResult], step: QaStep, boxes: Boxes) -> tuple[ProbeReport, QaReport]:
    """The verdict on a finished video, checked again on this side (``results`` follow ``check_steps``).
    Raises ``QaFailed`` when the video failed its probe, decode or QA, and ``SandboxResultInvalid`` when a
    report contradicts itself, the limits, the plan or the boxes of the worker's own copy (``boxes``)."""
    probed, decoded, judged = results
    if not probed.ok:
        raise QaFailed(probed.code)
    if not decoded.ok:
        raise QaFailed(decoded.code)
    if not judged.ok:
        raise QaFailed(judged.code, _qa_report(judged))
    probe_details, decode_details = dict(probed.report), dict(decoded.report)
    for details in (probe_details, decode_details):
        details.pop("reasons", None)
        details.pop("warnings", None)
    try:
        report = ProbeReport.model_validate(probe_details)
        decode = DecodeReport.model_validate(decode_details)
    except ValidationError:
        raise SandboxResultInvalid("a report does not follow the protocol") from None
    ceilings = SandboxLimits()
    if check_probe(report, "VIDEO", ceilings) or check_decode(decode, "VIDEO", "mov", ceilings):
        raise SandboxResultInvalid("a passed report fails the limits")
    if (report.display_width, report.display_height) != PROFILE_SIZES[step.profile]:
        raise SandboxResultInvalid("the probe does not report the profile's size")
    qa = _qa_report(judged)
    duration_ms = None if decode.duration_s is None else round(decode.duration_s * 1000)
    if (
        qa.format is None
        or qa.analysis is None
        or qa.failures
        or qa.expected_duration_ms != step.expected_duration_ms
        or qa.still_ms != step.still_ms
        or qa.boxes != boxes.types
        or qa.duration_ms != duration_ms
        or duration_ms is None
    ):
        raise SandboxResultInvalid("the QA report does not match its job")
    if (
        format_failures(qa.format, step.profile, audio=step.audio)
        or box_failures(boxes)
        or duration_failures(duration_ms, step)
    ):
        raise SandboxResultInvalid("a passed QA report fails its own checks")
    failures, found = qa_verdict(qa.analysis, duration_ms, step)
    if failures or tuple(found) != qa.warnings:
        raise SandboxResultInvalid("the QA verdict does not follow from its measures")
    return report.model_copy(update={"duration_s": decode.duration_s}), qa


# ---------------------------------------------------------------------------------- files
def head_of(handle: BinaryIO) -> bytes:
    handle.seek(0)
    head = handle.read(magic.RESOURCE_HEADER_BYTES)
    handle.seek(0)
    return head


def digest_of(handle: BinaryIO) -> str:
    handle.seek(0)
    digest = hashlib.sha256()
    while chunk := handle.read(_HASH_CHUNK):
        digest.update(chunk)
    handle.seek(0)
    return digest.hexdigest()


def copy_and_hash(source: BinaryIO, target: BinaryIO, size: int) -> str:
    """Copy ``size`` bytes of ``source`` from its start into ``target`` and hash them; both are rewound."""
    source.seek(0)
    digest = hashlib.sha256()
    copied = 0
    while chunk := source.read(_HASH_CHUNK):
        digest.update(chunk)
        target.write(chunk)
        copied += len(chunk)
    if copied != size:
        raise SandboxResultInvalid("render.mp4 is not the size the result declares")
    target.flush()
    source.seek(0)
    target.seek(0)
    return digest.hexdigest()

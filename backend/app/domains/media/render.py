"""RENDER jobs: one storyboard of a creative project to the next version of the project's output
(docs/phase-2/DESIGN.md sections 5.2, 5.3, 6.3 and 8).

One job, in order, each step failing closed:

1. The render must still be active (anything else: the job is done, nothing changes). A QUEUED render becomes
   RENDERING; a render already RENDERING or in QA is a retry and starts again from the beginning.
2. The storyboard is checked once more against the project's assets as they are now: an input archived,
   rejected or taken out of the selection since the request fails the render (``ASSET_UNAVAILABLE``), and so
   does a project that left EDITING. The timeline becomes a ``RenderStep`` in whole milliseconds and
   percentages; the sandbox checks its rules again.
3. The spool must hold the inputs, the render and its copies, or the job waits (``SpoolFull``). Each input's
   stored original is copied into the spool; its size and SHA-256 must be those recorded when it was accepted
   (``INPUT_INTEGRITY_FAILED`` otherwise: storage served other bytes).
4. The sandbox renders the timeline (a job of its own). The worker checks the result again: the frames and
   segments of the plan, and an MP4 with nothing that looks like a web page. It copies the video into a
   second job directory, out of the first job's reach, and hashes it on the way. The render and the project
   go to QA.
5. clamd scans the video (a detection fails the render). The sandbox probes, decodes and checks it (section
   8) and makes its thumbnail and preview; a probe, decode or QA failure ends the render as ``QA_FAILED``
   with the QA report. The worker validates every report again and recomputes the verdict from the measures
   and from the MP4 boxes of its own copy: a result that disagrees is ``SANDBOX_RESULT_INVALID``.
6. The video and its derivatives are stored in ``kbt-media`` under keys derived from the render (the same on
   every attempt). One transaction then finishes the job (only while this claim holds the lease), checks the
   inputs once more, creates the project's output asset the first time (``RENDER_OUTPUT``, ``RENDERED``),
   adds the version with its inputs (``version_inputs``, with each input's source and licence note as they
   are now), marks the render SUCCEEDED, moves the project from QA to REVIEW, notifies whoever asked for the
   render, queues the version's client preview when the project is linked to a client video (Phase 4,
   ``RENDER_PREVIEW``) and appends the audit event.

A render that fails at any point after the request ends FAILED or QA_FAILED with its code: no version, the
project back to EDITING (back to REVIEW when its latest version is still undecided: the render was requested
in review, and that version is still the one to decide on), the requester notified, an audit event, and
whatever an earlier attempt stored under the render's keys removed (best effort). A render whose job dies
(retries used up, a bug, a lost worker) is failed by ``fail`` (``RENDER_UNAVAILABLE`` or ``RENDER_ERROR``);
``stranded`` finds the active renders that no job will finish, and the worker's reclaim fails them, so no
project stays in QA for good.

Transient failures (storage, clamd, the sandbox, the spool) raise ``TransientMediaError`` and the job is
retried. A rendered version is never SCANNING: it is written once, CLEAN, in the transaction that records it.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from typing import Any, BinaryIO

from pydantic import ValidationError
from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.agents.notifications import NotificationKind, notify, project_link
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.creative.catalog import CatalogEntry, load_catalog
from app.domains.creative.renders import ACTIVE_RENDER_VALUES, RenderStatus, input_versions
from app.domains.creative.status import ProjectStatus, parse_status, require_transition
from app.domains.creative.storyboard import (
    StoryboardInvalid,
    StoryboardSpec,
    ValidatedStoryboard,
    validate_storyboard,
)
from app.domains.media import magic
from app.domains.media.client_previews import linked_video, queue_preview
from app.domains.media.context import MediaContext, all_units, unit_context
from app.domains.media.declarations import FORMATS
from app.domains.media.errors import (
    LeaseLost,
    MediaRejected,
    SandboxResultInvalid,
    SandboxUnavailable,
    StorageUnreachable,
)
from app.domains.media.ingest import scanner_version
from app.domains.media.jobs import ClaimedMediaJob, MediaJobKind, MediaJobStatus, finish, renew_lease
from app.domains.media.limits import MediaLimits
from app.domains.media.scanner import ClamdVersion, ScanKind
from app.domains.media.spool import OUTPUT_ALLOWANCE_BYTES, SandboxRun, SpoolFile, Workspace
from app.infrastructure.models import (
    Asset,
    AssetVersion,
    CreativeProject,
    MediaJob,
    RenderJob,
    ReviewDecision,
    Storyboard,
    VersionInput,
)
from app.infrastructure.storage import BUCKETS, ObjectNotFound, ObjectTooLarge, StorageUnavailable
from app.media_sandbox import derivatives
from app.media_sandbox.decode import DecodeReport, check_decode
from app.media_sandbox.limits import DERIVATIVE_LIMITS, PROBE_LIMITS
from app.media_sandbox.probe import ProbeReport, check_probe, warnings
from app.media_sandbox.protocol import (
    PROFILE_SIZES,
    PROTOCOL_VERSION,
    RENDER_OUTPUT,
    DecodeStep,
    DerivativesStep,
    JobEnvelope,
    JobResult,
    ProbeStep,
    QaStep,
    RenderInput,
    RenderMusic,
    RenderScene,
    RenderStep,
    RenderText,
    SandboxLimits,
    Step,
    StepResult,
    timeline_ms,
)
from app.media_sandbox.qa import (
    Boxes,
    QaReport,
    box_failures,
    boxes_of,
    duration_failures,
    format_failures,
    qa_verdict,
)
from app.media_sandbox.render import OUTPUT_LIMIT_BYTES, plan_segments
from app.media_sandbox.runner import DECODE_MIN_TIMEOUT_SECONDS, DECODE_TIME_FACTOR

log = get_logger("kbt.media.render")

# Ids derived from a render are the same on every attempt: its version, and the project's output asset.
RENDER_NAMESPACE = uuid.UUID("8ad21a88-b994-405d-b0a7-c4c53e389d69")
OUTPUT_NAME = "output.mp4"
OUTPUT_MIME = "video/mp4"
# What each derivative must sniff as, and the type it is stored with.
_DERIVATIVE_FORMATS = {
    derivatives.THUMBNAIL_NAME: ("jpeg", "image/jpeg"),
    derivatives.PREVIEW_NAME: ("mp4", "video/mp4"),
}
# Room a render needs besides its inputs: the video in out/, its private copy, the intermediate segments in
# work/ (each output of a render stops at OUTPUT_LIMIT_BYTES), then the derivatives and their copies.
RENDER_ROOM_BYTES = 3 * OUTPUT_LIMIT_BYTES + OUTPUT_ALLOWANCE_BYTES
# The render step's limit: five times the timeline plus a minute, at least two minutes. The slowest render
# measured (4K60 HEVC 10-bit sources to a vertical video) took about 2.6 times its duration.
RENDER_MIN_TIMEOUT_SECONDS = 120
RENDER_TIME_FACTOR = 5
# The QA step probes the video and analyses it in one more pass (black, frozen pictures, loudness).
QA_MIN_TIMEOUT_SECONDS = 120
QA_TIME_FACTOR = 3
MAX_STEP_SECONDS = 7200
_RESULT_SLACK_SECONDS = 60
_HASH_CHUNK = 1024 * 1024
_TEXT_COLUMN = 60  # scanner_engine, scanner_signatures, ffmpeg_version
# What a field error of the storyboard check says about an input (the asset changed since the request).
_ASSET_CODES = frozenset(
    {"asset_archived", "asset_not_ready", "asset_not_in_project", "asset_bound_to_other_project"}
)
# Active renders failed per reclaim (every minute) because no job will finish them.
STRANDED_BATCH = 50


class RenderOutcome(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    QA_FAILED = "QA_FAILED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"  # the render was no longer active


class QaFailed(MediaRejected):
    """The render output failed QA: its probe, its decode or the checks of section 8."""

    def __init__(self, code: str, report: QaReport | None = None) -> None:
        super().__init__(code)
        self.report = report


@dataclass(frozen=True)
class RenderTarget:
    """What the job needs of its render, read under the unit's RLS context."""

    render_id: uuid.UUID
    business_unit_id: uuid.UUID
    project_id: uuid.UUID
    storyboard_id: uuid.UUID
    profile: str
    status: str
    requested_by: uuid.UUID
    project_output_asset_id: uuid.UUID | None

    @property
    def output_asset_id(self) -> uuid.UUID:
        """The project's output asset: made by its first successful render, under an id derived from it."""
        return self.project_output_asset_id or uuid.uuid5(RENDER_NAMESPACE, f"output-asset/{self.project_id}")

    @property
    def version_id(self) -> uuid.UUID:
        return uuid.uuid5(RENDER_NAMESPACE, f"version/{self.render_id}")

    @property
    def prefix(self) -> str:
        return f"{self.business_unit_id}/{self.output_asset_id}/{self.version_id}"


@dataclass(frozen=True, slots=True)
class StoredInput:
    """Where an input version's original is, and what it was when it was accepted."""

    version_id: uuid.UUID
    extension: str
    storage_key: str | None
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class Source:
    """One input file of the render: its name in the job and the stored original it is copied from."""

    version_id: uuid.UUID
    name: str
    storage_key: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class RenderPlan:
    step: RenderStep
    sources: tuple[Source, ...]
    input_bytes: int
    total_ms: int  # how long the video plays
    still_ms: int  # how long it shows still images alone (section 8)


@dataclass(frozen=True, slots=True)
class RenderedFile:
    """The worker's own copy of the rendered video, in the QA job's in/ directory."""

    handle: BinaryIO
    size: int
    sha256: str


@dataclass(frozen=True)
class Rendered:
    sha256: str
    size_bytes: int
    report: ProbeReport  # the video's probe, with its decoded duration
    probe: dict[str, Any]
    qa_report: QaReport
    scanner: ClamdVersion
    tool_versions: dict[str, str]
    storage_key: str
    thumbnail_key: str
    preview_key: str


@dataclass(frozen=True)
class Failed:
    code: str
    qa_failed: bool = False
    qa_report: QaReport | None = None
    tool_versions: dict[str, str] | None = None


Result = Rendered | Failed


@dataclass
class _Attempt:
    """What one attempt has learnt so far, for a failure's record."""

    tool_versions: dict[str, str] | None = None


# ---------------------------------------------------------------------------------- the plan
def _milliseconds(seconds: Decimal | None) -> int:
    """Stored seconds (at most three decimals) as whole milliseconds, exactly."""
    if seconds is None:
        raise ValueError("a duration the plan needs is unknown")
    scaled = seconds * 1000
    whole = scaled.to_integral_value(rounding=ROUND_DOWN)
    if scaled != whole:
        raise ValueError("a duration has more than three decimals")
    return int(whole)


def _percent(volume: Decimal) -> int:
    """A volume in hundredths (0 to 1) as a whole percentage, exactly."""
    scaled = volume * 100
    whole = scaled.to_integral_value(rounding=ROUND_DOWN)
    if scaled != whole:
        raise ValueError("a volume has more than two decimals")
    return int(whole)


def render_timeout(total_ms: int) -> int:
    seconds = math.ceil(total_ms / 1000)
    return min(MAX_STEP_SECONDS, max(RENDER_MIN_TIMEOUT_SECONDS, 60 + RENDER_TIME_FACTOR * seconds))


def still_ms(step: RenderStep) -> int:
    """How long the timeline shows still images alone: each image scene outside its crossfades. A still is
    frozen by nature; QA judges frozen pictures only in the time that should move."""
    kinds = {item.name: item.kind for item in step.inputs}
    alone = 0
    for index, scene in enumerate(step.scenes):
        if kinds[scene.input] != "IMAGE":
            continue
        outgoing = step.scenes[index + 1].transition_ms if index + 1 < len(step.scenes) else 0
        alone += scene.length_ms - scene.transition_ms - outgoing
    return alone


def build_plan(
    spec: StoryboardSpec,
    checked: ValidatedStoryboard,
    catalog: Mapping[uuid.UUID, CatalogEntry],
    stored: Mapping[uuid.UUID, StoredInput],
) -> RenderPlan:
    """The render of a checked storyboard. Inputs are described from what was recorded when each file was
    accepted (never from the file); seconds become whole milliseconds and volumes whole percentages, exactly.
    Raises ``ValidationError`` when the protocol refuses the plan, ``ValueError`` when an input is not what a
    usable catalog entry always is (a stored original of its kind, with its decoded duration)."""
    names: dict[uuid.UUID, str] = {}
    inputs: list[RenderInput] = []
    sources: list[Source] = []
    for number, version_id in enumerate(input_versions(spec), start=1):
        entry = catalog[version_id]
        file = stored.get(version_id)
        declared = FORMATS.get(file.extension) if file is not None else None
        if file is None or file.storage_key is None or declared is None or declared.kind.value != entry.kind:
            raise ValueError("an input version is not a stored original of its kind")
        name = f"input-{number}.{file.extension}"
        names[version_id] = name
        visual = entry.kind != "AUDIO"
        inputs.append(
            RenderInput.model_validate(
                {
                    "name": name,
                    "kind": entry.kind,
                    "demuxer": declared.demuxer,
                    "display_width": entry.display_width if visual else None,
                    "display_height": entry.display_height if visual else None,
                    "duration_ms": None if entry.kind == "IMAGE" else _milliseconds(entry.duration_s),
                    "has_audio": entry.kind == "AUDIO" or (entry.kind == "VIDEO" and bool(entry.has_audio)),
                }
            )
        )
        sources.append(Source(version_id, name, file.storage_key, file.size_bytes, file.sha256))

    scenes: list[RenderScene] = []
    for index, (scene, timing) in enumerate(zip(spec.scenes, checked.timings, strict=True)):
        crossfade = index > 0 and scene.transition == "CROSSFADE"
        scenes.append(
            RenderScene(
                input=names[scene.asset_version_id],
                start_ms=_milliseconds(timing.start_s),
                length_ms=_milliseconds(timing.length_s),
                fit=scene.fit,
                keep_audio=scene.keep_audio,
                audio_volume_pct=_percent(scene.audio_volume),
                transition="CROSSFADE" if crossfade else "CUT",
                transition_ms=_milliseconds(scene.transition_s) if crossfade else 0,
                text=None
                if scene.text is None
                else RenderText(
                    content=scene.text.content, position=scene.text.position, size=scene.text.size
                ),
            )
        )
    music = None
    if spec.music is not None:
        music = RenderMusic(
            input=names[spec.music.asset_version_id],
            volume_pct=_percent(spec.music.volume),
            fade_in_ms=_milliseconds(spec.music.fade_in_s),
            fade_out_ms=_milliseconds(spec.music.fade_out_s),
        )
    timeline = tuple(scenes)
    total = timeline_ms(timeline)
    step = RenderStep(
        op="render",
        profile=spec.profile.value,
        inputs=tuple(inputs),
        scenes=timeline,
        music=music,
        timeout_s=render_timeout(total),
    )
    return RenderPlan(
        step=step,
        sources=tuple(sources),
        input_bytes=sum(source.size_bytes for source in sources),
        total_ms=total,
        still_ms=still_ms(step),
    )


def qa_steps(plan: RenderPlan) -> tuple[Step, ...]:
    """Probe, decode and QA of the rendered video, then its thumbnail and preview: one sandbox job."""
    seconds = math.ceil(plan.total_ms / 1000)
    common: dict[str, Any] = {"input": RENDER_OUTPUT, "demuxer": "mov"}
    return (
        ProbeStep(op="probe", expected_kind="VIDEO", **common),
        DecodeStep(
            op="decode",
            kind="VIDEO",
            timeout_s=min(MAX_STEP_SECONDS, max(DECODE_MIN_TIMEOUT_SECONDS, DECODE_TIME_FACTOR * seconds)),
            **common,
        ),
        QaStep(
            op="qa",
            profile=plan.step.profile,
            expected_duration_ms=plan.total_ms,
            still_ms=plan.still_ms,
            timeout_s=min(MAX_STEP_SECONDS, max(QA_MIN_TIMEOUT_SECONDS, 60 + QA_TIME_FACTOR * seconds)),
            **common,
        ),
        DerivativesStep(op="derivatives", kind="VIDEO", **common),
    )


def qa_step_of(steps: Sequence[Step]) -> QaStep:
    """The QA step of a job ``qa_steps`` made: the QA report is judged against what it asked for."""
    for step in steps:
        if isinstance(step, QaStep):
            return step
    raise ValueError("the job has no QA step")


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
    return total + _RESULT_SLACK_SECONDS


# ------------------------------------------------------------------------- checking results
def _head(handle: BinaryIO) -> bytes:
    handle.seek(0)
    head = handle.read(magic.RESOURCE_HEADER_BYTES)
    handle.seek(0)
    return head


def accepted_render(run: SandboxRun, step: RenderStep) -> SpoolFile:
    """The video of a render step that succeeded, checked against its plan: the frames and segments the
    sandbox reports must be the plan's, and the file an MP4 with nothing that looks like a web page."""
    [rendered] = run.result.steps
    segments = plan_segments(step.scenes)
    expected = {"frames": sum(segment.frames for segment in segments), "segments": len(segments)}
    if dict(rendered.report) != expected:
        raise SandboxResultInvalid("the render report does not match its plan")
    output = run.outputs[RENDER_OUTPUT]  # the spool accepts no other output of a successful render
    head = _head(output.handle)
    if magic.sniff(head) != "mp4" or magic.has_markup(head):
        raise SandboxResultInvalid("render.mp4 is not an MP4 file")
    return output


def _report(step: StepResult) -> QaReport:
    details = dict(step.report)
    details.pop("error", None)  # the excerpt of an error: diagnosis only, never stored
    try:
        return QaReport.model_validate(details)
    except ValidationError:
        raise SandboxResultInvalid("the QA report does not follow the protocol") from None


def judged_output(result: JobResult, step: QaStep, boxes: Boxes) -> tuple[ProbeReport, QaReport]:
    """The QA job's verdict on the rendered video, checked again on this side (``result`` follows the
    envelope of ``qa_steps``). Raises ``QaFailed`` when the video failed its probe, decode or QA,
    ``MediaRejected`` when its derivatives could not be made, and ``SandboxResultInvalid`` when a report
    contradicts itself, the limits, the plan or the boxes of the worker's own copy (``boxes``)."""
    probed, decoded, judged, made = result.steps
    if not probed.ok:
        raise QaFailed(probed.code)
    if not decoded.ok:
        raise QaFailed(decoded.code)
    if not judged.ok:
        raise QaFailed(judged.code, _report(judged))
    if not made.ok:
        raise MediaRejected(made.code)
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
    qa = _report(judged)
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


def _check_derivative(output: SpoolFile) -> None:
    expected, _ = _DERIVATIVE_FORMATS[output.name]
    if magic.sniff(_head(output.handle)) != expected:
        raise SandboxResultInvalid(f"{output.name} is not a {expected} file")


def _copy_and_hash(source: BinaryIO, target: BinaryIO, size: int) -> str:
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


def _digest(handle: BinaryIO) -> str:
    handle.seek(0)
    digest = hashlib.sha256()
    while chunk := handle.read(_HASH_CHUNK):
        digest.update(chunk)
    handle.seek(0)
    return digest.hexdigest()


def _text(value: str | None) -> str | None:
    return value[:_TEXT_COLUMN] if value else None


def storyboard_failure(exc: StoryboardInvalid) -> str:
    """The render's failure code for a storyboard that no longer fits: an input that changed is
    ``ASSET_UNAVAILABLE``; anything else (a limit lowered since, for one) ``STORYBOARD_INVALID``."""
    codes = {error.code for error in exc.field_errors or ()}
    return "ASSET_UNAVAILABLE" if codes & _ASSET_CODES else "STORYBOARD_INVALID"


def _spec(storyboard: Storyboard) -> StoryboardSpec:
    try:
        return StoryboardSpec.model_validate(storyboard.spec)
    except ValidationError:
        raise MediaRejected("STORYBOARD_INVALID") from None


def _checked(
    spec: StoryboardSpec,
    catalog: Mapping[uuid.UUID, CatalogEntry],
    project_id: uuid.UUID,
    limits: MediaLimits,
) -> ValidatedStoryboard:
    try:
        return validate_storyboard(spec, catalog, project_id=project_id, limits=limits)
    except StoryboardInvalid as exc:
        raise MediaRejected(storyboard_failure(exc)) from None


# ---------------------------------------------------------------------------------- the job
class RenderProcessor:
    def __init__(self, ctx: MediaContext) -> None:
        self.ctx = ctx

    async def handle(self, job: ClaimedMediaJob) -> RenderOutcome:
        """Process one RENDER job; returns a ``RenderOutcome``. Raises ``TransientMediaError`` (retry),
        ``LeaseLost`` (stop), or anything else for a bug (the worker buries the job: RENDER_ERROR)."""
        if job.business_unit_id is None or job.target_id is None:
            raise ValueError("a RENDER job names its business unit and its render")
        target = await self._load_target(job.business_unit_id, job.target_id)
        if target is None or target.status not in ACTIVE_RENDER_VALUES:
            async with self.ctx.database.session(rls=unit_context(job.business_unit_id)) as session:
                await self._finish(session, job)
                await session.commit()
            return RenderOutcome.SKIPPED
        await self._start(job, target)
        attempt = _Attempt()
        result: Result
        try:
            result = await self._process(job, target, attempt)
        except QaFailed as exc:
            result = Failed(
                exc.code, qa_failed=True, qa_report=exc.report, tool_versions=attempt.tool_versions
            )
        except MediaRejected as exc:
            if isinstance(exc, SandboxResultInvalid):
                # A sandbox that breaks the protocol may be compromised: worth an operator's attention.
                log.error("sandbox_result_invalid", render_id=str(target.render_id), detail=exc.detail)
            result = Failed(exc.code, tool_versions=attempt.tool_versions)
        try:
            recorded = await self._record(job, target, result)
        except LeaseLost:
            if isinstance(result, Rendered):
                await self._discard_if_failed(target)  # what this run stored may belong to no version
            raise
        outcome = _outcome(recorded) if recorded is not None else RenderOutcome.SKIPPED
        log.info(
            "render_done",
            render_id=str(target.render_id),
            outcome=outcome,
            code=recorded.code if isinstance(recorded, Failed) else None,
        )
        if isinstance(recorded, Failed):
            await self._discard(target)  # whatever an attempt stored under the render's keys
        elif recorded is None and isinstance(result, Rendered):
            await self._discard_if_failed(target)
        return outcome

    async def fail(self, *, business_unit_id: uuid.UUID, render_id: uuid.UUID, code: str) -> bool:
        """Fail a render whose job is dead (retries used up, a bug, a lost worker). True when it was still
        active; the project goes back as any failed render's does (``_status_after_failure``)."""
        target = await self._load_target(business_unit_id, render_id)
        if target is None or target.status not in ACTIVE_RENDER_VALUES:
            return False
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            uow = UnitOfWork(session, self.ctx.audit)
            recorded = await self._apply(uow, target, Failed(code))
            await uow.commit()
        log.warning("render_failed", render_id=str(render_id), code=code, applied=recorded is not None)
        if recorded is not None:
            await self._discard(target)
        return recorded is not None

    async def stranded(self, *, limit: int = STRANDED_BATCH) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """Active renders that no RENDER job will finish (none is QUEUED or RUNNING: it died and the failure
        did not follow, or it is gone), oldest first, as ``(business_unit_id, render_id)``. The API inserts a
        render and its job in one transaction, so a live render always has its job."""
        rls = await all_units(self.ctx.database)
        if rls is None:
            return []
        live_job = exists().where(
            MediaJob.kind == MediaJobKind.RENDER.value,
            MediaJob.target_id == RenderJob.id,
            MediaJob.status.in_((MediaJobStatus.QUEUED.value, MediaJobStatus.RUNNING.value)),
        )
        async with self.ctx.database.session(rls=rls) as session:
            rows = await session.execute(
                select(RenderJob.business_unit_id, RenderJob.id)
                .where(RenderJob.status.in_(ACTIVE_RENDER_VALUES), ~live_job)
                .order_by(RenderJob.created_at)
                .limit(limit)
            )
            return [(unit_id, render_id) for unit_id, render_id in rows.all()]

    # ------------------------------------------------------------------ the lease and the render's status
    async def _finish(self, session: AsyncSession, job: ClaimedMediaJob) -> None:
        """Mark the job DONE in the transaction that records its outcome, only while this claim holds it."""
        if not await finish(session, job, now=self.ctx.clock.now()):
            raise LeaseLost()

    async def _hold_lease(self, session: AsyncSession, job: ClaimedMediaJob) -> None:
        """Renew the lease in the transaction that writes something; a lost lease writes nothing. Renewed just
        before the outputs are stored, it also keeps another claim from starting while they are."""
        held = await renew_lease(
            session, job, now=self.ctx.clock.now(), lease_seconds=self.ctx.settings.media_job_lease_seconds
        )
        if not held:
            raise LeaseLost()

    async def _renew(self, job: ClaimedMediaJob, target: RenderTarget) -> None:
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            await self._hold_lease(session, job)
            await session.commit()

    async def _start(self, job: ClaimedMediaJob, target: RenderTarget) -> None:
        """A QUEUED render is RENDERING from now; one already started (an earlier attempt) stays as it is."""
        now = self.ctx.clock.now()
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            await self._hold_lease(session, job)
            await session.execute(
                update(RenderJob)
                .where(RenderJob.id == target.render_id, RenderJob.status == RenderStatus.QUEUED.value)
                .values(status=RenderStatus.RENDERING.value, started_at=now, updated_at=now)
                .execution_options(synchronize_session=False)
            )
            await session.commit()

    async def _enter_qa(self, job: ClaimedMediaJob, target: RenderTarget) -> None:
        """The render and its project are in QA once the video is made (a retry may find them there)."""
        now = self.ctx.clock.now()
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            await self._hold_lease(session, job)
            project = await _locked_project(session, target.project_id)
            changed = await session.execute(
                update(RenderJob)
                .where(
                    RenderJob.id == target.render_id,
                    RenderJob.status.in_((RenderStatus.RENDERING.value, RenderStatus.QA.value)),
                )
                .values(status=RenderStatus.QA.value, updated_at=now)
                .execution_options(synchronize_session=False)
            )
            if int(getattr(changed, "rowcount", 0) or 0) != 1:
                raise LeaseLost()  # decided by someone else: this attempt writes nothing more
            status = parse_status(project.status) if project is not None else None
            if project is None or status not in (ProjectStatus.EDITING, ProjectStatus.QA):
                raise MediaRejected("PROJECT_STATUS_CHANGED")
            if status is ProjectStatus.EDITING:
                require_transition(project.status, ProjectStatus.QA)
                project.status = ProjectStatus.QA.value
                project.version += 1
                project.updated_at = now
            await session.commit()

    async def _load_target(self, business_unit_id: uuid.UUID, render_id: uuid.UUID) -> RenderTarget | None:
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            row = (
                await session.execute(
                    select(RenderJob, CreativeProject.output_asset_id)
                    .join(CreativeProject, CreativeProject.id == RenderJob.project_id)
                    .where(RenderJob.id == render_id)
                )
            ).one_or_none()
        if row is None:
            return None
        render, output_asset_id = row
        return RenderTarget(
            render_id=render.id,
            business_unit_id=render.business_unit_id,
            project_id=render.project_id,
            storyboard_id=render.storyboard_id,
            profile=render.profile,
            status=render.status,
            requested_by=render.requested_by,
            project_output_asset_id=output_asset_id,
        )

    # ------------------------------------------------------------------ processing
    async def _process(self, job: ClaimedMediaJob, target: RenderTarget, attempt: _Attempt) -> Rendered:
        plan = await self._plan(target)
        spool = self.ctx.spool
        spool.ensure_space(plan.input_bytes + RENDER_ROOM_BYTES)
        workspace, video = await self._render(job, target, plan, attempt)
        try:
            scanner = await self._scan(video)
            steps = qa_steps(plan)
            run = await self._run(workspace, steps, wait_s=qa_wait_seconds(steps))
            report, qa_report = judged_output(run.result, qa_step_of(steps), boxes_of(video.handle.fileno()))
            for output in run.outputs.values():
                _check_derivative(output)
            await self._renew(job, target)
            keys = await self._store(target, video, run)
        finally:
            spool.remove(workspace)
        return Rendered(
            sha256=video.sha256,
            size_bytes=video.size,
            report=report,
            probe={**report.model_dump(mode="json"), "warnings": warnings(report)},
            qa_report=qa_report,
            scanner=scanner,
            tool_versions=attempt.tool_versions or {},
            storage_key=keys[OUTPUT_NAME],
            thumbnail_key=keys[derivatives.THUMBNAIL_NAME],
            preview_key=keys[derivatives.PREVIEW_NAME],
        )

    async def _plan(self, target: RenderTarget) -> RenderPlan:
        limits = self.ctx.settings.media_limits
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            project = (
                await session.execute(select(CreativeProject).where(CreativeProject.id == target.project_id))
            ).scalar_one()
            storyboard = (
                await session.execute(
                    select(Storyboard).where(
                        Storyboard.id == target.storyboard_id, Storyboard.project_id == project.id
                    )
                )
            ).scalar_one()
            if parse_status(project.status) not in (ProjectStatus.EDITING, ProjectStatus.QA):
                raise MediaRejected("PROJECT_STATUS_CHANGED")
            spec = _spec(storyboard)
            if spec.profile.value != target.profile:
                raise MediaRejected("STORYBOARD_INVALID")
            catalog = await load_catalog(session, project)
            checked = _checked(spec, catalog, project.id, limits)
            rows = await session.execute(
                select(
                    AssetVersion.id,
                    AssetVersion.extension,
                    AssetVersion.storage_key,
                    AssetVersion.size_bytes,
                    AssetVersion.sha256,
                ).where(AssetVersion.id.in_(input_versions(spec)))
            )
            stored = {
                row.id: StoredInput(row.id, row.extension, row.storage_key, row.size_bytes, row.sha256)
                for row in rows
            }
        try:
            return build_plan(spec, checked, catalog, stored)
        except ValidationError as exc:
            # The storyboard passed its own checks; the protocol's are stricter somewhere (a picture smaller
            # than 2 px, for one). Worth an operator's attention.
            log.error("render_plan_invalid", render_id=str(target.render_id), errors=exc.error_count())
            raise MediaRejected("RENDER_PLAN_INVALID") from None

    async def _render(
        self, job: ClaimedMediaJob, target: RenderTarget, plan: RenderPlan, attempt: _Attempt
    ) -> tuple[Workspace, RenderedFile]:
        """Render the plan; returns the QA job's workspace holding the worker's copy of the video. The
        render's own workspace (inputs, the sandbox's output) is removed before this returns."""
        spool = self.ctx.spool
        workspace = spool.open_workspace()
        try:
            for source in plan.sources:
                await self._download(source, workspace.create_input(source.name))
            run = await self._run(workspace, (plan.step,), wait_s=plan.step.timeout_s + _RESULT_SLACK_SECONDS)
            attempt.tool_versions = dict(run.result.tool_versions)
            [rendered] = run.result.steps
            if not rendered.ok:
                raise MediaRejected(rendered.code)
            output = accepted_render(run, plan.step)
            qa_workspace = spool.open_workspace()
            try:
                copy = qa_workspace.create_input(RENDER_OUTPUT)
                digest = await asyncio.to_thread(_copy_and_hash, output.handle, copy, output.size)
                await self._enter_qa(job, target)
            except BaseException:
                spool.remove(qa_workspace)
                raise
            return qa_workspace, RenderedFile(copy, output.size, digest)
        finally:
            spool.remove(workspace)

    async def _download(self, source: Source, handle: BinaryIO) -> None:
        try:
            size = await self.ctx.storage.download_into(
                BUCKETS.media, source.storage_key, handle, max_bytes=source.size_bytes
            )
        except ObjectNotFound:
            log.error("render_input_missing", version_id=str(source.version_id))
            raise MediaRejected("INPUT_NOT_FOUND") from None
        except ObjectTooLarge:
            size = -1
        except StorageUnavailable as exc:
            raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc
        if size != source.size_bytes or await asyncio.to_thread(_digest, handle) != source.sha256:
            # Storage served other bytes than the ones accepted: corruption, or someone else's hand.
            log.error("render_input_integrity_failed", version_id=str(source.version_id))
            raise MediaRejected("INPUT_INTEGRITY_FAILED")

    async def _run(self, workspace: Workspace, steps: tuple[Step, ...], *, wait_s: float) -> SandboxRun:
        envelope = JobEnvelope(
            version=PROTOCOL_VERSION, job_id=workspace.job_id, steps=steps, limits=SandboxLimits()
        )
        run = await self.ctx.spool.run(workspace, envelope, wait_s=wait_s)
        result = run.result
        if result.code == "JOB_INVALID":
            raise RuntimeError("the sandbox refused a job of the worker")  # a bug on one side: bury
        if result.code != "OK":
            raise SandboxUnavailable(result.code)  # SANDBOX_ERROR: an internal error of the sandbox
        if any(step.code == "INPUT_MISSING" for step in result.steps):
            raise SandboxUnavailable("INPUT_MISSING")  # the spool, not the render
        return run

    async def _scan(self, video: RenderedFile) -> ClamdVersion:
        scanner = await scanner_version(self.ctx)
        verdict = await self.ctx.clamd.scan(video.handle, max_bytes=video.size)
        video.handle.seek(0)
        if verdict.kind is ScanKind.INFECTED:
            # Made by the sandbox from clean inputs: a compromised sandbox, or a false positive.
            log.error("render_output_detected", signature=verdict.signature)
            raise MediaRejected("RENDER_OUTPUT_INFECTED")
        if verdict.kind is not ScanKind.CLEAN:
            raise MediaRejected("RENDER_OUTPUT_UNSCANNABLE")
        return scanner

    async def _store(self, target: RenderTarget, video: RenderedFile, run: SandboxRun) -> dict[str, str]:
        keys = {OUTPUT_NAME: f"{target.prefix}/{OUTPUT_NAME}"}
        await self._upload(keys[OUTPUT_NAME], video.handle, OUTPUT_MIME)
        for name, output in run.outputs.items():
            keys[name] = f"{target.prefix}/{name}"
            await self._upload(keys[name], output.handle, _DERIVATIVE_FORMATS[name][1])
        return keys

    async def _upload(self, key: str, handle: BinaryIO, content_type: str) -> None:
        try:
            await self.ctx.storage.upload_from(BUCKETS.media, key, handle, content_type=content_type)
        except StorageUnavailable as exc:
            raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc

    # ------------------------------------------------------------------ recording the outcome
    async def _record(self, job: ClaimedMediaJob, target: RenderTarget, result: Result) -> Result | None:
        """Finish the job and record how the render ended in one transaction. Returns what was recorded (a
        success can still fail the final check of its inputs), None when the render was already decided."""
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            await self._finish(session, job)
            uow = UnitOfWork(session, self.ctx.audit)
            recorded = await self._apply(uow, target, result)
            await uow.commit()
        return recorded

    async def _apply(self, uow: UnitOfWork, target: RenderTarget, result: Result) -> Result | None:
        session = uow.session
        now = self.ctx.clock.now()
        # The project row first, as the API's render requests and selection changes take it.
        project = await _locked_project(session, target.project_id)
        render = (
            await session.execute(
                select(RenderJob)
                .where(RenderJob.id == target.render_id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if project is None or render is None or render.status not in ACTIVE_RENDER_VALUES:
            return None
        if isinstance(result, Rendered):
            checked = await self._final_check(session, project, render)
            if isinstance(checked, Failed):
                result = Failed(checked.code, tool_versions=result.tool_versions)
            else:
                await self._apply_success(uow, project, render, target, result, checked, now)
                return result
        await self._apply_failure(uow, project, render, result, now)
        return result

    async def _final_check(
        self, session: AsyncSession, project: CreativeProject, render: RenderJob
    ) -> Failed | tuple[StoryboardSpec, dict[uuid.UUID, CatalogEntry]]:
        """The inputs once more, locked until the version is recorded: what it records as its inputs were
        usable when it was recorded."""
        if project.status != ProjectStatus.QA.value:
            return Failed("PROJECT_STATUS_CHANGED")
        storyboard = (
            await session.execute(select(Storyboard).where(Storyboard.id == render.storyboard_id))
        ).scalar_one()
        try:
            spec = _spec(storyboard)
            catalog = await load_catalog(session, project, lock=True)
            _checked(spec, catalog, project.id, self.ctx.settings.media_limits)
        except MediaRejected as exc:
            return Failed(exc.code)
        return spec, catalog

    async def _apply_success(
        self,
        uow: UnitOfWork,
        project: CreativeProject,
        render: RenderJob,
        target: RenderTarget,
        result: Rendered,
        checked: tuple[StoryboardSpec, dict[uuid.UUID, CatalogEntry]],
        now: datetime,
    ) -> None:
        session = uow.session
        spec, catalog = checked
        asset_id = target.output_asset_id
        if project.output_asset_id is None:
            asset = Asset(
                id=asset_id,
                business_unit_id=project.business_unit_id,
                kind="RENDER_OUTPUT",
                title=project.title,
                description=None,
                tags=[],
                status="READY",
                current_version_id=None,
                source="RENDERED",
                license_note=None,
                rights_status="UNCONFIRMED",
                rights_decided_by=None,
                rights_decided_at=None,
                rights_note=None,
                bound_project_id=None,
                original_filename=None,
                created_by=None,
                archived_at=None,
                archived_by=None,
                archive_reason=None,
                created_at=now,
                updated_at=now,
                version=1,
            )
            session.add(asset)
            await session.flush()
            project.output_asset_id = asset_id
            created = True
        elif project.output_asset_id == asset_id:
            asset = (
                await session.execute(
                    select(Asset).where(Asset.id == asset_id).with_for_update(key_share=True)
                )
            ).scalar_one()
            created = False
        else:  # the keys were derived from another asset than the project's: a bug, fail loudly
            raise RuntimeError("the render was stored for another output asset than the project's")
        latest = (
            await session.execute(
                select(func.max(AssetVersion.version_number)).where(AssetVersion.asset_id == asset_id)
            )
        ).scalar_one_or_none()
        report = result.report
        version = AssetVersion(
            id=target.version_id,
            business_unit_id=project.business_unit_id,
            asset_id=asset_id,
            version_number=(latest or 0) + 1,
            provenance="RENDER",
            upload_intent_id=None,
            render_job_id=render.id,
            sha256=result.sha256,
            size_bytes=result.size_bytes,
            mime_type=OUTPUT_MIME,
            extension="mp4",
            scan_status="CLEAN",
            reason_code=None,
            probe=result.probe,
            duration_seconds=None if report.duration_s is None else Decimal(str(round(report.duration_s, 3))),
            display_width=report.display_width,
            display_height=report.display_height,
            has_audio=report.has_audio,
            hdr=report.hdr,
            storage_key=result.storage_key,
            thumbnail_key=result.thumbnail_key,
            preview_key=result.preview_key,
            quarantine_key=None,
            scanner_engine=_text(result.scanner.engine),
            scanner_signatures=_text(result.scanner.signatures),
            scanner_signature_date=result.scanner.signature_date,
            ffmpeg_version=_text(result.tool_versions.get("ffmpeg")),
            created_at=now,
            updated_at=now,
            processed_at=now,
        )
        session.add(version)
        await session.flush()
        used = input_versions(spec)
        rows = await session.execute(
            select(Asset.id, Asset.license_note).where(
                Asset.id.in_({catalog[version_id].asset_id for version_id in used})
            )
        )
        notes: dict[uuid.UUID, str | None] = dict(rows.all())  # the licence notes as they are now
        for version_id in used:
            entry = catalog[version_id]
            session.add(
                VersionInput(
                    output_version_id=version.id,
                    input_version_id=version_id,
                    business_unit_id=project.business_unit_id,
                    input_asset_id=entry.asset_id,
                    input_kind=entry.kind,
                    source_at_render=entry.source,
                    license_note_at_render=notes.get(entry.asset_id),
                )
            )
        asset.current_version_id = version.id
        asset.status = "READY"
        asset.updated_at = now
        if not created:
            asset.version += 1
        # Before the project moves: app.guard_project_update lets the worker into REVIEW only with an
        # undecided current version to review.
        await session.flush()
        render.status = RenderStatus.SUCCEEDED.value
        render.output_version_id = version.id
        render.qa_report = result.qa_report.model_dump(mode="json")
        render.tool_versions = dict(result.tool_versions)
        render.finished_at = now
        render.updated_at = now
        status_from = project.status
        require_transition(project.status, ProjectStatus.REVIEW)
        project.status = ProjectStatus.REVIEW.value
        project.version += 1
        project.updated_at = now
        await session.flush()
        # A studio project linked to a client video: the version's watermarked preview (Phase 4, section
        # 5.11), queued with the version. The project row is locked, so a link made meanwhile waits for this
        # transaction and then queues the preview itself (ClientVideoService).
        video_id = await linked_video(session, project.id)
        if video_id is not None:
            await queue_preview(
                session,
                business_unit_id=project.business_unit_id,
                client_video_id=video_id,
                asset_version_id=version.id,
                requested_by=None,
                now=now,
            )
        await notify(
            session,
            business_unit_id=project.business_unit_id,
            recipients=[render.requested_by],
            kind=NotificationKind.RENDER_SUCCEEDED,
            title="Render selesai",
            body=f"{project.title} v{version.version_number}",
            link_path=project_link(project.id),
            now=now,
        )
        uow.record(
            _event(
                project,
                "creative.render.succeeded",
                Outcome.SUCCESS,
                None,
                {
                    "render_job_id": str(render.id),
                    "storyboard_id": str(render.storyboard_id),
                    "output_asset_id": str(asset_id),
                    "output_version_id": str(version.id),
                    "version_number": version.version_number,
                    "size_bytes": result.size_bytes,
                    "duration_ms": result.qa_report.duration_ms,
                    "warnings": [*result.probe["warnings"], *result.qa_report.warnings],
                    "inputs": len(used),
                    "ffmpeg_version": result.tool_versions.get("ffmpeg"),
                    "scanner_signatures": result.scanner.signatures,
                    "status_from": status_from,
                    "status_to": project.status,
                    "version": project.version,
                },
            )
        )

    async def _apply_failure(
        self, uow: UnitOfWork, project: CreativeProject, render: RenderJob, result: Failed, now: datetime
    ) -> None:
        session = uow.session
        render.status = (RenderStatus.QA_FAILED if result.qa_failed else RenderStatus.FAILED).value
        render.failure_code = result.code
        render.qa_report = None if result.qa_report is None else result.qa_report.model_dump(mode="json")
        render.tool_versions = result.tool_versions
        render.finished_at = now
        render.updated_at = now
        status_from = project.status
        status_to = await _status_after_failure(session, project)
        if status_to is not None:
            require_transition(project.status, status_to)
            project.status = status_to.value
            project.version += 1
            project.updated_at = now
        await session.flush()
        await notify(
            session,
            business_unit_id=project.business_unit_id,
            recipients=[render.requested_by],
            kind=NotificationKind.RENDER_FAILED,
            title="Render gagal",
            body=f"{project.title} (kode {result.code})",
            link_path=project_link(project.id),
            now=now,
        )
        uow.record(
            _event(
                project,
                "creative.render.failed",
                Outcome.FAILED,
                result.code,
                {
                    "render_job_id": str(render.id),
                    "storyboard_id": str(render.storyboard_id),
                    "status": render.status,
                    "failures": [] if result.qa_report is None else list(result.qa_report.failures),
                    "status_from": status_from,
                    "status_to": project.status,
                    "version": project.version,
                },
            )
        )

    # ------------------------------------------------------------------ after the outcome
    async def _discard(self, target: RenderTarget) -> None:
        """Best effort, once the render ended otherwise than SUCCEEDED (an end is final): remove what an
        attempt whose outcome was never recorded may have stored under the render's keys."""
        for name in (OUTPUT_NAME, *_DERIVATIVE_FORMATS):
            try:
                await self.ctx.storage.delete(BUCKETS.media, f"{target.prefix}/{name}")
            except StorageUnavailable as exc:
                # The message is an error code or class name only (StorageError).
                log.warning("render_leftovers_kept", prefix=target.prefix, error=str(exc)[:60])
                return

    async def _discard_if_failed(self, target: RenderTarget) -> None:
        """After a run that stored a video could not record it: if the render ended otherwise meanwhile, what
        the run stored is removed. A render still active keeps the objects (its next attempt overwrites the
        same keys); a SUCCEEDED one owns them."""
        current = await self._load_target(target.business_unit_id, target.render_id)
        if current is not None and current.status in (
            RenderStatus.FAILED.value,
            RenderStatus.QA_FAILED.value,
        ):
            await self._discard(current)


async def _status_after_failure(session: AsyncSession, project: CreativeProject) -> ProjectStatus | None:
    """Where a failed render leaves its project (DESIGN section 5.2); None: where it is. Back in REVIEW while
    the output's current version is undecided: the render was requested in review (one active render per
    project; a decision needs REVIEW, so nothing decided it meanwhile) and that version is still the one to
    decide on. Otherwise QA goes back to EDITING, and a render that failed before QA leaves EDITING as it is:
    no version yet, or the latest was decided (changes requested, or approved and reopened)."""
    status = parse_status(project.status)
    if status not in (ProjectStatus.EDITING, ProjectStatus.QA):
        return None
    if project.output_asset_id is not None:
        decided = select(ReviewDecision.id).where(ReviewDecision.version_id == Asset.current_version_id)
        awaiting = await session.execute(
            select(Asset.id).where(
                Asset.id == project.output_asset_id,
                Asset.current_version_id.is_not(None),
                ~decided.exists(),
            )
        )
        if awaiting.first() is not None:
            return ProjectStatus.REVIEW
    return ProjectStatus.EDITING if status is ProjectStatus.QA else None


async def _locked_project(session: AsyncSession, project_id: uuid.UUID) -> CreativeProject | None:
    return (
        await session.execute(
            select(CreativeProject)
            .where(CreativeProject.id == project_id)
            .with_for_update(key_share=True)  # FOR NO KEY UPDATE, as the API takes it
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def _event(
    project: CreativeProject, action: str, outcome: Outcome, reason: str | None, metadata: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type="creative_project",
        resource_id=str(project.id),
        outcome=outcome,
        actor_type=ActorType.SYSTEM,
        business_unit_id=project.business_unit_id,
        reason_code=reason,
        metadata=metadata,
    )


def _outcome(result: Result) -> RenderOutcome:
    if isinstance(result, Rendered):
        return RenderOutcome.SUCCEEDED
    return RenderOutcome.QA_FAILED if result.qa_failed else RenderOutcome.FAILED


__all__ = [
    "RENDER_NAMESPACE",
    "Failed",
    "QaFailed",
    "RenderOutcome",
    "RenderPlan",
    "RenderProcessor",
    "RenderTarget",
    "Rendered",
    "accepted_render",
    "build_plan",
    "judged_output",
    "qa_step_of",
    "qa_steps",
    "render_timeout",
    "still_ms",
    "storyboard_failure",
]

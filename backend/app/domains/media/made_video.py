"""A video the application made becomes a file of the library, whoever made it: a render of a storyboard
(``render``) or a final automatic video (``video_final``).

Its inputs are fetched as they were accepted, the video is scanned, its thumbnail and preview are made in the
job that checks it, and the three files are stored next to each other. The log names are those of the runbook
(docs/runbooks/MEDIA_OPERATIONS.md section 5)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, BinaryIO, Final

from app.core.logging import get_logger
from app.domains.media import magic
from app.domains.media.context import MediaContext
from app.domains.media.errors import MediaRejected, SandboxResultInvalid, StorageUnreachable
from app.domains.media.ingest import scanner_version
from app.domains.media.sandbox_jobs import digest_of, head_of, judged_video
from app.domains.media.scanner import ClamdVersion, ScanKind
from app.domains.media.spool import SandboxRun, SpoolFile
from app.infrastructure.models import Asset, AssetVersion
from app.infrastructure.storage import BUCKETS, ObjectNotFound, ObjectTooLarge, StorageUnavailable
from app.media_sandbox import derivatives
from app.media_sandbox.probe import ProbeReport, warnings
from app.media_sandbox.protocol import RENDER_OUTPUT, DerivativesStep, JobResult, QaStep, Step
from app.media_sandbox.qa import Boxes, QaReport

log = get_logger("kbt.media.render")

OUTPUT_NAME: Final = "output.mp4"
OUTPUT_MIME: Final = "video/mp4"
# What each derivative must sniff as, and the type it is stored with.
DERIVATIVE_FORMATS: Final = {
    derivatives.THUMBNAIL_NAME: ("jpeg", "image/jpeg"),
    derivatives.PREVIEW_NAME: ("mp4", "video/mp4"),
}
_TEXT_COLUMN: Final = 60  # scanner_engine, scanner_signatures, ffmpeg_version


@dataclass(frozen=True, slots=True)
class Source:
    """One input file: its name in the job and the stored original it is copied from."""

    version_id: uuid.UUID
    name: str
    storage_key: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class MadeVideo:
    """The worker's own copy of the video, in the in/ directory of the job that checks it."""

    handle: BinaryIO
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class StoredVideo:
    storage_key: str
    thumbnail_key: str
    preview_key: str


def with_derivatives(checks: Sequence[Step]) -> tuple[Step, ...]:
    """``checks`` of ``in/render.mp4``, then its thumbnail and preview: one sandbox job."""
    return (*checks, DerivativesStep(op="derivatives", kind="VIDEO", input=RENDER_OUTPUT, demuxer="mov"))


def judged_output(result: JobResult, step: QaStep, boxes: Boxes) -> tuple[ProbeReport, QaReport]:
    """``judged_video`` for a job of ``with_derivatives``. Raises ``MediaRejected`` as well when the video's
    derivatives could not be made."""
    *checks, made = result.steps
    judged = judged_video(checks, step, boxes)
    if not made.ok:
        raise MediaRejected(made.code)
    return judged


def check_derivative(output: SpoolFile) -> None:
    expected, _ = DERIVATIVE_FORMATS[output.name]
    if magic.sniff(head_of(output.handle)) != expected:
        raise SandboxResultInvalid(f"{output.name} is not a {expected} file")


def _column_text(value: str | None) -> str | None:
    return value[:_TEXT_COLUMN] if value else None


def probe_of(report: ProbeReport) -> dict[str, Any]:
    """The probe as an asset version keeps it."""
    return {**report.model_dump(mode="json"), "warnings": warnings(report)}


def made_version(
    version_id: uuid.UUID,
    asset: Asset,
    *,
    number: int,
    provenance: str,
    sha256: str,
    size_bytes: int,
    report: ProbeReport,
    probe: dict[str, Any],
    scanner: ClamdVersion,
    stored: StoredVideo,
    ffmpeg: str | None,
    now: datetime,
) -> AssetVersion:
    """The clean version of ``asset`` that this file is; the caller says what it came from."""
    return AssetVersion(
        id=version_id,
        business_unit_id=asset.business_unit_id,
        asset_id=asset.id,
        version_number=number,
        provenance=provenance,
        upload_intent_id=None,
        render_job_id=None,
        video_final_id=None,
        sha256=sha256,
        size_bytes=size_bytes,
        mime_type=OUTPUT_MIME,
        extension="mp4",
        scan_status="CLEAN",
        reason_code=None,
        probe=probe,
        duration_seconds=None if report.duration_s is None else Decimal(str(round(report.duration_s, 3))),
        display_width=report.display_width,
        display_height=report.display_height,
        has_audio=report.has_audio,
        hdr=report.hdr,
        storage_key=stored.storage_key,
        thumbnail_key=stored.thumbnail_key,
        preview_key=stored.preview_key,
        quarantine_key=None,
        scanner_engine=_column_text(scanner.engine),
        scanner_signatures=_column_text(scanner.signatures),
        scanner_signature_date=scanner.signature_date,
        ffmpeg_version=_column_text(ffmpeg),
        created_at=now,
        updated_at=now,
        processed_at=now,
    )


async def fetch(ctx: MediaContext, source: Source, handle: BinaryIO) -> None:
    """Copy a stored original into the job; it must be the bytes that were accepted."""
    try:
        size = await ctx.storage.download_into(
            BUCKETS.media, source.storage_key, handle, max_bytes=source.size_bytes
        )
    except ObjectNotFound:
        log.error("render_input_missing", version_id=str(source.version_id))
        raise MediaRejected("INPUT_NOT_FOUND") from None
    except ObjectTooLarge:
        size = -1
    except StorageUnavailable as exc:
        raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc
    if size != source.size_bytes or await asyncio.to_thread(digest_of, handle) != source.sha256:
        # Storage served other bytes than the ones accepted: corruption, or someone else's hand.
        log.error("render_input_integrity_failed", version_id=str(source.version_id))
        raise MediaRejected("INPUT_INTEGRITY_FAILED")


async def scan_made(ctx: MediaContext, video: MadeVideo) -> ClamdVersion:
    scanner = await scanner_version(ctx)
    verdict = await ctx.clamd.scan(video.handle, max_bytes=video.size)
    video.handle.seek(0)
    if verdict.kind is ScanKind.INFECTED:
        # Made by the sandbox from clean inputs: a compromised sandbox, or a false positive.
        log.error("render_output_detected", signature=verdict.signature)
        raise MediaRejected("RENDER_OUTPUT_INFECTED")
    if verdict.kind is not ScanKind.CLEAN:
        raise MediaRejected("RENDER_OUTPUT_UNSCANNABLE")
    return scanner


async def store(ctx: MediaContext, prefix: str, video: MadeVideo, run: SandboxRun) -> StoredVideo:
    """The video and the derivatives ``run`` made, under ``prefix``."""
    video.handle.seek(0)
    await _upload(ctx, f"{prefix}/{OUTPUT_NAME}", video.handle, OUTPUT_MIME)
    for name, output in run.outputs.items():
        await _upload(ctx, f"{prefix}/{name}", output.handle, DERIVATIVE_FORMATS[name][1])
    return StoredVideo(
        f"{prefix}/{OUTPUT_NAME}",
        f"{prefix}/{derivatives.THUMBNAIL_NAME}",
        f"{prefix}/{derivatives.PREVIEW_NAME}",
    )


async def _upload(ctx: MediaContext, key: str, handle: BinaryIO, content_type: str) -> None:
    try:
        await ctx.storage.upload_from(BUCKETS.media, key, handle, content_type=content_type)
    except StorageUnavailable as exc:
        raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc


async def discard(ctx: MediaContext, prefix: str) -> None:
    """Best effort: remove what an attempt whose outcome was never recorded may have stored."""
    for name in (OUTPUT_NAME, *DERIVATIVE_FORMATS):
        try:
            await ctx.storage.delete(BUCKETS.media, f"{prefix}/{name}")
        except StorageUnavailable as exc:
            # The message is an error code or class name only (StorageError).
            log.warning("render_leftovers_kept", prefix=prefix, error=str(exc)[:60])
            return

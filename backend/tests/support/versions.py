"""Versions of a project's output in integration tests, recorded by the media worker's own code without
running the sandbox: the API reads what the worker records, and the real render (seconds per version) is
covered by ``tests/integration/test_media_render.py``."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from app.domains.media.context import MediaContext
from app.domains.media.jobs import ClaimedMediaJob, MediaJobKind, claim_media_job
from app.domains.media.render import (
    OUTPUT_NAME,
    RENDER_NAMESPACE,
    Rendered,
    RenderOutcome,
    RenderProcessor,
    RenderTarget,
)
from app.domains.media.scanner import ClamdVersion
from app.media_sandbox import derivatives
from app.media_sandbox.probe import ProbeReport, warnings
from app.media_sandbox.qa import QaReport

SIZE_BYTES = 123_456
PROBE: dict[str, Any] = {
    "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
    "duration_s": 4.0,
    "stream_count": 2,
    "streams": [
        {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920, "fps": 30.0},
        {"index": 1, "codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": 48000},
    ],
    "display_width": 1080,
    "display_height": 1920,
    "rotation": 0,
    "fps": 30.0,
    "has_audio": True,
    "hdr": False,
}
QA: dict[str, Any] = {
    "format": {
        "container": "mov,mp4,m4a,3gp,3g2,mj2",
        "video_streams": 1,
        "audio_streams": 1,
        "other_streams": 0,
        "video_codec": "h264",
        "video_profile": "High",
        "pixel_format": "yuv420p",
        "width": 1080,
        "height": 1920,
        "square_pixels": True,
        "frame_rate": "30/1",
        "nominal_frame_rate": "30/1",
        "audio_codec": "aac",
        "sample_rate": 48000,
        "channels": 2,
    },
    "boxes": ["ftyp", "moov", "mdat"],
    "duration_ms": 4000,
    "expected_duration_ms": 4000,
    "still_ms": 0,
    "analysis": {"black_ms": 0, "frozen_ms": 0, "loudness_lufs": -16.5},
    "failures": [],
    "warnings": ["QA_LOUDNESS_OUT_OF_RANGE"],
}
SCANNER = ClamdVersion(engine="1.5.5", signatures="28196", signature_date=datetime(2026, 12, 1, tzinfo=UTC))


class RecordedRender(RenderProcessor):
    """The render step without the sandbox: the render and its project go to QA as a real render's do, and
    a made-up output is handed to the worker, which checks the inputs once more and records the version
    exactly as it records a real one. Nothing is stored in object storage."""

    async def _process(self, job: ClaimedMediaJob, target: RenderTarget, attempt: Any) -> Rendered:
        await self._enter_qa(job, target)
        report = ProbeReport.model_validate(PROBE)
        return Rendered(
            sha256=hashlib.sha256(target.render_id.bytes).hexdigest(),
            size_bytes=SIZE_BYTES,
            report=report,
            probe={**report.model_dump(mode="json"), "warnings": warnings(report)},
            qa_report=QaReport.model_validate(QA),
            scanner=SCANNER,
            tool_versions={"ffmpeg": "9.1"},
            storage_key=f"{target.prefix}/{OUTPUT_NAME}",
            thumbnail_key=f"{target.prefix}/{derivatives.THUMBNAIL_NAME}",
            preview_key=f"{target.prefix}/{derivatives.PREVIEW_NAME}",
        )


async def record_version(ctx: MediaContext, render_id: uuid.UUID) -> uuid.UUID:
    """Run the render's job through ``RecordedRender``; returns the id of the version it recorded."""
    async with ctx.database.session() as session:
        job = await claim_media_job(
            session,
            worker_id=ctx.worker_id,
            now=ctx.clock.now(),
            lease_seconds=ctx.settings.media_job_lease_seconds,
            kinds=(MediaJobKind.RENDER,),
        )
        await session.commit()
    assert job is not None
    assert job.target_id == render_id
    assert await RecordedRender(ctx).handle(job) is RenderOutcome.SUCCEEDED
    return uuid.uuid5(RENDER_NAMESPACE, f"version/{render_id}")

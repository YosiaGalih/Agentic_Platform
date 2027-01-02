"""Media worker (dispatcher): ``python -m app.media_worker``, service ``media-worker``, the API's image.

It claims INGEST, RENDER, RENDER_PREVIEW, DRAW_STILLS, DRAW_VIDEO, FINALIZE_VIDEO, COPY_PHOTO, COPY_VIDEO,
SCAN_DOCUMENT and PURGE jobs from ``media_jobs`` and runs them (``app.domains.media.ingest``, ``render``,
``preview``, ``video_render``, ``video_final``, ``copies``, ``documents`` and ``purge``). It holds the
media storage account and the ``kbt_media`` database role, talks to clamd, and hands files to the
network-less sandbox through the spool; it never runs FFmpeg itself. One worker per spool
(docs/runbooks/MEDIA_OPERATIONS.md). SIGTERM stops it after the current job.

Before claiming, the worker checks that clamd answers and that the sandbox's heartbeat is fresh; while either
is down it claims only PURGE jobs, and SCAN_DOCUMENT jobs while clamd answers (scanning a proof needs neither
the sandbox nor the spool), so an outage delays uploads and renders instead of using up their attempts.
A lease keeper renews the lease of the running job every minute and cancels the job if the lease was lost.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import signal
import socket
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert

from app.core.breaker import CircuitBreaker
from app.core.clock import Clock, SystemClock
from app.core.config import ConfigurationError, MediaWorkerSettings, load_media_worker_settings
from app.core.logging import configure_logging, get_logger
from app.domains.audit.service import AuditWriter
from app.domains.media import jobs
from app.domains.media.context import MediaContext
from app.domains.media.copies import CopyProcessor
from app.domains.media.documents import DocumentScanner
from app.domains.media.errors import LeaseLost, ScannerUnavailable, TransientMediaError
from app.domains.media.ingest import IngestProcessor
from app.domains.media.jobs import ClaimedMediaJob, MediaJobKind
from app.domains.media.photo_copy import PHOTO
from app.domains.media.preview import PreviewProcessor
from app.domains.media.purge import PurgeService
from app.domains.media.render import RenderProcessor
from app.domains.media.scanner import ClamdClient
from app.domains.media.spool import SpoolClient
from app.domains.media.video_copy import VIDEO
from app.domains.media.video_final import VideoFinalProcessor
from app.domains.media.video_render import VideoRenderProcessor
from app.domains.system.facts import MEDIA_WORKER
from app.infrastructure.db import Database
from app.infrastructure.models import ServiceHeartbeat
from app.infrastructure.storage import ObjectStorage

log = get_logger("kbt.media_worker")

HEARTBEAT_INTERVAL_SECONDS = 5.0
REPORT_INTERVAL_SECONDS = 30.0
MEDIA_WORKER_VERSION = "0.1.0"
LEASE_RENEW_SECONDS = 60.0
RECLAIM_INTERVAL_SECONDS = 60.0
READINESS_TTL_SECONDS = 5.0
SANDBOX_READY = (
    MediaJobKind.INGEST,
    MediaJobKind.RENDER,
    MediaJobKind.RENDER_PREVIEW,
    MediaJobKind.DRAW_STILLS,
    MediaJobKind.DRAW_VIDEO,
    MediaJobKind.FINALIZE_VIDEO,
    MediaJobKind.COPY_PHOTO,
    MediaJobKind.COPY_VIDEO,
    MediaJobKind.SCAN_DOCUMENT,
    MediaJobKind.PURGE,
)
SCAN_ONLY = (MediaJobKind.SCAN_DOCUMENT, MediaJobKind.PURGE)  # clamd answers; the sandbox or spool does not
PURGE_ONLY = (MediaJobKind.PURGE,)
# What a job's target becomes when the job dies: its retries used up (transient) or a bug (buried).
DEAD_JOB_CODES = {
    MediaJobKind.INGEST: ("INGEST_UNAVAILABLE", "INGEST_FAILED"),
    MediaJobKind.RENDER: ("RENDER_UNAVAILABLE", "RENDER_ERROR"),
    MediaJobKind.RENDER_PREVIEW: ("PREVIEW_UNAVAILABLE", "PREVIEW_ERROR"),
    MediaJobKind.SCAN_DOCUMENT: ("SCAN_UNAVAILABLE", "SCAN_ERROR"),
    MediaJobKind.DRAW_STILLS: ("DRAWING_UNAVAILABLE", "WORKER_ERROR"),
    MediaJobKind.DRAW_VIDEO: ("DRAWING_UNAVAILABLE", "WORKER_ERROR"),
    MediaJobKind.FINALIZE_VIDEO: ("FINAL_UNAVAILABLE", "WORKER_ERROR"),
    MediaJobKind.COPY_PHOTO: ("PHOTO_UNAVAILABLE", "PHOTO_ERROR"),
    MediaJobKind.COPY_VIDEO: ("VIDEO_UNAVAILABLE", "VIDEO_ERROR"),
}

_NOT_CODE = re.compile(r"[^A-Z0-9_]")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def error_code(exc: BaseException) -> str:
    """An exception's class name as a stored error code (``ValueError`` -> ``VALUE_ERROR``)."""
    code = _NOT_CODE.sub("_", _CAMEL.sub("_", type(exc).__name__).upper())[:60]
    return code if code[:1].isalpha() else "WORKER_ERROR"


class MediaWorker:
    def __init__(self, ctx: MediaContext, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self.ctx = ctx
        self.ingest = IngestProcessor(ctx)
        self.render = RenderProcessor(ctx)
        self.preview = PreviewProcessor(ctx)
        self.drawing = VideoRenderProcessor(ctx)
        self.finals = VideoFinalProcessor(ctx)
        self.copies = {maker.job: CopyProcessor(ctx, maker) for maker in (PHOTO, VIDEO)}
        self.documents = DocumentScanner(ctx)
        self.purge = PurgeService(ctx)
        self.breaker = CircuitBreaker(name="media")
        self._monotonic = monotonic
        self._ready: tuple[MediaJobKind, ...] = PURGE_ONLY
        self._ready_until = 0.0
        self._spool_safe = True

    # ------------------------------------------------------------------ housekeeping
    async def heartbeat_forever(self, stop: asyncio.Event) -> None:
        """Touch the heartbeat file while the process lives, even during a long job (the healthcheck)."""
        path = self.ctx.settings.media_worker_heartbeat_file
        while path and not stop.is_set():
            with contextlib.suppress(OSError):
                await asyncio.to_thread(Path(path).write_text, self.ctx.clock.now().isoformat(), "utf-8")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=HEARTBEAT_INTERVAL_SECONDS)

    async def report_forever(self, stop: asyncio.Event) -> None:
        """Say twice a minute that the worker lives and what it can reach, also during a long job."""
        while not stop.is_set():
            try:
                await self.report()
            except Exception as exc:  # noqa: BLE001 - e.g. the database is restarting: say it next time
                log.warning("media_report_failed", error=type(exc).__name__)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=REPORT_INTERVAL_SECONDS)

    async def report(self) -> None:
        """The scanner, the sandbox and the age of the virus list, for the page about the system
        (docs/phase-10/DESIGN.md section 5): nobody else reaches them."""
        scanner = await self.ctx.clamd.ping()
        virus_list_from = None
        if scanner:
            with contextlib.suppress(ScannerUnavailable):
                virus_list_from = (await self.ctx.clamd.version()).signature_date
        said = {
            "instance": self.ctx.worker_id,
            "version": MEDIA_WORKER_VERSION,
            "last_seen_at": self.ctx.clock.now(),
            "facts": {
                "scanner": scanner,
                "sandbox": self.ctx.spool.sandbox_alive() and self._spool_safe,
                "virus_list_from": virus_list_from.isoformat() if virus_list_from else None,
            },
        }
        async with self.ctx.database.session() as session:
            await session.execute(
                insert(ServiceHeartbeat)
                .values(service=MEDIA_WORKER, **said)
                .on_conflict_do_update(index_elements=[ServiceHeartbeat.service], set_=said)
            )
            await session.commit()

    async def start(self) -> None:
        """At start: check the spool's permissions, wipe what a previous run left in it, and queue a purge.

        A spool weaker than its layout refuses uploads in staging and production (purges go on) and is logged
        elsewhere, as stale ClamAV signatures are."""
        problems = self.ctx.spool.permission_problems()
        if problems and self.ctx.settings.app_env.is_hardened:
            self._spool_safe = False
            log.error("spool_permissions_weak", problems=list(problems), sandbox_jobs=False)
        elif problems:
            log.warning("spool_permissions_weak", problems=list(problems))
        wiped = self.ctx.spool.wipe_stale(older_than_s=0)
        await self.enqueue_purge()
        log.info("media_worker_started", worker_id=self.ctx.worker_id, spool_wiped=wiped)

    async def enqueue_purge(self) -> None:
        async with self.ctx.database.session() as session:
            await jobs.enqueue_purge(session, now=self.ctx.clock.now())
            await session.commit()

    async def reclaim(self) -> None:
        """Requeue the jobs of a worker that died (an upload, a render, a client preview, a drawing, a final
        video or a proof whose job used every attempt fails), then fail those no job will finish: their job
        died and the failure that should have followed did not happen (the worker stopped or the database
        failed in between)."""
        async with self.ctx.database.session() as session:
            expired = await jobs.reclaim_expired_media_leases(session, now=self.ctx.clock.now())
            await session.commit()
        for lease in expired:
            log.warning("media_job_lease_expired", kind=lease.kind.value, dead=lease.dead)
            if lease.dead:
                await self._fail_target(lease.kind, lease.business_unit_id, lease.target_id, transient=True)
        for unit_id, version_id in await self.ingest.stranded():
            log.warning("media_version_stranded", version_id=str(version_id))
            await self._fail_target(MediaJobKind.INGEST, unit_id, version_id, transient=True)
        for unit_id, render_id in await self.render.stranded():
            log.warning("media_render_stranded", render_id=str(render_id))
            await self._fail_target(MediaJobKind.RENDER, unit_id, render_id, transient=True)
        for unit_id, preview_id in await self.preview.stranded():
            log.warning("media_preview_stranded", preview_id=str(preview_id))
            await self._fail_target(MediaJobKind.RENDER_PREVIEW, unit_id, preview_id, transient=True)
        for unit_id, file_id in await self.documents.stranded():
            log.warning("media_document_stranded", file_id=str(file_id))
            await self._fail_target(MediaJobKind.SCAN_DOCUMENT, unit_id, file_id, transient=True)
        for unit_id, version_id, kind in await self.drawing.stranded():
            log.warning("media_drawing_stranded", version_id=str(version_id), kind=kind.value)
            await self._fail_target(kind, unit_id, version_id, transient=True)
        for unit_id, final_id in await self.finals.stranded():
            log.warning("media_final_stranded", final_id=str(final_id))
            await self._fail_target(MediaJobKind.FINALIZE_VIDEO, unit_id, final_id, transient=True)
        for kind, copies in self.copies.items():
            for unit_id, copy_id in await copies.stranded():
                log.warning("media_copy_stranded", copy_id=str(copy_id), kind=kind.value)
                await self._fail_target(kind, unit_id, copy_id, transient=True)

    # ------------------------------------------------------------------ claiming
    async def ready_kinds(self) -> tuple[MediaJobKind, ...]:
        """INGEST, RENDER, RENDER_PREVIEW, the copies and the video jobs need clamd, the sandbox and a
        safe spool; SCAN_DOCUMENT needs clamd; PURGE needs none. Cached for a few seconds."""
        now = self._monotonic()
        if now >= self._ready_until:
            clamd_up = await self.ctx.clamd.ping()
            sandbox_up = self.ctx.spool.sandbox_alive()
            usable = clamd_up and sandbox_up and self._spool_safe
            ready = SANDBOX_READY if usable else SCAN_ONLY if clamd_up else PURGE_ONLY
            if ready != self._ready:
                log.warning(
                    "media_readiness_changed",
                    clamd=clamd_up,
                    sandbox=sandbox_up,
                    spool=self._spool_safe,
                    sandbox_jobs=usable,
                )
            self._ready, self._ready_until = ready, now + READINESS_TTL_SECONDS
        return self._ready

    async def claim(self) -> ClaimedMediaJob | None:
        kinds = await self.ready_kinds() if self.breaker.allow(self._monotonic()) else PURGE_ONLY
        async with self.ctx.database.session() as session:
            job = await jobs.claim_media_job(
                session,
                worker_id=self.ctx.worker_id,
                now=self.ctx.clock.now(),
                lease_seconds=self.ctx.settings.media_job_lease_seconds,
                kinds=kinds,
            )
            await session.commit()
        return job

    async def run_once(self) -> bool:
        """Claim and process at most one job. Returns True when a job was processed."""
        job = await self.claim()
        if job is None:
            return False
        await self.process(job)
        return True

    # ------------------------------------------------------------------ one job
    async def process(self, job: ClaimedMediaJob) -> None:
        handler = asyncio.create_task(self._handle(job))
        lost = asyncio.Event()
        keeper = asyncio.create_task(self._keep_lease(job, handler, lost))
        try:
            await handler
        except asyncio.CancelledError:
            if not lost.is_set():
                raise  # the worker itself is being cancelled
            log.warning("media_job_lease_lost", kind=job.kind.value, attempt=job.attempts)
        finally:
            keeper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await keeper

    async def _keep_lease(
        self, job: ClaimedMediaJob, handler: asyncio.Task[None], lost: asyncio.Event
    ) -> None:
        while True:
            await asyncio.sleep(LEASE_RENEW_SECONDS)
            try:
                async with self.ctx.database.session() as session:
                    held = await jobs.renew_lease(
                        session,
                        job,
                        now=self.ctx.clock.now(),
                        lease_seconds=self.ctx.settings.media_job_lease_seconds,
                    )
                    await session.commit()
            except Exception as exc:  # noqa: BLE001 - a database hiccup: the lease outlives a few of them
                log.warning("media_lease_renewal_failed", error=type(exc).__name__)
                continue
            if not held:
                lost.set()
                handler.cancel()
                return

    async def _handle(self, job: ClaimedMediaJob) -> None:
        try:
            if job.kind is MediaJobKind.INGEST:
                await self.ingest.handle(job)
            elif job.kind is MediaJobKind.RENDER:
                await self.render.handle(job)
            elif job.kind is MediaJobKind.RENDER_PREVIEW:
                await self.preview.handle(job)
            elif job.kind is MediaJobKind.DRAW_STILLS:
                await self.drawing.stills(job)
            elif job.kind is MediaJobKind.DRAW_VIDEO:
                await self.drawing.video(job)
            elif job.kind is MediaJobKind.FINALIZE_VIDEO:
                await self.finals.handle(job)
            elif job.kind in self.copies:
                await self.copies[job.kind].handle(job)
            elif job.kind is MediaJobKind.SCAN_DOCUMENT:
                await self.documents.handle(job)
            elif job.kind is MediaJobKind.PURGE:
                await self.purge.sweep()
                async with self.ctx.database.session() as session:
                    if not await jobs.finish(session, job, now=self.ctx.clock.now()):
                        raise LeaseLost()
                    await session.commit()
            else:
                raise ValueError(f"no handler for {job.kind.value} jobs")
            self.breaker.success()
        except TransientMediaError as exc:
            self.breaker.failure(self._monotonic())
            log.warning(
                "media_job_transient_failure", kind=job.kind.value, attempt=job.attempts, code=exc.code
            )
            async with self.ctx.database.session() as session:
                dead = await jobs.retry_or_bury(session, job, error_code=exc.code, now=self.ctx.clock.now())
                await session.commit()
            if dead:
                await self._fail_target(job.kind, job.business_unit_id, job.target_id, transient=True)
        except LeaseLost:
            log.warning("media_job_lease_lost", kind=job.kind.value, attempt=job.attempts)
        except Exception as exc:
            log.exception("media_job_failed", kind=job.kind.value, error=type(exc).__name__)
            async with self.ctx.database.session() as session:
                buried = await jobs.bury(session, job, error_code=error_code(exc), now=self.ctx.clock.now())
                await session.commit()
            if buried:
                await self._fail_target(job.kind, job.business_unit_id, job.target_id, transient=False)

    async def _fail_target(
        self, kind: MediaJobKind, unit_id: uuid.UUID | None, target_id: uuid.UUID | None, *, transient: bool
    ) -> None:
        """Fail what a dead job was for: an upload's version is rejected, a render fails and its project goes
        back to EDITING (to REVIEW while its latest version is undecided), a client preview fails, a proof is
        rejected, a video version fails and can be tried again, and so does a final video; a copy
        of a photo or a video fails. PURGE jobs have no target."""
        codes = DEAD_JOB_CODES.get(kind)
        if codes is None or unit_id is None or target_id is None:
            return
        code = codes[0] if transient else codes[1]
        try:
            if kind is MediaJobKind.INGEST:
                await self.ingest.fail(business_unit_id=unit_id, version_id=target_id, code=code)
            elif kind is MediaJobKind.RENDER:
                await self.render.fail(business_unit_id=unit_id, render_id=target_id, code=code)
            elif kind is MediaJobKind.SCAN_DOCUMENT:
                await self.documents.fail(business_unit_id=unit_id, file_id=target_id, code=code)
            elif kind in (MediaJobKind.DRAW_STILLS, MediaJobKind.DRAW_VIDEO):
                await self.drawing.fail(business_unit_id=unit_id, version_id=target_id, kind=kind, code=code)
            elif kind is MediaJobKind.FINALIZE_VIDEO:
                await self.finals.fail(business_unit_id=unit_id, final_id=target_id, code=code)
            elif kind in self.copies:
                await self.copies[kind].fail(business_unit_id=unit_id, copy_id=target_id, code=code)
            else:
                await self.preview.fail(business_unit_id=unit_id, preview_id=target_id, code=code)
        except Exception as exc:  # noqa: BLE001 - the next reclaim fails the target (``stranded``)
            log.error(
                "media_fail_target_error", kind=kind.value, target_id=str(target_id), error=type(exc).__name__
            )

    # ------------------------------------------------------------------ the loop
    async def run_forever(self, stop: asyncio.Event) -> None:
        await self.start()
        beside = [
            asyncio.create_task(self.heartbeat_forever(stop)),
            asyncio.create_task(self.report_forever(stop)),
        ]
        next_reclaim = 0.0
        next_purge = self._monotonic() + self.ctx.settings.media_purge_interval_seconds
        poll = self.ctx.settings.media_poll_interval_seconds
        try:
            while not stop.is_set():
                try:
                    now = self._monotonic()
                    if now >= next_reclaim:
                        await self.reclaim()
                        next_reclaim = now + RECLAIM_INTERVAL_SECONDS
                    if now >= next_purge:
                        await self.enqueue_purge()
                        next_purge = now + self.ctx.settings.media_purge_interval_seconds
                    if await self.run_once():
                        continue
                    delay = poll
                except Exception as exc:  # noqa: BLE001 - e.g. the database is restarting: back off, keep going
                    log.error("media_worker_loop_error", error=type(exc).__name__)
                    delay = min(30.0, poll * 5)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=delay)
        finally:
            stop.set()
            await asyncio.gather(*beside)
        log.info("media_worker_stopped", worker_id=self.ctx.worker_id)


def build_context(settings: MediaWorkerSettings, *, clock: Clock | None = None) -> MediaContext:
    clock = clock or SystemClock()
    database = Database(
        settings.async_database_url,
        pool_size=3,
        max_overflow=2,
        statement_timeout_ms=settings.db_statement_timeout_ms,
        application_name="kbt-media-worker",
    )
    return MediaContext(
        database=database,
        audit=AuditWriter(database, settings.audit_keyring, clock),
        storage=ObjectStorage(
            endpoint_url=settings.storage_endpoint_url,
            public_base_url=settings.storage_endpoint_url,  # the worker signs no URL
            credentials=settings.storage_credentials,
            region=settings.storage_region,
        ),
        clamd=ClamdClient(settings.clamd_host, settings.clamd_port, timeout=settings.clamd_timeout_seconds),
        spool=SpoolClient(Path(settings.media_spool_dir), timeout_s=settings.media_sandbox_timeout_seconds),
        clock=clock,
        settings=settings,
        worker_id=(settings.media_worker_id or f"{socket.gethostname()}-{os.getpid()}")[:100],
    )


async def run(settings: MediaWorkerSettings) -> None:
    ctx = build_context(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        await MediaWorker(ctx).run_forever(stop)
    finally:
        await ctx.database.dispose()


def main() -> int:
    try:
        settings = load_media_worker_settings().ensure_valid()
    except ConfigurationError as exc:
        print(f"media worker configuration invalid: {'; '.join(exc.problems)}", file=sys.stderr)
        return 2
    configure_logging(settings.log_level, json=settings.log_json)
    os.umask(0o007)  # spool entries are shared with the sandbox through the group, with nobody else
    asyncio.run(run(settings))
    return 0


if __name__ == "__main__":
    sys.exit(main())

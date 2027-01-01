"""Agent worker: ``python -m app.worker`` (same image as the API, separate process and secrets).

It claims jobs from ``agent_jobs``, plans (one model call) and executes approved steps, works through an
evaluation while no job is ready, and sweeps expired approvals, deadlines, dead leases and abandoned
reservations. Beside that it asks the questions of automatic videos (``app.domains.video.lane``). Only this
process ever receives the Anthropic API key. SIGTERM stops it after the current job; a call for a video that
takes longer than a moment is left to its lease.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import socket
import sys
import time
from pathlib import Path

from sqlalchemy import text

from app.core.breaker import CircuitBreaker
from app.core.clock import Clock, SystemClock
from app.core.config import ConfigurationError, WorkerSettings, load_worker_settings
from app.core.logging import configure_logging, get_logger
from app.domains.agents import jobs
from app.domains.agents.engine import engine_of
from app.domains.agents.evals.runner import EvalRunner
from app.domains.agents.executor import Executor
from app.domains.agents.planner import Planner
from app.domains.agents.providers.base import ModelProvider
from app.domains.agents.providers.claude import ClaudeProvider
from app.domains.agents.providers.scripted import ScriptedProvider
from app.domains.agents.runtime import TransientJobError, WorkerContext
from app.domains.agents.states import FailureCode
from app.domains.agents.sweeper import Sweeper
from app.domains.audit.service import AuditWriter
from app.domains.video.captions import CaptionWriter
from app.domains.video.director.factory import build_director
from app.domains.video.lane import VideoLane
from app.domains.video.steps import VideoSteps
from app.infrastructure.db import Database

log = get_logger("kbt.worker")

WORKER_VERSION = "0.3.0"
HEARTBEAT_INTERVAL_SECONDS = 5.0
SWEEP_INTERVAL_SECONDS = 10.0
VIDEO_STOP_GRACE_SECONDS = 20.0  # within the time Compose gives the container to stop


def build_provider(settings: WorkerSettings) -> ModelProvider:
    if settings.agent_provider == "anthropic":
        if settings.anthropic_api_key is None:  # also rejected by settings validation
            raise ConfigurationError(["ANTHROPIC_API_KEY is required"])
        return ClaudeProvider(settings.anthropic_api_key.get_secret_value())
    return ScriptedProvider()


class Worker:
    def __init__(self, ctx: WorkerContext) -> None:
        self.ctx = ctx
        self.engine = engine_of(ctx.provider.name, ctx.settings)
        self.planner = Planner(ctx)
        self.executor = Executor(ctx)
        self.sweeper = Sweeper(ctx)
        self.evals = EvalRunner(ctx)
        self.videos = VideoLane(
            VideoSteps(ctx), CaptionWriter(ctx), poll_seconds=ctx.settings.worker_poll_interval_seconds
        )
        self.breaker = CircuitBreaker()
        self._monotonic = time.monotonic
        self._started_at = ctx.clock.now()

    async def heartbeat(self) -> None:
        now = self.ctx.clock.now()
        async with self.ctx.database.session() as session:
            await session.execute(
                text(
                    "INSERT INTO app.worker_heartbeats (worker_id, provider, model_id, effort, version, "
                    "started_at, last_seen_at) VALUES (:id, :provider, :model_id, :effort, :version, "
                    ":started, :now) ON CONFLICT (worker_id) DO UPDATE SET provider = EXCLUDED.provider, "
                    "model_id = EXCLUDED.model_id, effort = EXCLUDED.effort, version = EXCLUDED.version, "
                    "started_at = EXCLUDED.started_at, last_seen_at = EXCLUDED.last_seen_at"
                ),
                {
                    "id": self.ctx.worker_id,
                    "provider": self.engine.provider,
                    "model_id": self.engine.model_id,
                    "effort": self.engine.effort,
                    "version": WORKER_VERSION,
                    "started": self._started_at,
                    "now": now,
                },
            )
            await session.commit()
        if self.ctx.settings.worker_heartbeat_file:
            path = Path(self.ctx.settings.worker_heartbeat_file)
            await asyncio.to_thread(path.write_text, now.isoformat(), encoding="utf-8")

    async def claim(self) -> jobs.ClaimedJob | None:
        async with self.ctx.database.session() as session:
            job = await jobs.claim(
                session,
                worker_id=self.ctx.worker_id,
                now=self.ctx.clock.now(),
                lease_seconds=self.ctx.settings.worker_job_lease_seconds,
            )
            await session.commit()
            return job

    async def run_once(self) -> bool:
        """Claim and process at most one job, or one case of an evaluation when no job is ready. Returns True
        when there was something to do."""
        if not self.breaker.allow(self._monotonic()):
            return False
        job = await self.claim()
        if job is None:
            return await self._evaluate()
        await self.process(job)
        return True

    async def _evaluate(self) -> bool:
        try:
            if not await self.evals.run_once():
                return False
            self.breaker.success()
        except TransientJobError:  # recorded by the runner; an outage counts for the breaker whoever meets it
            self.breaker.failure(self._monotonic())
        return True

    async def process(self, job: jobs.ClaimedJob) -> None:
        handler = self.planner if job.kind is jobs.JobKind.PLAN else self.executor
        try:
            await handler.handle(job)
            self.breaker.success()
        except TransientJobError as exc:
            self.breaker.failure(self._monotonic())
            log.warning("job_transient_failure", kind=job.kind.value, attempt=job.attempts, code=exc.code)
            async with self.ctx.database.session() as session:
                dead = await jobs.retry_or_bury(session, job, error_code=exc.code, now=self.ctx.clock.now())
                await session.commit()
            if dead:
                await self.sweeper.fail_run_by_id(
                    job.run_id, job.business_unit_id, FailureCode.WORKER_RETRIES_EXHAUSTED
                )
        except Exception as exc:
            log.exception("job_failed", kind=job.kind.value, error=type(exc).__name__)
            async with self.ctx.database.session() as session:
                buried = await jobs.bury(
                    session, job, error_code=type(exc).__name__, now=self.ctx.clock.now()
                )
                await session.commit()
            if buried:
                await self.sweeper.fail_run_by_id(job.run_id, job.business_unit_id, FailureCode.WORKER_ERROR)

    async def run_forever(self, stop: asyncio.Event) -> None:
        """The agents' jobs and the videos beside each other, until ``stop`` is set."""
        beats = asyncio.create_task(self._heartbeat_forever(stop))
        videos = asyncio.create_task(self.videos.run(stop))
        try:
            await self._run_jobs(stop)
            await asyncio.wait({videos}, timeout=VIDEO_STOP_GRACE_SECONDS)
        finally:
            for task in (videos, beats):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    async def _heartbeat_forever(self, stop: asyncio.Event) -> None:
        """Say that the process lives, also during a long call of the model. Work that stands still
        although it lives shows in its queue."""
        while not stop.is_set():
            try:
                await self.heartbeat()
            except Exception as exc:  # noqa: BLE001 - e.g. the database is restarting: say it next time
                log.warning("worker_heartbeat_failed", error=type(exc).__name__)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=HEARTBEAT_INTERVAL_SECONDS)

    async def _run_jobs(self, stop: asyncio.Event) -> None:
        next_sweep = 0.0
        poll = self.ctx.settings.worker_poll_interval_seconds
        log.info("worker_started", worker_id=self.ctx.worker_id, provider=self.ctx.provider.name)
        while not stop.is_set():
            try:
                now = self._monotonic()
                if now >= next_sweep:
                    report = await self.sweeper.sweep()
                    next_sweep = now + SWEEP_INTERVAL_SECONDS
                    if report.errors:
                        log.warning("sweep_errors", errors=report.errors)
                if await self.run_once():
                    continue
                delay = poll
            except Exception as exc:  # noqa: BLE001 - e.g. the database is restarting: back off, keep going
                log.error("worker_loop_error", error=type(exc).__name__)
                delay = min(30.0, poll * 5)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay)
        log.info("worker_stopped", worker_id=self.ctx.worker_id)


async def run(settings: WorkerSettings, *, clock: Clock | None = None) -> None:
    clock = clock or SystemClock()
    database = Database(
        settings.async_database_url,
        pool_size=4,
        max_overflow=2,
        statement_timeout_ms=settings.db_statement_timeout_ms,
        application_name="kbt-worker",
    )
    provider = build_provider(settings)
    director = build_director(settings)
    ctx = WorkerContext(
        database=database,
        audit=AuditWriter(database, settings.audit_keyring, clock),
        clock=clock,
        settings=settings,
        provider=provider,
        director=director,
        worker_id=(settings.worker_id or f"{socket.gethostname()}-{os.getpid()}")[:100],
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        await Worker(ctx).run_forever(stop)
    finally:
        await provider.aclose()
        await director.aclose()
        await database.dispose()


def main() -> int:
    try:
        settings = load_worker_settings().ensure_valid()
    except ConfigurationError as exc:
        print(f"worker configuration invalid: {'; '.join(exc.problems)}", file=sys.stderr)
        return 2
    configure_logging(settings.log_level, json=settings.log_json)
    asyncio.run(run(settings))
    return 0


if __name__ == "__main__":
    sys.exit(main())

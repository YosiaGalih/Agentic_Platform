"""Scheduler of automations: ``python -m app.scheduler`` (same image as the API, separate process, database
role and secrets).

Every ``TICK_SECONDS`` it settles what ran, suspends what should not go on, fires what is due and tells people
(``app/domains/automations/scheduler.py``). It has no model key and no way out of the data network. SIGTERM
stops it after the current round.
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

from app.core.clock import Clock, SystemClock
from app.core.config import ConfigurationError, SchedulerSettings, load_scheduler_settings
from app.core.logging import configure_logging, get_logger
from app.domains.audit.service import AuditWriter
from app.domains.automations.registry import check_automations
from app.domains.automations.scheduler import Scheduler, SchedulerContext
from app.domains.system.monitor import SystemMonitor
from app.infrastructure.db import Database

log = get_logger("kbt.scheduler")

TICK_SECONDS = 30.0


async def run_forever(scheduler: Scheduler, monitor: SystemMonitor, stop: asyncio.Event) -> None:
    beat = scheduler.ctx.settings.scheduler_heartbeat_file
    log.info("scheduler_started", scheduler_id=scheduler.ctx.scheduler_id)
    while not stop.is_set():
        try:
            report = await scheduler.tick()
            if report.fired or report.failed or report.errors:
                log.info("scheduler_round", fired=report.fired, failed=report.failed, errors=report.errors)
            if beat:
                await asyncio.to_thread(
                    Path(beat).write_text, scheduler.ctx.clock.now().isoformat(), encoding="utf-8"
                )
        except Exception as exc:  # noqa: BLE001 - e.g. the database is restarting: come back in the next round
            log.error("scheduler_loop_error", error=type(exc).__name__)
        try:
            await monitor.maybe_look()
        except Exception as exc:  # noqa: BLE001 - the next look tries again; the automations go on
            log.error("system_monitor_error", error=type(exc).__name__)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=TICK_SECONDS)
    log.info("scheduler_stopped", scheduler_id=scheduler.ctx.scheduler_id)


async def run(settings: SchedulerSettings, *, clock: Clock | None = None) -> None:
    clock = clock or SystemClock()
    database = Database(
        settings.async_database_url,
        pool_size=2,
        max_overflow=1,
        statement_timeout_ms=settings.db_statement_timeout_ms,
        application_name="kbt-scheduler",
    )
    ctx = SchedulerContext(
        database=database,
        audit=AuditWriter(database, settings.audit_keyring, clock),
        clock=clock,
        settings=settings,
        scheduler_id=(settings.scheduler_id or f"{socket.gethostname()}-{os.getpid()}")[:100],
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        monitor = SystemMonitor(database=database, clock=clock, settings=settings, monotonic=time.monotonic)
        await run_forever(Scheduler(ctx), monitor, stop)
    finally:
        await database.dispose()


def main() -> int:
    try:
        settings = load_scheduler_settings().ensure_valid()
        problems = check_automations()
        if problems:
            raise ConfigurationError(problems)
    except ConfigurationError as exc:
        print(f"scheduler configuration invalid: {'; '.join(exc.problems)}", file=sys.stderr)
        return 2
    configure_logging(settings.log_level, json=settings.log_json)
    asyncio.run(run(settings))
    return 0


if __name__ == "__main__":
    sys.exit(main())

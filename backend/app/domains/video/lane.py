"""The lane of the video steps in the agent worker: three at a time, beside the agents' own jobs, because one
call can take minutes."""

from __future__ import annotations

import asyncio
import contextlib

from app.core.logging import get_logger
from app.domains.video.steps import VideoSteps

log = get_logger("kbt.video.lane")


class VideoLane:
    def __init__(self, steps: VideoSteps, *, workers: int = 3, poll_seconds: float = 1.0) -> None:
        self._steps = steps
        self._workers = workers
        self._poll = poll_seconds

    async def run(self, stop: asyncio.Event) -> None:
        """Until ``stop`` is set and the calls that are running have ended."""
        async with asyncio.TaskGroup() as group:
            for _ in range(self._workers):
                group.create_task(self._work(stop))

    async def _work(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            delay = self._poll
            try:
                if await self._steps.run_once():
                    continue
            except Exception as exc:  # noqa: BLE001 - e.g. the database is restarting: back off, keep going
                log.error("video_lane_error", error=type(exc).__name__)
                delay = min(30.0, self._poll * 5)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay)

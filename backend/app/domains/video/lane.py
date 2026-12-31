"""The lane of the calls for videos in the agent worker: three at a time, beside the agents' own jobs, because
one call can take minutes. The drafts of captions have their turn after the steps of videos."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Protocol

from app.core.logging import get_logger

log = get_logger("kbt.video.lane")


class Queue(Protocol):
    async def run_once(self) -> bool:
        """Take one call that is ready and see it through. False when there is none."""


class VideoLane:
    def __init__(self, *queues: Queue, workers: int = 3, poll_seconds: float = 1.0) -> None:
        self._queues = queues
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
                if await self._one():
                    continue
            except Exception as exc:  # noqa: BLE001 - e.g. the database is restarting: back off, keep going
                log.error("video_lane_error", error=type(exc).__name__)
                delay = min(30.0, self._poll * 5)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay)

    async def _one(self) -> bool:
        for queue in self._queues:
            if await queue.run_once():
                return True
        return False

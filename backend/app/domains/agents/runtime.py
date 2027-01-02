"""Dependencies shared by the worker's job handlers."""

from __future__ import annotations

from dataclasses import dataclass

from app.core.clock import Clock
from app.core.config import WorkerSettings
from app.domains.agents.providers.base import ModelProvider
from app.domains.audit.service import AuditWriter
from app.domains.video.director.base import Director
from app.infrastructure.db import Database


@dataclass(frozen=True)
class WorkerContext:
    database: Database
    audit: AuditWriter
    clock: Clock
    settings: WorkerSettings
    provider: ModelProvider
    director: Director
    worker_id: str


class TransientJobError(Exception):
    """A failure worth retrying (rate limit, overload, timeout): the job is requeued with backoff."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)

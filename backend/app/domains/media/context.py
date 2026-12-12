"""What the media worker's services share: the database, the audit writer, storage, clamd and the spool."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.core.clock import Clock
from app.core.config import MediaWorkerSettings
from app.domains.audit.service import AuditWriter
from app.domains.media.scanner import ClamdClient
from app.domains.media.spool import SpoolClient
from app.infrastructure.db import Database, RlsContext
from app.infrastructure.storage import ObjectStorage


@dataclass(frozen=True)
class MediaContext:
    database: Database
    audit: AuditWriter
    storage: ObjectStorage
    clamd: ClamdClient
    spool: SpoolClient
    clock: Clock
    settings: MediaWorkerSettings
    worker_id: str


def unit_context(business_unit_id: uuid.UUID) -> RlsContext:
    """The worker acts for no user, inside the one business unit its job belongs to."""
    return RlsContext(user_id=None, business_unit_ids=frozenset({business_unit_id}))

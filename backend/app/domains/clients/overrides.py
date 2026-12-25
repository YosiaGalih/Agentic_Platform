"""Owner overrides of the client gates (docs/phase-4/DESIGN.md section 5.10).

* Three kinds (``gates.OverrideKind``): start one video's production before the down payment, one revision
  round beyond its allowance, one delivery link (and downloads) before payment.
* Granted by a holder of ``clients.overrides.grant`` (the Owner) with a fresh MFA step-up and a reason
  (1 to 500 characters), for one video of an ``OPEN`` client project; each is used up once, by the gate it
  opens (``gates.py``). An ``Idempotency-Key`` makes a retry return the same override; another request with
  the key is 409 ``IDEMPOTENCY_KEY_REUSED``.
* Listed on the client project for every holder of ``clients.summary.read``, newest first, with the reason.
* Audit ``client.override.granted``: the override, its kind and the video, never the reason.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.domains.agents.canonical import payload_hash
from app.domains.assets.uploads import IDEMPOTENCY_KEY
from app.domains.assets.views import user_names
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.gates import OverrideKind, project_not_open
from app.domains.clients.project_service import project_event
from app.domains.clients.projects import PROJECT_RESOURCE_TYPE, ProjectLifecycle
from app.domains.clients.text import clean_reason
from app.domains.clients.units import require_permission, visible
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import ClientOverride, ClientProject, ClientProjectVideo

log = get_logger("kbt.clients.overrides")

REASON_MAX = 500


@dataclass(frozen=True, slots=True)
class OverrideView:
    id: uuid.UUID
    client_project_id: uuid.UUID
    video_id: uuid.UUID
    kind: str
    reason: str
    granted_by_id: uuid.UUID
    granted_by_name: str
    granted_at: datetime
    consumed_at: datetime | None


class OverrideService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    async def list(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID
    ) -> builtins.list[OverrideView]:
        project = await self._project(uow.session, principal, project_id, "client.override.list")
        overrides = (
            await uow.session.execute(
                select(ClientOverride)
                .where(ClientOverride.client_project_id == project.id)
                .order_by(ClientOverride.granted_at.desc(), ClientOverride.id.desc())
            )
        ).scalars()
        return await _views(uow.session, list(overrides))

    async def grant(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        kind: OverrideKind,
        video_id: uuid.UUID,
        reason: str,
        idempotency_key: str,
    ) -> OverrideView:
        action = "client.override.grant"
        if not IDEMPOTENCY_KEY.match(idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        session = uow.session
        project = await self._project(session, principal, project_id, action, for_update=True)
        await require_permission(
            principal,
            project,
            Permission.CLIENTS_OVERRIDES_GRANT,
            resource_type=PROJECT_RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        text = clean_reason(reason, max_length=REASON_MAX)
        fingerprint = payload_hash(
            {"project_id": str(project.id), "kind": kind.value, "video_id": str(video_id), "reason": text}
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        if project.lifecycle != ProjectLifecycle.OPEN.value:
            raise project_not_open()
        video = (
            await session.execute(
                select(ClientProjectVideo).where(
                    ClientProjectVideo.id == video_id, ClientProjectVideo.client_project_id == project.id
                )
            )
        ).scalar_one_or_none()
        if video is None:
            raise NotFound()
        now = self._clock.now()
        override = ClientOverride(
            id=uuid.uuid4(),
            business_unit_id=project.business_unit_id,
            client_project_id=project.id,
            client_video_id=video.id,
            kind=kind.value,
            reason=text,
            granted_by=principal.user_id,
            granted_at=now,
            # When the session last proved MFA: within the step-up window (checked above).
            step_up_at=principal.session.auth_time,
            consumed_at=None,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        try:
            async with session.begin_nested():
                session.add(override)
                await session.flush()
        except IntegrityError:
            # A concurrent request with the same key committed first.
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            raise
        uow.record(
            project_event(
                principal,
                project,
                "client.override.granted",
                {"override_id": str(override.id), "kind": override.kind, "video_id": str(video.id)},
            )
        )
        return (await _views(session, [override]))[0]

    async def _project(
        self,
        session: AsyncSession,
        principal: Principal,
        project_id: uuid.UUID,
        action: str,
        *,
        for_update: bool = False,
    ) -> ClientProject:
        return await visible(
            session,
            principal,
            ClientProject,
            project_id,
            Permission.CLIENTS_SUMMARY_READ,
            authorizer=self._authorizer,
            action=action,
            for_update=for_update,
        )

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> OverrideView | None:
        existing = (
            await session.execute(
                select(ClientOverride)
                .where(
                    ClientOverride.granted_by == principal.user_id,
                    ClientOverride.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise Conflict(
                "This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED"
            )
        return (await _views(session, [existing]))[0]


async def _views(
    session: AsyncSession, overrides: builtins.list[ClientOverride]
) -> builtins.list[OverrideView]:
    names = await user_names(session, {override.granted_by for override in overrides})
    return [
        OverrideView(
            id=override.id,
            client_project_id=override.client_project_id,
            video_id=override.client_video_id,
            kind=override.kind,
            reason=override.reason,
            granted_by_id=override.granted_by,
            granted_by_name=names.get(override.granted_by, ""),
            granted_at=override.granted_at,
            consumed_at=override.consumed_at,
        )
        for override in overrides
    ]


__all__ = ["OverrideService", "OverrideView"]

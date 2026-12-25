"""Redeeming a delivery link: the public, anonymous side of docs/phase-2/DESIGN.md section 5.4 (Task 15).

The page ``/d/<id>`` posts the secret it read from the link's fragment. Before anything is read, the request
takes one unit of two Redis limits, per client address and per link (each per 10 minutes). Without Redis
nothing is redeemed (503); over a limit the answer is 429 with ``Retry-After``.

``app.delivery_link_unit`` (SECURITY DEFINER) names the link's unit, so every later statement runs under that
unit's row-level security. Then, in one transaction with the link row locked (``FOR UPDATE``; the project row
is only read, never locked, which keeps the lock order "project, then its links"):

1. A locked link is refused.
2. A wrong secret (compared in constant time) counts a failed attempt. The tenth locks the link for good
   (``delivery.link.locked``). Both are committed before the refusal.
3. A revoked, used-up or expired link is refused.
4. So is a link to another version than the one the project approves now, a version without a clean file, and
   a version with an input whose rights are not ``CONFIRMED``.
5. Otherwise one download is taken, recorded with the client's network only (/24 IPv4, /48 IPv6) and
   audited as ``delivery.link.redeemed``. A 5-minute signed URL then saves the file as
   "<project title> v<n>.mp4".

Every refusal is the same 404 ``DELIVERY_UNAVAILABLE``. A refusal of an existing link is audited in its own
transaction as ``delivery.link.redeem_denied`` with its reason; one that names no link is only logged, so
anonymous parties cannot flood the audit chain (the Phase 0 rule for forged login callbacks). A redeem's audit
events name no person (``ANONYMOUS``);
like every audit event they keep the request's client address (ADR-005). Neither the secret nor the URL is
logged or audited.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import select, text

from app.core.clock import Clock
from app.core.config import Settings
from app.core.errors import DeliveryUnavailable, RateLimited, ServiceUnavailable
from app.core.logging import get_logger
from app.core.ratelimit import RateLimiter, RateLimiterUnavailable
from app.domains.assets.media_urls import MediaUrlService
from app.domains.assets.views import SignedUrl
from app.domains.audit.service import ActorType, AuditEvent, AuditWriter, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.gates import RedeemRefusal, redeem_refusals
from app.domains.creative.versions import output_filename
from app.domains.delivery.links import MAX_FAILED_ATTEMPTS, LinkState, input_rights, link_state
from app.domains.delivery.tokens import secret_matches, truncate_ip
from app.infrastructure.db import Database, RlsContext
from app.infrastructure.models import AssetVersion, CreativeProject, DeliveryDownload, DeliveryLink

log = get_logger("kbt.delivery.redeem")

_ADDRESS_BUCKET = "delivery_redeem_ip"
_LINK_BUCKET = "delivery_redeem_link"
_WINDOW_SECONDS = 600


class DenyReason(StrEnum):
    UNKNOWN_LINK = "unknown_link"
    LOCKED = "locked"
    WRONG_SECRET = "wrong_secret"  # noqa: S105  # nosec B105  # a reason code, not a secret
    REVOKED = "revoked"
    USED_UP = "used_up"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"  # the project approves another version now
    NOT_READY = "not_ready"  # the version has no clean file
    RIGHTS_NOT_CONFIRMED = "rights_not_confirmed"
    PAYMENT_REQUIRED = "payment_required"  # its client project is not paid (Phase 4, clients/gates.py)
    PROJECT_CANCELLED = "project_cancelled"  # its client project was cancelled (Phase 4, clients/gates.py)


_STATE_REASON = {
    LinkState.REVOKED: DenyReason.REVOKED,
    LinkState.LOCKED: DenyReason.LOCKED,
    LinkState.USED_UP: DenyReason.USED_UP,
    LinkState.EXPIRED: DenyReason.EXPIRED,
}


@dataclass(frozen=True, slots=True)
class Redeemed:
    url: SignedUrl
    filename: str


class _Refused(Exception):
    def __init__(self, reason: DenyReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


class RedeemService:
    def __init__(
        self,
        *,
        database: Database,
        audit: AuditWriter,
        limiter: RateLimiter,
        media_urls: MediaUrlService,
        clock: Clock,
        settings: Settings,
    ) -> None:
        self._database = database
        self._audit = audit
        self._limiter = limiter
        self._media_urls = media_urls
        self._clock = clock
        self._settings = settings

    async def redeem(self, link_id: uuid.UUID, secret: str, *, client_ip: str | None) -> Redeemed:
        await self._limit(
            _ADDRESS_BUCKET, client_ip or "unknown", self._settings.delivery_redeem_rate_limit_per_ip
        )
        await self._limit(_LINK_BUCKET, str(link_id), self._settings.delivery_redeem_rate_limit_per_link)
        unit: uuid.UUID | None = None
        try:
            unit = await self._unit_of(link_id)
            if unit is None:
                raise _Refused(DenyReason.UNKNOWN_LINK)
            return await self._redeem(link_id, unit, secret, client_ip)
        except _Refused as refused:
            log.info("delivery_redeem_refused", reason=refused.reason.value, link_id=str(link_id))
            if unit is None:
                # Not audited: a redeem that names no link is anonymous noise and is only logged, like a
                # forged login callback (an audit entry each would let anyone flood the serialized audit
                # chain). Refusals of an existing link are audited; its limit and lockout bound them.
                raise DeliveryUnavailable() from None
            await self._audit.record_independent(
                AuditEvent(
                    action="delivery.link.redeem_denied",
                    resource_type="delivery_link",
                    resource_id=str(link_id),
                    outcome=Outcome.DENIED,
                    actor_type=ActorType.ANONYMOUS,
                    business_unit_id=unit,
                    reason_code=refused.reason.value,
                )
            )
            raise DeliveryUnavailable() from None

    async def _limit(self, bucket: str, identifier: str, limit: int) -> None:
        try:
            decision = await self._limiter.hit(
                bucket, identifier, limit=limit, window_seconds=_WINDOW_SECONDS
            )
        except RateLimiterUnavailable as exc:
            log.error("delivery_redeem_rate_limiter_unavailable", error=str(exc))
            raise ServiceUnavailable() from exc
        if not decision.allowed:
            log.warning("rate_limited", bucket=bucket)
            raise RateLimited(headers={"Retry-After": str(decision.retry_after_seconds)})

    async def _unit_of(self, link_id: uuid.UUID) -> uuid.UUID | None:
        async with self._database.session() as session:
            unit = await session.scalar(text("SELECT app.delivery_link_unit(:link_id)"), {"link_id": link_id})
        return unit if isinstance(unit, uuid.UUID) else None

    async def _redeem(
        self, link_id: uuid.UUID, unit: uuid.UUID, secret: str, client_ip: str | None
    ) -> Redeemed:
        async with self._database.session(
            RlsContext(user_id=None, business_unit_ids=frozenset({unit}))
        ) as session:
            uow = UnitOfWork(session, self._audit)
            link = (
                await session.execute(
                    select(DeliveryLink).where(DeliveryLink.id == link_id).with_for_update()
                )
            ).scalar_one_or_none()
            if link is None:
                raise _Refused(DenyReason.UNKNOWN_LINK)
            now = self._clock.now()
            if link.locked_at is not None:
                raise _Refused(DenyReason.LOCKED)
            if not secret_matches(secret, link.secret_hash):
                link.failed_attempts += 1
                link.version += 1
                if link.failed_attempts >= MAX_FAILED_ATTEMPTS:
                    link.locked_at = now
                    uow.record(
                        _event(
                            link,
                            "delivery.link.locked",
                            {"project_id": str(link.project_id), "failed_attempts": link.failed_attempts},
                        )
                    )
                await uow.commit()
                raise _Refused(DenyReason.WRONG_SECRET)
            state = link_state(link, now)
            if state is not LinkState.ACTIVE:
                raise _Refused(_STATE_REASON[state])
            # Beyond the link, in links.LinkBlock's order: the list shows staff the same reason.
            project = await session.get(CreativeProject, link.project_id)
            if project is None or project.approved_version_id != link.version_id:
                raise _Refused(DenyReason.SUPERSEDED)
            version = await session.get(AssetVersion, link.version_id)
            if version is None or version.scan_status != "CLEAN" or version.storage_key is None:
                raise _Refused(DenyReason.NOT_READY)
            if not (await input_rights(session, version.id)).all_confirmed:
                raise _Refused(DenyReason.RIGHTS_NOT_CONFIRMED)
            refusal = (await redeem_refusals(session, [link])).get(link.id)
            if refusal is RedeemRefusal.PROJECT_CANCELLED:
                raise _Refused(DenyReason.PROJECT_CANCELLED)
            if refusal is not None:
                raise _Refused(DenyReason.PAYMENT_REQUIRED)
            link.download_count += 1
            link.last_redeemed_at = now
            link.version += 1
            session.add(
                DeliveryDownload(
                    id=uuid.uuid4(),
                    business_unit_id=link.business_unit_id,
                    link_id=link.id,
                    downloaded_at=now,
                    client_network=truncate_ip(client_ip),
                )
            )
            filename = output_filename(project.title, version.version_number)
            signed = self._media_urls.delivery_url(version, filename)
            uow.record(
                _event(
                    link,
                    "delivery.link.redeemed",
                    {
                        "project_id": str(link.project_id),
                        "version_id": str(link.version_id),
                        "download_count": link.download_count,
                        "max_downloads": link.max_downloads,
                    },
                )
            )
            await uow.commit()
            return Redeemed(url=signed, filename=filename)


def _event(link: DeliveryLink, action: str, metadata: dict[str, Any]) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type="delivery_link",
        resource_id=str(link.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.ANONYMOUS,
        business_unit_id=link.business_unit_id,
        metadata=metadata,
    )


__all__ = ["DenyReason", "RedeemService", "Redeemed"]

"""Delivery links made, listed and revoked by staff (docs/phase-2/DESIGN.md section 5.4; Task 15).

* Making a link takes ``deliveries.manage`` in the project's unit and a fresh MFA step-up (401
  ``STEP_UP_REQUIRED``). The link is for the version the project has approved (``APPROVED`` or
  ``DELIVERED``; 409 ``PROJECT_NOT_APPROVED`` otherwise). Every input of that version must have rights
  ``CONFIRMED`` (409 ``RIGHTS_NOT_CONFIRMED``, which says how many do). A project has at most 10 active links
  (409 ``DELIVERY_LINK_LIMIT``).
* The secret (256 bits) is returned once, in the fragment of the link's URL; only its SHA-256 is stored. The
  first link moves an ``APPROVED`` project to ``DELIVERED``.
* No ``Idempotency-Key``: a replay would have to return the same secret, which is not kept. A link lost to a
  retry is listed and can be revoked.
* Listing takes ``creative.read``, newest first. It never shows the secret, its hash or the URL.
* Revoking takes ``deliveries.manage`` and no step-up, because it only takes access away. It works at once and
  for good; revoking a revoked link changes nothing. A link is revoked through its own project only.
* Order of answers: 400 (body), 404, 403 (audited), 401 (making only), 404 (link), 409.
* Lock order: the project row, then its links. Of two links made at once, the second counts the first. The
  redeem never locks the project.
* Audit: ``delivery.link.created`` and ``delivery.link.revoked``. Their metadata names ids, numbers, the
  expiry and statuses, never the label, the secret or the URL.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Select, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.core.pagination import decode_cursor, encode_cursor
from app.core.text import TextRejected, clean_single_line
from app.domains.assets.views import user_names
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.gates import FinalFilePurpose, require_final_file
from app.domains.creative.projects import ProjectView, changeable_project, project_views, visible_project
from app.domains.creative.status import CONTENT_LOCKED, ProjectStatus, parse_status, require_transition
from app.domains.delivery.links import (
    LABEL_MAX_LENGTH,
    MAX_ACTIVE_LINKS,
    MAX_DOWNLOADS,
    MAX_EXPIRES_IN_HOURS,
    RevokeReason,
    active_link,
    blocked_links,
    input_rights,
    link_event,
    link_state,
)
from app.domains.delivery.tokens import new_secret, secret_hash
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import AssetVersion, DeliveryLink

log = get_logger("kbt.delivery")

MAX_PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class LinkTerms:
    expires_in_hours: int
    max_downloads: int
    label: str | None


@dataclass(frozen=True, slots=True)
class LinkView:
    id: uuid.UUID
    project_id: uuid.UUID
    version_id: uuid.UUID
    version_number: int
    label: str | None
    state: str
    blocked_reason: str | None  # a LinkBlock value, ACTIVE links only
    expires_at: datetime
    max_downloads: int
    download_count: int
    failed_attempts: int
    locked_at: datetime | None
    revoked_at: datetime | None
    revoke_reason: str | None
    revoked_by_id: uuid.UUID | None
    revoked_by_name: str | None
    last_redeemed_at: datetime | None
    created_by_id: uuid.UUID
    created_by_name: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class LinkPage:
    items: list[LinkView]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class CreatedLink:
    link: LinkView
    url: str  # shown once: the secret is in its fragment
    project: ProjectView


def link_terms(expires_in_hours: int, max_downloads: int, label: str | None) -> LinkTerms:
    """The terms of a new link, checked here too (the API's schema checks them first)."""
    errors: list[FieldError] = []
    if not 1 <= expires_in_hours <= MAX_EXPIRES_IN_HOURS:
        errors.append(FieldError(field="expires_in_hours", code="out_of_range"))
    if not 1 <= max_downloads <= MAX_DOWNLOADS:
        errors.append(FieldError(field="max_downloads", code="out_of_range"))
    cleaned: str | None = None
    if label is not None:
        try:
            cleaned = clean_single_line(label, max_length=LABEL_MAX_LENGTH, min_length=0) or None
        except TextRejected as exc:
            errors.append(FieldError(field="label", code=exc.code))
    if errors:
        raise ValidationFailed(field_errors=errors)
    return LinkTerms(expires_in_hours=expires_in_hours, max_downloads=max_downloads, label=cleaned)


class DeliveryService:
    def __init__(
        self,
        *,
        authorizer: Authorizer,
        clock: Clock,
        has_fresh_mfa: Callable[[Principal], bool],
        base_url: str,
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa
        self._base_url = base_url.rstrip("/")

    async def create(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        expires_in_hours: int,
        max_downloads: int,
        label: str | None,
    ) -> CreatedLink:
        action = "delivery.link.create"
        terms = link_terms(expires_in_hours, max_downloads, label)
        session = uow.session
        project = await changeable_project(
            session,
            principal,
            project_id,
            Permission.DELIVERIES_MANAGE,
            authorizer=self._authorizer,
            action=action,
        )
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        status = parse_status(project.status)
        version = (
            await session.get(AssetVersion, project.approved_version_id)
            if status in CONTENT_LOCKED and project.approved_version_id is not None
            else None
        )
        if version is None:
            raise Conflict(
                "Only an approved version is delivered: approve one first.", code="PROJECT_NOT_APPROVED"
            )
        rights = await input_rights(session, version.id)
        if not rights.all_confirmed:
            raise Conflict(
                f"{rights.confirmed} of {rights.total} inputs of the approved version have confirmed rights. "
                "Confirm the rights of every input before delivering it.",
                code="RIGHTS_NOT_CONFIRMED",
            )
        now = self._clock.now()
        # A studio project of the Client Services unit delivers only once its client project is paid, or
        # with an Owner override that this link uses up (Phase 4).
        override = await require_final_file(uow, principal, project, purpose=FinalFilePurpose.LINK, now=now)
        active = await session.scalar(
            select(func.count())
            .select_from(DeliveryLink)
            .where(DeliveryLink.project_id == project.id, active_link(now))
        )
        if int(active or 0) >= MAX_ACTIVE_LINKS:
            raise Conflict(
                f"The project already has {MAX_ACTIVE_LINKS} active links. Revoke one first.",
                code="DELIVERY_LINK_LIMIT",
            )
        status_from = project.status
        if status is ProjectStatus.APPROVED:
            require_transition(project.status, ProjectStatus.DELIVERED)
            project.status = ProjectStatus.DELIVERED.value
            project.version += 1
            project.updated_at = now
        secret = new_secret()
        link = DeliveryLink(
            id=uuid.uuid4(),
            business_unit_id=project.business_unit_id,
            project_id=project.id,
            version_id=version.id,
            secret_hash=secret_hash(secret),
            label=terms.label,
            expires_at=now + timedelta(hours=terms.expires_in_hours),
            max_downloads=terms.max_downloads,
            download_count=0,
            failed_attempts=0,
            created_by=principal.user_id,
            created_at=now,
            version=1,
            client_override_id=None if override is None else override.id,
        )
        session.add(link)
        await session.flush()
        uow.record(
            link_event(
                principal,
                link,
                "delivery.link.created",
                {
                    "project_id": str(project.id),
                    "version_id": str(version.id),
                    "version_number": version.version_number,
                    "expires_at": link.expires_at.isoformat(),
                    "max_downloads": link.max_downloads,
                    "status_from": status_from,
                    "status_to": project.status,
                    "client_override_id": None if override is None else str(override.id),
                },
            )
        )
        return CreatedLink(
            link=(await _link_views(session, [(link, version.version_number)], now))[0],
            url=f"{self._base_url}/d/{link.id}#{secret}",
            project=(await project_views(session, [project]))[0],
        )

    async def list(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, *, limit: int, cursor: str | None
    ) -> LinkPage:
        """The project's links, newest first, ``limit`` at a time."""
        project = await visible_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action="delivery.link.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement: Select[DeliveryLink, int] = (
            select(DeliveryLink, AssetVersion.version_number)
            .join(AssetVersion, AssetVersion.id == DeliveryLink.version_id)
            .where(DeliveryLink.project_id == project.id)
        )
        if cursor:
            created_at, link_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(DeliveryLink.created_at, DeliveryLink.id) < tuple_(created_at, link_id)
            )
        statement = statement.order_by(DeliveryLink.created_at.desc(), DeliveryLink.id.desc()).limit(
            limit + 1
        )
        rows = [(link, number) for link, number in await uow.session.execute(statement)]
        page = rows[:limit]
        next_cursor = encode_cursor(page[-1][0].created_at, page[-1][0].id) if len(rows) > limit else None
        return LinkPage(
            items=await _link_views(uow.session, page, self._clock.now()), next_cursor=next_cursor
        )

    async def revoke(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, link_id: uuid.UUID
    ) -> LinkView:
        session = uow.session
        project = await changeable_project(
            session,
            principal,
            project_id,
            Permission.DELIVERIES_MANAGE,
            authorizer=self._authorizer,
            action="delivery.link.revoke",
        )
        found = (
            await session.execute(
                select(DeliveryLink, AssetVersion.version_number)
                .join(AssetVersion, AssetVersion.id == DeliveryLink.version_id)
                .where(DeliveryLink.id == link_id, DeliveryLink.project_id == project.id)
                .with_for_update(of=DeliveryLink)
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if found is None:
            raise NotFound()
        link, number = found
        now = self._clock.now()
        if link.revoked_at is None:
            link.revoked_at = now
            link.revoked_by = principal.user_id
            link.revoke_reason = RevokeReason.MANUAL.value
            link.version += 1
            await session.flush()
            uow.record(
                link_event(
                    principal,
                    link,
                    "delivery.link.revoked",
                    {
                        "reason": RevokeReason.MANUAL.value,
                        "project_id": str(link.project_id),
                        "version_id": str(link.version_id),
                    },
                )
            )
        return (await _link_views(session, [(link, number)], now))[0]


async def _link_views(
    session: AsyncSession, rows: Sequence[tuple[DeliveryLink, int]], now: datetime
) -> builtins.list[LinkView]:
    people = {link.created_by for link, _ in rows} | {link.revoked_by for link, _ in rows if link.revoked_by}
    names = await user_names(session, people)
    blocked = await blocked_links(session, [link for link, _ in rows], now)
    return [
        LinkView(
            id=link.id,
            project_id=link.project_id,
            version_id=link.version_id,
            version_number=number,
            label=link.label,
            state=link_state(link, now).value,
            blocked_reason=blocked[link.id].value if link.id in blocked else None,
            expires_at=link.expires_at,
            max_downloads=link.max_downloads,
            download_count=link.download_count,
            failed_attempts=link.failed_attempts,
            locked_at=link.locked_at,
            revoked_at=link.revoked_at,
            revoke_reason=link.revoke_reason,
            revoked_by_id=link.revoked_by,
            revoked_by_name=names.get(link.revoked_by, "") if link.revoked_by else None,
            last_redeemed_at=link.last_redeemed_at,
            created_by_id=link.created_by,
            created_by_name=names.get(link.created_by, ""),
            created_at=link.created_at,
        )
        for link, number in rows
    ]


__all__ = ["CreatedLink", "DeliveryService", "LinkPage", "LinkTerms", "LinkView", "link_terms"]

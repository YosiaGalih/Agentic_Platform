"""The asset library (docs/phase-2/DESIGN.md sections 5.5, 10 and 14): browse, edit metadata, archive, and
decide usage rights.

* Reading needs ``assets.read`` in the asset's unit; any other asset (missing, another unit) is "not
  found". Changing anything first finds the asset that way, then checks the action's own permission
  (``assets.upload`` for metadata, ``assets.archive``, ``creative.approve`` for rights); a denial is a 403,
  audited in its own transaction.
* Metadata edits and rights decisions name the ``version`` they were made against: a stale one is a 409, so
  nobody confirms rights for a license note they have not seen. The source of an upload never changes.
* Changing the license note puts a decided asset back to ``UNCONFIRMED``: the decision was about the old note.
* Audit metadata names fields and statuses, never their text (titles, notes and reasons are user text).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, PermissionDenied, ValidationFailed
from app.core.pagination import decode_cursor, encode_cursor
from app.core.text import TextRejected, clean_single_line
from app.domains.assets.media_urls import MediaUrlService
from app.domains.assets.views import AssetView, asset_view, people_of, user_names, visible_asset
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import Asset, AssetVersion

MAX_PAGE_SIZE = 100
MAX_TAGS = 10
MAX_QUERY_LENGTH = 100
EDITABLE_FIELDS = frozenset({"title", "description", "tags", "license_note"})
_NOT_NULLABLE = frozenset({"title", "tags"})


class RightsDecision(StrEnum):
    CONFIRM = "CONFIRM"
    REVOKE = "REVOKE"


_DECIDED_STATUS = {RightsDecision.CONFIRM: "CONFIRMED", RightsDecision.REVOKE: "REVOKED"}
_DECISION_ACTION = {
    RightsDecision.CONFIRM: "asset.rights_confirmed",
    RightsDecision.REVOKE: "asset.rights_revoked",
}


@dataclass(frozen=True)
class AssetFilter:
    business_unit_id: uuid.UUID | None = None
    kind: str | None = None
    status: str | None = None
    query: str | None = None  # matched against the title and the tags, case-insensitively
    include_archived: bool = False


@dataclass(frozen=True)
class AssetPage:
    items: list[AssetView]
    next_cursor: str | None


def normalize_tags(tags: list[str]) -> list[str]:
    """Tags as given, without empty ones and without repeats that differ only in case (the first wins)."""
    kept: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        text = tag.strip()
        if text and text.casefold() not in seen:
            seen.add(text.casefold())
            kept.append(text)
    return kept


def _search_text(value: str | None) -> str | None:
    """The search text as typed, trimmed; control characters (NUL included) are a field error, not a query."""
    if value is None:
        return None
    try:
        return clean_single_line(value, max_length=MAX_QUERY_LENGTH, min_length=0) or None
    except TextRejected as exc:
        raise ValidationFailed(field_errors=[FieldError(field="q", code=exc.code)]) from exc


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class AssetLibrary:
    def __init__(self, *, authorizer: Authorizer, clock: Clock, media_urls: MediaUrlService) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._media_urls = media_urls

    # ------------------------------------------------------------------ read
    async def list_assets(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        filters: AssetFilter,
        limit: int,
        cursor: str | None,
    ) -> AssetPage:
        """Newest change first (``updated_at``, then id), ``limit`` at a time; archived assets on request."""
        units = await self._authorizer.units_for(
            principal, Permission.ASSETS_READ, filters.business_unit_id, action="asset.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(Asset).where(Asset.business_unit_id.in_(units))
        if filters.kind is not None:
            statement = statement.where(Asset.kind == filters.kind)
        if filters.status is not None:
            statement = statement.where(Asset.status == filters.status)
        if not filters.include_archived:
            statement = statement.where(Asset.archived_at.is_(None))
        query = _search_text(filters.query)
        if query:
            pattern = _like(query)
            statement = statement.where(
                or_(
                    Asset.title.ilike(pattern, escape="\\"),
                    func.array_to_string(Asset.tags, " ").ilike(pattern, escape="\\"),
                )
            )
        if cursor:
            updated_at, asset_id = decode_cursor(cursor)
            statement = statement.where(
                or_(
                    Asset.updated_at < updated_at,
                    (Asset.updated_at == updated_at) & (Asset.id < asset_id),
                )
            )
        statement = statement.order_by(Asset.updated_at.desc(), Asset.id.desc()).limit(limit + 1)
        assets = list((await uow.session.execute(statement)).scalars())
        page = assets[:limit]
        items = await self._views(uow.session, page)
        next_cursor = None
        if len(assets) > limit:
            next_cursor = encode_cursor(page[-1].updated_at, page[-1].id)
        return AssetPage(items=items, next_cursor=next_cursor)

    async def get_asset(self, uow: UnitOfWork, principal: Principal, asset_id: uuid.UUID) -> AssetView:
        asset = await visible_asset(
            uow.session, principal, asset_id, authorizer=self._authorizer, action="asset.get"
        )
        return (await self._views(uow.session, [asset]))[0]

    # ------------------------------------------------------------------ change
    async def update_metadata(
        self,
        uow: UnitOfWork,
        principal: Principal,
        asset_id: uuid.UUID,
        *,
        expected_version: int,
        changes: dict[str, Any],
    ) -> AssetView:
        """Change the fields in ``changes`` (only those the client sent; ``description`` and
        ``license_note`` may be None)."""
        unknown = set(changes) - EDITABLE_FIELDS
        if unknown or not changes:
            raise ValidationFailed(
                field_errors=[FieldError(field=f, code="not_editable") for f in sorted(unknown)]
                or [FieldError(field="body", code="no_changes")]
            )
        nulls = sorted(name for name in _NOT_NULLABLE if name in changes and changes[name] is None)
        if nulls:
            raise ValidationFailed(field_errors=[FieldError(field=n, code="null_not_allowed") for n in nulls])
        if "tags" in changes:
            changes = {**changes, "tags": normalize_tags(changes["tags"])}
            if len(changes["tags"]) > MAX_TAGS:
                raise ValidationFailed(field_errors=[FieldError(field="tags", code="too_many")])

        asset = await self._changeable(
            uow, principal, asset_id, Permission.ASSETS_UPLOAD, action="asset.metadata.update"
        )
        self._check_version(asset, expected_version)
        changed = [name for name in sorted(changes) if getattr(asset, name) != changes[name]]
        if not changed:
            return (await self._views(uow.session, [asset]))[0]
        for name in changed:
            setattr(asset, name, changes[name])
        previous_rights = asset.rights_status
        # A confirmation covered the note as it was; a revocation stands until a decider changes it.
        rights_reset = "license_note" in changed and previous_rights == "CONFIRMED"
        if rights_reset:
            asset.rights_status = "UNCONFIRMED"
            asset.rights_decided_by = None
            asset.rights_decided_at = None
            asset.rights_note = None
        self._touch(asset)
        await uow.session.flush()
        uow.record(self._event(principal, asset, "asset.metadata.updated", {"changed": changed}))
        if rights_reset:
            uow.record(
                self._event(principal, asset, "asset.rights_reset", {"previous_status": previous_rights})
            )
        return (await self._views(uow.session, [asset]))[0]

    async def archive(
        self, uow: UnitOfWork, principal: Principal, asset_id: uuid.UUID, *, reason: str
    ) -> AssetView:
        """Hide the asset from the library and from new selections; nothing is deleted. Archiving an
        archived asset changes nothing."""
        if not reason.strip():
            raise ValidationFailed(field_errors=[FieldError(field="reason", code="required")])
        asset = await self._changeable(
            uow, principal, asset_id, Permission.ASSETS_ARCHIVE, action="asset.archive"
        )
        if asset.archived_at is None:
            asset.archived_at = self._clock.now()
            asset.archived_by = principal.user_id
            asset.archive_reason = reason
            self._touch(asset)
            await uow.session.flush()
            uow.record(self._event(principal, asset, "asset.archived", {"status": asset.status}))
        return (await self._views(uow.session, [asset]))[0]

    async def decide_rights(
        self,
        uow: UnitOfWork,
        principal: Principal,
        asset_id: uuid.UUID,
        *,
        decision: RightsDecision,
        note: str | None,
        expected_version: int,
    ) -> AssetView:
        """Confirm or revoke the right to use an uploaded asset, with a note. Revoking blocks every delivery
        that uses the asset at its next check (section 5.5). Deciding what is already decided changes
        nothing."""
        if not note or not note.strip():
            raise ValidationFailed(field_errors=[FieldError(field="note", code="required")])
        asset = await self._changeable(
            uow, principal, asset_id, Permission.CREATIVE_APPROVE, action="asset.rights.decide"
        )
        self._check_version(asset, expected_version)
        if asset.kind == "RENDER_OUTPUT":
            raise Conflict(
                "A render output has no rights of its own; decide them for its inputs.",
                code="RIGHTS_NOT_APPLICABLE",
            )
        target = _DECIDED_STATUS[decision]
        previous = asset.rights_status
        if previous != target:
            asset.rights_status = target
            asset.rights_decided_by = principal.user_id
            asset.rights_decided_at = self._clock.now()
            asset.rights_note = note
            self._touch(asset)
            await uow.session.flush()
            uow.record(
                self._event(
                    principal,
                    asset,
                    _DECISION_ACTION[decision],
                    {"previous_status": previous, "source": asset.source},
                )
            )
        return (await self._views(uow.session, [asset]))[0]

    # ------------------------------------------------------------------ helpers
    async def _changeable(
        self,
        uow: UnitOfWork,
        principal: Principal,
        asset_id: uuid.UUID,
        permission: Permission,
        *,
        action: str,
    ) -> Asset:
        asset = await visible_asset(
            uow.session, principal, asset_id, authorizer=self._authorizer, action=action, for_update=True
        )
        if not principal.can_in_business_unit(permission, asset.business_unit_id):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="permission_denied",
                error=PermissionDenied(),
                permission=permission,
                business_unit_id=asset.business_unit_id,
                resource_type="asset",
                resource_id=str(asset.id),
            )
        return asset

    @staticmethod
    def _check_version(asset: Asset, expected_version: int) -> None:
        if asset.version != expected_version:
            raise Conflict(
                "The asset was changed by someone else. Reload and try again.", code="VERSION_CONFLICT"
            )

    def _touch(self, asset: Asset) -> None:
        asset.version += 1
        asset.updated_at = self._clock.now()

    @staticmethod
    def _event(principal: Principal, asset: Asset, action: str, metadata: dict[str, Any]) -> AuditEvent:
        return AuditEvent(
            action=action,
            resource_type="asset",
            resource_id=str(asset.id),
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.USER,
            actor_user_id=principal.user_id,
            actor_session_id=principal.session.id,
            business_unit_id=asset.business_unit_id,
            metadata={**metadata, "version": asset.version},
        )

    async def _views(self, session: AsyncSession, assets: list[Asset]) -> list[AssetView]:
        """Views with each asset's newest version, the names of its creator and rights decider and (when
        clean) a thumbnail URL of its current version, in at most three queries whatever the number of assets
        and of their versions."""
        if not assets:
            return []
        newest = (
            select(AssetVersion)
            .where(AssetVersion.asset_id.in_([asset.id for asset in assets]))
            .order_by(AssetVersion.asset_id, AssetVersion.version_number.desc())
            .ext(distinct_on(AssetVersion.asset_id))
        )
        latest = {version.asset_id: version for version in (await session.execute(newest)).scalars()}
        by_id = {version.id: version for version in latest.values()}
        # The current version is the newest clean one: older than the newest while a newer one is processing.
        missing = {
            asset.current_version_id
            for asset in assets
            if asset.current_version_id is not None and asset.current_version_id not in by_id
        }
        if missing:
            current = select(AssetVersion).where(AssetVersion.id.in_(missing))
            by_id |= {version.id: version for version in (await session.execute(current)).scalars()}
        names = await user_names(session, people_of(assets))
        return [
            asset_view(
                asset,
                latest.get(asset.id),
                names,
                self._media_urls.thumbnail(
                    by_id.get(asset.current_version_id) if asset.current_version_id is not None else None
                ),
            )
            for asset in assets
        ]

"""Versioned metadata of a stock item and its checklist (docs/phase-3/DESIGN.md sections 5.3 and 5.4).

* A version is never changed: saving makes the next version (1, 2, ...) and, for a person's version, makes it
  the item's current one. Its ``content_hash`` is the SHA-256 of the canonical JSON of the four fields.
* Exactly one author: a person, or an agent run (Task 13 inserts those through ``kbt_agent_worker``; they are
  drafts and never become current). ``adopt`` copies an agent draft into a new person's version that names the
  draft (409 ``ALREADY_HUMAN`` for a person's version); a person may then edit it as any other version.
* Text goes through ``stock/text.py`` and is refused, not rewritten (400 with one field error per field).
  Limits here are the loose ones of section 5.3; each marketplace's stricter limits are the checklist's.
  ``categories`` maps a marketplace key to a category or a list of at most 5; whether they are on the
  marketplace's list is the checklist's to say.
* The checklist of an item for a marketplace reads its clip, its attested content facts and its current
  (person's) metadata against the marketplace's current rule set.
* Reading needs ``stock.read``, writing ``stock.edit``, in the item's unit; an archived item takes no new
  version (409 ``ITEM_ARCHIVED``). Audit metadata names version ids and numbers, never the text.
"""

from __future__ import annotations

import builtins
import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, ValidationFailed
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents.ratings import Verdict, record_action
from app.domains.assets.views import user_names
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.stock.checklist import Checklist, clip_facts, evaluate
from app.domains.stock.items import StockItemService, item_event, require_active
from app.domains.stock.rules import RULE_SETS
from app.domains.stock.rules.base import MetadataFacts, PlatformKey, RuleSet
from app.domains.stock.text import (
    TextRejected,
    clean_category,
    clean_description,
    clean_keywords,
    clean_title,
)
from app.domains.stock.units import visible_stock_row
from app.infrastructure.models import AssetVersion, StockItem, StockMetadataVersion

MAX_PAGE_SIZE = 100
CATEGORIES_PER_PLATFORM_MAX = 5
PERSON = "PERSON"
AGENT = "AGENT"


@dataclass(frozen=True)
class MetadataIn:
    title: str
    description: str
    keywords: Sequence[str]
    categories: Mapping[str, str | Sequence[str]]


@dataclass(frozen=True)
class MetadataVersionView:
    id: uuid.UUID
    item_id: uuid.UUID
    business_unit_id: uuid.UUID
    version_number: int
    title: str
    description: str
    keywords: tuple[str, ...]
    categories: dict[str, Any]
    content_hash: str
    author: str  # PERSON or AGENT
    created_by_id: uuid.UUID | None
    created_by_name: str | None
    created_by_run_id: uuid.UUID | None
    adopted_from_id: uuid.UUID | None
    created_at: datetime
    current: bool


@dataclass(frozen=True)
class MetadataVersionPage:
    items: list[MetadataVersionView]
    next_cursor: str | None


@dataclass(frozen=True)
class ItemChecklist:
    checklist: Checklist
    rules: RuleSet
    metadata_version_id: uuid.UUID | None
    rules_stale: bool


# ---------------------------------------------------------------------- cleaning (shared with the agent tool)
def clean_category_list(values: Sequence[str]) -> list[str]:
    """A marketplace's categories: each cleaned, duplicates dropped in first-seen order, at most 5."""
    names: list[str] = []
    for name in (clean_category(entry) for entry in values):
        if name not in names:
            names.append(name)
    if len(names) > CATEGORIES_PER_PLATFORM_MAX:
        raise TextRejected("TOO_MANY")
    return names


def _categories(values: Mapping[str, str | Sequence[str]], errors: list[FieldError]) -> dict[str, Any]:
    known = {key.value for key in PlatformKey}
    if any(key not in known for key in values):
        errors.append(FieldError(field="categories", code="UNKNOWN_PLATFORM"))
        return {}
    cleaned: dict[str, Any] = {}
    for key in (key.value for key in PlatformKey if key.value in values):
        value = values[key]
        try:
            if isinstance(value, str):
                cleaned[key] = clean_category(value)
                continue
            names = clean_category_list(value)
            if names:
                cleaned[key] = names
        except TextRejected as exc:
            errors.append(FieldError(field=f"categories.{key}", code=exc.code))
    return cleaned


def clean_metadata(meta: MetadataIn) -> dict[str, Any]:
    """The cleaned fields of a metadata version, or one ``ValidationFailed`` naming every refused field."""
    cleaned: dict[str, Any] = {}
    errors: list[FieldError] = []
    try:
        cleaned["title"] = clean_title(meta.title)
    except TextRejected as exc:
        errors.append(FieldError(field="title", code=exc.code))
    try:
        cleaned["description"] = clean_description(meta.description)
    except TextRejected as exc:
        errors.append(FieldError(field="description", code=exc.code))
    try:
        cleaned["keywords"] = clean_keywords(meta.keywords)
    except TextRejected as exc:
        errors.append(FieldError(field="keywords", code=exc.code))
    cleaned["categories"] = _categories(meta.categories, errors)
    if errors:
        raise ValidationFailed(field_errors=errors)
    return cleaned


def numbering_lock_key(item_id: uuid.UUID) -> str:
    """The key of the transaction advisory lock that numbers the item's metadata versions."""
    return f"stock.metadata.numbering:{item_id}"


async def lock_numbering(session: AsyncSession, item_id: uuid.UUID) -> None:
    """Number the item's next version alone. A person's save also locks the item row, but the agent worker
    may not lock rows (that needs UPDATE): both writers take this lock instead, so neither reads a stale
    highest number and fails on the unique (item, number) pair. Held until the transaction ends."""
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(numbering_lock_key(item_id), 0)))
    )


async def next_version_number(session: AsyncSession, item_id: uuid.UUID) -> int:
    """The item's next version number; the caller holds ``lock_numbering``."""
    latest = await session.scalar(
        select(func.max(StockMetadataVersion.version_number)).where(StockMetadataVersion.item_id == item_id)
    )
    return int(latest or 0) + 1


def content_hash(fields: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of title, description, keywords and categories."""
    canonical = json.dumps(
        {key: fields[key] for key in ("title", "description", "keywords", "categories")},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def metadata_facts(version: StockMetadataVersion, platform: PlatformKey) -> MetadataFacts:
    value = (version.categories or {}).get(platform.value)
    categories: tuple[str, ...] = (
        () if value is None else (value,) if isinstance(value, str) else tuple(value)
    )
    return MetadataFacts(
        title=version.title,
        description=version.description,
        keywords=tuple(version.keywords),
        categories=categories,
    )


async def checklist_for(session: AsyncSession, item: StockItem, platform: PlatformKey) -> Checklist:
    """The item's checklist for ``platform`` under its current rule set, with the current person's
    metadata."""
    meta = (
        None
        if item.current_metadata_version_id is None
        else await session.get(StockMetadataVersion, item.current_metadata_version_id)
    )
    return await checklist_with(session, item, platform, meta)


async def checklist_with(
    session: AsyncSession, item: StockItem, platform: PlatformKey, meta: StockMetadataVersion | None
) -> Checklist:
    """The item's checklist for ``platform`` under its current rule set, with the given metadata version
    (a submission's, at approval)."""
    version = await session.get(AssetVersion, item.asset_version_id)
    if version is None:  # pragma: no cover - the item's foreign key keeps its version
        raise NotFound()
    rules = RULE_SETS[platform]
    return evaluate(
        clip_facts(item, version), None if meta is None else metadata_facts(meta, platform), rules
    )


# ---------------------------------------------------------------------- views
async def version_views(
    session: AsyncSession, versions: Sequence[StockMetadataVersion], current_id: uuid.UUID | None
) -> list[MetadataVersionView]:
    names = await user_names(session, {v.created_by for v in versions if v.created_by is not None})
    return [
        MetadataVersionView(
            id=version.id,
            item_id=version.item_id,
            business_unit_id=version.business_unit_id,
            version_number=version.version_number,
            title=version.title,
            description=version.description,
            keywords=tuple(version.keywords),
            categories=dict(version.categories or {}),
            content_hash=version.content_hash,
            author=AGENT if version.created_by_run_id is not None else PERSON,
            created_by_id=version.created_by,
            created_by_name=None if version.created_by is None else names.get(version.created_by, ""),
            created_by_run_id=version.created_by_run_id,
            adopted_from_id=version.adopted_from_id,
            created_at=version.created_at,
            current=version.id == current_id,
        )
        for version in versions
    ]


class MetadataService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock, items: StockItemService) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._items = items

    async def create_version(
        self, uow: UnitOfWork, principal: Principal, item_id: uuid.UUID, meta: MetadataIn
    ) -> MetadataVersionView:
        """A person's new version, now the item's current one."""
        item = await self._items.changeable(uow.session, principal, item_id, action="stock.metadata.create")
        require_active(item)
        fields = clean_metadata(meta)
        version = await self._insert(uow, principal, item, fields, adopted_from=None)
        uow.record(
            item_event(
                principal,
                item,
                "stock.metadata.version_created",
                {"metadata_version_id": str(version.id), "version_number": version.version_number},
            )
        )
        return (await version_views(uow.session, [version], item.current_metadata_version_id))[0]

    async def adopt(
        self, uow: UnitOfWork, principal: Principal, item_id: uuid.UUID, version_id: uuid.UUID
    ) -> MetadataVersionView:
        """Copy an agent's draft into a new person's version, now the item's current one."""
        item = await self._items.changeable(uow.session, principal, item_id, action="stock.metadata.adopt")
        require_active(item)
        draft = (
            await uow.session.execute(
                select(StockMetadataVersion).where(
                    StockMetadataVersion.id == version_id, StockMetadataVersion.item_id == item.id
                )
            )
        ).scalar_one_or_none()
        if draft is None:
            raise NotFound()
        if draft.created_by_run_id is None:
            raise Conflict("This version is already a person's.", code="ALREADY_HUMAN")
        fields = clean_metadata(
            MetadataIn(
                title=draft.title,
                description=draft.description,
                keywords=draft.keywords,
                categories=draft.categories or {},
            )
        )
        version = await self._insert(uow, principal, item, fields, adopted_from=draft.id)
        uow.record(
            item_event(
                principal,
                item,
                "stock.metadata.adopted",
                {
                    "metadata_version_id": str(version.id),
                    "adopted_from_id": str(draft.id),
                    "version_number": version.version_number,
                },
            )
        )
        await record_action(
            uow,
            principal,
            run_id=draft.created_by_run_id,
            tool_name="draft_stock_metadata",
            output_key="metadata_version_id",
            object_id=draft.id,
            verdict=Verdict.USED,
            now=version.created_at,
        )
        return (await version_views(uow.session, [version], item.current_metadata_version_id))[0]

    async def list_versions(
        self, uow: UnitOfWork, principal: Principal, item_id: uuid.UUID, *, limit: int, cursor: str | None
    ) -> MetadataVersionPage:
        """Newest first, ``limit`` at a time."""
        item = await self._visible(uow.session, principal, item_id, action="stock.metadata.list")
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(StockMetadataVersion).where(StockMetadataVersion.item_id == item.id)
        if cursor:
            created_at, version_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(StockMetadataVersion.created_at, StockMetadataVersion.id)
                < tuple_(created_at, version_id)
            )
        statement = statement.order_by(StockMetadataVersion.created_at.desc(), StockMetadataVersion.id.desc())
        versions = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = versions[:limit]
        next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(versions) > limit else None
        return MetadataVersionPage(
            items=await version_views(uow.session, page, item.current_metadata_version_id),
            next_cursor=next_cursor,
        )

    async def checklist(
        self, uow: UnitOfWork, principal: Principal, item_id: uuid.UUID, platform: PlatformKey
    ) -> ItemChecklist:
        item = await self._visible(uow.session, principal, item_id, action="stock.item.checklist")
        rules = RULE_SETS[platform]
        return ItemChecklist(
            checklist=await checklist_for(uow.session, item, platform),
            rules=rules,
            metadata_version_id=item.current_metadata_version_id,
            rules_stale=rules.stale_on(self._clock.now().date()),
        )

    # ------------------------------------------------------------------ helpers
    async def _visible(
        self, session: AsyncSession, principal: Principal, item_id: uuid.UUID, *, action: str
    ) -> StockItem:
        return await visible_stock_row(
            session,
            principal,
            StockItem,
            item_id,
            read=Permission.STOCK_READ,
            authorizer=self._authorizer,
            action=action,
        )

    async def _insert(
        self,
        uow: UnitOfWork,
        principal: Principal,
        item: StockItem,
        fields: dict[str, Any],
        *,
        adopted_from: uuid.UUID | None,
    ) -> StockMetadataVersion:
        """The next version of the (locked) item, by ``principal``, made current."""
        session = uow.session
        await lock_numbering(session, item.id)
        number = await next_version_number(session, item.id)
        now = self._clock.now()
        version = StockMetadataVersion(
            id=uuid.uuid4(),
            business_unit_id=item.business_unit_id,
            item_id=item.id,
            version_number=number,
            **fields,
            content_hash=content_hash(fields),
            adopted_from_id=adopted_from,
            created_by=principal.user_id,
            created_by_run_id=None,
            created_at=now,
        )
        session.add(version)
        await session.flush()
        item.current_metadata_version_id = version.id
        item.updated_at = now
        await session.flush()
        return version

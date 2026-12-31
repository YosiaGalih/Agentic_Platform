"""Stock items (docs/phase-3/DESIGN.md section 5.2): one clip of a STOCK_VIDEO unit offered to marketplaces.

* An item pins one asset version, made from
  - an upload: a ``VIDEO`` asset whose current version is ``CLEAN`` and which is not archived; or
  - a render: an output version of a creative project whose last review decision is ``APPROVE``; or
  - a final video of Video Otomatis that was made for marketplaces and not by the simulator.
  Each version makes at most one item (409 ``ITEM_EXISTS``); a newer version of the same asset makes a
  new item.
  The refusals, in the order they are checked: ``ITEM_EXISTS``, ``NOT_A_VIDEO``, ``ASSET_NOT_READY``,
  ``VERSION_NOT_CURRENT``, ``ASSET_ARCHIVED``, ``NOT_FOR_STOCK``, ``SIMULATED_ONLY``,
  ``RENDER_NOT_APPROVED`` (all 409). The asset row is locked
  first, so two requests for the same file make one item.
* Linking an idea: only an ``ACCEPTED`` or ``IN_PRODUCTION`` idea of the same unit (409 ``IDEA_NOT_OPEN``);
  the first item of an ``ACCEPTED`` idea moves it to ``IN_PRODUCTION``. A task must be readable in the same
  unit.
* Content facts are attested by a person (``update_facts``); until then they are NULL and the checklist fails.
  ``ai_generated`` is derived from the material (``rights.derived_ai``) and a person may only switch it on
  (409 ``AI_FLAG_DERIVED``); an AI clip names its generator (``ai_tool``), a clip that is not AI has none.
* The rights gate (``rights.rights_blocks``) is read live with every detail; it never blocks creating an item.
* Reading needs ``stock.read``, changing needs ``stock.edit``, in the item's unit (``stock/units.py``). Facts
  and archiving carry ``expected_version`` (409 ``VERSION_CONFLICT``); an archived item no longer changes
  (409 ``ITEM_ARCHIVED``). An item with an open submission (waiting, approved, submitted, in review or
  accepted) is not archived (409 ``SUBMISSION_OPEN``).
* Audit metadata names fields, origins and identifiers, never the content note or release names.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, ValidationFailed
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.stock.checklist import clip_facts
from app.domains.stock.ideas import RESOURCE_TYPE as IDEA_RESOURCE_TYPE
from app.domains.stock.ideas import IdeaStatus
from app.domains.stock.reports import ItemRoyalty, RoyaltyStep, item_royalties, item_royalty_steps
from app.domains.stock.rights import (
    APPROVE,
    Origin,
    RightsBlock,
    derived_ai,
    last_decision,
    render_inputs,
    rights_blocks,
)
from app.domains.stock.submission_status import OPEN_STATUSES, SubmissionStatus
from app.domains.stock.text import TextRejected, clean_line, clean_note, clean_release_names
from app.domains.stock.units import changeable_stock_row, require_stock_unit, require_task, visible_stock_row
from app.domains.video.finals import finals_not_for_sale
from app.infrastructure.models import (
    Asset,
    AssetVersion,
    RenderJob,
    StockIdea,
    StockItem,
    StockMetadataVersion,
    StockSubmission,
    StockSubmissionTransition,
)

MAX_PAGE_SIZE = 100
CONTENT_NOTE_MAX = 1000
AI_TOOL_MAX = 60
RESOURCE_TYPE = "stock_item"
VIDEO_KIND = "VIDEO"
CLEAN = "CLEAN"
LINKABLE_IDEA_STATUSES = frozenset({IdeaStatus.ACCEPTED.value, IdeaStatus.IN_PRODUCTION.value})


class ItemStatus(StrEnum):
    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"


class TimelineEvent(StrEnum):
    IDEA_CREATED = "IDEA_CREATED"
    ITEM_CREATED = "ITEM_CREATED"
    METADATA_VERSION_CREATED = "METADATA_VERSION_CREATED"
    FACTS_UPDATED = "FACTS_UPDATED"
    SUBMISSION_STATUS = "SUBMISSION_STATUS"
    ROYALTY_POSTED = "ROYALTY_POSTED"
    ROYALTY_VOIDED = "ROYALTY_VOIDED"
    ARCHIVED = "ARCHIVED"


# Events at the same moment keep this order.
_TIMELINE_ORDER = {event: position for position, event in enumerate(TimelineEvent)}


@dataclass(frozen=True)
class FactsIn:
    has_people: bool
    has_property: bool
    release_names: Sequence[str]
    content_note: str | None
    ai_generated: bool
    ai_tool: str | None


@dataclass(frozen=True)
class TechnicalFacts:
    duration_seconds: Decimal | None
    width: int | None
    height: int | None
    fps: Decimal | None
    video_codec: str | None
    has_audio: bool | None
    hdr: bool | None
    size_bytes: int
    extension: str


@dataclass(frozen=True)
class ContentFacts:
    has_people: bool | None
    has_property: bool | None
    release_names: tuple[str, ...]
    content_note: str | None
    ai_generated: bool
    ai_generated_derived: bool
    ai_tool: str | None
    updated_by_id: uuid.UUID | None
    updated_by_name: str | None
    updated_at: datetime | None


@dataclass(frozen=True)
class ItemView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    asset_id: uuid.UUID
    asset_version_id: uuid.UUID
    asset_title: str
    asset_version_number: int
    origin: str
    project_id: uuid.UUID | None
    idea_id: uuid.UUID | None
    task_id: uuid.UUID | None
    status: str
    technical: TechnicalFacts
    content: ContentFacts
    current_metadata_version_id: uuid.UUID | None
    created_by_id: uuid.UUID
    created_by_name: str
    created_at: datetime
    updated_at: datetime
    archived_by_id: uuid.UUID | None
    archived_by_name: str | None
    archived_at: datetime | None
    version: int


@dataclass(frozen=True)
class TimelineEntry:
    at: datetime
    event: TimelineEvent
    by_id: uuid.UUID | None  # a person; None for an agent run or the system
    by_name: str | None
    ref_id: uuid.UUID | None  # the idea, metadata version, ... the event is about
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ItemDetail:
    item: ItemView
    rights_blocks: list[RightsBlock]
    timeline: list[TimelineEntry]
    royalties: list[ItemRoyalty] | None  # None: the reader may not see royalties in the item's unit


@dataclass(frozen=True)
class ItemPage:
    items: list[ItemView]
    next_cursor: str | None


# ---------------------------------------------------------------------- facts
def clean_facts(facts: FactsIn) -> dict[str, Any]:
    """The cleaned columns of the content facts, or one ``ValidationFailed`` naming every refused field."""
    cleaned: dict[str, Any] = {
        "has_identifiable_people": facts.has_people,
        "has_identifiable_property": facts.has_property,
        "ai_generated": facts.ai_generated,
    }
    errors: list[FieldError] = []
    try:
        cleaned["release_names"] = clean_release_names(facts.release_names)
    except TextRejected as exc:
        errors.append(FieldError(field="release_names", code=exc.code))
    try:
        cleaned["content_note"] = clean_note(facts.content_note, max_length=CONTENT_NOTE_MAX)
    except TextRejected as exc:
        errors.append(FieldError(field="content_note", code=exc.code))
    tool = facts.ai_tool if facts.ai_tool is None or facts.ai_tool.strip() else None
    if facts.ai_generated and tool is None:
        errors.append(FieldError(field="ai_tool", code="required"))
    elif not facts.ai_generated and tool is not None:
        errors.append(FieldError(field="ai_tool", code="NOT_APPLICABLE"))
    else:
        try:
            cleaned["ai_tool"] = None if tool is None else clean_line(tool, max_length=AI_TOOL_MAX)
        except TextRejected as exc:
            errors.append(FieldError(field="ai_tool", code=exc.code))
    if errors:
        raise ValidationFailed(field_errors=errors)
    return cleaned


# ---------------------------------------------------------------------- views and events
async def item_views(session: AsyncSession, items: Sequence[StockItem]) -> list[ItemView]:
    if not items:
        return []
    assets = {
        asset.id: asset
        for asset in (
            await session.execute(select(Asset).where(Asset.id.in_({item.asset_id for item in items})))
        ).scalars()
    }
    versions = {
        version.id: version
        for version in (
            await session.execute(
                select(AssetVersion).where(AssetVersion.id.in_({item.asset_version_id for item in items}))
            )
        ).scalars()
    }
    people = {item.created_by for item in items}
    people |= {item.facts_updated_by for item in items if item.facts_updated_by is not None}
    people |= {item.archived_by for item in items if item.archived_by is not None}
    names = await user_names(session, people)
    views = []
    for item in items:
        version = versions[item.asset_version_id]
        clip = clip_facts(item, version)
        views.append(
            ItemView(
                id=item.id,
                business_unit_id=item.business_unit_id,
                asset_id=item.asset_id,
                asset_version_id=item.asset_version_id,
                asset_title=assets[item.asset_id].title,
                asset_version_number=version.version_number,
                origin=item.origin,
                project_id=item.project_id,
                idea_id=item.idea_id,
                task_id=item.task_id,
                status=item.status,
                technical=TechnicalFacts(
                    duration_seconds=version.duration_seconds,
                    width=version.display_width,
                    height=version.display_height,
                    fps=clip.fps,
                    video_codec=clip.video_codec,
                    has_audio=version.has_audio,
                    hdr=version.hdr,
                    size_bytes=version.size_bytes,
                    extension=version.extension,
                ),
                content=ContentFacts(
                    has_people=item.has_identifiable_people,
                    has_property=item.has_identifiable_property,
                    release_names=tuple(item.release_names or ()),
                    content_note=item.content_note,
                    ai_generated=item.ai_generated,
                    ai_generated_derived=item.ai_generated_derived,
                    ai_tool=item.ai_tool,
                    updated_by_id=item.facts_updated_by,
                    updated_by_name=(
                        None if item.facts_updated_by is None else names.get(item.facts_updated_by, "")
                    ),
                    updated_at=item.facts_updated_at,
                ),
                current_metadata_version_id=item.current_metadata_version_id,
                created_by_id=item.created_by,
                created_by_name=names.get(item.created_by, ""),
                created_at=item.created_at,
                updated_at=item.updated_at,
                archived_by_id=item.archived_by,
                archived_by_name=None if item.archived_by is None else names.get(item.archived_by, ""),
                archived_at=item.archived_at,
                version=item.version,
            )
        )
    return views


async def item_timeline(
    session: AsyncSession, item: StockItem, royalty_steps: Sequence[RoyaltyStep] = ()
) -> list[TimelineEntry]:
    """The item's life in order: its idea, the item, metadata versions, facts, submission steps, the posting
    and voiding of royalty imports that carry its lines, and archiving."""
    entries: list[TimelineEntry] = []
    people: set[uuid.UUID] = {item.created_by}
    people |= {step.by for step in royalty_steps}
    idea = None if item.idea_id is None else await session.get(StockIdea, item.idea_id)
    if idea is not None and idea.created_by is not None:
        people.add(idea.created_by)
    versions = builtins.list(
        (
            await session.execute(
                select(StockMetadataVersion)
                .where(StockMetadataVersion.item_id == item.id)
                .order_by(StockMetadataVersion.version_number)
            )
        ).scalars()
    )
    people |= {version.created_by for version in versions if version.created_by is not None}
    if item.facts_updated_by is not None:
        people.add(item.facts_updated_by)
    if item.archived_by is not None:
        people.add(item.archived_by)
    steps = (
        await session.execute(
            select(StockSubmissionTransition, StockSubmission.platform_key, StockSubmission.requested_at)
            .join(StockSubmission, StockSubmission.id == StockSubmissionTransition.submission_id)
            .where(StockSubmission.item_id == item.id)
        )
    ).all()
    # Same-moment steps keep the order of their submissions and of the state machine.
    status_order = {status.value: position for position, status in enumerate(SubmissionStatus)}
    submission_steps = sorted(
        steps,
        key=lambda row: (
            row[0].created_at,
            row[2],
            row[0].submission_id,
            row[0].from_status is not None,
            status_order[row[0].to_status],
        ),
    )
    people |= {step.actor_id for step, _, _ in submission_steps}
    names = await user_names(session, people)

    def by(person: uuid.UUID | None) -> tuple[uuid.UUID | None, str | None]:
        return person, None if person is None else names.get(person, "")

    if idea is not None:
        entries.append(
            TimelineEntry(idea.created_at, TimelineEvent.IDEA_CREATED, *by(idea.created_by), idea.id)
        )
    entries.append(TimelineEntry(item.created_at, TimelineEvent.ITEM_CREATED, *by(item.created_by), item.id))
    for version in versions:
        entries.append(
            TimelineEntry(
                version.created_at,
                TimelineEvent.METADATA_VERSION_CREATED,
                *by(version.created_by),
                version.id,
                {"version_number": version.version_number, "agent": version.created_by_run_id is not None},
            )
        )
    if item.facts_updated_at is not None:
        entries.append(
            TimelineEntry(
                item.facts_updated_at, TimelineEvent.FACTS_UPDATED, *by(item.facts_updated_by), None
            )
        )
    for step, platform_key, _ in submission_steps:
        entries.append(
            TimelineEntry(
                step.created_at,
                TimelineEvent.SUBMISSION_STATUS,
                *by(step.actor_id),
                step.submission_id,
                {"platform_key": platform_key, "status": step.to_status},
            )
        )
    for royalty in royalty_steps:
        entries.append(
            TimelineEntry(
                royalty.at,
                TimelineEvent.ROYALTY_VOIDED if royalty.voided else TimelineEvent.ROYALTY_POSTED,
                *by(royalty.by),
                royalty.import_id,
                {"platform_key": royalty.platform_key, "lines": royalty.lines},
            )
        )
    if item.archived_at is not None:
        entries.append(TimelineEntry(item.archived_at, TimelineEvent.ARCHIVED, *by(item.archived_by), None))
    return sorted(entries, key=lambda entry: (entry.at, _TIMELINE_ORDER[entry.event]))


async def item_detail(session: AsyncSession, principal: Principal, item: StockItem) -> ItemDetail:
    """The item, its rights gate and timeline; its royalties only for a reader with
    ``stock.royalties.read`` in its unit."""
    royalties_visible = principal.can_in_business_unit(Permission.STOCK_ROYALTIES_READ, item.business_unit_id)
    return ItemDetail(
        item=(await item_views(session, [item]))[0],
        rights_blocks=await rights_blocks(session, item),
        timeline=await item_timeline(
            session, item, await item_royalty_steps(session, item) if royalties_visible else ()
        ),
        royalties=await item_royalties(session, item) if royalties_visible else None,
    )


def item_event(principal: Principal, item: StockItem, action: str, metadata: dict[str, Any]) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(item.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=item.business_unit_id,
        metadata=metadata,
    )


def _version_conflict() -> Conflict:
    return Conflict("The item was changed by someone else. Reload and try again.", code="VERSION_CONFLICT")


def require_active(item: StockItem) -> None:
    if item.status != ItemStatus.ACTIVE.value:
        raise Conflict("The item is archived.", code="ITEM_ARCHIVED")


class StockItemService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def create(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        asset_version_id: uuid.UUID,
        idea_id: uuid.UUID | None = None,
        task_id: uuid.UUID | None = None,
    ) -> ItemDetail:
        session = uow.session
        units = await self._authorizer.units_for(
            principal, Permission.STOCK_EDIT, None, action="stock.item.create"
        )
        version = (
            await session.execute(
                select(AssetVersion).where(
                    AssetVersion.id == asset_version_id, AssetVersion.business_unit_id.in_(units)
                )
            )
        ).scalar_one_or_none()
        if version is None:
            raise NotFound()
        unit = version.business_unit_id
        await require_stock_unit(session, unit)
        asset = (
            await session.execute(
                select(Asset)
                .where(Asset.id == version.asset_id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        existing = await session.scalar(
            select(StockItem.id).where(
                StockItem.business_unit_id == unit, StockItem.asset_version_id == version.id
            )
        )
        if existing is not None:
            raise Conflict("This file already has a stock item.", code="ITEM_EXISTS")
        origin, project_id = await self._origin(session, asset, version)
        if task_id is not None:
            await require_task(session, principal, unit, task_id)
        idea = None if idea_id is None else await self._open_idea(session, unit, idea_id)
        ai = await derived_ai(session, version.id)
        now = self._clock.now()
        item = StockItem(
            id=uuid.uuid4(),
            business_unit_id=unit,
            asset_id=asset.id,
            asset_version_id=version.id,
            origin=origin.value,
            project_id=project_id,
            idea_id=idea_id,
            task_id=task_id,
            has_identifiable_people=None,
            has_identifiable_property=None,
            release_names=[],
            content_note=None,
            ai_generated=ai,
            ai_generated_derived=ai,
            ai_tool=None,
            facts_updated_by=None,
            facts_updated_at=None,
            status=ItemStatus.ACTIVE.value,
            archived_by=None,
            archived_at=None,
            current_metadata_version_id=None,
            created_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
        )
        session.add(item)
        await session.flush()
        uow.record(
            item_event(
                principal,
                item,
                "stock.item.created",
                {
                    "origin": item.origin,
                    "asset_version_id": str(version.id),
                    "idea_id": None if idea_id is None else str(idea_id),
                    "task_id": None if task_id is None else str(task_id),
                    "ai_generated": ai,
                },
            )
        )
        if idea is not None and idea.status == IdeaStatus.ACCEPTED.value:
            idea.status = IdeaStatus.IN_PRODUCTION.value
            idea.version += 1
            idea.updated_at = now
            await session.flush()
            uow.record(
                AuditEvent(
                    action="stock.idea.status_changed",
                    resource_type=IDEA_RESOURCE_TYPE,
                    resource_id=str(idea.id),
                    outcome=Outcome.SUCCESS,
                    actor_type=ActorType.USER,
                    actor_user_id=principal.user_id,
                    actor_session_id=principal.session.id,
                    business_unit_id=idea.business_unit_id,
                    metadata={
                        "from": IdeaStatus.ACCEPTED.value,
                        "to": IdeaStatus.IN_PRODUCTION.value,
                        "version": idea.version,
                        "item_id": str(item.id),
                    },
                )
            )
        return await item_detail(session, principal, item)

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: str | None,
        idea_id: uuid.UUID | None,
        limit: int,
        cursor: str | None,
    ) -> ItemPage:
        """Newest change first (``updated_at``, then id), ``limit`` at a time."""
        units = await self._authorizer.units_for(
            principal, Permission.STOCK_READ, business_unit_id, action="stock.item.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(StockItem).where(StockItem.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(StockItem.status == status)
        if idea_id is not None:
            statement = statement.where(StockItem.idea_id == idea_id)
        if cursor:
            updated_at, item_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(StockItem.updated_at, StockItem.id) < tuple_(updated_at, item_id)
            )
        statement = statement.order_by(StockItem.updated_at.desc(), StockItem.id.desc())
        items = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = items[:limit]
        next_cursor = encode_cursor(page[-1].updated_at, page[-1].id) if len(items) > limit else None
        return ItemPage(items=await item_views(uow.session, page), next_cursor=next_cursor)

    async def get(self, uow: UnitOfWork, principal: Principal, item_id: uuid.UUID) -> ItemDetail:
        item = await visible_stock_row(
            uow.session,
            principal,
            StockItem,
            item_id,
            read=Permission.STOCK_READ,
            authorizer=self._authorizer,
            action="stock.item.get",
        )
        return await item_detail(uow.session, principal, item)

    async def update_facts(
        self,
        uow: UnitOfWork,
        principal: Principal,
        item_id: uuid.UUID,
        *,
        expected_version: int,
        facts: FactsIn,
    ) -> ItemDetail:
        """Attest the item's content facts, all of them at once."""
        item = await self.changeable(uow.session, principal, item_id, action="stock.item.facts_update")
        if item.version != expected_version:
            raise _version_conflict()
        require_active(item)
        # An approval binds the facts it checked; the item row lock orders this with an approval in flight.
        approved = await uow.session.scalar(
            select(StockSubmission.id).where(
                StockSubmission.item_id == item.id,
                StockSubmission.status == SubmissionStatus.APPROVED_TO_SUBMIT.value,
            )
        )
        if approved is not None:
            raise Conflict(
                "A submission of this item is approved: withdraw it before changing the facts.",
                code="SUBMISSION_APPROVED",
            )
        cleaned = clean_facts(facts)
        if item.ai_generated_derived and not cleaned["ai_generated"]:
            raise Conflict(
                "The clip is made from AI-generated material; the AI flag stays on.", code="AI_FLAG_DERIVED"
            )
        changed = sorted(name for name, value in cleaned.items() if getattr(item, name) != value)
        if changed or item.facts_updated_at is None:
            for name, value in cleaned.items():
                setattr(item, name, value)
            now = self._clock.now()
            item.facts_updated_by = principal.user_id
            item.facts_updated_at = now
            item.version += 1
            item.updated_at = now
            await uow.session.flush()
            uow.record(
                item_event(
                    principal, item, "stock.item.facts_updated", {"changed": changed, "version": item.version}
                )
            )
        return await item_detail(uow.session, principal, item)

    async def link_task(
        self,
        uow: UnitOfWork,
        principal: Principal,
        item_id: uuid.UUID,
        *,
        expected_version: int,
        task_id: uuid.UUID | None,
    ) -> ItemDetail:
        """Link the item to a task of its unit, or unlink it (``None``): an agent run of that task may then
        draft the item's metadata (DESIGN section 11). Linking the same task again changes nothing."""
        item = await self.changeable(uow.session, principal, item_id, action="stock.item.task_link")
        if item.version != expected_version:
            raise _version_conflict()
        require_active(item)
        if task_id is not None:
            await require_task(uow.session, principal, item.business_unit_id, task_id)
        if item.task_id != task_id:
            item.task_id = task_id
            item.version += 1
            item.updated_at = self._clock.now()
            await uow.session.flush()
            uow.record(
                item_event(
                    principal,
                    item,
                    "stock.item.task_linked",
                    {"task_id": None if task_id is None else str(task_id), "version": item.version},
                )
            )
        return await item_detail(uow.session, principal, item)

    async def archive(
        self, uow: UnitOfWork, principal: Principal, item_id: uuid.UUID, *, expected_version: int
    ) -> ItemDetail:
        item = await self.changeable(uow.session, principal, item_id, action="stock.item.archive")
        if item.version != expected_version:
            raise _version_conflict()
        require_active(item)
        # The item row is locked: a submission request of this item waits for the archive, then sees it.
        open_submission = await uow.session.scalar(
            select(StockSubmission.id).where(
                StockSubmission.item_id == item.id,
                StockSubmission.status.in_([status.value for status in OPEN_STATUSES]),
            )
        )
        if open_submission is not None:
            raise Conflict(
                "Withdraw or close the item's open submissions before archiving it.", code="SUBMISSION_OPEN"
            )
        now = self._clock.now()
        item.status = ItemStatus.ARCHIVED.value
        item.archived_by = principal.user_id
        item.archived_at = now
        item.version += 1
        item.updated_at = now
        await uow.session.flush()
        uow.record(item_event(principal, item, "stock.item.archived", {"version": item.version}))
        return await item_detail(uow.session, principal, item)

    # ------------------------------------------------------------------ helpers
    async def changeable(
        self, session: AsyncSession, principal: Principal, item_id: uuid.UUID, *, action: str
    ) -> StockItem:
        """The item, locked, when the principal may change it (``stock.edit`` in its unit)."""
        return await changeable_stock_row(
            session,
            principal,
            StockItem,
            item_id,
            Permission.STOCK_EDIT,
            read=Permission.STOCK_READ,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )

    @staticmethod
    async def _origin(
        session: AsyncSession, asset: Asset, version: AssetVersion
    ) -> tuple[Origin, uuid.UUID | None]:
        """Where the clip comes from, once it may become an item; otherwise the 409 that says why not."""
        origin = Origin(version.provenance)
        if origin is not Origin.RENDER and asset.kind != VIDEO_KIND:
            raise Conflict("Only videos become stock items.", code="NOT_A_VIDEO")
        if version.scan_status != CLEAN or version.storage_key is None:
            raise Conflict("The file is not ready: it has not passed the scan.", code="ASSET_NOT_READY")
        if origin is not Origin.RENDER and asset.current_version_id != version.id:
            raise Conflict("Only the asset's current version becomes an item.", code="VERSION_NOT_CURRENT")
        if asset.archived_at is not None:
            raise Conflict("The asset is archived.", code="ASSET_ARCHIVED")
        # The clip itself, or what an approved render was cut from: the way it came here changes nothing.
        shown = [version.id] if origin is not Origin.RENDER else await render_inputs(session, version.id)
        refused = (await finals_not_for_sale(session, shown)).values()
        if any(not made.for_stock for made in refused):
            raise Conflict("This video was not made for marketplaces.", code="NOT_FOR_STOCK")
        if refused:
            raise Conflict("A simulated video is only for trying things out.", code="SIMULATED_ONLY")
        if origin is not Origin.RENDER:
            return origin, None
        if await last_decision(session, version.id) != APPROVE:
            raise Conflict("Only an approved render becomes an item.", code="RENDER_NOT_APPROVED")
        project_id = await session.scalar(
            select(RenderJob.project_id).where(RenderJob.id == version.render_job_id)
        )
        if project_id is None:  # pragma: no cover - a render version always names its job (CHECK constraint)
            raise NotFound()
        return origin, project_id

    @staticmethod
    async def _open_idea(session: AsyncSession, unit: uuid.UUID, idea_id: uuid.UUID) -> StockIdea:
        """The idea, locked, when it is in the item's unit and still takes items."""
        idea = (
            await session.execute(
                select(StockIdea)
                .where(StockIdea.id == idea_id, StockIdea.business_unit_id == unit)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if idea is None:
            raise NotFound()
        if idea.status not in LINKABLE_IDEA_STATUSES:
            raise Conflict("Only an accepted idea that is still open takes items.", code="IDEA_NOT_OPEN")
        return idea

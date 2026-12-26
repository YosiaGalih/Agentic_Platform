"""What an agent run on a stock task is shown, and the drafts it writes (docs/phase-3/DESIGN.md section 10).

* ``stock_context`` is frozen into the run's input snapshot when the run is requested (as the API, with the
  requester's permissions): the one ACTIVE item of the run's unit linked to the task, with its technical
  facts, what a person attested about its content (how many releases, never their names), its note, its idea,
  the current (person's) metadata and the unit's enabled marketplaces with their limits and category lists.
  With no linked item, or several, there is none: the model never names an item, and the application does not
  guess one. All of it is untrusted user text, invisible characters removed; the prompt labels it as data.
  ``stock_idea_context`` is what a new idea may build on: the enabled marketplaces, the latest idea titles
  (so that ideas do not repeat) and the best-selling clips by title and keywords, never with a figure
  (docs/phase-6/DESIGN.md section 5.4).
* ``draft_idea`` and ``draft_metadata`` run as the agent worker, in the run's unit, and only insert: a
  ``PROPOSED`` idea of source ``AGENT`` and a metadata draft that names the run. Neither changes the item, so
  a draft never becomes current; a person accepts the idea, or adopts the draft as their own version. The
  rows are written without ``RETURNING``: the worker reads only the columns section 10 grants it.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_DOWN, Decimal
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict
from app.core.text import strip_invisible
from app.domains.stock import ideas, items
from app.domains.stock import text as stock_text
from app.domains.stock.best_sellers import best_sellers
from app.domains.stock.checklist import clip_facts
from app.domains.stock.metadata import (
    MetadataIn,
    clean_metadata,
    content_hash,
    lock_numbering,
    next_version_number,
)
from app.domains.stock.platforms import enabled_platforms
from app.domains.stock.rules import RULE_SETS
from app.domains.stock.rules.base import PlatformKey
from app.domains.stock.units import STOCK_UNIT_CODE, require_stock_unit
from app.infrastructure.models import (
    AgentRun,
    AssetVersion,
    BusinessUnit,
    StockIdea,
    StockItem,
    StockMetadataVersion,
)

HUNDREDTH = Decimal("0.01")
NO_STOCK_ITEM = "NO_STOCK_ITEM"
RECENT_TITLES_MAX = 30
BEST_SELLERS_MAX = 5
SELLER_KEYWORDS_MAX = 10  # the first ones: a person puts the most telling keywords first


# ---------------------------------------------------------------------- what the agent is shown
async def stock_context(
    session: AsyncSession,
    *,
    task_id: uuid.UUID,
    business_unit_id: uuid.UUID,
    can_edit: bool,
    can_read: bool,
    can_read_royalties: bool,
    today: date,
) -> dict[str, Any]:
    """``stock_unit``: the task is in the stock unit and the requester may draft there (``stock.edit``).
    ``stock_item``: the task's one linked item, when the requester may also read it (``stock.read``).
    ``stock_idea_context``: what an idea may build on, for a requester who may do both and a task that is not
    about one item (that one is about its metadata); the best sellers only with ``stock.royalties.read``."""
    code = (
        await session.execute(select(BusinessUnit.code).where(BusinessUnit.id == business_unit_id))
    ).scalar_one_or_none()
    stock_unit = code == STOCK_UNIT_CODE and can_edit
    if code != STOCK_UNIT_CODE or not can_read:
        return {"stock_unit": stock_unit, "stock_item": None, "stock_idea_context": None}
    # Ids first: the scheduler asks for a new task and may not read a clip's release names.
    linked = (
        (
            await session.execute(
                select(StockItem.id)
                .where(
                    StockItem.business_unit_id == business_unit_id,
                    StockItem.task_id == task_id,
                    StockItem.status == items.ItemStatus.ACTIVE.value,
                )
                .limit(2)
            )
        )
        .scalars()
        .all()
    )
    item = await session.get(StockItem, linked[0]) if len(linked) == 1 else None
    if item is not None:
        context = await _item_context(session, item)
        return {"stock_unit": stock_unit, "stock_item": context, "stock_idea_context": None}
    idea_context = (
        await _idea_context(session, business_unit_id, with_sellers=can_read_royalties, today=today)
        if can_edit
        else None
    )
    return {"stock_unit": stock_unit, "stock_item": None, "stock_idea_context": idea_context}


async def _idea_context(
    session: AsyncSession, business_unit_id: uuid.UUID, *, with_sellers: bool, today: date
) -> dict[str, Any]:
    """Titles and keywords only: no units, no amounts, no ids."""
    titles = (
        await session.execute(
            select(StockIdea.title)
            .where(StockIdea.business_unit_id == business_unit_id)
            .order_by(StockIdea.created_at.desc(), StockIdea.id)
            .limit(RECENT_TITLES_MAX)
        )
    ).scalars()
    sellers = (
        await best_sellers(session, business_unit_id, today=today, limit=BEST_SELLERS_MAX)
        if with_sellers
        else []
    )
    enabled = await enabled_platforms(session, business_unit_id)
    return {
        "platforms": [key.value for key in PlatformKey if key in enabled],
        "recent_titles": [_line(title, ideas.TITLE_MAX) for title in titles],
        "best_sellers": [
            {
                "title": _line(row.title, stock_text.TITLE_MAX),
                "keywords": [
                    _line(keyword, stock_text.KEYWORD_MAX) for keyword in row.keywords[:SELLER_KEYWORDS_MAX]
                ],
            }
            for row in sellers
        ],
    }


async def _item_context(session: AsyncSession, item: StockItem) -> dict[str, Any]:
    version = await session.get(AssetVersion, item.asset_version_id)
    if version is None:  # pragma: no cover - the item's foreign key keeps its version
        raise LookupError("asset version")
    clip = clip_facts(item, version)
    duration = None if clip.duration_s is None else clip.duration_s.quantize(HUNDREDTH, rounding=ROUND_DOWN)
    idea = None if item.idea_id is None else await session.get(StockIdea, item.idea_id)
    meta = (
        None
        if item.current_metadata_version_id is None
        else await session.get(StockMetadataVersion, item.current_metadata_version_id)
    )
    enabled = await enabled_platforms(session, item.business_unit_id)
    return {
        "id": str(item.id),
        "technical": {
            "duration_s": None if duration is None else str(duration),
            "width": clip.width,
            "height": clip.height,
            "fps": None if clip.fps is None else str(clip.fps),
            "video_codec": None if clip.video_codec is None else _line(clip.video_codec, 30),
            "has_audio": version.has_audio,
            "hdr": version.hdr,
        },
        "content": {
            "has_identifiable_people": item.has_identifiable_people,
            "has_identifiable_property": item.has_identifiable_property,
            "release_count": len(item.release_names or ()),  # names identify people: never shown
            "ai_generated": bool(item.ai_generated),
        },
        "content_note": _text(item.content_note, items.CONTENT_NOTE_MAX),
        "idea": None
        if idea is None
        else {
            "title": _line(idea.title, ideas.TITLE_MAX),
            "concept": _text(idea.concept, ideas.CONCEPT_MAX),
            "shot_notes": _text(idea.shot_notes, ideas.SHOT_NOTES_MAX),
        },
        "latest_human_metadata": None if meta is None else _metadata(meta),
        "platforms": [platform_context(key) for key in PlatformKey if key in enabled],
    }


def _metadata(meta: StockMetadataVersion) -> dict[str, Any]:
    categories: dict[str, Any] = {}
    for key in (key.value for key in PlatformKey):
        value = (meta.categories or {}).get(key)
        if isinstance(value, str):
            categories[key] = _line(value, stock_text.CATEGORY_MAX)
        elif isinstance(value, list):
            categories[key] = [_line(str(name), stock_text.CATEGORY_MAX) for name in value]
    return {
        "version_number": meta.version_number,
        "title": _line(meta.title, stock_text.TITLE_MAX),
        "description": _line(meta.description, stock_text.DESCRIPTION_MAX),
        "keywords": [_line(keyword, stock_text.KEYWORD_MAX) for keyword in meta.keywords][
            : stock_text.KEYWORDS_MAX
        ],
        "categories": categories,
    }


def platform_context(key: PlatformKey) -> dict[str, Any]:
    rules = RULE_SETS[key]
    return {
        "key": key.value,
        "rule_set": rules.version,
        "limits": dict(rules.metadata_limits),
        "categories": None if rules.categories is None else list(rules.categories),
    }


def _line(value: str, max_length: int) -> str:
    return strip_invisible(value, max_length=max_length, single_line=True)


def _text(value: str | None, max_length: int) -> str | None:
    return None if value is None else strip_invisible(value, max_length=max_length, single_line=False) or None


# ---------------------------------------------------------------------- drafts the agent writes
@dataclass(frozen=True)
class DraftedIdea:
    id: uuid.UUID
    status: str
    task_id: uuid.UUID


@dataclass(frozen=True)
class DraftedMetadata:
    item_id: uuid.UUID
    id: uuid.UUID
    version_number: int


async def draft_idea(
    session: AsyncSession, *, run: AgentRun, fields: Mapping[str, Any], now: datetime
) -> DraftedIdea:
    """A ``PROPOSED`` idea of the run's unit and task, from fields the tool already cleaned (cleaned again
    here: the service owns the rule). 409 ``NOT_A_STOCK_UNIT`` outside the stock unit."""
    await require_stock_unit(session, run.business_unit_id)
    cleaned = ideas.clean_idea_fields(fields)
    idea_id = uuid.uuid4()
    await session.execute(
        insert(StockIdea).values(
            id=idea_id,
            business_unit_id=run.business_unit_id,
            **cleaned,
            status=ideas.IdeaStatus.PROPOSED.value,
            source=ideas.IdeaSource.AGENT.value,
            task_id=run.task_id,
            created_by=None,
            created_by_run_id=run.id,
            created_at=now,
            updated_at=now,
            version=1,
        )
    )
    return DraftedIdea(id=idea_id, status=ideas.IdeaStatus.PROPOSED.value, task_id=run.task_id)


async def draft_metadata(
    session: AsyncSession, *, run: AgentRun, item_id: uuid.UUID, meta: MetadataIn, now: datetime
) -> DraftedMetadata:
    """A metadata draft of the run for ``item_id`` (the item the run's snapshot was shown), which must still
    be an item of the run's unit linked to its task (409 ``NO_STOCK_ITEM``) and active (409
    ``ITEM_ARCHIVED``). The item is not changed: its current version stays the person's."""
    item = (
        await session.execute(
            select(StockItem.id, StockItem.task_id, StockItem.status).where(
                StockItem.id == item_id, StockItem.business_unit_id == run.business_unit_id
            )
        )
    ).one_or_none()
    if item is None or item.task_id != run.task_id:
        raise Conflict("The task has no stock item to describe.", code=NO_STOCK_ITEM)
    if item.status != items.ItemStatus.ACTIVE.value:
        raise Conflict("The item is archived.", code="ITEM_ARCHIVED")
    fields = clean_metadata(meta)
    await lock_numbering(session, item_id)
    number = await next_version_number(session, item_id)
    version_id = uuid.uuid4()
    await session.execute(
        insert(StockMetadataVersion).values(
            id=version_id,
            business_unit_id=run.business_unit_id,
            item_id=item_id,
            version_number=number,
            **fields,
            content_hash=content_hash(fields),
            adopted_from_id=None,
            created_by=None,
            created_by_run_id=run.id,
            created_at=now,
        )
    )
    return DraftedMetadata(item_id=item_id, id=version_id, version_number=number)

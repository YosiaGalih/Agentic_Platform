"""Stock ideas (docs/phase-3/DESIGN.md section 5.1): the backlog of clips to make.

* A person's idea starts ``ACCEPTED``; an agent's starts ``PROPOSED`` and a person accepts or discards it.
  ``ACCEPTED -> IN_PRODUCTION`` happens when the first item is linked to the idea (Task 4); ``DONE`` is set by
  hand; any open idea can be discarded. Only ``PROPOSED`` and ``ACCEPTED`` ideas are edited.
* Reading needs ``stock.read``, changing needs ``stock.edit``, both in the idea's unit (``stock/units.py``).
  Edits and moves carry ``expected_version`` (409 ``VERSION_CONFLICT`` when stale).
* Text is checked by ``stock/text.py`` and refused, not rewritten; keyword seeds follow the keyword rules.
* Audit metadata names fields, statuses and identifiers, never the idea's text.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, ValidationFailed
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents.ratings import Verdict, record_action
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.stock.rules.base import PlatformKey
from app.domains.stock.text import TextRejected, clean_keywords, clean_line, clean_note
from app.domains.stock.units import (
    changeable_stock_row,
    require_stock_unit,
    require_task,
    visible_stock_row,
)
from app.infrastructure.models import StockIdea

MAX_PAGE_SIZE = 100
TITLE_MAX = 120
CONCEPT_MAX = 2000
SHOT_NOTES_MAX = 2000
KEYWORD_SEEDS_MAX = 20
RATIONALE_MAX = 1000  # an agent's reason for proposing the idea
RESOURCE_TYPE = "stock_idea"


class IdeaStatus(StrEnum):
    PROPOSED = "PROPOSED"
    ACCEPTED = "ACCEPTED"
    IN_PRODUCTION = "IN_PRODUCTION"
    DONE = "DONE"
    DISCARDED = "DISCARDED"


class IdeaSource(StrEnum):
    HUMAN = "HUMAN"
    AGENT = "AGENT"


class Priority(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


IDEA_TRANSITIONS: Mapping[IdeaStatus, frozenset[IdeaStatus]] = {
    IdeaStatus.PROPOSED: frozenset({IdeaStatus.ACCEPTED, IdeaStatus.DISCARDED}),
    IdeaStatus.ACCEPTED: frozenset({IdeaStatus.IN_PRODUCTION, IdeaStatus.DISCARDED}),
    IdeaStatus.IN_PRODUCTION: frozenset({IdeaStatus.DONE, IdeaStatus.DISCARDED}),
    IdeaStatus.DONE: frozenset(),
    IdeaStatus.DISCARDED: frozenset(),
}
EDITABLE_STATUSES = frozenset({IdeaStatus.PROPOSED, IdeaStatus.ACCEPTED})
# The moves people make through the API, by target; IN_PRODUCTION follows from linking an item.
MOVE_ACTIONS: Mapping[IdeaStatus, str] = {
    IdeaStatus.ACCEPTED: "stock.idea.accept",
    IdeaStatus.DISCARDED: "stock.idea.discard",
    IdeaStatus.DONE: "stock.idea.done",
}
# What a move says about an idea the agent proposed (docs/phase-6/DESIGN.md section 5.2).
_VERDICTS = {IdeaStatus.ACCEPTED: Verdict.USED, IdeaStatus.DISCARDED: Verdict.NOT_USED}
EDITABLE_FIELDS = frozenset(
    {"title", "concept", "shot_notes", "keywords_seed", "target_platforms", "priority", "task_id"}
)
NULLABLE_FIELDS = frozenset({"shot_notes", "task_id"})


@dataclass(frozen=True)
class IdeaIn:
    business_unit_id: uuid.UUID
    title: str
    concept: str
    shot_notes: str | None
    keywords_seed: Sequence[str]
    target_platforms: Sequence[str]
    priority: str
    task_id: uuid.UUID | None


@dataclass(frozen=True)
class IdeaView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str
    concept: str
    shot_notes: str | None
    keywords_seed: tuple[str, ...]
    target_platforms: tuple[str, ...]
    priority: str
    status: str
    source: str
    rationale: str | None
    task_id: uuid.UUID | None
    created_by_id: uuid.UUID | None
    created_by_name: str | None
    created_by_run_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class IdeaPage:
    items: list[IdeaView]
    next_cursor: str | None


# ---------------------------------------------------------------------- cleaning (shared with the agent tool)
def _seeds(values: Sequence[str]) -> list[str]:
    if not values:
        return []
    seeds = clean_keywords(values)
    if len(seeds) > KEYWORD_SEEDS_MAX:
        raise TextRejected("TOO_MANY")
    return seeds


def _platforms(values: Sequence[str]) -> list[str]:
    known = {key.value for key in PlatformKey}
    if any(value not in known for value in values):
        raise TextRejected("UNKNOWN_PLATFORM")
    return [key.value for key in PlatformKey if key.value in set(values)]


def _priority(value: str) -> str:
    if value not in Priority.__members__:
        raise TextRejected("UNKNOWN_PRIORITY")
    return value


def _required_note(max_length: int) -> Callable[[str], str]:
    def clean(value: str) -> str:
        text = clean_note(value, max_length=max_length)
        if text is None:
            raise TextRejected("EMPTY")
        return text

    return clean


_CLEANERS: Mapping[str, Callable[[Any], Any]] = {
    "title": lambda value: clean_line(value, max_length=TITLE_MAX),
    "concept": _required_note(CONCEPT_MAX),
    "shot_notes": lambda value: clean_note(value, max_length=SHOT_NOTES_MAX),
    "keywords_seed": _seeds,
    "target_platforms": _platforms,
    "priority": _priority,
    "rationale": _required_note(RATIONALE_MAX),
}


def clean_idea_field(name: str, value: Any) -> Any:
    """One idea field cleaned as the API cleans it, or ``TextRejected``: the agent tool's validator."""
    return _CLEANERS[name](value)


def clean_idea_fields(values: Mapping[str, Any]) -> dict[str, Any]:
    """The cleaned values of the given idea fields, or one ``ValidationFailed`` naming every refused field."""
    cleaned: dict[str, Any] = {}
    errors: list[FieldError] = []
    for name, value in values.items():
        cleaner = _CLEANERS.get(name)
        if cleaner is None:
            cleaned[name] = value
            continue
        if value is None:
            if name in NULLABLE_FIELDS:
                cleaned[name] = None
            else:
                errors.append(FieldError(field=name, code="null_not_allowed"))
            continue
        try:
            cleaned[name] = cleaner(value)
        except TextRejected as exc:
            errors.append(FieldError(field=name, code=exc.code))
    if errors:
        raise ValidationFailed(field_errors=errors)
    return cleaned


# ---------------------------------------------------------------------- views and events
async def idea_views(session: AsyncSession, ideas: Sequence[StockIdea]) -> list[IdeaView]:
    names = await user_names(session, {idea.created_by for idea in ideas if idea.created_by is not None})
    return [
        IdeaView(
            id=idea.id,
            business_unit_id=idea.business_unit_id,
            title=idea.title,
            concept=idea.concept,
            shot_notes=idea.shot_notes,
            keywords_seed=tuple(idea.keywords_seed),
            target_platforms=tuple(idea.target_platforms),
            priority=idea.priority,
            status=idea.status,
            source=idea.source,
            rationale=idea.rationale,
            task_id=idea.task_id,
            created_by_id=idea.created_by,
            created_by_name=None if idea.created_by is None else names.get(idea.created_by, ""),
            created_by_run_id=idea.created_by_run_id,
            created_at=idea.created_at,
            updated_at=idea.updated_at,
            version=idea.version,
        )
        for idea in ideas
    ]


def idea_event(principal: Principal, idea: StockIdea, action: str, metadata: dict[str, Any]) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(idea.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=idea.business_unit_id,
        metadata=metadata,
    )


def _version_conflict() -> Conflict:
    return Conflict("The idea was changed by someone else. Reload and try again.", code="VERSION_CONFLICT")


class IdeaService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def create(self, uow: UnitOfWork, principal: Principal, new: IdeaIn) -> IdeaView:
        await self._authorizer.units_for(
            principal, Permission.STOCK_EDIT, new.business_unit_id, action="stock.idea.create"
        )
        await require_stock_unit(uow.session, new.business_unit_id)
        fields = clean_idea_fields(
            {
                "title": new.title,
                "concept": new.concept,
                "shot_notes": new.shot_notes,
                "keywords_seed": new.keywords_seed,
                "target_platforms": new.target_platforms,
                "priority": new.priority,
            }
        )
        if new.task_id is not None:
            await require_task(uow.session, principal, new.business_unit_id, new.task_id)
        now = self._clock.now()
        idea = StockIdea(
            id=uuid.uuid4(),
            business_unit_id=new.business_unit_id,
            **fields,
            status=IdeaStatus.ACCEPTED.value,
            source=IdeaSource.HUMAN.value,
            rationale=None,
            task_id=new.task_id,
            created_by=principal.user_id,
            created_by_run_id=None,
            created_at=now,
            updated_at=now,
            version=1,
        )
        uow.session.add(idea)
        await uow.session.flush()
        uow.record(
            idea_event(
                principal,
                idea,
                "stock.idea.created",
                {
                    "status": idea.status,
                    "source": idea.source,
                    "task_id": None if idea.task_id is None else str(idea.task_id),
                },
            )
        )
        return (await idea_views(uow.session, [idea]))[0]

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: str | None,
        limit: int,
        cursor: str | None,
    ) -> IdeaPage:
        """Newest change first (``updated_at``, then id), ``limit`` at a time."""
        units = await self._authorizer.units_for(
            principal, Permission.STOCK_READ, business_unit_id, action="stock.idea.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(StockIdea).where(StockIdea.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(StockIdea.status == status)
        if cursor:
            updated_at, idea_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(StockIdea.updated_at, StockIdea.id) < tuple_(updated_at, idea_id)
            )
        statement = statement.order_by(StockIdea.updated_at.desc(), StockIdea.id.desc())
        ideas = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = ideas[:limit]
        next_cursor = encode_cursor(page[-1].updated_at, page[-1].id) if len(ideas) > limit else None
        return IdeaPage(items=await idea_views(uow.session, page), next_cursor=next_cursor)

    async def get(self, uow: UnitOfWork, principal: Principal, idea_id: uuid.UUID) -> IdeaView:
        idea = await visible_stock_row(
            uow.session,
            principal,
            StockIdea,
            idea_id,
            read=Permission.STOCK_READ,
            authorizer=self._authorizer,
            action="stock.idea.get",
        )
        return (await idea_views(uow.session, [idea]))[0]

    async def update(
        self,
        uow: UnitOfWork,
        principal: Principal,
        idea_id: uuid.UUID,
        *,
        expected_version: int,
        changes: Mapping[str, Any],
    ) -> IdeaView:
        """Change the fields in ``changes`` (only those the client sent)."""
        unknown = set(changes) - EDITABLE_FIELDS
        if unknown or not changes:
            raise ValidationFailed(
                field_errors=[FieldError(field=f, code="not_editable") for f in sorted(unknown)]
                or [FieldError(field="body", code="no_changes")]
            )
        idea = await self._changeable(uow.session, principal, idea_id, action="stock.idea.update")
        if idea.version != expected_version:
            raise _version_conflict()
        if IdeaStatus(idea.status) not in EDITABLE_STATUSES:
            raise Conflict("Only proposed or accepted ideas can be edited.", code="IDEA_NOT_EDITABLE")
        cleaned = clean_idea_fields(changes)
        if cleaned.get("task_id") is not None:
            await require_task(uow.session, principal, idea.business_unit_id, cleaned["task_id"])
        changed = sorted(name for name, value in cleaned.items() if getattr(idea, name) != value)
        if changed:
            for name in changed:
                setattr(idea, name, cleaned[name])
            idea.version += 1
            idea.updated_at = self._clock.now()
            await uow.session.flush()
            uow.record(
                idea_event(
                    principal, idea, "stock.idea.updated", {"changed": changed, "version": idea.version}
                )
            )
        return (await idea_views(uow.session, [idea]))[0]

    async def transition(
        self,
        uow: UnitOfWork,
        principal: Principal,
        idea_id: uuid.UUID,
        target: IdeaStatus,
        *,
        expected_version: int,
    ) -> IdeaView:
        """Accept, discard or finish an idea (``MOVE_ACTIONS``)."""
        action = MOVE_ACTIONS.get(target)
        if action is None:
            raise ValueError(f"{target} is not a move people make")
        idea = await self._changeable(uow.session, principal, idea_id, action=action)
        if idea.version != expected_version:
            raise _version_conflict()
        current = IdeaStatus(idea.status)
        if target not in IDEA_TRANSITIONS[current]:
            raise Conflict(
                f"An idea cannot move from {current.value} to {target.value}.", code="INVALID_IDEA_TRANSITION"
            )
        idea.status = target.value
        idea.version += 1
        idea.updated_at = self._clock.now()
        await uow.session.flush()
        uow.record(
            idea_event(
                principal,
                idea,
                "stock.idea.status_changed",
                {"from": current.value, "to": target.value, "version": idea.version},
            )
        )
        verdict = _VERDICTS.get(target)
        if verdict is not None:
            await record_action(
                uow,
                principal,
                run_id=idea.created_by_run_id,
                tool_name="create_stock_idea_draft",
                output_key="idea_id",
                object_id=idea.id,
                verdict=verdict,
                now=idea.updated_at,
            )
        return (await idea_views(uow.session, [idea]))[0]

    # ------------------------------------------------------------------ helpers
    async def _changeable(
        self, session: AsyncSession, principal: Principal, idea_id: uuid.UUID, *, action: str
    ) -> StockIdea:
        return await changeable_stock_row(
            session,
            principal,
            StockIdea,
            idea_id,
            Permission.STOCK_EDIT,
            read=Permission.STOCK_READ,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )

"""Review of a creative project's versions (docs/phase-2/DESIGN.md sections 5.2 to 5.4).

* Comments: a holder of ``creative.edit`` in the project's unit comments on any version of the project, at a
  moment of the video (``at_seconds``: two decimals, rounded down so never past the moment chosen, from 0 to
  the version's duration) or on the whole of it. ``creative.read`` lists them, oldest first. A comment is
  never changed or deleted, and changes nothing about the project: an approved version can still be
  discussed.
* Decisions, by a holder of ``creative.approve``, only on the latest version of a project in ``REVIEW``, once
  per version (a database constraint backs it):
  - ``APPROVE`` also needs a fresh MFA step-up (the Phase 1 mechanism; 401 ``STEP_UP_REQUIRED``). The project
    becomes ``APPROVED`` naming the version, and its active delivery links to other versions are revoked
    (``SUPERSEDED``, one audit event each).
  - ``REQUEST_CHANGES``: the project goes back to ``EDITING`` for the next revision round. For a project
    linked to a client video (Phase 4) it says whether the client asked for the round
    (``client_requested``), and client rounds are held to the video's allowance (``clients/gates.py``).
  The project row is locked first, so of two decisions made at once one is made and the other finds the
  project out of review (409). The order of answers: 404, 403, 401 (approval), 404 (version), 409.
* ``creative.read`` lists the project's decisions, newest first.
* Audit: ``creative.review.comment`` and ``creative.review.decided``; their metadata names ids, numbers and
  statuses, never what people wrote.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum

from sqlalchemy import Select, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.core.pagination import decode_cursor, encode_cursor
from app.core.text import TextRejected, clean_multi_line
from app.domains.assets.views import user_names
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.gates import RevisionRound, check_revision
from app.domains.creative.projects import (
    ProjectView,
    changeable_project,
    project_event,
    project_views,
    require_permission,
    visible_project,
)
from app.domains.creative.status import ProjectStatus, next_revision_round
from app.domains.delivery.links import revoke_superseded
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import Asset, AssetVersion, CreativeProject, ReviewComment, ReviewDecision

log = get_logger("kbt.creative.review")

MAX_PAGE_SIZE = 100
COMMENT_MAX_LENGTH = 2000
NOTE_MAX_LENGTH = 1000
LONGEST_MOMENT = Decimal(600)  # the database's bound, for a version whose duration is unknown
_MOMENT = Decimal("0.01")


class Decision(StrEnum):
    APPROVE = "APPROVE"
    REQUEST_CHANGES = "REQUEST_CHANGES"


@dataclass(frozen=True, slots=True)
class CommentView:
    id: uuid.UUID
    project_id: uuid.UUID
    version_id: uuid.UUID
    at_seconds: Decimal | None
    body: str
    author_id: uuid.UUID
    author_name: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class CommentPage:
    items: list[CommentView]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class DecisionView:
    id: uuid.UUID
    project_id: uuid.UUID
    version_id: uuid.UUID
    version_number: int
    decision: str
    note: str | None
    revision_round: int  # the round the version was made in
    decided_by_id: uuid.UUID
    decided_by_name: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class DecisionPage:
    items: list[DecisionView]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class Decided:
    decision: DecisionView
    project: ProjectView
    superseded_links: int  # active delivery links to other versions the approval revoked


def moment(at_seconds: Decimal | None, duration: Decimal | None) -> Decimal | None:
    """The moment a comment marks, in hundredths of a second rounded down, within the version."""
    if at_seconds is None:
        return None
    value = at_seconds.quantize(_MOMENT, rounding=ROUND_DOWN)
    if value < 0:
        raise ValidationFailed(field_errors=[FieldError(field="at_seconds", code="out_of_range")])
    if value > (duration if duration is not None else LONGEST_MOMENT):
        raise ValidationFailed(field_errors=[FieldError(field="at_seconds", code="beyond_duration")])
    return value


def _clean(value: str, *, field: str, max_length: int) -> str:
    try:
        return clean_multi_line(value, max_length=max_length)
    except TextRejected as exc:
        raise ValidationFailed(field_errors=[FieldError(field=field, code=exc.code)]) from exc


def _comment_body(value: str) -> str:
    body = _clean(value, field="body", max_length=COMMENT_MAX_LENGTH)
    if not body:
        raise ValidationFailed(field_errors=[FieldError(field="body", code="too_short")])
    return body


def _note(value: str | None) -> str | None:
    if value is None:
        return None
    return _clean(value, field="note", max_length=NOTE_MAX_LENGTH) or None


async def project_version(
    session: AsyncSession, project: CreativeProject, version_id: uuid.UUID
) -> AssetVersion:
    """A version of the project's output. Another project's version and a missing one are the same 404."""
    version = None
    if project.output_asset_id is not None:
        version = (
            await session.execute(
                select(AssetVersion).where(
                    AssetVersion.id == version_id, AssetVersion.asset_id == project.output_asset_id
                )
            )
        ).scalar_one_or_none()
    if version is None:
        raise NotFound()
    return version


class ReviewService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ comments
    async def comment(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        body: str,
        at_seconds: Decimal | None,
    ) -> CommentView:
        action = "creative.review.comment"
        text = _comment_body(body)
        project = await visible_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action=action
        )
        await require_permission(
            principal, project, Permission.CREATIVE_EDIT, authorizer=self._authorizer, action=action
        )
        version = await project_version(uow.session, project, version_id)
        comment = ReviewComment(
            id=uuid.uuid4(),
            business_unit_id=project.business_unit_id,
            project_id=project.id,
            version_id=version.id,
            at_seconds=moment(at_seconds, version.duration_seconds),
            body=text,
            author_id=principal.user_id,
            created_at=self._clock.now(),
        )
        uow.session.add(comment)
        await uow.session.flush()
        uow.record(
            project_event(
                principal,
                project,
                action,
                {
                    "comment_id": str(comment.id),
                    "version_id": str(version.id),
                    "version_number": version.version_number,
                    "at_seconds": None if comment.at_seconds is None else str(comment.at_seconds),
                },
            )
        )
        return (await _comment_views(uow.session, [comment]))[0]

    async def list_comments(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        limit: int,
        cursor: str | None,
    ) -> CommentPage:
        """Oldest first, ``limit`` at a time."""
        project = await visible_project(
            uow.session,
            principal,
            project_id,
            authorizer=self._authorizer,
            action="creative.review.comment.list",
        )
        version = await project_version(uow.session, project, version_id)
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(ReviewComment).where(ReviewComment.version_id == version.id)
        if cursor:
            created_at, comment_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(ReviewComment.created_at, ReviewComment.id) > tuple_(created_at, comment_id)
            )
        statement = statement.order_by(ReviewComment.created_at, ReviewComment.id).limit(limit + 1)
        comments = list((await uow.session.execute(statement)).scalars())
        page = comments[:limit]
        next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(comments) > limit else None
        return CommentPage(items=await _comment_views(uow.session, page), next_cursor=next_cursor)

    # ------------------------------------------------------------------ decisions
    async def decide(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        decision: Decision,
        note: str | None,
        client_requested: bool | None = None,
    ) -> Decided:
        action = "creative.review.decide"
        text = _note(note)
        session = uow.session
        project = await changeable_project(
            session,
            principal,
            project_id,
            Permission.CREATIVE_APPROVE,
            authorizer=self._authorizer,
            action=action,
        )
        if decision is Decision.APPROVE and not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        version = await project_version(session, project, version_id)
        if project.status != ProjectStatus.REVIEW.value:
            raise Conflict("The project is not waiting for a review decision.", code="PROJECT_NOT_IN_REVIEW")
        latest = await session.scalar(
            select(Asset.current_version_id).where(Asset.id == project.output_asset_id)
        )
        if version.id != latest:
            raise Conflict("A newer version exists: decide on the latest one.", code="VERSION_NOT_LATEST")
        if await session.scalar(select(ReviewDecision.id).where(ReviewDecision.version_id == version.id)):
            raise Conflict("This version has already been decided.", code="VERSION_ALREADY_DECIDED")
        now = self._clock.now()
        # A new round of a studio project linked to a client video counts against its allowance (Phase 4).
        revision = (
            await check_revision(uow, principal, project, client_requested=client_requested, now=now)
            if decision is Decision.REQUEST_CHANGES
            else RevisionRound(client_requested=None, override=None)
        )
        reviewed_round = project.revision_round
        superseded = 0
        if decision is Decision.APPROVE:
            project.status = ProjectStatus.APPROVED.value
            project.approved_version_id = version.id
            superseded = await revoke_superseded(uow, principal, project.id, version.id, now)
        else:
            project.revision_round = next_revision_round(project.revision_round)
            project.status = ProjectStatus.EDITING.value
        project.version += 1
        project.updated_at = now
        record = ReviewDecision(
            id=uuid.uuid4(),
            business_unit_id=project.business_unit_id,
            project_id=project.id,
            version_id=version.id,
            decision=decision.value,
            reason=text,
            revision_round=reviewed_round,
            decided_by=principal.user_id,
            decision_session_id=principal.session.id,
            # When the session last proved MFA: within the step-up window for an approval (checked above).
            decision_mfa_at=principal.session.auth_time if principal.session.mfa_authenticated else None,
            created_at=now,
            client_requested=revision.client_requested,
        )
        session.add(record)
        await session.flush()
        uow.record(
            project_event(
                principal,
                project,
                "creative.review.decided",
                {
                    "decision": decision.value,
                    "decision_id": str(record.id),
                    "version_id": str(version.id),
                    "version_number": version.version_number,
                    "revision_round": reviewed_round,
                    "status_from": ProjectStatus.REVIEW.value,
                    "status_to": project.status,
                    "step_up": decision is Decision.APPROVE,
                    "superseded_links": superseded,
                    "client_requested": revision.client_requested,
                    "override_id": None if revision.override is None else str(revision.override.id),
                },
            )
        )
        return Decided(
            decision=(await _decision_views(session, [(record, version.version_number)]))[0],
            project=(await project_views(session, [project]))[0],
            superseded_links=superseded,
        )

    async def list_decisions(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, *, limit: int, cursor: str | None
    ) -> DecisionPage:
        """The project's decisions, newest first, ``limit`` at a time."""
        project = await visible_project(
            uow.session,
            principal,
            project_id,
            authorizer=self._authorizer,
            action="creative.review.decision.list",
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement: Select[ReviewDecision, int] = (
            select(ReviewDecision, AssetVersion.version_number)
            .join(AssetVersion, AssetVersion.id == ReviewDecision.version_id)
            .where(ReviewDecision.project_id == project.id)
        )
        if cursor:
            created_at, decision_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(ReviewDecision.created_at, ReviewDecision.id) < tuple_(created_at, decision_id)
            )
        statement = statement.order_by(ReviewDecision.created_at.desc(), ReviewDecision.id.desc()).limit(
            limit + 1
        )
        rows = [(record, number) for record, number in await uow.session.execute(statement)]
        page = rows[:limit]
        next_cursor = encode_cursor(page[-1][0].created_at, page[-1][0].id) if len(rows) > limit else None
        return DecisionPage(items=await _decision_views(uow.session, page), next_cursor=next_cursor)


async def _comment_views(
    session: AsyncSession, comments: Sequence[ReviewComment]
) -> builtins.list[CommentView]:
    names = await user_names(session, {comment.author_id for comment in comments})
    return [
        CommentView(
            id=comment.id,
            project_id=comment.project_id,
            version_id=comment.version_id,
            at_seconds=comment.at_seconds,
            body=comment.body,
            author_id=comment.author_id,
            author_name=names.get(comment.author_id, ""),
            created_at=comment.created_at,
        )
        for comment in comments
    ]


async def _decision_views(
    session: AsyncSession, rows: Sequence[tuple[ReviewDecision, int]]
) -> builtins.list[DecisionView]:
    names = await user_names(session, {record.decided_by for record, _ in rows})
    return [
        DecisionView(
            id=record.id,
            project_id=record.project_id,
            version_id=record.version_id,
            version_number=number,
            decision=record.decision,
            note=record.reason,
            revision_round=record.revision_round,
            decided_by_id=record.decided_by,
            decided_by_name=names.get(record.decided_by, ""),
            created_at=record.created_at,
        )
        for record, number in rows
    ]


__all__ = [
    "CommentPage",
    "CommentView",
    "Decided",
    "Decision",
    "DecisionPage",
    "DecisionView",
    "ReviewService",
    "moment",
    "project_version",
]

"""Stock submissions (docs/phase-3/DESIGN.md sections 5.5 and 5.6).

* A person with ``stock.edit`` asks for approval of one item on one marketplace. The request names the
  metadata version and the rule set version the person reviewed: a newer metadata version is 409
  ``METADATA_CHANGED``, other rules 409 ``RULES_CHANGED`` (they attest what they saw). The marketplace
  is enabled (``PLATFORM_DISABLED``), the rights gate passes (``RIGHTS_BLOCKED``, the blocks as field
  errors), the current metadata is a person's (``NO_METADATA``, ``METADATA_NOT_HUMAN``), every AUTO
  check passes (``CHECKLIST_FAILED``) and every ATTEST check is checked (``ATTESTATION_MISSING``); one
  open submission per item and marketplace (``SUBMISSION_OPEN_EXISTS``). The item row is locked, so
  requests of one item happen one at a time; the partial unique index backs it.
* An approver (``stock.approve``) approves with a fresh MFA step-up (401 ``STEP_UP_REQUIRED``) and the payload
  hash their screen showed: it is recomputed from the stored rows (``PAYLOAD_CHANGED``). The rights gate, the
  marketplace, the AUTO checks and the attestations are evaluated again with the submission's metadata
  version, under the rule set version the request named (``RULES_CHANGED`` after a deploy). The requester
  does not approve their own request unless they are the global Owner (``SELF_APPROVAL``).
* Every move locks the submission row (``FOR NO KEY UPDATE``) and writes a transition and an audit event in
  the same transaction. Recorded marketplace statuses carry an Idempotency-Key, kept on their transition.
* Untrusted text (reasons, notes) is stored as written after the stock text rules; audit events carry ids,
  statuses and codes, never that text.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents.canonical import payload_hash
from app.domains.assets.uploads import IDEMPOTENCY_KEY
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.domains.stock.checklist import Checklist
from app.domains.stock.items import RESOURCE_TYPE as ITEM_RESOURCE_TYPE
from app.domains.stock.items import require_active
from app.domains.stock.metadata import checklist_with
from app.domains.stock.package import package_filename
from app.domains.stock.platforms import enabled_platforms
from app.domains.stock.rights import RightsBlock, rights_blocks
from app.domains.stock.rules import RULE_SETS
from app.domains.stock.rules.base import CheckResult, PlatformKey
from app.domains.stock.submission_status import (
    OPEN_STATUSES,
    RejectionCode,
    SubmissionStatus,
    require_submission_transition,
    submission_payload_hash,
)
from app.domains.stock.text import TextRejected, clean_note
from app.domains.stock.units import changeable_stock_row, require_stock_permission, visible_stock_row
from app.infrastructure.models import (
    Asset,
    AssetVersion,
    StockItem,
    StockMetadataVersion,
    StockSubmission,
    StockSubmissionTransition,
)

log = get_logger(__name__)

RESOURCE_TYPE = "stock_submission"
MAX_PAGE_SIZE = 100
DECLINE_REASON_MAX = 500
WITHDRAW_REASON_MAX = 500
REJECTION_NOTE_MAX = 1000
REMOVAL_NOTE_MAX = 500
_OPEN_VALUES = frozenset(status.value for status in OPEN_STATUSES)
RECORDABLE = frozenset(
    {
        SubmissionStatus.SUBMITTED,
        SubmissionStatus.UNDER_REVIEW,
        SubmissionStatus.ACCEPTED,
        SubmissionStatus.REJECTED,
        SubmissionStatus.REMOVED,
    }
)


# ---------------------------------------------------------------------- views
@dataclass(frozen=True)
class Person:
    id: uuid.UUID
    display_name: str


@dataclass(frozen=True)
class TransitionView:
    from_status: str | None
    to_status: str
    by: Person
    note: str | None
    at: datetime


@dataclass(frozen=True)
class SubmittedMetadata:
    version_number: int
    title: str
    description: str
    keywords: list[str]
    categories: list[str]


@dataclass(frozen=True)
class SubmissionView:
    submission: StockSubmission
    item_title: str
    requested_by: Person
    approved_by: Person | None
    needs_takedown: bool


@dataclass(frozen=True)
class SubmissionDetail:
    view: SubmissionView
    metadata: SubmittedMetadata
    rights_blocks: list[RightsBlock]
    transitions: list[TransitionView]
    replayed: bool = False


@dataclass(frozen=True)
class SubmissionPage:
    items: list[SubmissionView]
    next_cursor: str | None


@dataclass(frozen=True)
class SubmissionRequest:
    item_id: uuid.UUID
    platform_key: PlatformKey
    metadata_version_id: uuid.UUID
    rule_set_version: str
    attestations: Mapping[str, bool] = field(default_factory=dict)

    def fingerprint(self) -> str:
        return payload_hash(
            {
                "item_id": str(self.item_id),
                "platform_key": self.platform_key.value,
                "metadata_version_id": str(self.metadata_version_id),
                "rule_set_version": self.rule_set_version,
                "attestations": dict(self.attestations),
            }
        )


@dataclass(frozen=True)
class StatusRecord:
    target: SubmissionStatus
    submitted_at: datetime | None = None
    external_asset_id: str | None = None
    rejection_code: RejectionCode | None = None
    note: str | None = None

    def fingerprint(self, submission_id: uuid.UUID) -> str:
        return payload_hash(
            {
                "submission_id": str(submission_id),
                "target": self.target.value,
                "submitted_at": None if self.submitted_at is None else self.submitted_at.isoformat(),
                "external_asset_id": self.external_asset_id,
                "rejection_code": None if self.rejection_code is None else self.rejection_code.value,
                "note": self.note,
            }
        )


def checklist_snapshot(checklist: Checklist) -> dict[str, Any]:
    """The checklist as the requester saw it, stored with the submission."""
    return {
        "platform_key": checklist.platform_key.value,
        "rule_set_version": checklist.rule_set_version,
        "passed": checklist.passed,
        "items": [
            {
                "code": entry.code,
                "kind": entry.kind.value,
                "result": entry.result.value,
                "message_id": entry.message_id,
                "message": entry.message,
                "params": dict(entry.params),
            }
            for entry in checklist.items
        ],
    }


def _failed(checklist: Checklist) -> Conflict:
    return Conflict(
        "The checklist does not pass.",
        code="CHECKLIST_FAILED",
        field_errors=[
            FieldError(field=f"checklist.{entry.code}", code="FAIL")
            for entry in checklist.items
            if entry.result is CheckResult.FAIL
        ]
        or [FieldError(field="checklist", code="FAIL")],
    )


def _rights_blocked(blocks: Sequence[RightsBlock]) -> Conflict:
    return Conflict(
        "The rights gate refuses this clip.",
        code="RIGHTS_BLOCKED",
        field_errors=[FieldError(field="rights", code=block.value) for block in blocks],
    )


def _note(value: str | None, field_name: str, max_length: int, *, required: bool = False) -> str | None:
    try:
        text = clean_note(value, max_length=max_length)
    except TextRejected as exc:
        raise ValidationFailed(field_errors=[FieldError(field=field_name, code=exc.code)]) from None
    if text is None and required:
        raise ValidationFailed(field_errors=[FieldError(field=field_name, code="EMPTY")])
    return text


def submission_event(
    principal: Principal, submission: StockSubmission, action: str, metadata: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(submission.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=submission.business_unit_id,
        metadata={
            "item_id": str(submission.item_id),
            "platform_key": submission.platform_key,
            **metadata,
        },
    )


async def _locked_item(session: AsyncSession, submission: StockSubmission) -> StockItem:
    item = (
        await session.execute(
            select(StockItem)
            .where(StockItem.id == submission.item_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if item is None:  # pragma: no cover - the foreign key keeps the item
        raise NotFound()
    return item


async def _item_of(session: AsyncSession, submission: StockSubmission) -> StockItem:
    item = await session.get(StockItem, submission.item_id)
    if item is None:  # pragma: no cover - the foreign key keeps the item
        raise NotFound()
    return item


# Where the clip is at the marketplace: a revoked right then needs the upload cancelled or the clip removed.
_AT_MARKETPLACE = frozenset(
    status.value
    for status in (SubmissionStatus.SUBMITTED, SubmissionStatus.UNDER_REVIEW, SubmissionStatus.ACCEPTED)
)


async def _needs_takedown(session: AsyncSession, submissions: Sequence[StockSubmission]) -> set[uuid.UUID]:
    """Submissions sent to, reviewed at or accepted by the marketplace whose clip the rights gate refuses now
    (section 5.5): the upload must be cancelled or the clip taken down."""
    flagged: set[uuid.UUID] = set()
    for submission in submissions:
        if submission.status in _AT_MARKETPLACE and await rights_blocks(
            session, await _item_of(session, submission)
        ):
            flagged.add(submission.id)
    return flagged


async def submission_views(
    session: AsyncSession, submissions: Sequence[StockSubmission]
) -> list[SubmissionView]:
    if not submissions:
        return []
    people = {s.requested_by for s in submissions} | {s.approved_by for s in submissions if s.approved_by}
    names = await user_names(session, people)
    items = {s.item_id for s in submissions}
    rows = await session.execute(
        select(StockItem.id, Asset.title)
        .join(Asset, Asset.id == StockItem.asset_id)
        .where(StockItem.id.in_(items))
    )
    titles: dict[uuid.UUID, str] = {row.id: row.title for row in rows}
    takedown = await _needs_takedown(session, submissions)
    return [
        SubmissionView(
            submission=s,
            item_title=titles.get(s.item_id, ""),
            requested_by=Person(s.requested_by, names.get(s.requested_by, "")),
            approved_by=None
            if s.approved_by is None
            else Person(s.approved_by, names.get(s.approved_by, "")),
            needs_takedown=s.id in takedown,
        )
        for s in submissions
    ]


async def submission_detail(
    session: AsyncSession, submission: StockSubmission, *, replayed: bool = False
) -> SubmissionDetail:
    meta = await session.get(StockMetadataVersion, submission.metadata_version_id)
    if meta is None:  # pragma: no cover - the foreign key keeps the version
        raise NotFound()
    value = (meta.categories or {}).get(submission.platform_key)
    categories = [] if value is None else [value] if isinstance(value, str) else builtins.list(value)
    steps = builtins.list(
        (
            await session.execute(
                select(StockSubmissionTransition)
                .where(StockSubmissionTransition.submission_id == submission.id)
                .order_by(StockSubmissionTransition.created_at, StockSubmissionTransition.id)
            )
        ).scalars()
    )
    names = await user_names(session, {step.actor_id for step in steps})
    transitions = [
        TransitionView(
            from_status=step.from_status,
            to_status=step.to_status,
            by=Person(step.actor_id, names.get(step.actor_id, "")),
            note=step.note,
            at=step.created_at,
        )
        for step in steps
    ]
    # Same-moment transitions keep the state machine's order.
    order = {status.value: position for position, status in enumerate(SubmissionStatus)}
    transitions.sort(key=lambda step: (step.at, step.from_status is not None, order[step.to_status]))
    return SubmissionDetail(
        view=(await submission_views(session, [submission]))[0],
        metadata=SubmittedMetadata(
            version_number=meta.version_number,
            title=meta.title,
            description=meta.description,
            keywords=builtins.list(meta.keywords),
            categories=categories,
        ),
        rights_blocks=await rights_blocks(session, await _item_of(session, submission)),
        transitions=transitions,
        replayed=replayed,
    )


# ---------------------------------------------------------------------- service
class SubmissionService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ request
    async def request(
        self, uow: UnitOfWork, principal: Principal, new: SubmissionRequest, *, idempotency_key: str
    ) -> SubmissionDetail:
        if not IDEMPOTENCY_KEY.match(idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        session = uow.session
        item = await changeable_stock_row(
            session,
            principal,
            StockItem,
            new.item_id,
            Permission.STOCK_EDIT,
            read=Permission.STOCK_READ,
            resource_type=ITEM_RESOURCE_TYPE,
            authorizer=self._authorizer,
            action="stock.submission.request",
        )
        fingerprint = new.fingerprint()
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        require_active(item)
        platform = new.platform_key
        if platform not in await enabled_platforms(session, item.business_unit_id):
            raise Conflict("This marketplace is not enabled for the unit.", code="PLATFORM_DISABLED")
        blocks = await rights_blocks(session, item)
        if blocks:
            raise _rights_blocked(blocks)
        meta = await self._current_metadata(session, item)
        if meta.id != new.metadata_version_id:
            raise Conflict(
                "A newer metadata version was saved: review it and request again.", code="METADATA_CHANGED"
            )
        rules = RULE_SETS[platform]
        if new.rule_set_version != rules.version:
            raise Conflict("The marketplace rules changed: review the checklist again.", code="RULES_CHANGED")
        checklist = await checklist_with(session, item, platform, meta)
        if not checklist.passed:
            raise _failed(checklist)
        attestations = self._attestations(checklist, new.attestations)
        if await self._open_exists(session, item.id, platform):
            raise _open_exists()
        version = await session.get(AssetVersion, item.asset_version_id)
        if version is None:  # pragma: no cover - the item's foreign key keeps its version
            raise NotFound()
        now = self._clock.now()
        submission = StockSubmission(
            id=uuid.uuid4(),
            business_unit_id=item.business_unit_id,
            item_id=item.id,
            platform_key=platform.value,
            metadata_version_id=meta.id,
            rule_set_version=rules.version,
            checklist=checklist_snapshot(checklist),
            attestations=attestations,
            package_filename=package_filename(item.id, version.extension),
            release_names=list(item.release_names or ()),
            file_sha256=version.sha256,
            payload_hash="0" * 64,
            status=SubmissionStatus.READY_FOR_APPROVAL.value,
            requested_by=principal.user_id,
            requested_at=now,
            approved_by=None,
            approved_at=None,
            step_up_at=None,
            decline_reason=None,
            submitted_at=None,
            external_asset_id=None,
            rejection_code=None,
            status_note=None,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            created_at=now,
            updated_at=now,
            version=1,
        )
        submission.payload_hash = submission_payload_hash(submission, version.sha256, meta.content_hash)
        try:
            async with session.begin_nested():
                session.add(submission)
        except IntegrityError:
            # A concurrent request with the same key committed first, or the one-open index refused.
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            if await self._open_exists(session, item.id, platform):
                raise _open_exists() from None
            raise
        self._transition(session, principal, submission, None, now)
        await session.flush()
        uow.record(
            submission_event(
                principal,
                submission,
                "stock.submission.requested",
                {
                    "status_to": submission.status,
                    "metadata_version_id": str(meta.id),
                    "rule_set_version": rules.version,
                    "attestations": sorted(attestations),
                    "payload_hash": submission.payload_hash,
                },
            )
        )
        return await submission_detail(session, submission)

    # ------------------------------------------------------------------ approval
    async def approve(
        self, uow: UnitOfWork, principal: Principal, submission_id: uuid.UUID, *, payload_hash: str
    ) -> SubmissionDetail:
        action = "stock.submission.approve"
        session = uow.session
        submission = await self._changeable(
            session, principal, submission_id, Permission.STOCK_APPROVE, action
        )
        # Refusals no step-up can change come first: nobody signs in again only to be refused.
        current = SubmissionStatus(submission.status)
        require_submission_transition(current, SubmissionStatus.APPROVED_TO_SUBMIT)
        own = submission.requested_by == principal.user_id
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="self_approval_forbidden",
                error=Conflict("Another approver approves your request.", code="SELF_APPROVAL"),
                business_unit_id=submission.business_unit_id,
                resource_type=RESOURCE_TYPE,
                resource_id=str(submission.id),
            )
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        # Lock order: submission, then item. The item lock waits for a facts update in flight (and holds the
        # next one back until this approval commits): the facts checked here are the facts approved.
        item = await _locked_item(session, submission)
        if list(item.release_names or ()) != list(submission.release_names):
            raise Conflict(
                "The item's releases changed after the request: withdraw it and request again.",
                code="FACTS_CHANGED",
            )
        version = await session.get(AssetVersion, item.asset_version_id)
        meta = await session.get(StockMetadataVersion, submission.metadata_version_id)
        if version is None or meta is None:  # pragma: no cover - foreign keys keep both
            raise NotFound()
        recomputed = submission_payload_hash(submission, version.sha256, meta.content_hash)
        if payload_hash != recomputed or recomputed != submission.payload_hash:
            raise Conflict(
                "What you reviewed is not what is stored. Reload the submission.", code="PAYLOAD_CHANGED"
            )
        require_active(item)
        platform = PlatformKey(submission.platform_key)
        if platform not in await enabled_platforms(session, item.business_unit_id):
            raise Conflict("This marketplace is not enabled for the unit.", code="PLATFORM_DISABLED")
        blocks = await rights_blocks(session, item)
        if blocks:
            raise _rights_blocked(blocks)
        # A rule set deployed since the request: the operator attested the old checklist. Decline it, so the
        # operator requests again under the new rules.
        if submission.rule_set_version != RULE_SETS[platform].version:
            raise Conflict(
                "The marketplace rules changed since the request: decline it so it is requested again.",
                code="RULES_CHANGED",
            )
        checklist = await checklist_with(session, item, platform, meta)
        if not checklist.passed:
            raise _failed(checklist)
        unattested = [
            code for code in checklist.attestations_required if not submission.attestations.get(code)
        ]
        if unattested:
            raise _attestation_missing(unattested)
        now = self._clock.now()
        submission.status = SubmissionStatus.APPROVED_TO_SUBMIT.value
        submission.approved_by = principal.user_id
        submission.approved_at = now
        # When the session last proved MFA: within the step-up window (checked above).
        submission.step_up_at = principal.session.auth_time
        self._bump(submission, now)
        self._transition(session, principal, submission, current, now)
        await session.flush()
        uow.record(
            submission_event(
                principal,
                submission,
                "stock.submission.approved",
                {
                    "status_from": current.value,
                    "status_to": submission.status,
                    "payload_hash": submission.payload_hash,
                    "step_up": True,
                    "own_request": own,
                },
            )
        )
        return await submission_detail(session, submission)

    async def decline(
        self, uow: UnitOfWork, principal: Principal, submission_id: uuid.UUID, *, reason: str
    ) -> SubmissionDetail:
        text = _note(reason, "reason", DECLINE_REASON_MAX, required=True)
        session = uow.session
        submission = await self._changeable(
            session, principal, submission_id, Permission.STOCK_APPROVE, "stock.submission.decline"
        )
        current = SubmissionStatus(submission.status)
        require_submission_transition(current, SubmissionStatus.DECLINED)
        now = self._clock.now()
        submission.status = SubmissionStatus.DECLINED.value
        submission.decline_reason = text
        self._bump(submission, now)
        self._transition(session, principal, submission, current, now, note=text)
        await session.flush()
        uow.record(
            submission_event(
                principal,
                submission,
                "stock.submission.declined",
                {"status_from": current.value, "status_to": submission.status},
            )
        )
        return await submission_detail(session, submission)

    async def withdraw(
        self, uow: UnitOfWork, principal: Principal, submission_id: uuid.UUID, *, reason: str | None
    ) -> SubmissionDetail:
        text = _note(reason, "reason", WITHDRAW_REASON_MAX)
        session = uow.session
        submission = await self._changeable(
            session, principal, submission_id, Permission.STOCK_EDIT, "stock.submission.withdraw"
        )
        current = SubmissionStatus(submission.status)
        require_submission_transition(current, SubmissionStatus.WITHDRAWN)
        now = self._clock.now()
        submission.status = SubmissionStatus.WITHDRAWN.value
        submission.status_note = text
        self._bump(submission, now)
        self._transition(session, principal, submission, current, now, note=text)
        await session.flush()
        uow.record(
            submission_event(
                principal,
                submission,
                "stock.submission.withdrawn",
                {"status_from": current.value, "status_to": submission.status},
            )
        )
        return await submission_detail(session, submission)

    # ------------------------------------------------------------------ marketplace statuses
    async def record_status(
        self,
        uow: UnitOfWork,
        principal: Principal,
        submission_id: uuid.UUID,
        record: StatusRecord,
        *,
        idempotency_key: str,
    ) -> SubmissionDetail:
        if not IDEMPOTENCY_KEY.match(idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        if record.target not in RECORDABLE:  # pragma: no cover - the routes name only these
            raise ValueError(record.target)
        limit = REJECTION_NOTE_MAX if record.target is SubmissionStatus.REJECTED else REMOVAL_NOTE_MAX
        note = _note(record.note, "note", limit)
        session = uow.session
        submission = await self._changeable(
            session, principal, submission_id, Permission.STOCK_EDIT, "stock.submission.record_status"
        )
        fingerprint = StatusRecord(
            record.target, record.submitted_at, record.external_asset_id, record.rejection_code, note
        ).fingerprint(submission.id)
        done = (
            await session.execute(
                select(StockSubmissionTransition).where(
                    StockSubmissionTransition.actor_id == principal.user_id,
                    StockSubmissionTransition.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if done is not None:
            if done.request_fingerprint != fingerprint or done.submission_id != submission.id:
                raise _key_reused()
            return await submission_detail(session, submission, replayed=True)
        current = SubmissionStatus(submission.status)
        target = record.target
        require_submission_transition(current, target)
        now = self._clock.now()
        if target is SubmissionStatus.SUBMITTED:
            submitted_at = record.submitted_at or now
            if submission.approved_at is None or not submission.approved_at <= submitted_at <= now:
                raise Conflict(
                    "The upload time is between the approval and now.", code="INVALID_SUBMITTED_AT"
                )
            submission.submitted_at = submitted_at
        elif target is SubmissionStatus.ACCEPTED:
            if record.external_asset_id is None:  # pragma: no cover - the route's body requires it
                raise ValidationFailed(field_errors=[FieldError(field="external_asset_id", code="missing")])
            if await self._external_id_taken(session, submission, record.external_asset_id):
                raise _external_id_taken()
            submission.external_asset_id = record.external_asset_id
        elif target is SubmissionStatus.REJECTED:
            if record.rejection_code is None:  # pragma: no cover - the route's body requires it
                raise ValidationFailed(field_errors=[FieldError(field="rejection_code", code="missing")])
            submission.rejection_code = record.rejection_code.value
            submission.status_note = note
        elif target is SubmissionStatus.REMOVED:
            submission.status_note = note
        submission.status = target.value
        self._bump(submission, now)
        self._transition(
            session,
            principal,
            submission,
            current,
            now,
            note=note,
            key=idempotency_key,
            fingerprint=fingerprint,
        )
        try:
            async with session.begin_nested():
                await session.flush()
        except IntegrityError:
            # Another submission of the unit and marketplace took the marketplace id at the same moment.
            if target is SubmissionStatus.ACCEPTED:
                raise _external_id_taken() from None
            raise
        metadata: dict[str, Any] = {"status_from": current.value, "status_to": target.value}
        if submission.external_asset_id is not None and target is SubmissionStatus.ACCEPTED:
            metadata["external_asset_id"] = submission.external_asset_id
        if target is SubmissionStatus.REJECTED:
            metadata["rejection_code"] = submission.rejection_code
        uow.record(submission_event(principal, submission, "stock.submission.status_recorded", metadata))
        return await submission_detail(session, submission)

    # ------------------------------------------------------------------ reading
    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: SubmissionStatus | None,
        platform_key: PlatformKey | None,
        limit: int,
        cursor: str | None,
        item_id: uuid.UUID | None = None,
    ) -> SubmissionPage:
        """Newest change first (``updated_at``, then id), ``limit`` at a time.

        ``item_id`` narrows the page to one item's submissions."""
        units = await self._authorizer.units_for(
            principal, Permission.STOCK_READ, business_unit_id, action="stock.submission.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(StockSubmission).where(StockSubmission.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(StockSubmission.status == status.value)
        if platform_key is not None:
            statement = statement.where(StockSubmission.platform_key == platform_key.value)
        if item_id is not None:
            statement = statement.where(StockSubmission.item_id == item_id)
        if cursor:
            updated_at, submission_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(StockSubmission.updated_at, StockSubmission.id) < tuple_(updated_at, submission_id)
            )
        statement = statement.order_by(StockSubmission.updated_at.desc(), StockSubmission.id.desc())
        rows = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = rows[:limit]
        next_cursor = encode_cursor(page[-1].updated_at, page[-1].id) if len(rows) > limit else None
        return SubmissionPage(items=await submission_views(uow.session, page), next_cursor=next_cursor)

    async def get(self, uow: UnitOfWork, principal: Principal, submission_id: uuid.UUID) -> SubmissionDetail:
        submission = await visible_stock_row(
            uow.session,
            principal,
            StockSubmission,
            submission_id,
            read=Permission.STOCK_READ,
            authorizer=self._authorizer,
            action="stock.submission.get",
        )
        return await submission_detail(uow.session, submission)

    # ------------------------------------------------------------------ helpers
    async def _changeable(
        self,
        session: AsyncSession,
        principal: Principal,
        submission_id: uuid.UUID,
        permission: Permission,
        action: str,
    ) -> StockSubmission:
        submission = await visible_stock_row(
            session,
            principal,
            StockSubmission,
            submission_id,
            read=Permission.STOCK_READ,
            authorizer=self._authorizer,
            action=action,
            for_update=True,
        )
        await require_stock_permission(
            principal,
            submission,
            permission,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        return submission

    async def _replay(
        self, session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> SubmissionDetail | None:
        existing = (
            await session.execute(
                select(StockSubmission)
                .where(
                    StockSubmission.requested_by == principal.user_id,
                    StockSubmission.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise _key_reused()
        return await submission_detail(session, existing, replayed=True)

    @staticmethod
    async def _current_metadata(session: AsyncSession, item: StockItem) -> StockMetadataVersion:
        if item.current_metadata_version_id is None:
            drafts = await session.scalar(
                select(StockMetadataVersion.id).where(StockMetadataVersion.item_id == item.id).limit(1)
            )
            if drafts is not None:
                raise Conflict(
                    "Only an agent draft exists: save it as your own version first.",
                    code="METADATA_NOT_HUMAN",
                )
            raise Conflict("Write the item's metadata first.", code="NO_METADATA")
        meta = await session.get(StockMetadataVersion, item.current_metadata_version_id)
        if meta is None or meta.created_by is None:  # pragma: no cover - only people set the current version
            raise Conflict("The current metadata is not a person's.", code="METADATA_NOT_HUMAN")
        return meta

    @staticmethod
    def _attestations(checklist: Checklist, given: Mapping[str, bool]) -> dict[str, bool]:
        required = checklist.attestations_required
        unknown = sorted(code for code in given if code not in required)
        if unknown:
            raise ValidationFailed(
                field_errors=[
                    FieldError(field=f"attestations.{code}", code="UNKNOWN_ATTESTATION") for code in unknown
                ]
            )
        missing = [code for code in required if given.get(code) is not True]
        if missing:
            raise _attestation_missing(missing)
        return dict.fromkeys(required, True)

    @staticmethod
    async def _open_exists(session: AsyncSession, item_id: uuid.UUID, platform: PlatformKey) -> bool:
        found = await session.scalar(
            select(StockSubmission.id).where(
                StockSubmission.item_id == item_id,
                StockSubmission.platform_key == platform.value,
                StockSubmission.status.in_(_OPEN_VALUES),
            )
        )
        return found is not None

    @staticmethod
    async def _external_id_taken(
        session: AsyncSession, submission: StockSubmission, external_id: str
    ) -> bool:
        found = await session.scalar(
            select(StockSubmission.id).where(
                StockSubmission.business_unit_id == submission.business_unit_id,
                StockSubmission.platform_key == submission.platform_key,
                StockSubmission.external_asset_id == external_id,
                StockSubmission.id != submission.id,
            )
        )
        return found is not None

    @staticmethod
    def _bump(submission: StockSubmission, now: datetime) -> None:
        submission.version += 1
        submission.updated_at = now

    @staticmethod
    def _transition(
        session: AsyncSession,
        principal: Principal,
        submission: StockSubmission,
        current: SubmissionStatus | None,
        now: datetime,
        *,
        note: str | None = None,
        key: str | None = None,
        fingerprint: str | None = None,
    ) -> None:
        session.add(
            StockSubmissionTransition(
                id=uuid.uuid4(),
                business_unit_id=submission.business_unit_id,
                submission_id=submission.id,
                from_status=None if current is None else current.value,
                to_status=submission.status,
                actor_id=principal.user_id,
                note=note,
                idempotency_key=key,
                request_fingerprint=fingerprint,
                created_at=now,
            )
        )


def _open_exists() -> Conflict:
    return Conflict(
        "This item already has an open submission for this marketplace.", code="SUBMISSION_OPEN_EXISTS"
    )


def _key_reused() -> Conflict:
    return Conflict("This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED")


def _external_id_taken() -> Conflict:
    return Conflict(
        "Another submission of this marketplace already has this marketplace id.", code="EXTERNAL_ID_TAKEN"
    )


def _attestation_missing(codes: Sequence[str]) -> Conflict:
    return Conflict(
        "Every attestation must be checked.",
        code="ATTESTATION_MISSING",
        field_errors=[FieldError(field=f"attestations.{code}", code="REQUIRED") for code in codes],
    )

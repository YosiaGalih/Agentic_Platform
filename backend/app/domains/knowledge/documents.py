"""Documents of the Knowledge Base (docs/phase-9/DESIGN.md section 6): written, sent in, approved by somebody
else, replaced, taken out of use.

* One draft at a time. Any editor of the unit may carry on with it, and everybody who did is its author. Every
  step names the ``revision`` that was read (409 ``VERSION_CONFLICT``), so what is approved is what was
  read. The revisions of a document go on counting over all of its versions: a draft that was put away gives
  its number back, never its revisions.
* Neither an author nor who sent it in approves it (409 ``SELF_APPROVAL``); the global Owner may, recorded as
  ``own_request``. Who may approve is told that it waits, and its authors what was decided (``notices.py``).
  Approving takes a fresh MFA. The text is cut into its sections in the same transaction.
* An approved version never changes: a correction is the next version. A document is taken out of use once.
* A document nobody approved anything of is a 404 for who only reads, as if it were not there.
* The audit says who did what with which version, never what it says."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, ScopeDenied, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.domains.assets.views import user_names
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.numbering import jakarta_today
from app.domains.finance.limits import FIRST_DAY
from app.domains.finance.scope import holds_for_company
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.domains.knowledge.access import (
    RESOURCE_TYPE,
    of_units,
    require_approve,
    require_edit,
    sees_drafts,
    visible_document,
)
from app.domains.knowledge.notices import tell_decided, tell_waiting
from app.domains.knowledge.text import clean_body, clean_source, clean_title, cut
from app.domains.knowledge.versions import (
    OPEN,
    DocumentKind,
    Signed,
    Standing,
    VersionStatus,
    VersionView,
    hands_in,
    people_in,
    shown_of,
    standings,
    view_of,
)
from app.domains.kopi.records import check_idempotency_key, event, key_reused, version_conflict
from app.domains.kopi.text import clean_reason
from app.domains.publishing.views import Person
from app.infrastructure.models import KnowledgeDocument, KnowledgeSection, KnowledgeVersion

log = get_logger("kbt.knowledge")

AHEAD: Final = timedelta(days=366)
LIST_LIMIT: Final = 1_000


@dataclass(frozen=True)
class DraftInput:
    title: str
    body: str
    source: str | None
    effective_from: date


@dataclass(frozen=True)
class Text:
    version: VersionView
    body: str


@dataclass(frozen=True)
class Retired(Signed):
    reason: str


@dataclass(frozen=True)
class DocumentView:
    id: uuid.UUID
    business_unit_id: uuid.UUID | None
    kind: str
    created: Signed
    retired: Retired | None
    current: Text | None  # in force, else the next to come, else the last of a document out of use
    open: Text | None  # the draft, for who may write or approve it
    versions: Sequence[VersionView]  # the newest first


@dataclass(frozen=True)
class DocumentRow:
    id: uuid.UUID
    business_unit_id: uuid.UUID | None
    kind: str
    title: str
    standing: Standing
    effective_from: date
    open: Standing | None


@dataclass(frozen=True)
class DocumentList:
    items: Sequence[DocumentRow]
    truncated: bool


def _moved() -> Conflict:
    return Conflict(
        "The draft is not in a state for this step. Reload and look again.",
        code="INVALID_KNOWLEDGE_TRANSITION",
    )


class KnowledgeService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ reading
    async def list_documents(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None = None,
        company: bool = False,
        kind: DocumentKind | None = None,
        state: Standing = Standing.IN_FORCE,
    ) -> DocumentList:
        """What the person may read, by title. ``state``: a document counts as WAITING or DRAFT for its draft,
        whatever is in force meanwhile, and as DISCARDED when nothing is left but drafts that were put
        away."""
        session = uow.session
        units = await self._authorizer.units_for(
            principal, Permission.KNOWLEDGE_READ, business_unit_id, action="knowledge.documents.list"
        )
        query = select(KnowledgeDocument).order_by(KnowledgeDocument.created_at.desc()).limit(LIST_LIMIT + 1)
        if company:
            query = query.where(KnowledgeDocument.business_unit_id.is_(None))
        elif business_unit_id is not None:
            query = query.where(KnowledgeDocument.business_unit_id == business_unit_id)
        else:
            query = query.where(of_units(KnowledgeDocument.business_unit_id, units))
        if kind is not None:
            query = query.where(KnowledgeDocument.kind == kind.value)
        documents = (await session.scalars(query)).all()
        versions = await self._versions(session, [document.id for document in documents])
        rows = [
            row
            for document in documents[:LIST_LIMIT]
            if (row := self._row(principal, document, versions.get(document.id, ()), state)) is not None
        ]
        rows.sort(key=lambda row: (row.title.casefold(), str(row.id)))
        return DocumentList(rows, truncated=len(documents) > LIST_LIMIT)

    async def get(self, uow: UnitOfWork, principal: Principal, document_id: uuid.UUID) -> DocumentView:
        document = await visible_document(
            uow.session,
            principal,
            document_id,
            authorizer=self._authorizer,
            action="knowledge.document.read",
        )
        return await self._view(uow.session, principal, document)

    async def version(
        self, uow: UnitOfWork, principal: Principal, document_id: uuid.UUID, version_id: uuid.UUID
    ) -> Text:
        """One version with its text, also one that was replaced."""
        seen = await self.get(uow, principal, document_id)
        view = next((version for version in seen.versions if version.id == version_id), None)
        if view is None:
            raise NotFound()
        return await self._text(uow.session, view)

    # ------------------------------------------------------------------ writing
    async def create(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        kind: DocumentKind,
        draft: DraftInput,
        idempotency_key: str,
    ) -> DocumentView:
        """``idempotency_key``: of this person, for this text. Its document has an id made from both, so the
        same request sent again finds the document and never writes a second one."""
        check_idempotency_key(idempotency_key)
        action = "knowledge.document.create"
        await self._authorizer.units_for(
            principal, Permission.KNOWLEDGE_EDIT, business_unit_id, action=action
        )
        if business_unit_id is None and not holds_for_company(principal, Permission.KNOWLEDGE_EDIT):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="scope_denied",
                error=ScopeDenied(),
                permission=Permission.KNOWLEDGE_EDIT,
            )
        written = self._clean(draft)
        now = self._clock.now()
        document = KnowledgeDocument(
            id=uuid.uuid5(principal.user_id, f"knowledge-document:{idempotency_key}"),
            business_unit_id=business_unit_id,
            kind=kind.value,
            created_by=principal.user_id,
            created_at=now,
        )
        try:
            async with uow.session.begin_nested():
                uow.session.add(document)
        except IntegrityError:
            return await self._written_before(uow.session, principal, document, written)
        uow.session.add(self._draft(document, 1, written, principal, now, revision=1))
        await uow.session.flush()
        self._record(uow, principal, document, "knowledge.document.created", kind=kind.value)
        return await self._view(uow.session, principal, document)

    async def _written_before(
        self, session: AsyncSession, principal: Principal, asked: KnowledgeDocument, written: DraftInput
    ) -> DocumentView:
        known = await session.get(KnowledgeDocument, asked.id)
        first: KnowledgeVersion | None = await session.scalar(
            select(KnowledgeVersion).where(
                KnowledgeVersion.document_id == asked.id, KnowledgeVersion.version_number == 1
            )
        )
        if (
            known is None
            or first is None
            or (known.business_unit_id, known.kind) != (asked.business_unit_id, asked.kind)
            or DraftInput(first.title, first.body, first.source, first.effective_from) != written
        ):
            raise key_reused()
        return await self._view(session, principal, known)

    async def save_draft(
        self,
        uow: UnitOfWork,
        principal: Principal,
        document_id: uuid.UUID,
        *,
        revision: int,
        draft: DraftInput,
    ) -> DocumentView:
        """The draft as it is now, or the first of a new version. ``revision``: the newest one of the document
        that the person read, of its draft when there was one."""
        session = uow.session
        document = await self._writable(session, principal, document_id, "knowledge.version.save")
        written = self._clean(draft)
        now = self._clock.now()
        version = await self._open(session, document)
        if version is not None and version.status != VersionStatus.DRAFT:
            raise _moved()
        used, newest = await self._counted(session, document)
        if revision != newest:
            raise version_conflict()
        if version is None:
            version = self._draft(document, used + 1, written, principal, now, revision=newest + 1)
            session.add(version)
        else:
            version.title, version.body = written.title, written.body
            version.source, version.effective_from = written.source, written.effective_from
            version.written_by, version.written_at = principal.user_id, now
            version.revision += 1
        await session.flush()
        self._record(
            uow,
            principal,
            document,
            "knowledge.version.saved",
            version=version.version_number,
            revision=version.revision,
        )
        return await self._view(session, principal, document)

    async def submit(
        self, uow: UnitOfWork, principal: Principal, document_id: uuid.UUID, *, revision: int
    ) -> DocumentView:
        document = await self._writable(uow.session, principal, document_id, "knowledge.version.submit")
        version = await self._step(uow.session, document, VersionStatus.DRAFT, revision)
        now = self._clock.now()
        version.status = VersionStatus.WAITING.value
        version.submitted_by, version.submitted_at = principal.user_id, now
        version.returned_by = version.returned_at = version.returned_reason = None
        await tell_waiting(uow.session, principal, version, now)
        return await self._done(uow, principal, document, version, "submitted")

    async def withdraw(
        self, uow: UnitOfWork, principal: Principal, document_id: uuid.UUID, *, revision: int
    ) -> DocumentView:
        document = await self._writable(uow.session, principal, document_id, "knowledge.version.withdraw")
        version = await self._step(uow.session, document, VersionStatus.WAITING, revision)
        self._back_to_draft(version)
        return await self._done(uow, principal, document, version, "withdrawn")

    async def discard(
        self, uow: UnitOfWork, principal: Principal, document_id: uuid.UUID, *, revision: int
    ) -> DocumentView:
        document = await self._writable(uow.session, principal, document_id, "knowledge.version.discard")
        version = await self._step(uow.session, document, VersionStatus.DRAFT, revision)
        version.status = VersionStatus.DISCARDED.value
        return await self._done(uow, principal, document, version, "discarded")

    # ------------------------------------------------------------------ deciding
    async def approve(
        self, uow: UnitOfWork, principal: Principal, document_id: uuid.UUID, *, revision: int
    ) -> DocumentView:
        session, action = uow.session, "knowledge.version.approve"
        document = await self._decidable(session, principal, document_id, action)
        version = await self._step(session, document, VersionStatus.WAITING, revision)
        authors = hands_in(version)
        own = principal.user_id in authors
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="self_approval_forbidden",
                error=Conflict("Somebody else than its authors approves a document.", code="SELF_APPROVAL"),
                business_unit_id=document.business_unit_id,
                resource_type=RESOURCE_TYPE,
                resource_id=str(document.id),
            )
        self._fresh(principal, action)
        now = self._clock.now()
        session.add_all(
            KnowledgeSection(
                id=uuid.uuid4(),
                version_id=version.id,
                document_id=document.id,
                business_unit_id=document.business_unit_id,
                position=position,
                title=version.title,
                heading=section.heading,
                text=section.text,
            )
            for position, section in enumerate(cut(version.body), start=1)
        )
        await session.flush()
        version.status = VersionStatus.APPROVED.value
        version.decided_by, version.decided_at = principal.user_id, now
        version.step_up_at, version.own_request = principal.session.auth_time, own
        await tell_decided(session, principal, version, authors, now)
        return await self._done(
            uow,
            principal,
            document,
            version,
            "approved",
            effective_from=version.effective_from.isoformat(),
            step_up=True,
            own_request=own,
        )

    async def return_draft(
        self, uow: UnitOfWork, principal: Principal, document_id: uuid.UUID, *, revision: int, reason: str
    ) -> DocumentView:
        action = "knowledge.version.return"
        document = await self._decidable(uow.session, principal, document_id, action)
        cleaned = clean_reason(reason)
        version = await self._step(uow.session, document, VersionStatus.WAITING, revision)
        self._fresh(principal, action)
        authors, now = hands_in(version), self._clock.now()
        self._back_to_draft(version)
        version.returned_by, version.returned_at = principal.user_id, now
        version.returned_reason = cleaned
        await tell_decided(uow.session, principal, version, authors, now)
        return await self._done(uow, principal, document, version, "returned")

    async def retire(
        self, uow: UnitOfWork, principal: Principal, document_id: uuid.UUID, *, reason: str
    ) -> DocumentView:
        session, action = uow.session, "knowledge.document.retire"
        document = await self._decidable(session, principal, document_id, action)
        cleaned = clean_reason(reason)
        if await self._open(session, document) is not None:
            raise Conflict("Put its draft away first.", code="DOCUMENT_HAS_DRAFT")
        if not await self._ever_approved(session, document):
            raise _moved()
        self._fresh(principal, action)
        document.retired_by, document.retired_at = principal.user_id, self._clock.now()
        document.retired_reason = cleaned
        await session.flush()
        self._record(uow, principal, document, "knowledge.document.retired", kind=document.kind)
        return await self._view(session, principal, document)

    # ------------------------------------------------------------------ the parts
    async def _writable(
        self, session: AsyncSession, principal: Principal, document_id: uuid.UUID, action: str
    ) -> KnowledgeDocument:
        document = await self._held(session, principal, document_id, action)
        await require_edit(principal, document, authorizer=self._authorizer, action=action)
        return self._in_use(document)

    async def _decidable(
        self, session: AsyncSession, principal: Principal, document_id: uuid.UUID, action: str
    ) -> KnowledgeDocument:
        document = await self._held(session, principal, document_id, action)
        await require_approve(principal, document, authorizer=self._authorizer, action=action)
        return self._in_use(document)

    async def _held(
        self, session: AsyncSession, principal: Principal, document_id: uuid.UUID, action: str
    ) -> KnowledgeDocument:
        """The document, locked: one step at a time."""
        document = await visible_document(
            session, principal, document_id, authorizer=self._authorizer, action=action, for_update=True
        )
        if not sees_drafts(principal, document.business_unit_id) and not await self._ever_approved(
            session, document
        ):
            raise NotFound()
        return document

    @staticmethod
    def _in_use(document: KnowledgeDocument) -> KnowledgeDocument:
        if document.retired_at is not None:
            raise Conflict("The document is out of use.", code="DOCUMENT_RETIRED")
        return document

    @staticmethod
    async def _ever_approved(session: AsyncSession, document: KnowledgeDocument) -> bool:
        found = await session.scalar(
            select(KnowledgeVersion.id)
            .where(
                KnowledgeVersion.document_id == document.id,
                KnowledgeVersion.status == VersionStatus.APPROVED.value,
            )
            .limit(1)
        )
        return found is not None

    @staticmethod
    async def _open(session: AsyncSession, document: KnowledgeDocument) -> KnowledgeVersion | None:
        version: KnowledgeVersion | None = await session.scalar(
            select(KnowledgeVersion)
            .where(KnowledgeVersion.document_id == document.id, KnowledgeVersion.status.in_(OPEN))
            .execution_options(populate_existing=True)
        )
        return version

    @staticmethod
    async def _counted(session: AsyncSession, document: KnowledgeDocument) -> tuple[int, int]:
        """The highest number in use and the newest revision of the document."""
        kept = KnowledgeVersion.status != VersionStatus.DISCARDED.value
        row = await session.execute(
            select(
                func.coalesce(func.max(KnowledgeVersion.version_number).filter(kept), 0),
                func.max(KnowledgeVersion.revision),
            ).where(KnowledgeVersion.document_id == document.id)
        )
        used, newest = row.one()
        return int(used), int(newest)

    async def _step(
        self, session: AsyncSession, document: KnowledgeDocument, status: VersionStatus, revision: int
    ) -> KnowledgeVersion:
        version = await self._open(session, document)
        if version is None or version.status != status:
            raise _moved()
        if version.revision != revision:
            raise version_conflict()
        return version

    @staticmethod
    def _back_to_draft(version: KnowledgeVersion) -> None:
        version.status = VersionStatus.DRAFT.value
        version.submitted_by = version.submitted_at = None

    def _fresh(self, principal: Principal, action: str) -> None:
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()

    async def _done(
        self,
        uow: UnitOfWork,
        principal: Principal,
        document: KnowledgeDocument,
        version: KnowledgeVersion,
        what: str,
        **more: Any,
    ) -> DocumentView:
        version.revision += 1
        await uow.session.flush()
        self._record(
            uow, principal, document, f"knowledge.version.{what}", version=version.version_number, **more
        )
        return await self._view(uow.session, principal, document)

    @staticmethod
    def _record(
        uow: UnitOfWork, principal: Principal, document: KnowledgeDocument, action: str, **metadata: Any
    ) -> None:
        uow.record(
            event(
                principal,
                action=action,
                resource_type=RESOURCE_TYPE,
                resource_id=document.id,
                business_unit_id=document.business_unit_id,
                metadata=metadata,
            )
        )

    def _clean(self, draft: DraftInput) -> DraftInput:
        today = jakarta_today(self._clock)
        if not FIRST_DAY <= draft.effective_from <= today + AHEAD:
            raise ValidationFailed(field_errors=[FieldError(field="effective_from", code="out_of_range")])
        return DraftInput(
            title=clean_title(draft.title),
            body=clean_body(draft.body),
            source=clean_source(draft.source),
            effective_from=draft.effective_from,
        )

    @staticmethod
    def _draft(
        document: KnowledgeDocument,
        number: int,
        written: DraftInput,
        principal: Principal,
        now: datetime,
        *,
        revision: int,
    ) -> KnowledgeVersion:
        return KnowledgeVersion(
            id=uuid.uuid4(),
            document_id=document.id,
            business_unit_id=document.business_unit_id,
            version_number=number,
            status=VersionStatus.DRAFT.value,
            title=written.title,
            body=written.body,
            source=written.source,
            effective_from=written.effective_from,
            written_by=principal.user_id,
            written_at=now,
            revision=revision,
            created_at=now,
        )

    # ------------------------------------------------------------------ the answers
    @staticmethod
    async def _versions(
        session: AsyncSession, documents: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, list[KnowledgeVersion]]:
        """Every version of these documents without its text, the newest first."""
        found: dict[uuid.UUID, list[KnowledgeVersion]] = {}
        rows = await session.scalars(
            select(KnowledgeVersion)
            .where(KnowledgeVersion.document_id.in_(documents))
            .order_by(KnowledgeVersion.version_number.desc(), KnowledgeVersion.created_at.desc())
            .options(defer(KnowledgeVersion.body))
        )
        for version in rows:
            found.setdefault(version.document_id, []).append(version)
        return found

    def _row(
        self,
        principal: Principal,
        document: KnowledgeDocument,
        versions: Sequence[KnowledgeVersion],
        state: Standing,
    ) -> DocumentRow | None:
        standing = standings(
            versions, today=jakarta_today(self._clock), retired=document.retired_at is not None
        )
        current = shown_of(versions, standing)
        draft = put_away = None
        if sees_drafts(principal, document.business_unit_id):
            draft = next((version for version in versions if version.status in OPEN), None)
            put_away = next(iter(versions), None)
        shown = current or draft or put_away
        if shown is None:
            return None
        states = {standing[version.id] for version in versions if version.status == VersionStatus.APPROVED}
        states.add(standing[(draft or shown).id])
        if state not in states:
            return None
        return DocumentRow(
            id=document.id,
            business_unit_id=document.business_unit_id,
            kind=document.kind,
            title=shown.title,
            standing=standing[shown.id],
            effective_from=shown.effective_from,
            open=None if draft is None else standing[draft.id],
        )

    async def _view(
        self, session: AsyncSession, principal: Principal, document: KnowledgeDocument
    ) -> DocumentView:
        versions = (await self._versions(session, [document.id])).get(document.id, [])
        if not sees_drafts(principal, document.business_unit_id):
            versions = [version for version in versions if version.status == VersionStatus.APPROVED]
            if not versions:
                raise NotFound()
        standing = standings(
            versions, today=jakarta_today(self._clock), retired=document.retired_at is not None
        )
        people = {document.created_by, *(who for version in versions for who in people_in(version))}
        if document.retired_by is not None:
            people.add(document.retired_by)
        names = await user_names(session, people)

        def person(who: uuid.UUID) -> Person:
            return Person(who, names.get(who, "?"))

        views = {version.id: view_of(version, standing[version.id], names) for version in versions}
        current = shown_of(versions, standing)
        draft = next((version for version in versions if version.status in OPEN), None)
        retired = None
        if document.retired_by is not None and document.retired_at is not None:
            retired = Retired(person(document.retired_by), document.retired_at, document.retired_reason or "")
        return DocumentView(
            id=document.id,
            business_unit_id=document.business_unit_id,
            kind=document.kind,
            created=Signed(person(document.created_by), document.created_at),
            retired=retired,
            current=None if current is None else await self._text(session, views[current.id]),
            open=None if draft is None else await self._text(session, views[draft.id]),
            versions=[views[version.id] for version in versions],
        )

    @staticmethod
    async def _text(session: AsyncSession, view: VersionView) -> Text:
        body = await session.scalar(select(KnowledgeVersion.body).where(KnowledgeVersion.id == view.id))
        return Text(view, body or "")

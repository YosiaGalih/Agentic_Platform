"""The Knowledge Base (docs/phase-9/DESIGN.md section 6): documents in versions, approved before they count.

Reading needs ``knowledge.read`` and shows what is approved. Drafts are for who may write or approve there.
Every step on a draft names the ``revision`` that was read (409 ``VERSION_CONFLICT``); no two texts of a
document have the same one. Approving, sending back
and taking out of use need ``knowledge.approve``; approving takes a fresh MFA and somebody else than the
author. The text is plain text: ``# `` starts a section, ``- `` a list item, and nothing in it is ever
rendered as HTML."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query
from pydantic import BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.publications import user_ref
from app.api.v1.schemas import RequestModel, UserRef
from app.domains.knowledge.documents import DocumentView, DraftInput, Text
from app.domains.knowledge.search import excerpt_of, typed_words
from app.domains.knowledge.text import BODY_MAX, SOURCE_MAX, TITLE_MAX
from app.domains.knowledge.versions import DocumentKind, Standing, VersionView
from app.domains.kopi.text import REASON_MAX

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

QUESTION_MAX = 100

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]
Revision = Annotated[int, Field(ge=1, description="Of the draft the person read.")]


# ---------------------------------------------------------------------- requests
class KnowledgeText(RequestModel):
    title: Annotated[str, Field(min_length=1, max_length=2 * TITLE_MAX)]
    body: Annotated[str, Field(min_length=1, max_length=2 * BODY_MAX)]
    source: Annotated[str, Field(max_length=2 * SOURCE_MAX)] | None = Field(
        default=None, description="Where it comes from, in words. Never opened."
    )
    effective_from: date = Field(description="The day in WIB it starts to count, once approved.")

    def draft(self) -> DraftInput:
        return DraftInput(self.title, self.body, self.source, self.effective_from)


class KnowledgeCreate(KnowledgeText):
    business_unit_id: uuid.UUID | None = Field(description="Null for every unit.")
    kind: DocumentKind


class KnowledgeSave(KnowledgeText):
    revision: Annotated[
        int,
        Field(
            ge=1,
            description="The newest of the versions the person read. Without a draft a new version begins.",
        ),
    ]


class KnowledgeStep(RequestModel):
    revision: Revision


class KnowledgeReturn(KnowledgeStep):
    reason: Annotated[str, Field(min_length=1, max_length=2 * REASON_MAX)]


class KnowledgeRetire(RequestModel):
    reason: Annotated[str, Field(min_length=1, max_length=2 * REASON_MAX)]


# ---------------------------------------------------------------------- answers
class KnowledgeSignedOut(BaseModel):
    by: UserRef
    at: datetime


class KnowledgeReasonedOut(KnowledgeSignedOut):
    reason: str


class KnowledgeDecidedOut(KnowledgeSignedOut):
    own_request: bool = Field(description="The Owner approved their own text.")


class KnowledgeVersionOut(BaseModel):
    id: uuid.UUID
    number: int
    standing: Standing
    title: str
    source: str | None
    effective_from: date
    revision: int
    written: KnowledgeSignedOut = Field(description="The last time somebody wrote in it.")
    writers: list[UserRef] = Field(description="Everybody who wrote in it: none of them approves it.")
    submitted: KnowledgeSignedOut | None
    returned: KnowledgeReasonedOut | None
    decided: KnowledgeDecidedOut | None


class KnowledgeTextOut(KnowledgeVersionOut):
    body: str


class KnowledgeDocumentOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID | None
    kind: DocumentKind
    created: KnowledgeSignedOut
    retired: KnowledgeReasonedOut | None
    current: KnowledgeTextOut | None = Field(
        description="The version in force, else the next to come, else the last of a document out of use."
    )
    open: KnowledgeTextOut | None = Field(description="The draft; null for who only reads.")
    versions: list[KnowledgeVersionOut] = Field(description="The newest first, without their text.")


class KnowledgeRowOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID | None
    kind: DocumentKind
    title: str
    standing: Standing
    effective_from: date
    open: Standing | None = Field(description="DRAFT or WAITING; null for who only reads.")


class KnowledgeListOut(BaseModel):
    items: list[KnowledgeRowOut]
    truncated: bool


class KnowledgeFoundOut(BaseModel):
    document_id: uuid.UUID
    business_unit_id: uuid.UUID | None
    kind: DocumentKind
    title: str
    heading: str = Field(description="Of the part that was found; empty before the first heading.")
    excerpt: str = Field(description="Plain text of that part.")


class KnowledgeSearchOut(BaseModel):
    items: list[KnowledgeFoundOut]


def _version(view: VersionView) -> KnowledgeVersionOut:
    submitted, returned, decided = view.submitted, view.returned, view.decided
    return KnowledgeVersionOut(
        id=view.id,
        number=view.number,
        standing=view.standing,
        title=view.title,
        source=view.source,
        effective_from=view.effective_from,
        revision=view.revision,
        written=KnowledgeSignedOut(by=user_ref(view.written.by), at=view.written.at),
        writers=[user_ref(writer) for writer in view.writers],
        submitted=submitted and KnowledgeSignedOut(by=user_ref(submitted.by), at=submitted.at),
        returned=returned
        and KnowledgeReasonedOut(by=user_ref(returned.by), at=returned.at, reason=returned.reason),
        decided=decided
        and KnowledgeDecidedOut(by=user_ref(decided.by), at=decided.at, own_request=decided.own_request),
    )


def _text(text: Text) -> KnowledgeTextOut:
    return KnowledgeTextOut(**_version(text.version).model_dump(), body=text.body)


def document_out(view: DocumentView) -> KnowledgeDocumentOut:
    retired = view.retired
    return KnowledgeDocumentOut(
        id=view.id,
        business_unit_id=view.business_unit_id,
        kind=DocumentKind(view.kind),
        created=KnowledgeSignedOut(by=user_ref(view.created.by), at=view.created.at),
        retired=retired
        and KnowledgeReasonedOut(by=user_ref(retired.by), at=retired.at, reason=retired.reason),
        current=view.current and _text(view.current),
        open=view.open and _text(view.open),
        versions=[_version(version) for version in view.versions],
    )


# ---------------------------------------------------------------------- routes
@router.get("/documents", response_model=KnowledgeListOut)
async def list_documents(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: Annotated[uuid.UUID | None, Query()] = None,
    company: Annotated[bool, Query(description="Only documents for every unit.")] = False,
    kind: Annotated[DocumentKind | None, Query()] = None,
    state: Annotated[
        Literal["IN_FORCE", "UPCOMING", "WAITING", "DRAFT", "RETIRED", "DISCARDED"], Query()
    ] = "IN_FORCE",
) -> KnowledgeListOut:
    """By title. WAITING and DRAFT are the documents with such a draft, also when one version is in force;
    DISCARDED those with nothing left but drafts that were put away."""
    found = await services.knowledge.list_documents(
        uow,
        principal,
        business_unit_id=business_unit_id,
        company=company,
        kind=kind,
        state=Standing(state),
    )
    return KnowledgeListOut(
        items=[
            KnowledgeRowOut(
                id=row.id,
                business_unit_id=row.business_unit_id,
                kind=DocumentKind(row.kind),
                title=row.title,
                standing=row.standing,
                effective_from=row.effective_from,
                open=row.open,
            )
            for row in found.items
        ],
        truncated=found.truncated,
    )


@router.get("/search", response_model=KnowledgeSearchOut)
async def search_documents(
    q: Annotated[str, Query(min_length=2, max_length=QUESTION_MAX)],
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: Annotated[uuid.UUID | None, Query()] = None,
    company: Annotated[bool, Query(description="Only documents for every unit.")] = False,
) -> KnowledgeSearchOut:
    """The documents in force that have the most of these words, the best part of each."""
    found = await services.knowledge_search.find(
        uow, principal, q, business_unit_id=business_unit_id, company=company
    )
    return KnowledgeSearchOut(
        items=[
            KnowledgeFoundOut(
                document_id=row.document_id,
                business_unit_id=row.business_unit_id,
                kind=DocumentKind(row.kind),
                title=row.title,
                heading=row.heading,
                excerpt=excerpt_of(row.text, typed_words(q)),
            )
            for row in found
        ]
    )


@router.post("/documents", response_model=KnowledgeDocumentOut, status_code=201)
async def create_document(
    body: KnowledgeCreate,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> KnowledgeDocumentOut:
    """The same request with the same ``Idempotency-Key`` gives back the document it made (409
    ``IDEMPOTENCY_KEY_REUSED`` for another text, kind or unit)."""
    view = await services.knowledge.create(
        uow,
        principal,
        business_unit_id=body.business_unit_id,
        kind=body.kind,
        draft=body.draft(),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return document_out(view)


@router.get("/documents/{document_id}", response_model=KnowledgeDocumentOut)
async def read_document(
    document_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KnowledgeDocumentOut:
    return document_out(await services.knowledge.get(uow, principal, document_id))


@router.get("/documents/{document_id}/versions/{version_id}", response_model=KnowledgeTextOut)
async def read_version(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> KnowledgeTextOut:
    """One version with its text, also one that was replaced."""
    return _text(await services.knowledge.version(uow, principal, document_id, version_id))


@router.put("/documents/{document_id}/draft", response_model=KnowledgeDocumentOut)
async def save_draft(
    document_id: uuid.UUID, body: KnowledgeSave, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KnowledgeDocumentOut:
    """While it waits it does not change (409 ``INVALID_KNOWLEDGE_TRANSITION``): take it back first."""
    view = await services.knowledge.save_draft(
        uow, principal, document_id, revision=body.revision, draft=body.draft()
    )
    await uow.commit()
    return document_out(view)


@router.post("/documents/{document_id}/draft/submit", response_model=KnowledgeDocumentOut)
async def submit_draft(
    document_id: uuid.UUID, body: KnowledgeStep, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KnowledgeDocumentOut:
    view = await services.knowledge.submit(uow, principal, document_id, revision=body.revision)
    await uow.commit()
    return document_out(view)


@router.post("/documents/{document_id}/draft/withdraw", response_model=KnowledgeDocumentOut)
async def withdraw_draft(
    document_id: uuid.UUID, body: KnowledgeStep, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KnowledgeDocumentOut:
    """Takes it back from waiting, to change it."""
    view = await services.knowledge.withdraw(uow, principal, document_id, revision=body.revision)
    await uow.commit()
    return document_out(view)


@router.post("/documents/{document_id}/draft/discard", response_model=KnowledgeDocumentOut)
async def discard_draft(
    document_id: uuid.UUID, body: KnowledgeStep, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KnowledgeDocumentOut:
    """Puts the draft away. It stays in the history of who may write here."""
    view = await services.knowledge.discard(uow, principal, document_id, revision=body.revision)
    await uow.commit()
    return document_out(view)


@router.post("/documents/{document_id}/draft/approve", response_model=KnowledgeDocumentOut)
async def approve_draft(
    document_id: uuid.UUID, body: KnowledgeStep, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KnowledgeDocumentOut:
    """409 ``SELF_APPROVAL`` for its author and who sent it in, except the Owner; 401 ``STEP_UP_REQUIRED``."""
    view = await services.knowledge.approve(uow, principal, document_id, revision=body.revision)
    await uow.commit()
    return document_out(view)


@router.post("/documents/{document_id}/draft/return", response_model=KnowledgeDocumentOut)
async def return_draft(
    document_id: uuid.UUID, body: KnowledgeReturn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KnowledgeDocumentOut:
    """Back to its author with a reason. 401 ``STEP_UP_REQUIRED``."""
    view = await services.knowledge.return_draft(
        uow, principal, document_id, revision=body.revision, reason=body.reason
    )
    await uow.commit()
    return document_out(view)


@router.post("/documents/{document_id}/retire", response_model=KnowledgeDocumentOut)
async def retire_document(
    document_id: uuid.UUID, body: KnowledgeRetire, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KnowledgeDocumentOut:
    """Out of use for good. 409 ``DOCUMENT_HAS_DRAFT`` while it has a draft; 401 ``STEP_UP_REQUIRED``."""
    view = await services.knowledge.retire(uow, principal, document_id, reason=body.reason)
    await uow.commit()
    return document_out(view)

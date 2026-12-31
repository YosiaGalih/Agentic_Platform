"""Publishing a video on Facebook or TikTok by hand (docs/phase-7/DESIGN.md sections 5.8 and 11). Nothing here
contacts a platform: a person uploads the approved file and records its address."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Query, Response
from pydantic import BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import RequestModel, SignedUrlOut, UserRef
from app.domains.assets.media_urls import UrlPurpose
from app.domains.publishing.platforms import SocialPlatform
from app.domains.publishing.publications import NewPublication
from app.domains.publishing.status import PublicationStatus, Visibility
from app.domains.publishing.text import post_text
from app.domains.publishing.views import Person, PublicationDetail, PublicationView

router = APIRouter(prefix="/publications", tags=["publications"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]
PlatformName = Literal["facebook", "tiktok"]
StatusName = Literal["WAITING", "APPROVED", "DECLINED", "WITHDRAWN", "PUBLISHED", "REMOVED"]
VisibilityName = Literal["PUBLIC", "PRIVATE"]


# ---------------------------------------------------------------------- bodies
class PublicationCreate(RequestModel):
    asset_id: uuid.UUID
    asset_version_id: uuid.UUID = Field(description="The file the person watched.")
    platform: PlatformName
    account_name: Annotated[str, Field(max_length=400, description="Where it goes, at most 100 characters.")]
    caption: Annotated[
        str,
        Field(max_length=10_000, description="With the hashtags at most 2200 characters; an emoji is two."),
    ]
    hashtags: Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=100)] = Field(
        default_factory=list, description="At most ten, with or without the sign."
    )
    visibility: VisibilityName = "PUBLIC"


class PublicationApprove(RequestModel):
    payload_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] = Field(
        description="Of the publication as the approver read it."
    )


class PublicationDecline(RequestModel):
    reason: Annotated[str, Field(max_length=2_000, description="At most 500 characters.")]


class PublicationWithdraw(RequestModel):
    reason: Annotated[str, Field(max_length=2_000)] | None = None


class PublicationRecord(RequestModel):
    outcome: Literal["PUBLISHED", "CORRECTED", "REMOVED"]
    post_url: Annotated[str, Field(max_length=2_000)] | None = Field(
        default=None,
        description="With PUBLISHED and CORRECTED: the https address of the post. It is never opened here.",
    )
    note: Annotated[str, Field(max_length=2_000)] | None = Field(
        default=None, description="With REMOVED: why, at most 500 characters."
    )


class PublicationFileRequest(RequestModel):
    purpose: Literal["PLAY", "DOWNLOAD"]


# ---------------------------------------------------------------------- answers
class PublicationTransitionOut(BaseModel):
    from_status: str | None
    to_status: str
    by: UserRef
    note: str | None
    post_url: str | None = Field(description="The address as it was recorded in this step.")
    at: datetime


class PublicationOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    asset_id: uuid.UUID
    asset_version_id: uuid.UUID
    asset_title: str
    platform: PlatformName
    account_name: str
    caption: str
    hashtags: list[str]
    post_text: str = Field(description="Caption and hashtags as they are pasted.")
    visibility: VisibilityName
    ai_label: bool = Field(description="The platform's AI label has to be switched on.")
    status: StatusName
    payload_hash: str
    requested_by: UserRef
    approved_by: UserRef | None
    approved_at: datetime | None
    published_at: datetime | None
    post_url: str | None
    blocks: list[str] = Field(description="Why it may not be published now.")
    needs_takedown: bool = Field(description="It is online although it may not be.")
    created_at: datetime
    updated_at: datetime
    version: int


class PublicationDetailOut(PublicationOut):
    published_before: bool = Field(description="This file already went to this account.")
    transitions: list[PublicationTransitionOut]


class PublicationPageOut(BaseModel):
    items: list[PublicationOut]
    next_cursor: str | None


class PublishedOut(BaseModel):
    platform: PlatformName
    account_name: str
    published_at: datetime
    post_url: str


class PublicationCheckOut(BaseModel):
    asset_version_id: uuid.UUID | None
    ai_label: bool
    blocks: list[str]
    caption_version_id: uuid.UUID | None = Field(
        description="The version of an automatic video whose script a caption can be drafted from."
    )
    published: list[PublishedOut] = Field(description="Where this asset is online now.")


class PublicationFileOut(SignedUrlOut):
    filename: str


def _user(person: Person) -> UserRef:
    return UserRef(id=person.id, display_name=person.display_name)


def _fields(view: PublicationView) -> dict[str, Any]:
    p = view.publication
    return {
        "id": p.id,
        "business_unit_id": p.business_unit_id,
        "asset_id": p.asset_id,
        "asset_version_id": p.asset_version_id,
        "asset_title": view.asset_title,
        "platform": p.platform_key,
        "account_name": p.account_name,
        "caption": p.caption,
        "hashtags": list(p.hashtags),
        "post_text": post_text(p.caption, p.hashtags),
        "visibility": p.visibility,
        "ai_label": p.ai_label,
        "status": p.status,
        "payload_hash": p.payload_hash,
        "requested_by": _user(view.requested_by),
        "approved_by": None if view.approved_by is None else _user(view.approved_by),
        "approved_at": p.approved_at,
        "published_at": p.published_at,
        "post_url": p.post_url,
        "blocks": [block.value for block in view.blocks],
        "needs_takedown": view.needs_takedown,
        "created_at": p.created_at,
        "updated_at": p.updated_at,
        "version": p.version,
    }


def _detail(detail: PublicationDetail) -> PublicationDetailOut:
    return PublicationDetailOut(
        **_fields(detail.view),
        published_before=detail.published_before,
        transitions=[
            PublicationTransitionOut(
                from_status=step.from_status,
                to_status=step.to_status,
                by=_user(step.by),
                note=step.note,
                post_url=step.post_url,
                at=step.at,
            )
            for step in detail.transitions
        ],
    )


# ---------------------------------------------------------------------- routes
@router.get("", response_model=PublicationPageOut)
async def list_publications(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: StatusName | None = None,
    asset_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> PublicationPageOut:
    """The last change first (``stock.read``)."""
    page = await services.publications.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        status=None if status is None else PublicationStatus(status),
        asset_id=asset_id,
        limit=limit,
        cursor=cursor,
    )
    await uow.commit()
    return PublicationPageOut(
        items=[PublicationOut(**_fields(view)) for view in page.items], next_cursor=page.next_cursor
    )


@router.get("/check", response_model=PublicationCheckOut)
async def check_publication(
    asset_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PublicationCheckOut:
    """What stands in the way of publishing this video (``stock.edit``)."""
    found = await services.publications.check(uow, principal, asset_id)
    await uow.commit()
    return PublicationCheckOut(
        asset_version_id=found.asset_version_id,
        ai_label=found.ai_label,
        blocks=[block.value for block in found.blocks],
        caption_version_id=found.caption_version_id,
        published=[PublishedOut.model_validate(row, from_attributes=True) for row in found.published],
    )


@router.post("", response_model=PublicationDetailOut, status_code=201)
async def request_publication(
    body: PublicationCreate,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> PublicationDetailOut:
    """Ask for approval (``stock.edit``). 409: ``PUBLISHING_BLOCKED`` with the reasons, ``FILE_CHANGED``,
    ``PUBLICATION_OPEN_EXISTS``, ``NOT_A_STOCK_UNIT``."""
    detail = await services.publications.request(
        uow,
        principal,
        NewPublication(
            asset_id=body.asset_id,
            asset_version_id=body.asset_version_id,
            platform=SocialPlatform(body.platform),
            account_name=body.account_name,
            caption=body.caption,
            hashtags=tuple(body.hashtags),
            visibility=Visibility(body.visibility),
        ),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    if detail.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return _detail(detail)


@router.get("/{publication_id}", response_model=PublicationDetailOut)
async def get_publication(
    publication_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PublicationDetailOut:
    detail = await services.publications.get(uow, principal, publication_id)
    await uow.commit()
    return _detail(detail)


@router.post("/{publication_id}/approve", response_model=PublicationDetailOut)
async def approve_publication(
    publication_id: uuid.UUID,
    body: PublicationApprove,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> PublicationDetailOut:
    """Approve exactly this file, text and account (``social.publications.approve``, second factor; not the
    requester, except the Owner). 409: ``PAYLOAD_CHANGED``, ``PUBLISHING_BLOCKED``, ``FACTS_CHANGED``,
    ``SELF_APPROVAL``."""
    detail = await services.publications.approve(
        uow, principal, publication_id, payload_hash=body.payload_hash
    )
    await uow.commit()
    return _detail(detail)


@router.post("/{publication_id}/decline", response_model=PublicationDetailOut)
async def decline_publication(
    publication_id: uuid.UUID,
    body: PublicationDecline,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> PublicationDetailOut:
    detail = await services.publications.decline(uow, principal, publication_id, reason=body.reason)
    await uow.commit()
    return _detail(detail)


@router.post("/{publication_id}/withdraw", response_model=PublicationDetailOut)
async def withdraw_publication(
    publication_id: uuid.UUID,
    body: PublicationWithdraw,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> PublicationDetailOut:
    """Before it is online (``stock.edit``)."""
    detail = await services.publications.withdraw(uow, principal, publication_id, reason=body.reason)
    await uow.commit()
    return _detail(detail)


@router.post("/{publication_id}/record", response_model=PublicationDetailOut)
async def record_publication(
    publication_id: uuid.UUID,
    body: PublicationRecord,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> PublicationDetailOut:
    """Where a person put it, that this address was wrong, or that they took it down (``stock.edit``). Sending
    the same again changes nothing. 409 ``POST_URL_TAKEN``."""
    if body.outcome == "REMOVED":
        detail = await services.publications.removed(uow, principal, publication_id, note=body.note)
    else:
        detail = await services.publications.published(
            uow,
            principal,
            publication_id,
            post_url=body.post_url or "",
            corrected=body.outcome == "CORRECTED",
        )
    await uow.commit()
    return _detail(detail)


@router.post("/{publication_id}/file-url", response_model=PublicationFileOut)
async def publication_file_url(
    publication_id: uuid.UUID,
    body: PublicationFileRequest,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> PublicationFileOut:
    """A 5-minute signed URL of exactly this file: to watch (``stock.read``), or to save once it is approved
    (``stock.edit``). It counts against the hourly quota. 409 ``NOT_APPROVED``, ``PUBLISHING_BLOCKED``."""
    issued = await services.publications.file_url(uow, principal, publication_id, UrlPurpose(body.purpose))
    await uow.commit()
    return PublicationFileOut(
        url=issued.signed.url,
        expires_at=issued.signed.expires_at,
        expires_in_seconds=issued.signed.expires_in_seconds,
        filename=issued.filename,
    )

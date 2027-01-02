"""The content calendar (docs/phase-8/DESIGN.md sections 4 and 9). Reading needs ``marketing.read`` in KOPI
BUKA TUTUP or ``stock.read`` in Stock Video, writing ``marketing.edit`` or ``stock.edit``. Nothing here goes
online by itself: a post is sent for approval, and a person uploads it (``publications``)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Query, Response
from pydantic import AwareDatetime, BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.publications import (
    CLAIMS_TEXT,
    ClaimOut,
    OutFileOut,
    PlatformName,
    PublicationDetailOut,
    claims_out,
    detail_out,
    file_out,
    user_ref,
)
from app.api.v1.schemas import RequestModel, UserRef
from app.domains.clients.pricing import rupiah_text
from app.domains.marketing.calendar import PostList, PostRow, PostState
from app.domains.marketing.fields import FILES_MAX, NOTE_MAX, TITLE_MAX
from app.domains.marketing.posts import NewCopy
from app.domains.marketing.readings import NUMBER_MAX, NUMBERS
from app.domains.marketing.views import PostDetail
from app.domains.publishing.platforms import SocialPlatform
from app.domains.publishing.post_requests import PostRequest
from app.domains.publishing.text import ACCOUNT_MAX, CAPTION_MAX, post_text

router = APIRouter(prefix="/marketing", tags=["marketing"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]
Version = Annotated[int, Field(ge=1, description="The post as the person read it.")]
Title = Annotated[str, Field(min_length=1, max_length=2 * TITLE_MAX)]
Note = Annotated[str, Field(max_length=2 * NOTE_MAX)]
Account = Annotated[str, Field(max_length=2 * ACCOUNT_MAX)]
Caption = Annotated[str, Field(max_length=2 * CAPTION_MAX)]
Hashtags = Annotated[list[Annotated[str, Field(max_length=100)]], Field(max_length=30)]
Count = Annotated[int, Field(strict=True, ge=0, le=NUMBER_MAX)]
Files = Annotated[
    list[uuid.UUID],
    Field(max_length=FILES_MAX, description="One video or 1 to 10 photos of the library, in this order."),
]


class PostCreate(RequestModel):
    business_unit_id: uuid.UUID
    status: Literal["IDEA", "DRAFT"] = "DRAFT"
    title: Title
    note: Note | None = None
    platform: PlatformName | None = None
    account_name: Account | None = None
    planned_at: AwareDatetime | None = Field(
        default=None, description="A reminder: nothing starts by itself."
    )
    product_id: uuid.UUID | None = None
    campaign_id: uuid.UUID | None = None
    caption: Caption = Field(default="", description="A price is written as ``{{harga:CODE}}``.")
    hashtags: Hashtags = Field(default_factory=list)
    visibility: Literal["PUBLIC", "PRIVATE"] = "PUBLIC"
    asset_ids: Files = Field(default_factory=list)


class PostUpdate(RequestModel):
    """Only the fields that are sent change."""

    expected_version: Version
    status: Literal["IDEA", "DRAFT"] | None = None
    title: Title | None = None
    note: Note | None = None
    platform: PlatformName | None = None
    account_name: Account | None = None
    planned_at: AwareDatetime | None = None
    product_id: uuid.UUID | None = None
    campaign_id: uuid.UUID | None = None
    caption: Caption | None = None
    hashtags: Hashtags | None = None
    visibility: Literal["PUBLIC", "PRIVATE"] | None = None
    asset_ids: Files | None = None


class PostMove(RequestModel):
    expected_version: Version


class PostCopy(RequestModel):
    platform: PlatformName
    account_name: Account | None = None


class PostSend(RequestModel):
    expected_version: Version
    people_confirmed: bool = Field(
        description="No face or data of a customer is in it without their consent. Required."
    )


class PostRowOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    state: PostState = Field(description="Read from its publication; a declined one is a draft again.")
    missed: bool = Field(description="It should be online by now and is not.")
    title: str
    idea: str | None = Field(
        description="The note of an idea, which is what it is chosen by; null for others."
    )
    platform: PlatformName | None
    account_name: str | None
    planned_at: datetime | None
    file_count: int
    kind: Literal["VIDEO", "PHOTO"] | None
    publication_id: uuid.UUID | None
    post_url: str | None
    blocked: bool = Field(description="It was sent, and may not go online as it is.")
    needs_takedown: bool = Field(description="It is online although it may not be.")
    updated_at: datetime
    version: int


class PostPageOut(BaseModel):
    items: list[PostRowOut]
    next_cursor: str | None


class CalendarOut(BaseModel):
    items: list[PostRowOut]
    truncated: bool = Field(description="There are more than are shown.")
    missed: int = Field(description="All that should be online and are not, not only of these days.")
    undated: int


class PostFileOut(OutFileOut):
    copy_status: Literal["QUEUED", "READY", "FAILED"] | None = Field(
        description="The copy that goes out. None: nobody asked for one yet. Choosing the file again does."
    )
    copy_error: str | None = Field(description="Why it failed: a code of docs/runbooks/MEDIA_OPERATIONS.md.")
    outdated: bool = Field(description="The library has a newer file: choose it again.")


class ProductOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str


class CampaignNameOut(BaseModel):
    id: uuid.UUID
    name: str


class NumbersOut(BaseModel):
    """As the platform showed them; null is unknown, not zero."""

    views: int | None
    likes: int | None
    comments: int | None
    shares: int | None
    clicks: int | None


class ReadingOut(NumbersOut):
    read_on: date
    recorded_by: UserRef
    recorded_at: datetime


class ReadingCreate(RequestModel):
    read_on: date = Field(description="The day in WIB on which the numbers were read on the platform.")
    views: Count | None = None
    likes: Count | None = None
    comments: Count | None = None
    shares: Count | None = None
    clicks: Count | None = None


class NamedPriceOut(BaseModel):
    code: str
    amount: str | None = Field(
        description="Rupiah in the price list now, or in the text that was sent; null when there is none."
    )


class PostPublicationOut(BaseModel):
    id: uuid.UUID
    status: Literal["WAITING", "APPROVED", "DECLINED", "WITHDRAWN", "PUBLISHED", "REMOVED"]
    requested_by: UserRef
    requested_at: datetime
    published_at: datetime | None
    post_url: str | None
    blocked: bool = Field(description="It waits or was approved, and may not go online as it is.")
    needs_takedown: bool
    note: str | None = Field(description="What was written with its last move.")


class PostOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    state: PostState
    missed: bool
    title: str
    note: str | None
    platform: PlatformName | None
    account_name: str | None
    planned_at: datetime | None
    product: ProductOut | None
    campaign: CampaignNameOut | None
    caption: str = Field(description="As it was written, with its placeholders.")
    hashtags: list[str]
    visibility: Literal["PUBLIC", "PRIVATE"]
    text: str | None = Field(
        description="As it would go online now, with the prices of today; once it was sent, as it was sent."
    )
    text_problem: str | None = Field(description="Why it cannot go online as it is.")
    prices: list[NamedPriceOut]
    files: list[PostFileOut]
    copied_from_id: uuid.UUID | None
    written_by_ai: bool = Field(description="An agent drafted it, for the person who asked for the run.")
    agent_run_id: uuid.UUID | None
    claims: list[ClaimOut] = Field(description=CLAIMS_TEXT)
    publications: list[PostPublicationOut] = Field(description="Every time it was sent, the newest first.")
    metrics: list[ReadingOut] = Field(description="How it did, the newest reading first; that one counts.")
    created_by: UserRef
    updated_by: UserRef
    created_at: datetime
    updated_at: datetime
    version: int


def row_out(row: PostRow) -> PostRowOut:
    post = row.post
    return PostRowOut.model_validate(
        {
            "id": post.id,
            "business_unit_id": post.business_unit_id,
            "state": row.state,
            "missed": row.missed,
            "title": post.title,
            "idea": post.note or None if row.state is PostState.IDEA else None,
            "platform": post.platform_key,
            "account_name": post.account_name,
            "planned_at": post.planned_at,
            "file_count": row.file_count,
            "kind": row.kind,
            "publication_id": row.publication_id,
            "post_url": row.post_url,
            "blocked": row.blocked,
            "needs_takedown": row.needs_takedown,
            "updated_at": post.updated_at,
            "version": post.version,
        }
    )


def _post(detail: PostDetail) -> PostOut:
    post = detail.post
    fields: dict[str, Any] = {
        name: getattr(post, name)
        for name in (
            "id",
            "business_unit_id",
            "title",
            "note",
            "account_name",
            "planned_at",
            "caption",
            "hashtags",
            "visibility",
            "copied_from_id",
            "created_at",
            "updated_at",
            "version",
        )
    }
    product = detail.product
    return PostOut.model_validate(
        fields
        | {
            "state": detail.state,
            "missed": detail.missed,
            "platform": post.platform_key,
            "written_by_ai": post.created_by_run_id is not None,
            "agent_run_id": post.created_by_run_id,
            "claims": claims_out(detail.text or post_text(post.caption, post.hashtags)),
            "campaign": None
            if detail.campaign is None
            else CampaignNameOut(id=detail.campaign.id, name=detail.campaign.name),
            "metrics": [
                ReadingOut.model_validate(
                    {
                        **reading.numbers,
                        "read_on": reading.read_on,
                        "recorded_by": user_ref(reading.recorded_by),
                        "recorded_at": reading.recorded_at,
                    }
                )
                for reading in detail.readings
            ],
            "product": None
            if product is None
            else ProductOut(id=product.id, code=product.code, name=product.name),
            "text": detail.text,
            "text_problem": detail.text_problem,
            "prices": [
                NamedPriceOut(code=code, amount=None if amount is None else rupiah_text(amount))
                for code, amount in detail.prices.items()
            ],
            "files": [
                PostFileOut.model_validate(
                    file_out(file.file).model_dump()
                    | {
                        "copy_status": file.copy_status,
                        "copy_error": file.copy_error,
                        "outdated": file.outdated,
                    }
                )
                for file in detail.files
            ],
            "publications": [
                PostPublicationOut.model_validate(
                    {
                        "id": sent.view.publication.id,
                        "status": sent.view.publication.status,
                        "requested_by": user_ref(sent.view.requested_by),
                        "requested_at": sent.view.publication.created_at,
                        "published_at": sent.view.publication.published_at,
                        "post_url": sent.view.publication.post_url,
                        "blocked": sent.view.blocked,
                        "needs_takedown": sent.view.needs_takedown,
                        "note": sent.note,
                    }
                )
                for sent in detail.publications
            ],
            "created_by": user_ref(detail.created_by),
            "updated_by": user_ref(detail.updated_by),
        }
    )


@router.get("/calendar", response_model=CalendarOut)
async def read_calendar(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    first: Annotated[date, Query(alias="from", description="A day in WIB.")],
    last: Annotated[date, Query(alias="to", description="Included; at most 42 days in all.")],
    business_unit_id: uuid.UUID | None = None,
) -> CalendarOut:
    """What is planned in these days, earliest first."""
    week = await services.posts.week(
        uow, principal, business_unit_id=business_unit_id, first=first, last=last
    )
    return CalendarOut(
        items=[row_out(row) for row in week.items],
        truncated=week.truncated,
        missed=week.missed,
        undated=week.undated,
    )


@router.get("/posts", response_model=PostPageOut)
async def list_posts(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    view: PostList = PostList.OPEN,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: str | None = None,
) -> PostPageOut:
    """The last change first; the missed ones the longest forgotten first."""
    page = await services.posts.list(
        uow, principal, business_unit_id=business_unit_id, which=view, limit=limit, cursor=cursor
    )
    return PostPageOut(items=[row_out(row) for row in page.items], next_cursor=page.next_cursor)


@router.post("/posts", response_model=PostOut, status_code=201)
async def create_post(
    body: PostCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PostOut:
    """An idea or a draft."""
    fields = body.model_dump(exclude={"business_unit_id"})
    detail = await services.posts.create(uow, principal, body.business_unit_id, fields)
    await uow.commit()
    return _post(detail)


@router.get("/posts/{post_id}", response_model=PostOut)
async def get_post(
    post_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PostOut:
    return _post(await services.posts.get(uow, principal, post_id))


@router.patch("/posts/{post_id}", response_model=PostOut)
async def update_post(
    post_id: uuid.UUID, body: PostUpdate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PostOut:
    """409 ``POST_IS_FROZEN`` once it was sent: then only the planned time may move, until it is online, and
    the campaign it is counted with, always."""
    detail = await services.posts.update(
        uow,
        principal,
        post_id,
        expected_version=body.expected_version,
        changes={name: getattr(body, name) for name in body.model_fields_set - {"expected_version"}},
    )
    await uow.commit()
    return _post(detail)


@router.post("/posts/{post_id}/copy", response_model=PostOut, status_code=201)
async def copy_post(
    post_id: uuid.UUID, body: PostCopy, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PostOut:
    """The same post for another platform or account, as a draft of its own."""
    detail = await services.posts.copy(
        uow, principal, post_id, NewCopy(SocialPlatform(body.platform), body.account_name)
    )
    await uow.commit()
    return _post(detail)


@router.post("/posts/{post_id}/discard", response_model=PostOut)
async def discard_post(
    post_id: uuid.UUID, body: PostMove, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PostOut:
    """Put away, never deleted."""
    detail = await services.posts.discard(uow, principal, post_id, expected_version=body.expected_version)
    await uow.commit()
    return _post(detail)


@router.post("/posts/{post_id}/restore", response_model=PostOut)
async def restore_post(
    post_id: uuid.UUID, body: PostMove, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PostOut:
    detail = await services.posts.restore(uow, principal, post_id, expected_version=body.expected_version)
    await uow.commit()
    return _post(detail)


@router.post("/posts/{post_id}/metrics", response_model=PostOut, status_code=201)
async def record_metrics(
    post_id: uuid.UUID, body: ReadingCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PostOut:
    """How a post that went online did, as somebody read it there. Readings are added, never changed. 409
    ``POST_NOT_ONLINE``."""
    detail = await services.post_metrics.record(
        uow, principal, post_id, read_on=body.read_on, numbers=body.model_dump(include=set(NUMBERS))
    )
    await uow.commit()
    return _post(detail)


@router.post("/posts/{post_id}/request", response_model=PublicationDetailOut, status_code=201)
async def request_post(
    post_id: uuid.UUID,
    body: PostSend,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> PublicationDetailOut:
    """Send a draft for approval. The prices are filled in from the price list. 409: ``PUBLISHING_BLOCKED``
    with the reasons, ``FILE_CHANGED``, ``POST_ALREADY_REQUESTED``, ``POST_DISCARDED``, ``POST_IS_AN_IDEA``,
    ``VERSION_CONFLICT``."""
    detail = await services.post_requests.request(
        uow,
        principal,
        PostRequest(post_id, body.expected_version, body.people_confirmed),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    if detail.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return detail_out(detail)

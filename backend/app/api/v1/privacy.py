"""Requests of people about their own data (docs/phase-10/DESIGN.md section 4). Every route needs
``privacy.manage`` for the whole company, which only the Owner has; erasing needs step-up as well."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from fastapi import Response as RawResponse
from pydantic import AwareDatetime, BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.publications import user_ref
from app.api.v1.schemas import RequestModel, UserRef
from app.domains.privacy.people import Counted, PersonKind, PersonView
from app.domains.privacy.requests import (
    Refusal,
    RequestDetail,
    RequestInput,
    RequestKind,
    RequestStatus,
    RequestView,
)

router = APIRouter(prefix="/privacy", tags=["privacy"])

_CSV: dict[int | str, dict[str, Any]] = {
    200: {"content": {"text/csv": {}}, "description": "What is kept about the person, as an attachment."}
}
Via = Literal["WHATSAPP", "TELEPON", "EMAIL", "DATANG", "LAINNYA", "RETENSI"]
_Version = Annotated[int, Field(ge=1, strict=True)]


class PersonOut(BaseModel):
    kind: PersonKind
    id: uuid.UUID
    business_unit_id: uuid.UUID
    name: str
    contact_name: str | None
    phone: str | None
    email: str | None
    archived: bool
    erased: bool


class PersonListOut(BaseModel):
    items: list[PersonOut]


class IdleCustomerOut(BaseModel):
    person: PersonOut
    last_order_on: date | None = Field(description="Null: they never ordered.")


class IdleCustomerListOut(BaseModel):
    items: list[IdleCustomerOut]


class CountedOut(BaseModel):
    code: str
    count: int


class PlaceOut(BaseModel):
    kind: Literal["PROJECT", "TASK"]
    id: uuid.UUID
    title: str


class PrivacyRequestOut(BaseModel):
    id: uuid.UUID
    kind: RequestKind
    person: PersonOut
    received_at: datetime
    received_via: Via
    due_at: datetime = Field(description="72 hours after it was received.")
    overdue: bool
    status: RequestStatus
    refusal: Refusal | None
    identity_checked_by: UserRef | None
    identity_checked_at: datetime | None
    copied_at: datetime | None
    closed_by: UserRef | None
    closed_at: datetime | None
    created_by: UserRef
    created_at: datetime
    version: int


class PrivacyRequestListOut(BaseModel):
    items: list[PrivacyRequestOut]


class PrivacyRequestDetailOut(PrivacyRequestOut):
    open_work: list[CountedOut] = Field(description="What has to be finished before an erasure.")
    remains: list[CountedOut] = Field(description="What an erasure leaves behind.")
    places: list[PlaceOut] = Field(description="Titles somebody typed, which may hold the name.")


class PrivacyRequestCreate(RequestModel):
    person_kind: PersonKind
    person_id: uuid.UUID
    kind: RequestKind
    received_at: AwareDatetime
    received_via: Via = Field(
        description="``RETENSI``: nobody asked; an erasure of a customer without an order for two years."
    )
    identity_checked: bool = Field(description="Somebody made sure that this person is asking.")


class RequestStep(RequestModel):
    expected_version: _Version


class RequestClose(RequestStep):
    refusal: Refusal | None = Field(default=None, description="Left out: the request was answered.")


def _person(view: PersonView) -> PersonOut:
    return PersonOut(
        kind=view.kind,
        id=view.id,
        business_unit_id=view.business_unit_id,
        name=view.name,
        contact_name=view.contact_name,
        phone=view.phone,
        email=view.email,
        archived=view.archived,
        erased=view.erased,
    )


def _counted(rows: Sequence[Counted]) -> list[CountedOut]:
    return [CountedOut(code=row.code, count=row.count) for row in rows]


def _request(view: RequestView) -> dict[str, Any]:
    return {
        "id": view.id,
        "kind": view.kind,
        "person": _person(view.person),
        "received_at": view.received_at,
        "received_via": view.received_via,
        "due_at": view.due_at,
        "overdue": view.overdue,
        "status": view.status,
        "refusal": view.refusal,
        "identity_checked_by": None
        if view.identity_checked_by is None
        else user_ref(view.identity_checked_by),
        "identity_checked_at": view.identity_checked_at,
        "copied_at": view.copied_at,
        "closed_by": None if view.closed_by is None else user_ref(view.closed_by),
        "closed_at": view.closed_at,
        "created_by": user_ref(view.created_by),
        "created_at": view.created_at,
        "version": view.version,
    }


def _detail(detail: RequestDetail) -> PrivacyRequestDetailOut:
    return PrivacyRequestDetailOut(
        **_request(detail.request),
        open_work=_counted(detail.open_work),
        remains=_counted(detail.remains),
        places=[
            PlaceOut.model_validate({"kind": place.kind, "id": place.id, "title": place.title})
            for place in detail.places
        ],
    )


@router.get("/people", response_model=PersonListOut)
async def find_people(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    q: Annotated[str, Query(max_length=200, description="Part of a name, number or email address.")],
) -> PersonListOut:
    """Customers of the coffee shop and clients, at most 20 of each; nobody who was erased."""
    return PersonListOut(items=[_person(view) for view in await services.privacy.people(uow, principal, q)])


@router.get("/idle-customers", response_model=IdleCustomerListOut)
async def list_idle_customers(
    principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> IdleCustomerListOut:
    """Customers of the coffee shop without an order for two years, at most 100: a suggestion, never more."""
    return IdleCustomerListOut(
        items=[
            IdleCustomerOut(person=_person(idle.person), last_order_on=idle.last_order_on)
            for idle in await services.privacy.idle(uow, principal)
        ]
    )


@router.get("/requests", response_model=PrivacyRequestListOut)
async def list_requests(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    closed: Annotated[
        bool, Query(description="The latest 200 closed ones instead of the open ones.")
    ] = False,
) -> PrivacyRequestListOut:
    views = await services.privacy.list(uow, principal, closed=closed)
    return PrivacyRequestListOut(items=[PrivacyRequestOut(**_request(view)) for view in views])


@router.get("/requests/{request_id}", response_model=PrivacyRequestDetailOut)
async def get_request(
    request_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PrivacyRequestDetailOut:
    return _detail(await services.privacy.get(uow, principal, request_id))


@router.post("/requests", status_code=201, response_model=PrivacyRequestDetailOut)
async def create_request(
    body: PrivacyRequestCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PrivacyRequestDetailOut:
    """Record what somebody asked. One open request of a kind for each person (409 ``REQUEST_OPEN``)."""
    detail = await services.privacy.create(uow, principal, RequestInput(**body.model_dump()))
    await uow.commit()
    return _detail(detail)


@router.post("/requests/{request_id}/identity", response_model=PrivacyRequestDetailOut)
async def confirm_identity(
    request_id: uuid.UUID, body: RequestStep, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PrivacyRequestDetailOut:
    """Record that the person who asks was recognised."""
    detail = await services.privacy.confirm_identity(
        uow, principal, request_id, expected_version=body.expected_version
    )
    await uow.commit()
    return _detail(detail)


@router.post("/requests/{request_id}/copy", response_class=RawResponse, responses=_CSV)
async def make_copy(
    request_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RawResponse:
    """The copy for the person, and the record that it was made. Its name holds no name."""
    made = await services.privacy.copy(uow, principal, request_id)
    await uow.commit()
    return RawResponse(
        content=made.content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{made.filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.post("/requests/{request_id}/close", response_model=PrivacyRequestDetailOut)
async def close_request(
    request_id: uuid.UUID, body: RequestClose, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PrivacyRequestDetailOut:
    """Answered, or refused with a reason from the list. An erasure is closed by erasing."""
    detail = await services.privacy.close(
        uow, principal, request_id, expected_version=body.expected_version, refusal=body.refusal
    )
    await uow.commit()
    return _detail(detail)


@router.post("/requests/{request_id}/erase", response_model=PrivacyRequestDetailOut)
async def erase_person(
    request_id: uuid.UUID, body: RequestStep, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PrivacyRequestDetailOut:
    """Erase the person and close the request; needs step-up and no open work (409 ``WORK_STILL_OPEN``).
    Nobody can take this back."""
    detail = await services.privacy.erase(uow, principal, request_id, expected_version=body.expected_version)
    await uow.commit()
    return _detail(detail)

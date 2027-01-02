"""What people ask about their own data, and how it was answered (docs/phase-10/DESIGN.md section 4).

Only ``privacy.manage`` (the Owner) comes here. A request names the person, the kind, the way it came in and
when; its deadline is 72 hours later. It has no free text, and neither the audit log nor a log line says more
than the kind and the ids: what was erased must not be written down again beside its erasure.

* ``SALINAN``: one file with what is kept (``copy.py``). It can be made again while the request is open.
* ``PERBAIKAN``: the change itself is made on the page of the customer or the client; here it is closed.
* ``HAPUS``: step-up, and only when no work of that person is open (409 ``WORK_STILL_OPEN``). It closes the
  request in the same transaction. Nobody takes it back.

Nothing is handed out, changed or erased before somebody recorded that the person was recognised. The one
exception is an erasure nobody asked for (``RETENTION``): a customer of the coffee shop without an order for
``IDLE_AFTER``. The Owner sees those as a list and decides about each of them; nothing goes by itself."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.core.text import TextRejected, clean_single_line
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.privacy.copy import copy_csv, copy_filename
from app.domains.privacy.erasure import erase_person
from app.domains.privacy.people import (
    Counted,
    IdleCustomer,
    PersonKind,
    PersonRow,
    PersonView,
    Place,
    find_people,
    idle_customers,
    load_person,
    open_work,
    person_view,
    places,
    remains,
)
from app.domains.publishing.views import Person
from app.infrastructure.models import Client, KopiCustomer, PrivacyRequest

log = get_logger("kbt.privacy")

RESOURCE_TYPE: Final = "privacy_request"
ANSWER_WITHIN: Final = timedelta(hours=72)
RECEIVED_AGO_MAX: Final = timedelta(days=366)
QUESTION_MIN: Final = 2
QUESTION_MAX: Final = 100
CLOSED_SHOWN: Final = 200
RETENTION: Final = "RETENSI"  # the way in of a request nobody made
IDLE_AFTER: Final = timedelta(days=730)


class RequestKind(StrEnum):
    SALINAN = "SALINAN"
    PERBAIKAN = "PERBAIKAN"
    HAPUS = "HAPUS"


class RequestStatus(StrEnum):
    OPEN = "OPEN"
    DONE = "DONE"
    REFUSED = "REFUSED"


class Refusal(StrEnum):
    NOT_IDENTIFIED = "NOT_IDENTIFIED"
    WITHDRAWN = "WITHDRAWN"
    STILL_OPEN = "STILL_OPEN"
    KEPT_BY_LAW = "KEPT_BY_LAW"


@dataclass(frozen=True)
class RequestInput:
    person_kind: PersonKind
    person_id: uuid.UUID
    kind: RequestKind
    received_at: datetime
    received_via: str
    identity_checked: bool


@dataclass(frozen=True)
class RequestView:
    id: uuid.UUID
    kind: RequestKind
    person: PersonView
    received_at: datetime
    received_via: str
    due_at: datetime
    overdue: bool
    status: RequestStatus
    refusal: Refusal | None
    identity_checked_by: Person | None
    identity_checked_at: datetime | None
    copied_at: datetime | None
    closed_by: Person | None
    closed_at: datetime | None
    created_by: Person
    created_at: datetime
    version: int


@dataclass(frozen=True)
class RequestDetail:
    request: RequestView
    open_work: Sequence[Counted]
    remains: Sequence[Counted]
    places: Sequence[Place]


@dataclass(frozen=True)
class CopyFile:
    filename: str
    content: bytes


def _conflict(code: str, message: str, details: dict[str, list[str]] | None = None) -> Conflict:
    return Conflict(message, code=code, details=details)


def _refuse_field(field: str, code: str) -> ValidationFailed:
    return ValidationFailed(field_errors=[FieldError(field=field, code=code)])


class PrivacyService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ reading
    async def people(self, uow: UnitOfWork, principal: Principal, question: str) -> Sequence[PersonView]:
        await self._require(principal, "privacy.people.find")
        try:
            words = clean_single_line(question, max_length=QUESTION_MAX)
        except TextRejected as rejected:
            raise _refuse_field("q", rejected.code) from None
        if len(words) < QUESTION_MIN:
            raise _refuse_field("q", "too_short")
        return await find_people(uow.session, words)

    async def idle(self, uow: UnitOfWork, principal: Principal) -> Sequence[IdleCustomer]:
        await self._require(principal, "privacy.idle.list")
        return await idle_customers(uow.session, self._clock.now() - IDLE_AFTER)

    async def list(
        self, uow: UnitOfWork, principal: Principal, *, closed: bool = False
    ) -> Sequence[RequestView]:
        """Open ones with the nearest deadline first, or the latest closed ones."""
        await self._require(principal, "privacy.request.list")
        statement = select(PrivacyRequest)
        if closed:
            statement = (
                statement.where(PrivacyRequest.status != RequestStatus.OPEN)
                .order_by(PrivacyRequest.closed_at.desc(), PrivacyRequest.id)
                .limit(CLOSED_SHOWN)
            )
        else:
            statement = statement.where(PrivacyRequest.status == RequestStatus.OPEN).order_by(
                PrivacyRequest.due_at, PrivacyRequest.id
            )
        return await self._views(uow.session, (await uow.session.scalars(statement)).all())

    async def get(self, uow: UnitOfWork, principal: Principal, request_id: uuid.UUID) -> RequestDetail:
        await self._require(principal, "privacy.request.read")
        request = await self._load(uow.session, request_id)
        return await self._detail(uow.session, request)

    # ------------------------------------------------------------------ recording
    async def create(self, uow: UnitOfWork, principal: Principal, new: RequestInput) -> RequestDetail:
        await self._require(principal, "privacy.request.create")
        now = self._clock.now()
        if new.received_at > now:
            raise _refuse_field("received_at", "future")
        if new.received_at < now - RECEIVED_AGO_MAX:
            raise _refuse_field("received_at", "too_early")
        person = await load_person(uow.session, new.person_kind, new.person_id)
        if person is None:
            raise _refuse_field("person_id", "unknown")
        if person.erased_at is not None:
            raise _conflict("ALREADY_ERASED", "This person was erased; nothing is kept to ask about.")
        if new.received_via == RETENTION:
            if new.kind is not RequestKind.HAPUS or new.identity_checked:
                raise _refuse_field("received_via", "retention_is_an_erasure")
            if person.id not in {idle.person.id for idle in await self.idle(uow, principal)}:
                raise _conflict("NOT_IDLE", "This person is no customer without an order for two years.")
        request = PrivacyRequest(
            id=uuid.uuid4(),
            business_unit_id=person.business_unit_id,
            kind=new.kind.value,
            kopi_customer_id=person.id if isinstance(person, KopiCustomer) else None,
            client_id=person.id if isinstance(person, Client) else None,
            received_at=new.received_at,
            received_via=new.received_via,
            due_at=new.received_at + ANSWER_WITHIN,
            identity_checked_by=principal.user_id if new.identity_checked else None,
            identity_checked_at=now if new.identity_checked else None,
            status=RequestStatus.OPEN.value,
            created_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
        )
        try:
            async with uow.session.begin_nested():
                uow.session.add(request)
        except IntegrityError as error:
            if "ux_privacy_requests_one_open" in str(error.orig):
                raise _conflict("REQUEST_OPEN", "A request of this kind is still open.") from None
            raise
        uow.record(
            self._event(
                principal, request, "privacy.request_recorded", {"identity_checked": new.identity_checked}
            )
        )
        return await self._detail(uow.session, request)

    async def confirm_identity(
        self, uow: UnitOfWork, principal: Principal, request_id: uuid.UUID, *, expected_version: int
    ) -> RequestDetail:
        await self._require(principal, "privacy.request.identify")
        request = await self._open(uow.session, request_id, expected_version)
        if request.identity_checked_at is None and request.received_via != RETENTION:
            request.identity_checked_by = principal.user_id
            request.identity_checked_at = self._clock.now()
            await self._changed(uow, request)
            uow.record(self._event(principal, request, "privacy.identity_checked"))
        return await self._detail(uow.session, request)

    # ------------------------------------------------------------------ answering
    async def copy(self, uow: UnitOfWork, principal: Principal, request_id: uuid.UUID) -> CopyFile:
        """The file for the person. It can be made again while the request is open."""
        await self._require(principal, "privacy.request.copy")
        request = await self._open(uow.session, request_id, None)
        self._require_kind(request, RequestKind.SALINAN)
        self._require_known(request)
        person = await self._person(uow.session, request)
        content = await copy_csv(uow.session, person)
        now = self._clock.now()
        request.copied_at = now
        await self._changed(uow, request)
        uow.record(self._event(principal, request, "privacy.copy_made"))
        return CopyFile(filename=copy_filename(request.id, now), content=content)

    async def close(
        self,
        uow: UnitOfWork,
        principal: Principal,
        request_id: uuid.UUID,
        *,
        expected_version: int,
        refusal: Refusal | None,
    ) -> RequestDetail:
        """Done, or refused with a reason from the list. An erasure is done by ``erase`` only."""
        await self._require(principal, "privacy.request.close")
        request = await self._open(uow.session, request_id, expected_version)
        if refusal is None:
            self._require_known(request)
            if request.kind == RequestKind.HAPUS:
                raise _conflict("ERASE_INSTEAD", "An erasure is closed by erasing.")
            if request.kind == RequestKind.SALINAN and request.copied_at is None:
                raise _conflict("COPY_NOT_MADE", "Make the copy first.")
        await self._finish(uow, principal, request, refusal)
        return await self._detail(uow.session, request)

    async def erase(
        self, uow: UnitOfWork, principal: Principal, request_id: uuid.UUID, *, expected_version: int
    ) -> RequestDetail:
        action = "privacy.request.erase"
        await self._require(principal, action)
        if not self._has_fresh_mfa(principal):
            raise StepUpRequired()
        request = await self._open(uow.session, request_id, expected_version)
        self._require_kind(request, RequestKind.HAPUS)
        self._require_known(request)
        person = await self._person(uow.session, request, for_update=True)
        now = self._clock.now()
        request.step_up_at = now
        # A person erased before (after a restore the list is worked off again) is only closed here.
        if person.erased_at is None:
            waiting = await open_work(uow.session, person)
            if waiting:
                raise _conflict(
                    "WORK_STILL_OPEN",
                    "Work of this person is still open.",
                    {"open": [f"{work.code}:{work.count}" for work in waiting]},
                )
            await erase_person(uow.session, person, by=principal.user_id, now=now)
            uow.record(self._event(principal, request, "privacy.person_erased", {"step_up": True}))
            log.warning(
                "privacy.person_erased",
                person_kind=self._kind_of(request).value,
                person_id=str(person.id),
                request_id=str(request.id),
            )
        await self._finish(uow, principal, request, None)
        return await self._detail(uow.session, request)

    # ------------------------------------------------------------------ inner parts
    async def _require(self, principal: Principal, action: str) -> None:
        await self._authorizer.require_global(principal, Permission.PRIVACY_MANAGE, action=action)

    @staticmethod
    async def _load(
        session: AsyncSession, request_id: uuid.UUID, *, for_update: bool = False
    ) -> PrivacyRequest:
        statement = select(PrivacyRequest).where(PrivacyRequest.id == request_id)
        if for_update:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        request = (await session.execute(statement)).scalar_one_or_none()
        if request is None:
            raise NotFound()
        return request

    async def _open(
        self, session: AsyncSession, request_id: uuid.UUID, expected_version: int | None
    ) -> PrivacyRequest:
        request = await self._load(session, request_id, for_update=True)
        if request.status != RequestStatus.OPEN:
            raise _conflict("REQUEST_CLOSED", "This request was closed.")
        if expected_version is not None and request.version != expected_version:
            raise _conflict("VERSION_CONFLICT", "The request was changed. Reload and try again.")
        return request

    @staticmethod
    def _require_kind(request: PrivacyRequest, kind: RequestKind) -> None:
        if request.kind != kind:
            raise _conflict("OTHER_KIND", "This request asks for something else.")

    @staticmethod
    def _require_known(request: PrivacyRequest) -> None:
        if request.identity_checked_at is None and request.received_via != RETENTION:
            raise _conflict("IDENTITY_NOT_CHECKED", "First make sure who is asking.")

    @staticmethod
    def _kind_of(request: PrivacyRequest) -> PersonKind:
        return PersonKind.KOPI_CUSTOMER if request.client_id is None else PersonKind.CLIENT

    async def _person(
        self, session: AsyncSession, request: PrivacyRequest, *, for_update: bool = False
    ) -> PersonRow:
        person_id = request.client_id or request.kopi_customer_id
        person = (
            None
            if person_id is None
            else await load_person(session, self._kind_of(request), person_id, for_update=for_update)
        )
        if person is None:  # pragma: no cover - the foreign key keeps the person
            raise NotFound()
        return person

    async def _changed(self, uow: UnitOfWork, request: PrivacyRequest) -> None:
        request.version += 1
        request.updated_at = self._clock.now()
        await uow.session.flush()

    async def _finish(
        self, uow: UnitOfWork, principal: Principal, request: PrivacyRequest, refusal: Refusal | None
    ) -> None:
        now = self._clock.now()
        request.status = (RequestStatus.DONE if refusal is None else RequestStatus.REFUSED).value
        request.refusal = None if refusal is None else refusal.value
        request.closed_by, request.closed_at = principal.user_id, now
        await self._changed(uow, request)
        uow.record(
            self._event(
                principal,
                request,
                "privacy.request_closed",
                {
                    "status": request.status,
                    "refusal": request.refusal,
                    "in_time": now <= request.due_at,
                },
            )
        )

    def _event(
        self,
        principal: Principal,
        request: PrivacyRequest,
        action: str,
        metadata: dict[str, Any] | None = None,
    ) -> AuditEvent:
        return AuditEvent(
            action=action,
            resource_type=RESOURCE_TYPE,
            resource_id=str(request.id),
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.USER,
            actor_user_id=principal.user_id,
            actor_session_id=principal.session.id,
            business_unit_id=request.business_unit_id,
            metadata={
                "kind": request.kind,
                "person_kind": self._kind_of(request).value,
                "person_id": str(request.client_id or request.kopi_customer_id),
                **(metadata or {}),
            },
        )

    async def _detail(self, session: AsyncSession, request: PrivacyRequest) -> RequestDetail:
        person = await self._person(session, request)
        erased = person.erased_at is not None
        return RequestDetail(
            request=(await self._views(session, [request]))[0],
            open_work=() if erased else await open_work(session, person),
            remains=await remains(session, person),
            places=await places(session, person),
        )

    async def _views(
        self, session: AsyncSession, requests: Sequence[PrivacyRequest]
    ) -> Sequence[RequestView]:
        now = self._clock.now()
        people: dict[uuid.UUID, PersonRow] = {}
        for model, ids in (
            (KopiCustomer, [r.kopi_customer_id for r in requests if r.kopi_customer_id]),
            (Client, [r.client_id for r in requests if r.client_id]),
        ):
            table: Any = model
            if ids:
                rows: Sequence[PersonRow] = (
                    await session.scalars(select(table).where(table.id.in_(ids)))
                ).all()
                people.update({row.id: row for row in rows})
        names = await user_names(
            session,
            {
                user
                for r in requests
                for user in (r.created_by, r.closed_by, r.identity_checked_by)
                if user is not None
            },
        )

        def by(user: uuid.UUID | None) -> Person | None:
            return None if user is None else Person(id=user, display_name=names.get(user, "?"))

        views = []
        for request in requests:
            subject = request.client_id or request.kopi_customer_id
            recorder = by(request.created_by)
            if subject is None or recorder is None:  # pragma: no cover - both columns are held by CHECKs
                continue
            open_ = request.status == RequestStatus.OPEN
            views.append(
                RequestView(
                    id=request.id,
                    kind=RequestKind(request.kind),
                    person=person_view(people[subject]),
                    received_at=request.received_at,
                    received_via=request.received_via,
                    due_at=request.due_at,
                    overdue=open_ and now > request.due_at,
                    status=RequestStatus(request.status),
                    refusal=None if request.refusal is None else Refusal(request.refusal),
                    identity_checked_by=by(request.identity_checked_by),
                    identity_checked_at=request.identity_checked_at,
                    copied_at=request.copied_at,
                    closed_by=by(request.closed_by),
                    closed_at=request.closed_at,
                    created_by=recorder,
                    created_at=request.created_at,
                    version=request.version,
                )
            )
        return views

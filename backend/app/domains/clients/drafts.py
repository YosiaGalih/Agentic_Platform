"""What an agent run on a client task is shown, the drafts it writes, and the drafts people read
(docs/phase-4/DESIGN.md section 10).

* ``client_context`` is frozen into the run's input snapshot when the run is requested (as the API, with the
  requester's permissions). Only for a task of the Client Services unit whose requester may edit clients
  (``clients.edit``): the client or client project the task is linked to (``client_task_links``), the client's
  display name, the project's code, title, scope, delivery date and videos (code, title, stage, revision
  allowance and use), and the code, name and unit of each package of the active rate card. Never a contact, an
  address, a tax number, a bank account, a proof of payment or an amount. All of it is untrusted user text,
  invisible characters removed; the prompt labels it as data. The link's ids are kept for the handler, which
  refuses a draft when the link changed after planning; the prompt never shows them.
* ``draft_intake`` and ``draft_message`` run as the agent worker, in the run's unit, and only insert a draft
  that names the run, the task, the client and the project of the link as it is now. The rows are written
  without ``RETURNING``: the worker reads only the columns section 10 grants it.
* ``ClientDraftService`` lists a task's drafts for people who read its unit's clients
  (``clients.summary.read``), and fills a message's placeholders for the person who copies it, with only what
  that person may read: the client's name, a video's code and the delivery date for every reader; a quote's
  number with ``clients.read`` and its total also with ``clients.invoices.read``; an invoice's number, amount,
  balance and due date and the bank account with ``clients.invoices.read``. A placeholder without a value
  stays as it is.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Literal

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, ValidationFailed
from app.core.text import strip_invisible
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients import placeholders
from app.domains.clients import text as client_text
from app.domains.clients.documents import long_date
from app.domains.clients.invoices import InvoiceState, invoice_views
from app.domains.clients.money import money_states
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.pricing import format_rupiah
from app.domains.clients.profile import active_profile
from app.domains.clients.project_service import link_of, video_rows
from app.domains.clients.projects import VIDEO_TITLE_MAX
from app.domains.clients.quote_status import QuoteStatus, is_expired
from app.domains.clients.rate_card import ItemKind
from app.domains.clients.settings import SettingsStatus
from app.domains.clients.stages import video_stage
from app.domains.clients.units import CLIENT_UNIT_CODE, require_client_unit, visible
from app.domains.clients.videos import RevisionUsage, revision_usages
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import (
    AgentRun,
    BusinessUnit,
    Client,
    ClientAgentDraft,
    ClientDocumentProfile,
    ClientInvoice,
    ClientProject,
    ClientProjectVideo,
    ClientQuote,
    ClientQuoteVersion,
    ClientRateCard,
    ClientRateCardItem,
    ClientTaskLink,
    Task,
)

RESOURCE_TYPE = "client_agent_draft"
SNAPSHOT_MAX_VIDEOS = 20  # a project has at most 99 videos: the run sees the first 20
SNAPSHOT_MAX_PACKAGES = 20  # a rate card has at most 50 items
LIST_LIMIT = 50
# The quotes whose current version the Owner approved: their number and total may be named to the client.
_APPROVED_QUOTE = frozenset({QuoteStatus.APPROVED, QuoteStatus.SENT, QuoteStatus.ACCEPTED})

# An intake draft (the tool's arguments; ``agents/tools.py`` enforces them).
OBJECTIVE_MAX = 500
AUDIENCE_MAX = 500
KEY_MESSAGE_MAX = 500
DEADLINE_MAX = 100
BUDGET_MAX = 100
QUESTION_MAX = 300
MAX_QUESTIONS = 10
MAX_SUGGESTED_PACKAGES = 5
MAX_VIDEO_COUNT = 20
MIN_DURATION_S = 5
MAX_DURATION_S = 600


class DraftKind(StrEnum):
    INTAKE = "INTAKE"
    MESSAGE = "MESSAGE"


# The kinds of message (the table's check constraint names the same five).
MessageKind = Literal["QUOTE_COVER", "INVOICE_REMINDER", "PROJECT_UPDATE", "PREVIEW_COVER", "CLARIFICATION"]
# About work of a project: a draft of one of these needs a task linked to a project. A quote is sent before
# there is a project, and a question may come at any time.
PROJECT_MESSAGE_KINDS = frozenset({"INVOICE_REMINDER", "PROJECT_UPDATE", "PREVIEW_COVER"})


def _no_link() -> Conflict:
    return Conflict("The task is not linked to a client.", code="NO_CLIENT_LINK")


def _link_changed() -> Conflict:
    return Conflict("The task's client link changed after the plan was made.", code="CLIENT_LINK_CHANGED")


# ---------------------------------------------------------------------- what the agent is shown
async def client_context(
    session: AsyncSession, *, task_id: uuid.UUID, business_unit_id: uuid.UUID, can_edit: bool
) -> dict[str, Any]:
    """``client_unit``: the task is in the Client Services unit and the requester may edit clients there.
    ``client``, ``project`` and ``packages``: what the run may draft about, for a linked task only."""
    code = (
        await session.execute(select(BusinessUnit.code).where(BusinessUnit.id == business_unit_id))
    ).scalar_one_or_none()
    client_unit = code == CLIENT_UNIT_CODE and can_edit
    empty: dict[str, Any] = {"client_unit": client_unit, "client": None, "project": None, "packages": []}
    if not client_unit:
        return empty
    link = await link_of(session, task_id)
    if link is None:
        return empty
    name = (
        await session.execute(
            # Held until the run is there: an erasure of this client counts it then, or was first and this
            # reads what is left (docs/phase-10/DESIGN.md section 4).
            select(Client.display_name)
            .where(Client.id == link.client_id, Client.business_unit_id == business_unit_id)
            .with_for_update(read=True, key_share=True)
        )
    ).scalar_one_or_none()
    if name is None:  # pragma: no cover - the link's foreign key keeps its client in the task's unit
        return empty
    project = (
        None if link.client_project_id is None else await _project_context(session, link.client_project_id)
    )
    return {
        "client_unit": True,
        "client": {"display_name": _line(name, client_text.DISPLAY_NAME_MAX)},
        "project": project,
        "packages": await _packages(session, business_unit_id),
        # For the handler only: ``prompts.py`` never renders it, and the model never names a client.
        "client_link": {
            "client_id": str(link.client_id),
            "client_project_id": None if link.client_project_id is None else str(link.client_project_id),
        },
    }


async def _project_context(session: AsyncSession, project_id: uuid.UUID) -> dict[str, Any] | None:
    project = await session.get(ClientProject, project_id)
    if project is None:  # pragma: no cover - the link's foreign key keeps its project
        return None
    scope = (
        await session.execute(
            select(ClientQuoteVersion.scope)
            .join(ClientQuote, ClientQuote.current_version_id == ClientQuoteVersion.id)
            .where(ClientQuote.id == project.base_quote_id)
        )
    ).scalar_one_or_none()
    money = await money_states(session, [project.id])
    dp_paid = project.id in money and money[project.id].dp_paid
    rows = (await video_rows(session, [project.id])).get(project.id, [])[:SNAPSHOT_MAX_VIDEOS]
    usages = await revision_usages(session, [row.video.id for row in rows])
    videos = []
    for row in rows:
        usage = usages.get(row.video.id, RevisionUsage(allowance=0, used=0, internal=0))
        stage = video_stage(
            dp_paid=dp_paid,
            linked=row.video.creative_project_id is not None,
            studio_status=row.studio_status,
            redeemed=row.redeemed,
        )
        videos.append(
            {
                "code": row.video.code,
                "title": _line(row.video.title, VIDEO_TITLE_MAX),
                "stage": stage.value,
                "allowance": usage.allowance,
                "used": usage.used,
            }
        )
    return {
        "code": project.code,
        "title": _line(project.title, client_text.QUOTE_TITLE_MAX),
        "scope": None if scope is None else _text(scope, client_text.SCOPE_MAX),
        "delivery_due": project.delivery_due.isoformat(),
        "videos": videos,
    }


async def _packages(session: AsyncSession, business_unit_id: uuid.UUID) -> list[dict[str, Any]]:
    """The packages (never the add-ons) of the unit's active rate card, as it lists them."""
    rows = await session.execute(
        select(ClientRateCardItem.code, ClientRateCardItem.name, ClientRateCardItem.unit)
        .join(ClientRateCard, ClientRateCard.id == ClientRateCardItem.rate_card_id)
        .where(
            ClientRateCard.business_unit_id == business_unit_id,
            ClientRateCard.status == SettingsStatus.ACTIVE.value,
            ClientRateCardItem.kind == ItemKind.PACKAGE.value,
        )
        .order_by(ClientRateCardItem.position)
        .limit(SNAPSHOT_MAX_PACKAGES)
    )
    return [
        {"code": code, "name": _line(name, client_text.ITEM_NAME_MAX), "unit": unit}
        for code, name, unit in rows
    ]


def _line(value: str, max_length: int) -> str:
    return strip_invisible(value, max_length=max_length, single_line=True)


def _text(value: str, max_length: int) -> str | None:
    return strip_invisible(value, max_length=max_length, single_line=False) or None


# ---------------------------------------------------------------------- drafts the agent writes
@dataclass(frozen=True)
class Drafted:
    id: uuid.UUID
    kind: DraftKind
    client_id: uuid.UUID
    client_project_id: uuid.UUID | None


async def _link_as_shown(session: AsyncSession, run: AgentRun) -> tuple[uuid.UUID, uuid.UUID | None]:
    """The task's link now, which must be the one the run was shown (409 ``NO_CLIENT_LINK`` or
    ``CLIENT_LINK_CHANGED``): a draft never lands on a client the plan was not made for."""
    await require_client_unit(session, run.business_unit_id)
    link = (
        await session.execute(
            select(ClientTaskLink.client_id, ClientTaskLink.client_project_id).where(
                ClientTaskLink.task_id == run.task_id,
                ClientTaskLink.business_unit_id == run.business_unit_id,
            )
        )
    ).one_or_none()
    if link is None:
        raise _no_link()
    shown = run.input_snapshot.get("client_link") if isinstance(run.input_snapshot, Mapping) else None
    project = None if link.client_project_id is None else str(link.client_project_id)
    if (
        not isinstance(shown, Mapping)
        or shown.get("client_id") != str(link.client_id)
        or shown.get("client_project_id") != project
    ):
        raise _link_changed()
    return link.client_id, link.client_project_id


async def _active_package_codes(session: AsyncSession, business_unit_id: uuid.UUID) -> set[str]:
    rows = await session.execute(
        select(ClientRateCardItem.code)
        .join(ClientRateCard, ClientRateCard.id == ClientRateCardItem.rate_card_id)
        .where(
            ClientRateCard.business_unit_id == business_unit_id,
            ClientRateCard.status == SettingsStatus.ACTIVE.value,
            ClientRateCardItem.kind == ItemKind.PACKAGE.value,
        )
    )
    return set(rows.scalars())


async def _insert(
    session: AsyncSession,
    *,
    run: AgentRun,
    kind: DraftKind,
    message_kind: str | None,
    link: tuple[uuid.UUID, uuid.UUID | None],
    content: dict[str, Any],
    now: datetime,
) -> Drafted:
    if run.task_id is None:  # pragma: no cover - a run always belongs to a task
        raise _no_link()
    draft_id = uuid.uuid4()
    client_id, project_id = link
    await session.execute(
        insert(ClientAgentDraft).values(
            id=draft_id,
            business_unit_id=run.business_unit_id,
            kind=kind.value,
            message_kind=message_kind,
            client_id=client_id,
            client_project_id=project_id,
            task_id=run.task_id,
            created_by_run_id=run.id,
            content=content,
            created_at=now,
        )
    )
    return Drafted(id=draft_id, kind=kind, client_id=client_id, client_project_id=project_id)


async def draft_intake(
    session: AsyncSession, *, run: AgentRun, content: dict[str, Any], now: datetime
) -> Drafted:
    """An intake draft for the client of the task's link, from arguments the tool already validated. Every
    suggested package is still a package of the unit's active rate card (409 ``UNKNOWN_PACKAGE``)."""
    link = await _link_as_shown(session, run)
    suggested = {str(package["code"]) for package in content.get("suggested_packages", [])}
    if suggested - await _active_package_codes(session, run.business_unit_id):
        raise Conflict("A suggested package is not on the active rate card.", code="UNKNOWN_PACKAGE")
    return await _insert(
        session, run=run, kind=DraftKind.INTAKE, message_kind=None, link=link, content=content, now=now
    )


async def draft_message(
    session: AsyncSession, *, run: AgentRun, message_kind: str, text: str, now: datetime
) -> Drafted:
    """A message draft for the task's client and project. A message about a project's work needs a linked
    project (409 ``NO_LINKED_PROJECT``)."""
    link = await _link_as_shown(session, run)
    if message_kind in PROJECT_MESSAGE_KINDS and link[1] is None:
        raise Conflict("This message is about a project, and the task has none.", code="NO_LINKED_PROJECT")
    return await _insert(
        session,
        run=run,
        kind=DraftKind.MESSAGE,
        message_kind=message_kind,
        link=link,
        content={"text": text},
        now=now,
    )


# ---------------------------------------------------------------------- drafts people read
@dataclass(frozen=True, slots=True)
class DraftView:
    id: uuid.UUID
    kind: str
    message_kind: str | None
    content: dict[str, Any]
    created_by_run_id: uuid.UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class FilledText:
    text: str
    filled: builtins.list[str]
    unfilled: builtins.list[str]


@dataclass(frozen=True, slots=True)
class Subject:
    """At most one record the message is about: a quote, an invoice or a video of the draft's client."""

    quote_id: uuid.UUID | None = None
    invoice_id: uuid.UUID | None = None
    video_id: uuid.UUID | None = None

    def check(self) -> None:
        named = [name for name in ("quote_id", "invoice_id", "video_id") if getattr(self, name) is not None]
        if len(named) > 1:
            raise ValidationFailed(field_errors=[FieldError(field=named[1], code="one_of")])


class ClientDraftService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def list(
        self, uow: UnitOfWork, principal: Principal, task_id: uuid.UUID
    ) -> builtins.list[DraftView]:
        """The task's drafts, newest first (at most ``LIST_LIMIT``)."""
        session = uow.session
        readable = await self._authorizer.units_for(
            principal, Permission.CLIENTS_SUMMARY_READ, None, action="client.draft.list"
        )
        task = (
            await session.execute(
                select(Task.id).where(Task.id == task_id, Task.business_unit_id.in_(readable))
            )
        ).scalar_one_or_none()
        if task is None:
            raise NotFound()
        rows = await session.execute(
            select(ClientAgentDraft)
            .where(ClientAgentDraft.task_id == task)
            .order_by(ClientAgentDraft.created_at.desc(), ClientAgentDraft.id.desc())
            .limit(LIST_LIMIT)
        )
        return [
            DraftView(
                id=draft.id,
                kind=draft.kind,
                message_kind=draft.message_kind,
                content=dict(draft.content),
                created_by_run_id=draft.created_by_run_id,
                created_at=draft.created_at,
            )
            for draft in rows.scalars()
        ]

    async def fill(
        self, uow: UnitOfWork, principal: Principal, draft_id: uuid.UUID, subject: Subject
    ) -> FilledText:
        """The message with every placeholder the caller may see filled: 409 ``NOT_A_MESSAGE`` for an intake,
        404 for a subject that is not the draft's client's (or project's), 409 ``INVOICE_VOIDED`` for a
        voided invoice, 409 ``QUOTE_NOT_APPROVED`` for a quote whose current version the Owner has not
        approved (draft, waiting, rejected, withdrawn or declined) and 409 ``QUOTE_EXPIRED`` for an open quote
        past its validity: approval by ``payload_hash`` is the only permit for a price to reach the client."""
        subject.check()
        session = uow.session
        draft = await visible(
            session,
            principal,
            ClientAgentDraft,
            draft_id,
            Permission.CLIENTS_SUMMARY_READ,
            authorizer=self._authorizer,
            action="client.draft.fill",
        )
        if draft.kind != DraftKind.MESSAGE.value:
            raise Conflict("Only a message draft has placeholders to fill.", code="NOT_A_MESSAGE")
        text = str(draft.content.get("text", ""))
        unit = draft.business_unit_id

        def may(*permissions: Permission) -> bool:
            return all(principal.can_in_business_unit(p, unit) for p in permissions)

        values: dict[str, str] = {}
        project = (
            None
            if draft.client_project_id is None
            else await session.get(ClientProject, draft.client_project_id)
        )
        client_id = (
            draft.client_id if draft.client_id is not None else (project.client_id if project else None)
        )
        client = None if client_id is None else await session.get(Client, client_id)
        if client is not None:
            values["nama_klien"] = client.display_name
        if project is not None:
            values["tenggat"] = long_date(project.delivery_due)
        profile_id: uuid.UUID | None = None
        if subject.video_id is not None:
            values["kode_video"] = (await self._video(session, draft, subject.video_id)).code
        if subject.quote_id is not None:
            quote, version = await self._quote(
                session, draft, client_id, project, subject.quote_id, jakarta_today(self._clock)
            )
            if may(Permission.CLIENTS_READ) and quote.number:
                values["nomor_penawaran"] = quote.number
            if version is not None:
                if may(Permission.CLIENTS_READ, Permission.CLIENTS_INVOICES_READ):
                    values["total_penawaran"] = format_rupiah(version.total)
                profile_id = version.profile_id
        if subject.invoice_id is not None:
            invoice = await self._invoice(session, draft, subject.invoice_id)
            if may(Permission.CLIENTS_INVOICES_READ):
                [view] = await invoice_views(session, [invoice])
                values["nomor_invoice"] = invoice.number
                values["jumlah_invoice"] = format_rupiah(invoice.amount)
                values["sisa_tagihan"] = format_rupiah(view.outstanding)
                values["jatuh_tempo"] = long_date(invoice.due_on)
            profile_id = invoice.profile_id
        if may(Permission.CLIENTS_INVOICES_READ):
            profile = (
                await active_profile(session, unit)
                if profile_id is None
                else await session.get(ClientDocumentProfile, profile_id)
            )
            if profile is not None:
                values["rekening_tujuan"] = (
                    f"{profile.bank_name} {profile.bank_account_number} a.n. {profile.bank_account_holder}"
                )
        named = placeholders.placeholders_in(text)
        filled = [name for name in named if name in values]
        return FilledText(
            text=placeholders.fill_placeholders(text, {name: values[name] for name in filled}),
            filled=filled,
            unfilled=[name for name in named if name not in values],
        )

    @staticmethod
    async def _video(
        session: AsyncSession, draft: ClientAgentDraft, video_id: uuid.UUID
    ) -> ClientProjectVideo:
        video = (
            None
            if draft.client_project_id is None
            else (
                await session.execute(
                    select(ClientProjectVideo).where(
                        ClientProjectVideo.id == video_id,
                        ClientProjectVideo.client_project_id == draft.client_project_id,
                    )
                )
            ).scalar_one_or_none()
        )
        if video is None:
            raise NotFound()
        return video

    @staticmethod
    async def _quote(
        session: AsyncSession,
        draft: ClientAgentDraft,
        client_id: uuid.UUID | None,
        project: ClientProject | None,
        quote_id: uuid.UUID,
        today: date,
    ) -> tuple[ClientQuote, ClientQuoteVersion | None]:
        """A quote of the draft's client, approved and still valid; for a project's draft, the project's base
        or an additional quote."""
        quote = (
            await session.execute(
                select(ClientQuote).where(
                    ClientQuote.id == quote_id,
                    ClientQuote.business_unit_id == draft.business_unit_id,
                    ClientQuote.client_id == client_id,
                )
            )
        ).scalar_one_or_none()
        if quote is None or (
            project is not None
            and quote.id != project.base_quote_id
            and quote.client_project_id != project.id
        ):
            raise NotFound()
        version = (
            None
            if quote.current_version_id is None
            else await session.get(ClientQuoteVersion, quote.current_version_id)
        )
        status = QuoteStatus(quote.status)
        if version is None or status not in _APPROVED_QUOTE:
            raise Conflict(
                "Only a quote the Owner approved is named to the client.", code="QUOTE_NOT_APPROVED"
            )
        if is_expired(status, version.valid_until, today):
            raise Conflict("The quote is past its validity.", code="QUOTE_EXPIRED")
        return quote, version

    @staticmethod
    async def _invoice(
        session: AsyncSession, draft: ClientAgentDraft, invoice_id: uuid.UUID
    ) -> ClientInvoice:
        invoice = (
            None
            if draft.client_project_id is None
            else (
                await session.execute(
                    select(ClientInvoice).where(
                        ClientInvoice.id == invoice_id,
                        ClientInvoice.client_project_id == draft.client_project_id,
                    )
                )
            ).scalar_one_or_none()
        )
        if invoice is None:
            raise NotFound()
        if invoice.state == InvoiceState.VOID.value:
            raise Conflict("A voided invoice is not asked for.", code="INVOICE_VOIDED")
        return invoice

"""Cancelling a client project (docs/phase-4/DESIGN.md section 5.13; IMPLEMENTATION_PLAN.md Task 13).

Only a holder of ``clients.projects.cancel`` (the Owner) cancels an ``OPEN`` project, with a reason and a
step-up. Checks in this order, so no MFA prompt comes before a refusal a re-authentication cannot cure:
permission (403) → idempotent replay → lifecycle (409 ``PROJECT_NOT_OPEN``) → a payment waiting for
verification (409 ``PAYMENT_PENDING``: Finance verifies or rejects it first) → reason (400) → step-up (401).

In the same transaction, each ``ISSUED`` invoice of the project is judged by the sum of its ``VERIFIED``
payments, in SQL: nothing verified → ``VOID`` with the reason "proyek dibatalkan"; part of it → ``CLOSED`` (no
longer owed; the rest is not billed); all of it → kept (paid). The active delivery links of the studio
projects linked to its videos are revoked (``PROJECT_CANCELLED``), and the project becomes ``CANCELLED`` for
good (the database guard refuses any other move). Its money is then settled by refunds (``refunds.py``).

Locks, in this order: the project, its invoices (by id), the links. Issuing an invoice locks the quote then
the project; recording, verifying and reversing a payment lock the invoice; so a payment recorded meanwhile
either waits and finds its invoice no longer open, or is pending and holds the cancellation.

Audit (ids, numbers and counts, never the reason): ``client.project.cancelled``, ``client.invoice.voided``,
``client.invoice.closed`` and one ``delivery.link.revoked`` per link.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.domains.agents.canonical import payload_hash
from app.domains.assets.uploads import IDEMPOTENCY_KEY
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.invoices import InvoiceState, invoice_event
from app.domains.clients.pricing import rupiah_text
from app.domains.clients.project_service import ClientProjectService, ProjectView, project_event
from app.domains.clients.projects import PROJECT_RESOURCE_TYPE, ProjectLifecycle
from app.domains.clients.text import clean_reason
from app.domains.clients.units import require_permission, visible
from app.domains.delivery.links import RevokeReason, active_link, link_event
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import (
    ClientInvoice,
    ClientPayment,
    ClientProject,
    ClientProjectVideo,
    DeliveryLink,
)

log = get_logger(__name__)

REASON_MAX = 500
VOID_REASON = "proyek dibatalkan"

# How much of each issued invoice its verified payments cover: NONE, PART or ALL (cash plus PPh 23 withheld).
_COVERAGE = text(
    """
    SELECT i.id,
           CASE WHEN x.paid = 0 THEN 'NONE' WHEN x.paid < i.amount THEN 'PART' ELSE 'ALL' END AS coverage,
           x.paid
    FROM app.client_invoices i
    CROSS JOIN LATERAL (
        SELECT COALESCE(sum(p.cash_amount + p.withholding_amount), 0) AS paid
        FROM app.client_payments p WHERE p.invoice_id = i.id AND p.status = 'VERIFIED'
    ) x
    WHERE i.id = ANY(:ids)
    """
).bindparams(bindparam("ids", type_=ARRAY(UUID(as_uuid=True))))


def _key_reused() -> Conflict:
    return Conflict("This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED")


class CancellationService:
    def __init__(
        self,
        *,
        authorizer: Authorizer,
        clock: Clock,
        has_fresh_mfa: Callable[[Principal], bool],
        projects: ClientProjectService,
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa
        self._projects = projects

    async def cancel(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        reason: str,
        idempotency_key: str,
    ) -> ProjectView:
        action = "client.project.cancel"
        if not IDEMPOTENCY_KEY.match(idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        session = uow.session
        project = await visible(
            session,
            principal,
            ClientProject,
            project_id,
            Permission.CLIENTS_SUMMARY_READ,
            authorizer=self._authorizer,
            action=action,
            for_update=True,
        )
        await require_permission(
            principal,
            project,
            Permission.CLIENTS_PROJECTS_CANCEL,
            resource_type=PROJECT_RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        fingerprint = payload_hash({"client_project_id": str(project.id), "reason": reason.strip()})
        if project.cancel_idempotency_key == idempotency_key and project.cancelled_by == principal.user_id:
            if project.cancel_request_fingerprint != fingerprint:
                raise _key_reused()
            return await self._projects.view(session, principal, project)
        if project.lifecycle != ProjectLifecycle.OPEN.value:
            raise Conflict("The client project is no longer open.", code="PROJECT_NOT_OPEN")
        invoices = (
            (
                await session.execute(
                    select(ClientInvoice)
                    .where(
                        ClientInvoice.client_project_id == project.id,
                        ClientInvoice.state == InvoiceState.ISSUED.value,
                    )
                    .order_by(ClientInvoice.id)
                    .with_for_update(key_share=True)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        pending = await session.scalar(
            select(ClientPayment.id)
            .where(
                ClientPayment.invoice_id.in_([invoice.id for invoice in invoices]),
                ClientPayment.status == "PENDING_VERIFICATION",
            )
            .limit(1)
        )
        if pending is not None:
            raise Conflict(
                "A payment of this project waits for verification: verify or reject it first.",
                code="PAYMENT_PENDING",
            )
        cleaned = clean_reason(reason, max_length=REASON_MAX)
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()

        now = self._clock.now()
        coverage = {
            row.id: (row.coverage, row.paid)
            for row in await session.execute(_COVERAGE, {"ids": [invoice.id for invoice in invoices]})
        }
        voided: list[str] = []
        closed: list[str] = []
        events: list[Any] = []
        for invoice in invoices:
            covered, paid = coverage[invoice.id]
            if covered == "NONE":
                invoice.state = InvoiceState.VOID.value
                invoice.voided_by = principal.user_id
                invoice.voided_at = now
                invoice.void_reason = VOID_REASON
                invoice.void_step_up_at = principal.session.auth_time
                voided.append(invoice.number)
                events.append(
                    invoice_event(
                        principal,
                        invoice,
                        "client.invoice.voided",
                        {
                            "number": invoice.number,
                            "kind": invoice.kind,
                            "step_up": True,
                            "cancellation": True,
                        },
                    )
                )
            elif covered == "PART":
                invoice.state = InvoiceState.CLOSED.value
                invoice.closed_at = now
                closed.append(invoice.number)
                events.append(
                    invoice_event(
                        principal,
                        invoice,
                        "client.invoice.closed",
                        {"number": invoice.number, "kind": invoice.kind, "paid_amount": rupiah_text(paid)},
                    )
                )
            else:
                continue
            invoice.updated_at = now
            invoice.version += 1
        revoked = await self._revoke_links(uow, principal, project, now)

        project.lifecycle = ProjectLifecycle.CANCELLED.value
        project.cancelled_by = principal.user_id
        project.cancelled_at = now
        project.cancel_reason = cleaned
        # When the session last proved MFA: within the step-up window (checked above).
        project.cancel_step_up_at = principal.session.auth_time
        project.cancel_idempotency_key = idempotency_key
        project.cancel_request_fingerprint = fingerprint
        project.updated_at = now
        project.version += 1
        await session.flush()
        for event in events:
            uow.record(event)
        uow.record(
            project_event(
                principal,
                project,
                "client.project.cancelled",
                {
                    "code": project.code,
                    "voided_invoices": voided,
                    "closed_invoices": closed,
                    "revoked_links": revoked,
                    "step_up": True,
                },
            )
        )
        return await self._projects.view(session, principal, project)

    @staticmethod
    async def _revoke_links(
        uow: UnitOfWork, principal: Principal, project: ClientProject, now: datetime
    ) -> int:
        """Revoke the links active at ``now`` of the studio projects linked to the project's videos; returns
        how many. ``FOR UPDATE`` waits for a redeem of one of them to finish, then reads the link again."""
        studio_ids = select(ClientProjectVideo.creative_project_id).where(
            ClientProjectVideo.client_project_id == project.id,
            ClientProjectVideo.creative_project_id.is_not(None),
        )
        links = (
            (
                await uow.session.execute(
                    select(DeliveryLink)
                    .where(DeliveryLink.project_id.in_(studio_ids), active_link(now))
                    .order_by(DeliveryLink.created_at, DeliveryLink.id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        for link in links:
            link.revoked_at = now
            link.revoked_by = principal.user_id
            link.revoke_reason = RevokeReason.PROJECT_CANCELLED.value
            link.version += 1
            uow.record(
                link_event(
                    principal,
                    link,
                    "delivery.link.revoked",
                    {
                        "reason": RevokeReason.PROJECT_CANCELLED.value,
                        "project_id": str(link.project_id),
                        "client_project_id": str(project.id),
                    },
                )
            )
        return len(links)


__all__ = ["VOID_REASON", "CancellationService"]

"""The proofs of a cost: a receipt, an invoice, a transfer slip (docs/phase-9/DESIGN.md section 4).

They go the way of the proofs of payment of Phase 4 (``app.domains.clients.proofs``): at most 5 MiB, JPEG, PNG
or PDF by their bytes, scanned before anybody gets them, saved and never shown. What differs is who may have
them: only who reads the cost, and only through it. A file needs a unit; the proof of a cost of the whole
company is filed under Client Services, where its purpose keeps it out of every list and every download of
that unit."""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy import func, select

from app.core.clock import Clock
from app.core.errors import Conflict, NotFound
from app.domains.agents.canonical import payload_hash
from app.domains.assets.media_urls import MediaUrlService
from app.domains.assets.views import SignedUrl
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.proofs import ProofIntake, ScanStatus, check_body, proof_filename
from app.domains.clients.units import CLIENT_UNIT_CODE
from app.domains.finance.expenses import visible_expense
from app.domains.finance.ledger import RESOURCE_TYPE
from app.domains.finance.limits import PROOFS_MAX
from app.domains.finance.scope import require_on
from app.domains.finance.views import ExpenseView, expense_views
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.records import check_idempotency_key, event
from app.infrastructure.models import BusinessUnit, ClientDocumentFile, Expense, ExpenseFile

PURPOSE: Final = "EXPENSE_PROOF"


class ExpenseProofService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, media_urls: MediaUrlService, intake: ProofIntake
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._media_urls = media_urls
        self._intake = intake

    async def add(
        self,
        uow: UnitOfWork,
        principal: Principal,
        expense_id: uuid.UUID,
        *,
        body: bytes,
        idempotency_key: str,
    ) -> tuple[ExpenseView, uuid.UUID]:
        """The cost with its proofs, and which one this is. Key (400) → visible (404) → permission (403) →
        bytes (400, 413, 415) → replay → at most five (409) → hourly quota (429, 503). A proof may come after
        the month was locked: it changes no figure."""
        check_idempotency_key(idempotency_key)
        session, action = uow.session, "finance.expense.add_proof"
        expense = await visible_expense(
            session, principal, expense_id, authorizer=self._authorizer, action=action, for_update=True
        )
        await require_on(
            principal,
            expense.business_unit_id,
            Permission.FINANCE_EXPENSES_RECORD,
            resource_type=RESOURCE_TYPE,
            resource_id=expense.id,
            authorizer=self._authorizer,
            action=action,
        )
        checked = check_body(body)
        fingerprint = payload_hash({"expense_id": str(expense.id), "sha256": checked.sha256})
        known = await self._intake.replay(session, principal, idempotency_key, fingerprint)
        if known is not None:
            return await self._shown(uow, expense), known.id
        there = await session.scalar(
            select(func.count()).select_from(ExpenseFile).where(ExpenseFile.expense_id == expense.id)
        )
        if (there or 0) >= PROOFS_MAX:
            raise Conflict("A cost has at most five proofs.", code="TOO_MANY_PROOFS")
        file, made = await self._intake.take(
            uow,
            principal,
            checked,
            business_unit_id=await self._filed_under(uow, expense),
            purpose=PURPOSE,
            idempotency_key=idempotency_key,
            fingerprint=fingerprint,
        )
        if made:
            session.add(
                ExpenseFile(
                    file_id=file.id,
                    business_unit_id=expense.business_unit_id,
                    expense_id=expense.id,
                    added_by=principal.user_id,
                    added_at=self._clock.now(),
                )
            )
            await session.flush()
            self._audit(uow, principal, expense, file, "proof_added")
        return await self._shown(uow, expense), file.id

    async def download_url(
        self, uow: UnitOfWork, principal: Principal, expense_id: uuid.UUID, file_id: uuid.UUID
    ) -> SignedUrl:
        """For whoever reads the cost, once the file is CLEAN (409 ``PROOF_NOT_CLEAN``). Audited, without the
        URL."""
        session = uow.session
        expense = await visible_expense(
            session, principal, expense_id, authorizer=self._authorizer, action="finance.expense.proof_url"
        )
        file: ClientDocumentFile | None = await session.scalar(
            select(ClientDocumentFile)
            .join(ExpenseFile, ExpenseFile.file_id == ClientDocumentFile.id)
            .where(ExpenseFile.expense_id == expense.id, ClientDocumentFile.id == file_id)
        )
        if file is None or file.storage_key is None:
            raise NotFound()
        if file.scan_status != ScanStatus.CLEAN.value:
            raise Conflict("The file has not passed its scan.", code="PROOF_NOT_CLEAN")
        signed = await self._media_urls.client_document_url(
            principal, key=file.storage_key, content_type=file.mime_type, filename=proof_filename(file)
        )
        self._audit(uow, principal, expense, file, "proof_downloaded")
        return signed

    @staticmethod
    async def _filed_under(uow: UnitOfWork, expense: Expense) -> uuid.UUID:
        if expense.business_unit_id is not None:
            return expense.business_unit_id
        unit: uuid.UUID = (
            await uow.session.execute(select(BusinessUnit.id).where(BusinessUnit.code == CLIENT_UNIT_CODE))
        ).scalar_one()
        return unit

    @staticmethod
    async def _shown(uow: UnitOfWork, expense: Expense) -> ExpenseView:
        [view] = await expense_views(uow.session, [expense])
        return view

    @staticmethod
    def _audit(
        uow: UnitOfWork, principal: Principal, expense: Expense, file: ClientDocumentFile, step: str
    ) -> None:
        uow.record(
            event(
                principal,
                action=f"finance.expense.{step}",
                resource_type=RESOURCE_TYPE,
                resource_id=expense.id,
                business_unit_id=expense.business_unit_id,
                metadata={"file_id": str(file.id), "mime_type": file.mime_type, "sha256": file.sha256},
            )
        )

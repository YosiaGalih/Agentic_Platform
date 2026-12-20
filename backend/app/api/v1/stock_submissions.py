"""Stock submissions: requests for approval, step-up approval, and the marketplace statuses a person records
(docs/phase-3/DESIGN.md sections 5.5, 5.6 and 11). Nothing here talks to a marketplace."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Response
from fastapi.responses import Response as RawResponse

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import UserRef
from app.api.v1.stock_schemas import (
    PlatformKeyName,
    StockChecklistItemOut,
    StockPackageCsvRequest,
    StockPackageFileOut,
    StockSubmissionApprove,
    StockSubmissionChecklistOut,
    StockSubmissionCreate,
    StockSubmissionDecline,
    StockSubmissionDetailOut,
    StockSubmissionMarkAccepted,
    StockSubmissionMarkRejected,
    StockSubmissionMarkRemoved,
    StockSubmissionMarkSubmitted,
    StockSubmissionMarkUnderReview,
    StockSubmissionOut,
    StockSubmissionPageOut,
    StockSubmissionTransitionOut,
    StockSubmissionWithdraw,
    StockSubmittedMetadataOut,
    SubmissionStatusName,
)
from app.domains.stock.rules.base import PlatformKey
from app.domains.stock.submission_status import RejectionCode, SubmissionStatus
from app.domains.stock.submissions import (
    Person,
    StatusRecord,
    SubmissionDetail,
    SubmissionRequest,
    SubmissionView,
)

router = APIRouter(prefix="/stock/submissions", tags=["stock"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]


def _user(person: Person | None) -> UserRef | None:
    return None if person is None else UserRef(id=person.id, display_name=person.display_name)


def _fields(view: SubmissionView) -> dict[str, Any]:
    s = view.submission
    return {
        "id": s.id,
        "business_unit_id": s.business_unit_id,
        "item_id": s.item_id,
        "item_title": view.item_title,
        "platform_key": s.platform_key,
        "status": s.status,
        "metadata_version_id": s.metadata_version_id,
        "rule_set_version": s.rule_set_version,
        "package_filename": s.package_filename,
        "release_names": list(s.release_names),
        "file_sha256": s.file_sha256,
        "payload_hash": s.payload_hash,
        "requested_by": _user(view.requested_by),
        "requested_at": s.requested_at,
        "approved_by": _user(view.approved_by),
        "approved_at": s.approved_at,
        "decline_reason": s.decline_reason,
        "submitted_at": s.submitted_at,
        "external_asset_id": s.external_asset_id,
        "rejection_code": s.rejection_code,
        "status_note": s.status_note,
        "needs_takedown": view.needs_takedown,
        "created_at": s.created_at,
        "updated_at": s.updated_at,
        "version": s.version,
    }


def submission_out(view: SubmissionView) -> StockSubmissionOut:
    return StockSubmissionOut(**_fields(view))


def submission_detail_out(detail: SubmissionDetail) -> StockSubmissionDetailOut:
    s = detail.view.submission
    checklist = s.checklist
    return StockSubmissionDetailOut(
        **_fields(detail.view),
        attestations=dict(s.attestations),
        checklist=StockSubmissionChecklistOut(
            platform_key=checklist["platform_key"],
            rule_set_version=checklist["rule_set_version"],
            passed=checklist["passed"],
            items=[StockChecklistItemOut(**entry) for entry in checklist["items"]],
        ),
        rights_blocks=[block.value for block in detail.rights_blocks],
        metadata=StockSubmittedMetadataOut(
            version_number=detail.metadata.version_number,
            title=detail.metadata.title,
            description=detail.metadata.description,
            keywords=detail.metadata.keywords,
            categories=detail.metadata.categories,
        ),
        transitions=[
            StockSubmissionTransitionOut(
                from_status=step.from_status,
                to_status=step.to_status,
                by=UserRef(id=step.by.id, display_name=step.by.display_name),
                note=step.note,
                at=step.at,
            )
            for step in detail.transitions
        ],
    )


def _replayed(response: Response, detail: SubmissionDetail) -> StockSubmissionDetailOut:
    if detail.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return submission_detail_out(detail)


@router.get("", response_model=StockSubmissionPageOut)
async def list_submissions(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: SubmissionStatusName | None = None,
    platform_key: PlatformKeyName | None = None,
    item_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> StockSubmissionPageOut:
    """Submissions of the units the principal reads (``stock.read``), newest change first; ``item_id``
    narrows the list to one item's submissions."""
    page = await services.stock_submissions.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        status=None if status is None else SubmissionStatus(status),
        platform_key=None if platform_key is None else PlatformKey(platform_key),
        limit=limit,
        cursor=cursor,
        item_id=item_id,
    )
    return StockSubmissionPageOut(
        items=[submission_out(view) for view in page.items], next_cursor=page.next_cursor
    )


@router.post("", status_code=201, response_model=StockSubmissionDetailOut)
async def request_submission(
    body: StockSubmissionCreate,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> StockSubmissionDetailOut:
    """Ask for approval to submit an item to a marketplace (``stock.edit``). 409: ``ITEM_ARCHIVED``,
    ``PLATFORM_DISABLED``, ``RIGHTS_BLOCKED``, ``NO_METADATA``, ``METADATA_NOT_HUMAN``, ``METADATA_CHANGED``,
    ``RULES_CHANGED``, ``CHECKLIST_FAILED``, ``ATTESTATION_MISSING``, ``SUBMISSION_OPEN_EXISTS``,
    ``IDEMPOTENCY_KEY_REUSED``. A retry with the same ``Idempotency-Key`` returns the same submission (header
    ``Idempotent-Replayed: true``)."""
    detail = await services.stock_submissions.request(
        uow,
        principal,
        SubmissionRequest(
            item_id=body.item_id,
            platform_key=PlatformKey(body.platform_key),
            metadata_version_id=body.metadata_version_id,
            rule_set_version=body.rule_set_version,
            attestations=body.attestations,
        ),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return _replayed(response, detail)


@router.post(
    "/package/csv",
    response_class=RawResponse,
    responses={200: {"content": {"text/csv": {}}, "description": "The marketplace CSV, as an attachment."}},
)
async def export_package_csv(
    body: StockPackageCsvRequest, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RawResponse:
    """The marketplace CSV of 1-500 ``APPROVED_TO_SUBMIT`` submissions of one unit (``stock.edit``). 409:
    ``MIXED_UNITS``, ``MIXED_PLATFORMS``, ``NOT_APPROVED`` and ``RIGHTS_BLOCKED`` (per submission in
    ``field_errors``), ``PACKAGE_CSV_TOO_LARGE`` (over 1 MB: choose fewer)."""
    exported = await services.stock_packages.csv(
        uow, principal, platform_key=PlatformKey(body.platform_key), submission_ids=body.submission_ids
    )
    await uow.commit()
    return RawResponse(
        content=exported.content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{exported.filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/{submission_id}", response_model=StockSubmissionDetailOut)
async def get_submission(
    submission_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockSubmissionDetailOut:
    return submission_detail_out(await services.stock_submissions.get(uow, principal, submission_id))


@router.post("/{submission_id}/approve", response_model=StockSubmissionDetailOut)
async def approve_submission(
    submission_id: uuid.UUID,
    body: StockSubmissionApprove,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> StockSubmissionDetailOut:
    """READY_FOR_APPROVAL -> APPROVED_TO_SUBMIT (``stock.approve``, MFA within 15 minutes: 401
    ``STEP_UP_REQUIRED``). 409: ``PAYLOAD_CHANGED``, ``SELF_APPROVAL``, ``ITEM_ARCHIVED``,
    ``PLATFORM_DISABLED``, ``RIGHTS_BLOCKED``, ``CHECKLIST_FAILED``, ``ATTESTATION_MISSING``,
    ``INVALID_SUBMISSION_TRANSITION``."""
    detail = await services.stock_submissions.approve(
        uow, principal, submission_id, payload_hash=body.payload_hash
    )
    await uow.commit()
    return submission_detail_out(detail)


@router.post("/{submission_id}/decline", response_model=StockSubmissionDetailOut)
async def decline_submission(
    submission_id: uuid.UUID,
    body: StockSubmissionDecline,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> StockSubmissionDetailOut:
    """READY_FOR_APPROVAL -> DECLINED with a reason (``stock.approve``)."""
    detail = await services.stock_submissions.decline(uow, principal, submission_id, reason=body.reason)
    await uow.commit()
    return submission_detail_out(detail)


@router.post("/{submission_id}/withdraw", response_model=StockSubmissionDetailOut)
async def withdraw_submission(
    submission_id: uuid.UUID,
    body: StockSubmissionWithdraw,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> StockSubmissionDetailOut:
    """READY_FOR_APPROVAL or APPROVED_TO_SUBMIT -> WITHDRAWN (``stock.edit``)."""
    detail = await services.stock_submissions.withdraw(uow, principal, submission_id, reason=body.reason)
    await uow.commit()
    return submission_detail_out(detail)


async def _record(
    services: ServicesDep,
    uow: UowDep,
    principal: PrincipalDep,
    submission_id: uuid.UUID,
    record: StatusRecord,
    idempotency_key: str,
    response: Response,
) -> StockSubmissionDetailOut:
    detail = await services.stock_submissions.record_status(
        uow, principal, submission_id, record, idempotency_key=idempotency_key
    )
    await uow.commit()
    return _replayed(response, detail)


@router.post("/{submission_id}/mark-submitted", response_model=StockSubmissionDetailOut)
async def mark_submitted(
    submission_id: uuid.UUID,
    body: StockSubmissionMarkSubmitted,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> StockSubmissionDetailOut:
    """APPROVED_TO_SUBMIT -> SUBMITTED: a person uploaded the package (``stock.edit``). 409
    ``INVALID_SUBMITTED_AT`` outside approval..now."""
    record = StatusRecord(SubmissionStatus.SUBMITTED, submitted_at=body.submitted_at)
    return await _record(services, uow, principal, submission_id, record, idempotency_key, response)


@router.post("/{submission_id}/mark-under-review", response_model=StockSubmissionDetailOut)
async def mark_under_review(
    submission_id: uuid.UUID,
    body: StockSubmissionMarkUnderReview,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> StockSubmissionDetailOut:
    """SUBMITTED -> UNDER_REVIEW (``stock.edit``)."""
    record = StatusRecord(SubmissionStatus.UNDER_REVIEW)
    return await _record(services, uow, principal, submission_id, record, idempotency_key, response)


@router.post("/{submission_id}/mark-accepted", response_model=StockSubmissionDetailOut)
async def mark_accepted(
    submission_id: uuid.UUID,
    body: StockSubmissionMarkAccepted,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> StockSubmissionDetailOut:
    """SUBMITTED or UNDER_REVIEW -> ACCEPTED with the marketplace's id (``stock.edit``). 409
    ``EXTERNAL_ID_TAKEN``."""
    record = StatusRecord(SubmissionStatus.ACCEPTED, external_asset_id=body.external_asset_id)
    return await _record(services, uow, principal, submission_id, record, idempotency_key, response)


@router.post("/{submission_id}/mark-rejected", response_model=StockSubmissionDetailOut)
async def mark_rejected(
    submission_id: uuid.UUID,
    body: StockSubmissionMarkRejected,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> StockSubmissionDetailOut:
    """SUBMITTED or UNDER_REVIEW -> REJECTED with a code and the marketplace's note (``stock.edit``)."""
    record = StatusRecord(
        SubmissionStatus.REJECTED, rejection_code=RejectionCode(body.rejection_code), note=body.note
    )
    return await _record(services, uow, principal, submission_id, record, idempotency_key, response)


@router.post("/{submission_id}/mark-removed", response_model=StockSubmissionDetailOut)
async def mark_removed(
    submission_id: uuid.UUID,
    body: StockSubmissionMarkRemoved,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
) -> StockSubmissionDetailOut:
    """ACCEPTED -> REMOVED: the clip was taken down (``stock.edit``)."""
    record = StatusRecord(SubmissionStatus.REMOVED, note=body.note)
    return await _record(services, uow, principal, submission_id, record, idempotency_key, response)


@router.post("/{submission_id}/package/file-url", response_model=StockPackageFileOut)
async def package_file_url(
    submission_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockPackageFileOut:
    """A 5-minute signed URL of the clip, saved as the package name (``stock.edit``; counts against the
    hourly full-resolution quota: 429 ``RATE_LIMITED``). 409: ``NOT_APPROVED`` (only APPROVED_TO_SUBMIT or
    SUBMITTED), ``RIGHTS_BLOCKED``."""
    issued = await services.stock_packages.file_url(uow, principal, submission_id)
    await uow.commit()
    return StockPackageFileOut(
        url=issued.signed.url,
        expires_at=issued.signed.expires_at,
        expires_in_seconds=issued.signed.expires_in_seconds,
        filename=issued.filename,
    )

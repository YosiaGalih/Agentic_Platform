"""The submission state machine and the payload an approval binds (docs/phase-3/DESIGN.md section 5.6).

Pure code: the service reads and locks the rows, this module decides which moves exist and what an approval
covers. The payload hash is the SHA-256 of the canonical JSON of the submission's id, marketplace, rule set
version, the clip file's SHA-256, the metadata version's id and content hash, the attestations and the
package filename: an approver approves exactly that, and a changed fact is a different hash.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol

from app.core.errors import Conflict
from app.domains.agents.canonical import payload_hash


class SubmissionStatus(StrEnum):
    READY_FOR_APPROVAL = "READY_FOR_APPROVAL"
    APPROVED_TO_SUBMIT = "APPROVED_TO_SUBMIT"
    DECLINED = "DECLINED"
    WITHDRAWN = "WITHDRAWN"
    SUBMITTED = "SUBMITTED"
    UNDER_REVIEW = "UNDER_REVIEW"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    REMOVED = "REMOVED"


class RejectionCode(StrEnum):
    TECHNICAL_QUALITY = "TECHNICAL_QUALITY"
    METADATA = "METADATA"
    SIMILAR_CONTENT = "SIMILAR_CONTENT"
    RELEASE_MISSING = "RELEASE_MISSING"
    IP_TRADEMARK = "IP_TRADEMARK"
    AI_POLICY = "AI_POLICY"
    OTHER = "OTHER"


_S = SubmissionStatus
SUBMISSION_TRANSITIONS: Mapping[SubmissionStatus, frozenset[SubmissionStatus]] = MappingProxyType(
    {
        _S.READY_FOR_APPROVAL: frozenset({_S.APPROVED_TO_SUBMIT, _S.DECLINED, _S.WITHDRAWN}),
        _S.APPROVED_TO_SUBMIT: frozenset({_S.WITHDRAWN, _S.SUBMITTED}),
        _S.SUBMITTED: frozenset({_S.UNDER_REVIEW, _S.ACCEPTED, _S.REJECTED}),
        _S.UNDER_REVIEW: frozenset({_S.ACCEPTED, _S.REJECTED}),
        _S.ACCEPTED: frozenset({_S.REMOVED}),
        _S.DECLINED: frozenset(),
        _S.WITHDRAWN: frozenset(),
        _S.REJECTED: frozenset(),
        _S.REMOVED: frozenset(),
    }
)
# At most one of these per item and marketplace (the partial unique index of migration 0005); a closed
# submission lets a revision start.
OPEN_STATUSES = frozenset(
    {_S.READY_FOR_APPROVAL, _S.APPROVED_TO_SUBMIT, _S.SUBMITTED, _S.UNDER_REVIEW, _S.ACCEPTED}
)


def require_submission_transition(current: SubmissionStatus, target: SubmissionStatus) -> None:
    if target not in SUBMISSION_TRANSITIONS[current]:
        raise Conflict(
            f"A submission cannot move from {current.value} to {target.value}.",
            code="INVALID_SUBMISSION_TRANSITION",
        )


class PayloadFacts(Protocol):
    @property
    def id(self) -> uuid.UUID: ...

    @property
    def platform_key(self) -> str: ...

    @property
    def rule_set_version(self) -> str: ...

    @property
    def metadata_version_id(self) -> uuid.UUID: ...

    @property
    def attestations(self) -> Mapping[str, Any]: ...

    @property
    def package_filename(self) -> str: ...

    @property
    def release_names(self) -> Sequence[str]: ...


def submission_payload_hash(submission: PayloadFacts, item_version_sha256: str, metadata_hash: str) -> str:
    """What an approver approves: recomputed from the stored rows at approval and compared with the hash the
    approver's screen showed."""
    return payload_hash(
        {
            "submission_id": str(submission.id),
            "platform_key": submission.platform_key,
            "rule_set_version": submission.rule_set_version,
            "file_sha256": item_version_sha256,
            "metadata_version_id": str(submission.metadata_version_id),
            "metadata_hash": metadata_hash,
            "attestations": dict(submission.attestations),
            "package_filename": submission.package_filename,
            "release_names": list(submission.release_names),
        }
    )

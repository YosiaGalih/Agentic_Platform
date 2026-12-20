"""The submission state machine, its payload hash and the package filename (docs/phase-3/DESIGN.md sections
5.6 and 5.7)."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

import pytest
from app.core.errors import Conflict
from app.domains.stock.package import package_filename
from app.domains.stock.submission_status import (
    OPEN_STATUSES,
    SUBMISSION_TRANSITIONS,
    RejectionCode,
    SubmissionStatus,
    require_submission_transition,
    submission_payload_hash,
)

S = SubmissionStatus

# DESIGN section 5.6, row by row.
ALLOWED = {
    (S.READY_FOR_APPROVAL, S.APPROVED_TO_SUBMIT),
    (S.READY_FOR_APPROVAL, S.DECLINED),
    (S.READY_FOR_APPROVAL, S.WITHDRAWN),
    (S.APPROVED_TO_SUBMIT, S.WITHDRAWN),
    (S.APPROVED_TO_SUBMIT, S.SUBMITTED),
    (S.SUBMITTED, S.UNDER_REVIEW),
    (S.SUBMITTED, S.ACCEPTED),
    (S.UNDER_REVIEW, S.ACCEPTED),
    (S.SUBMITTED, S.REJECTED),
    (S.UNDER_REVIEW, S.REJECTED),
    (S.ACCEPTED, S.REMOVED),
}


def test_the_statuses_and_rejection_codes_are_the_designs() -> None:
    assert [status.value for status in S] == [
        "READY_FOR_APPROVAL",
        "APPROVED_TO_SUBMIT",
        "DECLINED",
        "WITHDRAWN",
        "SUBMITTED",
        "UNDER_REVIEW",
        "ACCEPTED",
        "REJECTED",
        "REMOVED",
    ]
    assert [code.value for code in RejectionCode] == [
        "TECHNICAL_QUALITY",
        "METADATA",
        "SIMILAR_CONTENT",
        "RELEASE_MISSING",
        "IP_TRADEMARK",
        "AI_POLICY",
        "OTHER",
    ]


def test_the_transition_table_is_the_designs() -> None:
    assert {
        (source, target) for source, targets in SUBMISSION_TRANSITIONS.items() for target in targets
    } == ALLOWED


@pytest.mark.parametrize("source", list(S))
@pytest.mark.parametrize("target", list(S))
def test_every_pair_is_allowed_or_refused(source: SubmissionStatus, target: SubmissionStatus) -> None:
    if (source, target) in ALLOWED:
        require_submission_transition(source, target)
        return
    with pytest.raises(Conflict) as refused:
        require_submission_transition(source, target)
    assert refused.value.code == "INVALID_SUBMISSION_TRANSITION"


def test_a_closed_submission_lets_a_new_one_start() -> None:
    # One open submission per item and marketplace; DECLINED, WITHDRAWN, REJECTED and REMOVED let a
    # revision in.
    assert (
        frozenset({S.READY_FOR_APPROVAL, S.APPROVED_TO_SUBMIT, S.SUBMITTED, S.UNDER_REVIEW, S.ACCEPTED})
        == OPEN_STATUSES
    )
    for closed in (S.DECLINED, S.WITHDRAWN, S.REJECTED, S.REMOVED):
        assert not SUBMISSION_TRANSITIONS[closed]


@dataclass
class _Submission:
    id: uuid.UUID = field(default_factory=lambda: uuid.UUID("11111111-1111-4111-8111-111111111111"))
    platform_key: str = "adobe_stock"
    rule_set_version: str = "adobe_stock.video.2026-12-19"
    metadata_version_id: uuid.UUID = field(
        default_factory=lambda: uuid.UUID("22222222-2222-4222-8222-222222222222")
    )
    attestations: dict[str, Any] = field(default_factory=lambda: {"NOT_UPSCALED": True, "CATEGORY": True})
    package_filename: str = "kbt_aaaaaaaaaaaa.mp4"
    release_names: list[str] = field(default_factory=lambda: ["Rilis model A", "Rilis kedai"])


FILE = "a" * 64
META = "b" * 64


def test_the_payload_hash_is_the_sha256_of_the_canonical_payload() -> None:
    submission = _Submission()
    expected = json.dumps(
        {
            "submission_id": str(submission.id),
            "platform_key": "adobe_stock",
            "rule_set_version": "adobe_stock.video.2026-12-19",
            "file_sha256": FILE,
            "metadata_version_id": str(submission.metadata_version_id),
            "metadata_hash": META,
            "attestations": {"CATEGORY": True, "NOT_UPSCALED": True},
            "package_filename": "kbt_aaaaaaaaaaaa.mp4",
            "release_names": ["Rilis model A", "Rilis kedai"],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    assert submission_payload_hash(submission, FILE, META) == hashlib.sha256(expected.encode()).hexdigest()


@pytest.mark.parametrize(
    "change",
    [
        {"id": uuid.UUID("33333333-3333-4333-8333-333333333333")},
        {"platform_key": "shutterstock"},
        {"rule_set_version": "adobe_stock.video.2027-01-01"},
        {"metadata_version_id": uuid.UUID("44444444-4444-4444-8444-444444444444")},
        {"attestations": {"NOT_UPSCALED": True, "CATEGORY": False}},
        {"package_filename": "kbt_bbbbbbbbbbbb.mp4"},
        {"release_names": ["Rilis model B", "Rilis kedai"]},
        {"release_names": ["Rilis kedai", "Rilis model A"]},
        {"release_names": []},
    ],
)
def test_every_bound_fact_changes_the_hash(change: dict[str, Any]) -> None:
    base = submission_payload_hash(_Submission(), FILE, META)
    assert submission_payload_hash(_Submission(**change), FILE, META) != base


def test_the_file_and_the_metadata_text_are_bound_too() -> None:
    base = submission_payload_hash(_Submission(), FILE, META)
    assert submission_payload_hash(_Submission(), "c" * 64, META) != base
    assert submission_payload_hash(_Submission(), FILE, "c" * 64) != base
    # The order the attestations were sent in does not matter.
    reordered = _Submission(attestations={"CATEGORY": True, "NOT_UPSCALED": True})
    assert submission_payload_hash(reordered, FILE, META) == base


@pytest.mark.parametrize("extension", ["mp4", "mov"])
def test_the_package_filename_is_twenty_safe_characters(extension: str) -> None:
    item = uuid.UUID("5f0c8a52-1d4e-4b7a-9c3e-2a6b8d0f1e34")
    name = package_filename(item, extension)
    assert len(name) == 20
    assert re.fullmatch(r"[a-z0-9_]+\.(mp4|mov)", name)
    assert name == "kbt_" + base64.b32encode(item.bytes).decode()[:12].lower() + "." + extension
    # The database's own check (migration 0005).
    assert re.fullmatch(r"kbt_[a-z2-7]{12}\.(mp4|mov)", name)


def test_the_package_filename_is_deterministic_and_differs_per_item() -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    assert package_filename(first, "mp4") == package_filename(first, "mp4")
    assert package_filename(first, "mp4") != package_filename(second, "mp4")


@pytest.mark.parametrize("extension", ["MP4", "mkv", "", "mp4 ", "../mp4"])
def test_only_the_two_package_extensions_are_accepted(extension: str) -> None:
    with pytest.raises(ValueError, match=r"an \.mp4 or \.mov file"):
        package_filename(uuid.uuid4(), extension)

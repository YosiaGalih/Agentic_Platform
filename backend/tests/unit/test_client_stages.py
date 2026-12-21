"""Derived stages of client videos and projects (docs/phase-4/DESIGN.md section 5.5): never stored."""

from __future__ import annotations

import pytest
from app.domains.clients.stages import ProjectStage, VideoStage, project_stage, video_stage
from app.domains.creative.status import ProjectStatus

V = VideoStage
P = ProjectStage
BEFORE_REVIEW = [
    ProjectStatus.DRAFT,
    ProjectStatus.BRIEF_APPROVED,
    ProjectStatus.PLANNED,
    ProjectStatus.GENERATING,
    ProjectStatus.EDITING,
    ProjectStatus.QA,
]


@pytest.mark.parametrize(
    ("dp_paid", "expected"),
    [(False, V.MENUNGGU_DP), (True, V.SIAP_PRODUKSI)],
)
@pytest.mark.parametrize("redeemed", [False, True])
def test_an_unlinked_video_waits_for_the_down_payment(
    dp_paid: bool, redeemed: bool, expected: VideoStage
) -> None:
    assert video_stage(dp_paid=dp_paid, linked=False, studio_status=None, redeemed=redeemed) is expected


@pytest.mark.parametrize("dp_paid", [False, True])  # linked under an Owner override, the DP may still be open
@pytest.mark.parametrize("redeemed", [False, True])
@pytest.mark.parametrize("status", BEFORE_REVIEW)
def test_a_linked_video_before_review_is_in_production(
    dp_paid: bool, redeemed: bool, status: ProjectStatus
) -> None:
    assert (
        video_stage(dp_paid=dp_paid, linked=True, studio_status=status.value, redeemed=redeemed) is V.PRODUKSI
    )


@pytest.mark.parametrize("redeemed", [False, True])
def test_a_video_in_studio_review_is_in_review(redeemed: bool) -> None:
    assert video_stage(dp_paid=True, linked=True, studio_status="REVIEW", redeemed=redeemed) is V.REVIEW


@pytest.mark.parametrize("status", ["APPROVED", "DELIVERED"])
@pytest.mark.parametrize(("redeemed", "expected"), [(False, V.DISETUJUI), (True, V.TERKIRIM)])
def test_an_approved_video_is_sent_once_a_link_was_redeemed(
    status: str, redeemed: bool, expected: VideoStage
) -> None:
    assert video_stage(dp_paid=True, linked=True, studio_status=status, redeemed=redeemed) is expected


def test_an_unknown_studio_status_reads_as_production() -> None:
    assert video_stage(dp_paid=True, linked=True, studio_status="SOMETHING_NEW", redeemed=False) is V.PRODUKSI


@pytest.mark.parametrize(
    ("lifecycle", "expected"),
    [("COMPLETED", P.SELESAI), ("CANCELLED", P.DIBATALKAN)],
)
def test_a_closed_project_shows_its_lifecycle(lifecycle: str, expected: ProjectStage) -> None:
    for videos in ([V.MENUNGGU_DP], [V.TERKIRIM, V.TERKIRIM]):
        assert project_stage(lifecycle=lifecycle, dp_paid=False, all_paid=False, videos=videos) is expected


def test_an_open_project_waits_for_its_down_payment_whatever_its_videos() -> None:
    for videos in ([V.MENUNGGU_DP], [V.PRODUKSI, V.REVIEW], [V.DISETUJUI]):
        assert project_stage(lifecycle="OPEN", dp_paid=False, all_paid=False, videos=videos) is P.MENUNGGU_DP


@pytest.mark.parametrize(
    ("videos", "expected"),
    [
        ([V.SIAP_PRODUKSI, V.SIAP_PRODUKSI], P.SIAP_PRODUKSI),
        ([V.SIAP_PRODUKSI, V.REVIEW], P.SIAP_PRODUKSI),
        ([V.REVIEW, V.PRODUKSI], P.PRODUKSI),  # the earliest stage of its videos
        ([V.DISETUJUI, V.REVIEW, V.TERKIRIM], P.REVIEW),
        ([V.PRODUKSI], P.PRODUKSI),
    ],
)
def test_an_open_project_with_a_down_payment_is_at_its_earliest_video(
    videos: list[VideoStage], expected: ProjectStage
) -> None:
    for all_paid in (False, True):
        assert project_stage(lifecycle="OPEN", dp_paid=True, all_paid=all_paid, videos=videos) is expected


@pytest.mark.parametrize(
    ("videos", "all_paid", "expected"),
    [
        ([V.DISETUJUI, V.DISETUJUI], False, P.MENUNGGU_PELUNASAN),
        ([V.DISETUJUI, V.TERKIRIM], False, P.MENUNGGU_PELUNASAN),
        ([V.TERKIRIM, V.TERKIRIM], False, P.MENUNGGU_PELUNASAN),  # sent under an override, still owed
        ([V.DISETUJUI, V.DISETUJUI], True, P.SIAP_KIRIM),
        ([V.DISETUJUI, V.TERKIRIM], True, P.SIAP_KIRIM),
        ([V.TERKIRIM, V.TERKIRIM], True, P.TERKIRIM),
    ],
)
def test_once_every_video_is_approved_the_money_decides(
    videos: list[VideoStage], all_paid: bool, expected: ProjectStage
) -> None:
    assert project_stage(lifecycle="OPEN", dp_paid=True, all_paid=all_paid, videos=videos) is expected


def test_a_project_without_videos_goes_by_its_down_payment() -> None:
    assert project_stage(lifecycle="OPEN", dp_paid=False, all_paid=False, videos=[]) is P.MENUNGGU_DP
    assert project_stage(lifecycle="OPEN", dp_paid=True, all_paid=False, videos=[]) is P.SIAP_PRODUKSI


def test_an_unknown_lifecycle_is_refused() -> None:
    with pytest.raises(ValueError, match="lifecycle"):
        project_stage(lifecycle="ARCHIVED", dp_paid=True, all_paid=True, videos=[V.TERKIRIM])


def test_board_columns_follow_the_work() -> None:
    assert [stage.value for stage in ProjectStage] == [
        "MENUNGGU_DP",
        "SIAP_PRODUKSI",
        "PRODUKSI",
        "REVIEW",
        "DISETUJUI",
        "MENUNGGU_PELUNASAN",
        "SIAP_KIRIM",
        "TERKIRIM",
        "SELESAI",
        "DIBATALKAN",
    ]
    assert [stage.value for stage in VideoStage] == [
        "MENUNGGU_DP",
        "SIAP_PRODUKSI",
        "PRODUKSI",
        "REVIEW",
        "DISETUJUI",
        "TERKIRIM",
    ]

"""Derived stages of client videos and projects (docs/phase-4/DESIGN.md section 5.5).

Pure functions: nothing here is stored. The only stored state is the project's lifecycle (OPEN, COMPLETED,
CANCELLED); every stage the board shows is computed from the money state, the studio status of each linked
video and whether a delivery link of that studio project was redeemed. Enum order is the order of the work,
so "the earliest stage" is the smallest member.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum


class VideoStage(StrEnum):
    MENUNGGU_DP = "MENUNGGU_DP"
    SIAP_PRODUKSI = "SIAP_PRODUKSI"
    PRODUKSI = "PRODUKSI"
    REVIEW = "REVIEW"
    DISETUJUI = "DISETUJUI"
    TERKIRIM = "TERKIRIM"


class ProjectStage(StrEnum):
    """Board columns, left to right."""

    MENUNGGU_DP = "MENUNGGU_DP"
    SIAP_PRODUKSI = "SIAP_PRODUKSI"
    PRODUKSI = "PRODUKSI"
    REVIEW = "REVIEW"
    DISETUJUI = "DISETUJUI"  # kept for a stable interface: a project goes from REVIEW to a money stage
    MENUNGGU_PELUNASAN = "MENUNGGU_PELUNASAN"
    SIAP_KIRIM = "SIAP_KIRIM"
    TERKIRIM = "TERKIRIM"
    SELESAI = "SELESAI"
    DIBATALKAN = "DIBATALKAN"


_VIDEO_ORDER = {stage: index for index, stage in enumerate(VideoStage)}
_APPROVED_STUDIO = frozenset({"APPROVED", "DELIVERED"})


def video_stage(*, dp_paid: bool, linked: bool, studio_status: str | None, redeemed: bool) -> VideoStage:
    if not linked:
        return VideoStage.SIAP_PRODUKSI if dp_paid else VideoStage.MENUNGGU_DP
    if studio_status == "REVIEW":
        return VideoStage.REVIEW
    if studio_status in _APPROVED_STUDIO:
        return VideoStage.TERKIRIM if redeemed else VideoStage.DISETUJUI
    return VideoStage.PRODUKSI


def project_stage(
    *, lifecycle: str, dp_paid: bool, all_paid: bool, videos: Sequence[VideoStage]
) -> ProjectStage:
    if lifecycle == "COMPLETED":
        return ProjectStage.SELESAI
    if lifecycle == "CANCELLED":
        return ProjectStage.DIBATALKAN
    if lifecycle != "OPEN":
        raise ValueError(f"unknown project lifecycle {lifecycle!r}")
    if not dp_paid:
        return ProjectStage.MENUNGGU_DP
    if not videos:
        return ProjectStage.SIAP_PRODUKSI
    earliest = min(videos, key=_VIDEO_ORDER.__getitem__)
    if _VIDEO_ORDER[earliest] < _VIDEO_ORDER[VideoStage.DISETUJUI]:
        return ProjectStage(earliest.value)
    if not all_paid:
        return ProjectStage.MENUNGGU_PELUNASAN
    if earliest is VideoStage.TERKIRIM:
        return ProjectStage.TERKIRIM
    return ProjectStage.SIAP_KIRIM

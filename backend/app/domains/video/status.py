"""The states of a video, its versions and its AI steps (docs/phase-7/DESIGN.md section 5.1). The database
holds the same table of moves and says which process may make which (migrations
0009 and 0010)."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Final


class ProjectStatus(StrEnum):
    WORKING = "WORKING"  # a version is being made
    REVIEW = "REVIEW"  # a person looks at what came of it
    FINALIZING = "FINALIZING"  # the file of a final video is being made
    FINAL = "FINAL"  # it is in the library; opening the video again goes back to REVIEW


class VersionStatus(StrEnum):
    QUEUED = "QUEUED"
    PLANNING = "PLANNING"  # the script, or what a person wants changed, becomes a plan
    DESIGNING = "DESIGNING"  # the drawings that scenes share
    WRITING = "WRITING"  # the scenes
    STILLS = "STILLS"  # the sandbox draws three pictures of every scene and checks them
    REVIEWING = "REVIEWING"  # one look at those pictures
    DRAWING = "DRAWING"  # the sandbox draws the video
    READY = "READY"
    FAILED = "FAILED"  # can go on where it stopped
    CANCELLED = "CANCELLED"


class StepStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"


class FinalStatus(StrEnum):
    WORKING = "WORKING"
    DONE = "DONE"
    FAILED = "FAILED"


_S = VersionStatus
RUNNING: Final = frozenset(
    {_S.QUEUED, _S.PLANNING, _S.DESIGNING, _S.WRITING, _S.STILLS, _S.REVIEWING, _S.DRAWING}
)
FINISHED: Final = frozenset({_S.READY, _S.FAILED, _S.CANCELLED})
# A version that fails in one of these has all its scenes.
WRITTEN: Final = frozenset({_S.STILLS, _S.REVIEWING, _S.DRAWING})
_STOPS: Final = frozenset({_S.FAILED, _S.CANCELLED})
TRANSITIONS: Final[Mapping[VersionStatus, frozenset[VersionStatus]]] = {
    _S.QUEUED: _STOPS | {_S.PLANNING},
    _S.PLANNING: _STOPS | {_S.DESIGNING, _S.WRITING, _S.STILLS},
    _S.DESIGNING: _STOPS | {_S.WRITING, _S.STILLS},
    _S.WRITING: _STOPS | {_S.STILLS},
    _S.STILLS: _STOPS | {_S.REVIEWING, _S.DRAWING},
    _S.REVIEWING: _STOPS | {_S.WRITING, _S.DRAWING},
    _S.DRAWING: _STOPS | {_S.READY},
    _S.READY: frozenset({_S.DRAWING}),  # when its file was removed: drawn again, without the AI
    _S.FAILED: RUNNING,  # to where it stopped, and only there
    _S.CANCELLED: frozenset(),
}


def may_move(before: VersionStatus, after: VersionStatus) -> bool:
    return after in TRANSITIONS[before]


class Failure(StrEnum):
    PLAN_INVALID = "PLAN_INVALID"
    REVISION_INVALID = "REVISION_INVALID"
    SCENE_INVALID = "SCENE_INVALID"
    MODEL_REFUSED = "MODEL_REFUSED"
    MODEL_ERROR = "MODEL_ERROR"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    VIDEO_BUDGET_EXCEEDED = "VIDEO_BUDGET_EXCEEDED"
    VIDEO_DAILY_BUDGET_EXCEEDED = "VIDEO_DAILY_BUDGET_EXCEEDED"
    REQUESTER_NOT_AUTHORIZED = "REQUESTER_NOT_AUTHORIZED"
    ENGINE_CHANGED = "ENGINE_CHANGED"
    DRAWING_FAILED = "DRAWING_FAILED"
    DRAWING_TOO_HEAVY = "DRAWING_TOO_HEAVY"
    DRAWING_UNAVAILABLE = "DRAWING_UNAVAILABLE"
    WORKER_ERROR = "WORKER_ERROR"


# What people read; "Coba lagi" goes on with the steps that are not done.
FAILURE_TEXT: Final[Mapping[str, str]] = {
    Failure.PLAN_INVALID: "AI dua kali tidak berhasil membagi naskah menjadi adegan. Coba lagi, atau "
    "sederhanakan naskahnya.",
    Failure.REVISION_INVALID: "AI tidak menangkap apa yang harus diubah. Tulis perbaikannya lebih jelas, "
    "misalnya sebut nomor adegannya.",
    Failure.SCENE_INVALID: "AI dua kali tidak berhasil menggambar satu bagian video. Coba lagi untuk "
    "melanjutkan bagian itu saja.",
    Failure.MODEL_REFUSED: "AI menolak membuat isi ini. Ubah naskah atau permintaannya.",
    Failure.MODEL_ERROR: "Layanan AI menolak permintaan ini karena masalah teknis.",
    Failure.MODEL_UNAVAILABLE: "Layanan AI sedang tidak bisa dihubungi. Coba lagi nanti.",
    Failure.VIDEO_BUDGET_EXCEEDED: "Batas biaya untuk versi video ini tercapai. Yang sudah jadi tetap "
    "tersimpan: Owner bisa menaikkan batasnya supaya video ini dilanjutkan. Naskah yang lebih pendek lebih "
    "murah.",
    Failure.VIDEO_DAILY_BUDGET_EXCEEDED: "Batas biaya video untuk hari ini tercapai. Yang sudah jadi tetap "
    "tersimpan; lanjutkan besok.",
    Failure.REQUESTER_NOT_AUTHORIZED: "Orang yang meminta video ini tidak lagi berwenang membuat video.",
    Failure.ENGINE_CHANGED: "Mesin AI sudah diganti sejak video ini dimulai. Buat video baru.",
    Failure.DRAWING_FAILED: "Program gagal menggambar video ini. Coba lagi tanpa biaya AI; kalau tetap "
    "gagal, minta perbaikan pada adegannya.",
    Failure.DRAWING_TOO_HEAVY: "Gambarnya terlalu rumit untuk selesai dalam batas waktu. Coba lagi tanpa "
    "biaya AI; kalau tetap gagal, minta perbaikan yang membuat adegannya lebih sederhana.",
    Failure.DRAWING_UNAVAILABLE: "Bagian yang menggambar video sedang tidak bisa bekerja. Coba lagi nanti "
    "tanpa biaya AI.",
    Failure.WORKER_ERROR: "Ada masalah di aplikasi saat membuat video ini. Coba lagi.",
}


class FinalFailure(StrEnum):
    MUSIC_RIGHTS_MISSING = "MUSIC_RIGHTS_MISSING"
    MUSIC_UNAVAILABLE = "MUSIC_UNAVAILABLE"
    VIDEO_FILE_LOST = "VIDEO_FILE_LOST"
    FINAL_FAILED = "FINAL_FAILED"
    FINAL_UNAVAILABLE = "FINAL_UNAVAILABLE"
    WORKER_ERROR = "WORKER_ERROR"


# The version stays as it is: a person can ask again.
FINAL_FAILURE_TEXT: Final[Mapping[str, str]] = {
    FinalFailure.MUSIC_RIGHTS_MISSING: "Hak pakai musiknya belum dikonfirmasi atau sudah dicabut. Konfirmasi "
    "dulu di Aset, atau pilih musik lain.",
    FinalFailure.MUSIC_UNAVAILABLE: "File musiknya tidak bisa dipakai lagi. Pilih musik lain.",
    FinalFailure.VIDEO_FILE_LOST: "File video versi ini hilang atau berubah di penyimpanan. Minta satu "
    "perbaikan kecil supaya versi baru dibuat.",
    FinalFailure.FINAL_FAILED: "Program gagal menyiapkan file finalnya. Coba lagi; kalau tetap gagal, coba "
    "tanpa musik atau dengan musik lain.",
    FinalFailure.FINAL_UNAVAILABLE: "Bagian yang menyiapkan file sedang tidak bisa bekerja. Coba lagi nanti.",
    FinalFailure.WORKER_ERROR: "Ada masalah di aplikasi saat menyiapkan file final. Coba lagi.",
}

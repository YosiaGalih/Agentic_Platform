"""Request/response models of automatic video (``/api/v1/stock/videos``, docs/phase-7/DESIGN.md section 11).

Request models forbid unknown fields and bound the raw size of every value. The rules (how long a script may
be, which format fits a purpose) belong to the video service, which answers 400 ``VALIDATION_FAILED`` with one
field error per refused field."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.api.v1.schemas import RequestModel, Usd, UserRef

PurposeName = Literal["SOCIAL", "STOCK"]
FormatName = Literal["vertical", "square", "landscape"]
ProjectStatusName = Literal["WORKING", "REVIEW", "FINALIZING", "FINAL"]
VersionStatusName = Literal[
    "QUEUED",
    "PLANNING",
    "DESIGNING",
    "WRITING",
    "STILLS",
    "REVIEWING",
    "DRAWING",
    "READY",
    "FAILED",
    "CANCELLED",
]

_Seconds = Annotated[int, Field(strict=True, description="5 to 60.")]


# ---------------------------------------------------------------------- requests
class VideoCreate(RequestModel):
    business_unit_id: uuid.UUID
    script: Annotated[str, Field(max_length=16_000, description="10 to 6000 characters.")]
    purpose: PurposeName
    format: FormatName = Field(description="A video for marketplaces is landscape or vertical.")
    seconds: _Seconds | None = Field(default=None, description="Null: as long as the script needs.")


class VideoRevise(RequestModel):
    base_version_id: uuid.UUID = Field(description="The version that is changed; it stays as it is.")
    text: Annotated[str, Field(max_length=6_000, description="3 to 2000 characters.")]
    scene: Annotated[int, Field(ge=1, strict=True)] | None = Field(
        default=None, description="The scene it is about; null: the text says so."
    )


_Dollars = Annotated[str, Field(pattern=r"^[0-9]{1,3}(\.[0-9]{1,2})?$", description="Like 7.00.")]


class VideoRetry(RequestModel):
    limit_usd: _Dollars | None = Field(
        default=None,
        description="What the version may cost altogether from now on, more than it did cost. Above the "
        "limit per video it needs ``stock.videos.raise_limit`` and a recent second factor. Null: as it is.",
    )


class VideoFinalize(RequestModel):
    """What the person who watched it says; each has to be true. The media worker makes the file."""

    watched: bool = Field(strict=True, description="They watched it to the end.")
    nobody_elses: bool = Field(strict=True, description="No brand, character or face of others is in it.")
    knows_ai: bool = Field(strict=True, description="They know that it is AI content.")
    no_writing: bool = Field(
        default=False,
        strict=True,
        description="No writing or logo is in it; needed for a clip for marketplaces.",
    )
    music_asset_id: uuid.UUID | None = Field(
        default=None, description="A sound of the library with confirmed rights; never for marketplaces."
    )


class VideoEstimateRequest(RequestModel):
    business_unit_id: uuid.UUID
    seconds: _Seconds | None = None
    base_version_id: uuid.UUID | None = Field(default=None, description="For a revision of this version.")


# ---------------------------------------------------------------------- responses
class VideoSceneOut(BaseModel):
    position: int
    state: Literal["WAITING", "WRITING", "WRITTEN"]
    description: str
    seconds: float
    action: str = Field(description="Against the version it revises.")
    source_position: int | None


class VideoNoteOut(BaseModel):
    """Something that was seen in the pictures and is still there."""

    scene: int
    note: str
    code: str | None = Field(description="Null: the review of the AI said it, not a check.")


class VideoVersionOut(BaseModel):
    id: uuid.UUID
    number: int
    base_number: int | None
    instruction: str | None
    instruction_scene: int | None
    status: VersionStatusName
    failure_code: str | None
    failure_message: str | None = Field(description="Why it stopped, for people.")
    can_cancel: bool
    can_retry: bool = Field(description="It goes on where it stopped; what is finished is not paid again.")
    can_revise: bool
    can_finalize: bool
    can_redraw: bool = Field(description="Its file was removed to save room; drawing it again costs no AI.")
    file_removed: bool
    renderer: str | None = Field(
        description="The drawing program; another one may draw a little differently."
    )
    simulated: bool = Field(description="Made without AI, to try the application out.")
    scenes: list[VideoSceneOut]
    notes: list[VideoNoteOut]
    review: Literal["PENDING", "DONE", "SKIPPED", "NOT_NEEDED"]
    omitted: str | None = Field(description="What of the script did not fit.")
    cost_usd: Usd = Field(description="Of the AI; a running call counts with the most it can cost.")
    limit_usd: Usd = Field(description="What it may cost altogether.")
    may_reach_usd: Usd | None = Field(
        description="It stopped for its limit, and up to here that can be raised (``retry``)."
    )
    duration_seconds: float | None
    size_bytes: int | None
    requested_by: UserRef
    created_at: datetime
    finished_at: datetime | None


class VideoFinalOut(BaseModel):
    """A version that became final: the file is an asset of the library (watch, download, rights)."""

    id: uuid.UUID
    version_id: uuid.UUID
    version_number: int
    simulated: bool = Field(description="Never a stock item and never published.")
    status: Literal["WORKING", "DONE", "FAILED"]
    failure_code: str | None
    failure_message: str | None
    asset_id: uuid.UUID | None
    asset_version_id: uuid.UUID | None
    asset_row_version: int | None = Field(description="``expected_version`` of a decision on its rights.")
    rights_status: Literal["UNCONFIRMED", "CONFIRMED", "REVOKED"] | None
    archived: bool
    stock_item_id: uuid.UUID | None
    music_asset_id: uuid.UUID | None
    music_title: str | None
    requested_by: UserRef
    created_at: datetime
    finished_at: datetime | None


class VideoOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str | None = Field(description="From the plan of the AI; null until there is one.")
    script: str
    purpose: PurposeName
    format: FormatName
    seconds: int | None = Field(description="What was asked for.")
    status: ProjectStatusName
    ai_paused: bool = Field(description="Nothing goes on until an Owner or Administrator switches it on.")
    created_by: UserRef
    created_at: datetime
    updated_at: datetime
    can_reopen: bool
    finals: list[VideoFinalOut] = Field(description="Newest first.")
    versions: list[VideoVersionOut] = Field(description="Newest first.")


class VideoLatestOut(BaseModel):
    id: uuid.UUID
    number: int
    status: VersionStatusName
    failure_code: str | None


class VideoItemOut(BaseModel):
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str | None
    purpose: PurposeName
    format: FormatName
    status: ProjectStatusName
    created_by: UserRef
    created_at: datetime
    updated_at: datetime
    latest: VideoLatestOut


class VideoPageOut(BaseModel):
    items: list[VideoItemOut]
    next_cursor: str | None


class VideoEstimateOut(BaseModel):
    low_usd: Usd
    high_usd: Usd
    basis: Literal["TABLE", "AVERAGE", "SIMULATED"] = Field(
        description="An estimate, the average of finished videos like it, or the simulator, which is free."
    )
    version_limit_usd: Usd
    daily_limit_usd: Usd
    spent_today_usd: Usd = Field(description="With what running calls can still cost.")


# ---------------------------------------------------------------------- captions
class VideoCaptionRequest(RequestModel):
    platform: Literal["facebook", "tiktok"]


class VideoCaptionOut(BaseModel):
    id: uuid.UUID
    version_id: uuid.UUID
    platform: Literal["facebook", "tiktok"]
    status: Literal["PENDING", "RUNNING", "DONE", "FAILED"]
    caption: str | None
    hashtags: list[str]
    error_code: str | None
    error: str | None = Field(description="Why there is no draft, for people.")
    created_at: datetime

"""The copy of a photo that goes out (docs/phase-8/DESIGN.md section 8; IMPLEMENTATION_PLAN.md, decision 5):
the size it gets, the command that makes it, the job it may be asked in, and what the worker accepts as a
picture and nothing else. ``tests/integration/test_photo_copies.py`` makes real ones in the real sandbox."""

from __future__ import annotations

import io
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from app.domains.media.errors import MediaRejected, SandboxResultInvalid
from app.domains.media.jpeg import picture_size
from app.domains.media.photo_copy import copy_steps, judged_copy
from app.media_sandbox import commands, photo
from app.media_sandbox.protocol import JobEnvelope, JobResult, SandboxLimits
from PIL import Image
from pydantic import ValidationError

SOURCE = Path("/spool/jobs/x/in/photo")
TARGET = Path("/spool/jobs/x/out/photo.jpg")


# ---------------------------------------------------------------------- size and command
@pytest.mark.parametrize(
    ("shown", "made"),
    [
        ((1080, 1350), (1080, 1350)),
        ((4000, 3000), (2160, 1620)),
        ((3000, 4000), (1620, 2160)),
        ((8192, 8), (2160, 2)),
        ((51, 61), (52, 60)),
        ((1, 1), (2, 2)),
    ],
)
def test_a_copy_keeps_the_shape_and_is_never_larger_than_needed(
    shown: tuple[int, int], made: tuple[int, int]
) -> None:
    assert photo.copy_size(*shown) == made


def test_the_command_is_made_of_fixed_tokens_and_numbers() -> None:
    argv = photo.copy_argv(SOURCE, TARGET, "jpeg_pipe", (1620, 2160), 1234)
    assert argv[0] == commands.FFMPEG
    graph = argv[argv.index("-filter_complex") + 1]
    assert "color=white:s=1620x2160" in graph
    assert "scale=1620:2160" in graph
    assert argv[argv.index("-map_metadata") + 1] == "-1"
    assert "+bitexact" in argv  # or the encoder signs the file
    assert argv[argv.index("-frames:v") + 1] == "1"
    assert argv[-1] == commands.file_url(TARGET)


# ---------------------------------------------------------------------- the job
def envelope(steps: list[dict[str, Any]]) -> JobEnvelope:
    document = {"version": 1, "job_id": str(uuid.uuid4()), "steps": steps, "limits": {}}
    return JobEnvelope.model_validate_json(json.dumps(document))


PROBE = {"op": "probe", "input": "photo", "demuxer": "png_pipe", "expected_kind": "IMAGE"}
COPY = {"op": "photo_copy", "input": "photo", "demuxer": "png_pipe"}


def test_a_copy_is_a_job_of_its_own_after_the_probe_of_its_photo() -> None:
    assert envelope([PROBE, COPY])
    assert list(copy_steps("png")) == list(envelope([PROBE, COPY]).steps)
    for steps in (
        [COPY],
        [COPY, PROBE],
        [PROBE, COPY, COPY],
        [PROBE, {**COPY, "demuxer": "jpeg_pipe"}],
        [PROBE, {**COPY, "input": "other"}],
        [{**PROBE, "demuxer": "mov", "expected_kind": "VIDEO"}, {**COPY, "demuxer": "mov"}],
    ):
        with pytest.raises(ValidationError):
            envelope(steps)


def test_a_photo_the_library_does_not_know_is_refused() -> None:
    with pytest.raises(MediaRejected, match="PHOTO_SOURCE_INVALID"):
        copy_steps("gif")


# ---------------------------------------------------------------------- what the worker accepts
def jpeg(**options: Any) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 30, 30)).save(out, "JPEG", **options)
    return out.getvalue()


def test_a_plain_jpeg_is_a_picture() -> None:
    assert picture_size(io.BytesIO(jpeg())) == (40, 30)


def with_place() -> bytes:
    exif = Image.Exif()
    exif.get_ifd(0x8825)[2] = (6.0, 10.0, 30.0)
    return jpeg(exif=exif)


@pytest.mark.parametrize(
    "data",
    [
        with_place(),
        jpeg(comment=b"kamera saya"),
        jpeg(icc_profile=b"x" * 200),
        jpeg(progressive=True),
        jpeg() + b"<html>",
        jpeg()[:-2],
        jpeg()[:60],
        b"\xff\xd8\xff",
        b"",
        b"\x89PNG\r\n\x1a\n" + b"0" * 100,
    ],
    ids=["gps", "comment", "icc", "progressive", "tail", "cut", "short", "head", "empty", "png"],
)
def test_anything_but_a_plain_picture_is_a_fault_of_the_sandbox(data: bytes) -> None:
    with pytest.raises(SandboxResultInvalid):
        picture_size(io.BytesIO(data))


def answer(*, probe: str = "OK", copy: str = "OK", size: tuple[int, int] = (4000, 3000)) -> JobResult:
    report = {
        "format_name": "png_pipe",
        "stream_count": 1,
        "streams": [{"index": 0, "codec_type": "video", "codec_name": "png", "width": 1, "height": 1}],
        "display_width": size[0],
        "display_height": size[1],
        "rotation": 0,
        "has_audio": False,
        "hdr": False,
        "duration_s": None,
        "fps": None,
    }
    document = {
        "version": 1,
        "job_id": str(uuid.uuid4()),
        "code": "OK",
        "steps": [
            {"op": "probe", "ok": probe == "OK", "code": probe, "report": report if probe == "OK" else {}},
            {"op": "photo_copy", "ok": copy == "OK", "code": copy},
        ],
    }
    return JobResult.model_validate_json(json.dumps(document))


def test_the_worker_says_itself_how_large_the_copy_must_be() -> None:
    assert judged_copy(answer()) == (2160, 1620)
    with pytest.raises(MediaRejected, match="IMAGE_TOO_LARGE"):
        judged_copy(answer(probe="IMAGE_TOO_LARGE", copy="SKIPPED"))
    with pytest.raises(MediaRejected, match="PHOTO_TIMEOUT"):
        judged_copy(answer(copy="PHOTO_TIMEOUT"))
    with pytest.raises(SandboxResultInvalid):
        judged_copy(answer(size=(SandboxLimits().image_max_side + 1, 10)))

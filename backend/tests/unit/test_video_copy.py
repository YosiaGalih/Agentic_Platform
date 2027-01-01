"""The copy of a video that goes out (docs/phase-10/DESIGN.md section 6): the command that makes it, the job
it may be asked in, and what the worker accepts as pictures and sound and nothing else.
``tests/integration/test_video_copies.py`` makes real ones in the real sandbox."""

from __future__ import annotations

import io
import json
import struct
import uuid
from pathlib import Path
from typing import Any

import pytest
from app.domains.media.container import names_a_place, require_plain
from app.domains.media.errors import MediaRejected, SandboxResultInvalid
from app.domains.media.limits import CLAMAV_MAX_FILE_BYTES
from app.domains.media.video_copy import copy_steps, judged_copy
from app.media_sandbox import commands, video_copy
from app.media_sandbox.protocol import JobEnvelope, JobResult
from pydantic import ValidationError

SOURCE = Path("/spool/jobs/x/in/video")
TARGET = Path("/spool/jobs/x/out/video-copy")
PHONE = Path(__file__).parents[1] / "fixtures" / "media" / "clip_phone.mov"


# ---------------------------------------------------------------------- the command
def value_of(argv: list[str], option: str) -> str:
    return argv[argv.index(option) + 1]


@pytest.mark.parametrize(
    ("codec", "container", "filter_"),
    [("h264", "mp4", "filter_units=remove_types=6"), ("hevc", "mov", "filter_units=remove_types=39-40")],
)
def test_pictures_and_sound_are_copied_and_nothing_else(codec: str, container: str, filter_: str) -> None:
    argv = video_copy.copy_argv(SOURCE, TARGET, codec, container, 1234)
    assert argv[0] == commands.FFMPEG
    assert [argv[at + 1] for at, word in enumerate(argv) if word == "-map"] == ["0:V:0", "0:a:0?"]
    assert (value_of(argv, "-c"), value_of(argv, "-bsf:v"), argv[-4:]) == (
        "copy",
        filter_,
        ["-f", container, "-n", commands.file_url(TARGET)],
    )
    assert (value_of(argv, "-map_metadata"), value_of(argv, "-map_chapters")) == ("-1", "-1")
    assert "+bitexact" in argv


def test_a_codec_without_messages_between_its_pictures_needs_no_filter() -> None:
    assert "-bsf:v" not in video_copy.copy_argv(SOURCE, TARGET, "prores", "mov", 1234)


def test_a_copy_is_never_larger_than_the_scanner_reads() -> None:
    assert video_copy.OUTPUT_LIMIT_BYTES == CLAMAV_MAX_FILE_BYTES


# ---------------------------------------------------------------------- the job
def envelope(steps: list[dict[str, Any]]) -> JobEnvelope:
    document = {"version": 1, "job_id": str(uuid.uuid4()), "steps": steps, "limits": {}}
    return JobEnvelope.model_validate_json(json.dumps(document))


PROBE = {"op": "probe", "input": "video", "demuxer": "mov", "expected_kind": "VIDEO"}
COPY = {"op": "video_copy", "input": "video", "container": "mov"}


def test_a_copy_is_a_job_of_its_own_after_the_probe_of_its_video() -> None:
    assert list(copy_steps("mov")) == list(envelope([PROBE, COPY]).steps)
    assert copy_steps("mp4")[1].container == "mp4"
    for steps in (
        [COPY],
        [COPY, PROBE],
        [PROBE, COPY, COPY],
        [PROBE, {**COPY, "input": "other"}],
        [PROBE, {**COPY, "container": "matroska"}],
        [{**PROBE, "expected_kind": "AUDIO"}, COPY],
    ):
        with pytest.raises(ValidationError):
            envelope(steps)


@pytest.mark.parametrize("extension", ["png", "m4a", "mkv"])
def test_what_is_no_video_of_the_library_is_refused(extension: str) -> None:
    with pytest.raises(MediaRejected, match="VIDEO_SOURCE_INVALID"):
        copy_steps(extension)


# ---------------------------------------------------------------------- what the sandbox says
def stream(index: int, codec_type: str, codec: str, **more: Any) -> dict[str, Any]:
    return {"index": index, "codec_type": codec_type, "codec_name": codec, **more}


PICTURES = stream(0, "video", "h264", width=320, height=240)
SOUND = stream(1, "audio", "aac", channels=2)
PLACES = stream(2, "data", "bin_data")


def report(*streams: dict[str, Any], **changed: Any) -> dict[str, Any]:
    return {
        "format_name": "mov",
        "stream_count": len(streams),
        "streams": list(streams),
        "display_width": 240,
        "display_height": 320,
        "rotation": 90,
        "has_audio": any(one["codec_type"] == "audio" for one in streams),
        "hdr": False,
        "duration_s": 2.0,
        "fps": 30.0,
        **changed,
    }


def answer(made: dict[str, Any], *, probe: str = "OK", copy: str = "OK") -> JobResult:
    before = report(PICTURES, SOUND, PLACES)
    document = {
        "version": 1,
        "job_id": str(uuid.uuid4()),
        "code": "OK",
        "steps": [
            {"op": "probe", "ok": probe == "OK", "code": probe, "report": before if probe == "OK" else {}},
            {"op": "video_copy", "ok": copy == "OK", "code": copy, "report": {"output": made}},
        ],
    }
    return JobResult.model_validate_json(json.dumps(document))


def test_the_copy_is_shown_as_the_video_was() -> None:
    assert judged_copy(answer(report(PICTURES, SOUND))) == (240, 320)


@pytest.mark.parametrize(
    "made",
    [
        report(PICTURES, SOUND, PLACES),
        report(PICTURES),
        report(PICTURES, SOUND, {**SOUND, "index": 2}),
        report({**PICTURES, "codec_name": "hevc"}, SOUND),
        report({**PICTURES, "width": 640}, SOUND),
        report(PICTURES, SOUND, rotation=0),
        report(PICTURES, SOUND, duration_s=0.5),
        report(PICTURES, SOUND, duration_s=None),
        {"format_name": "mov"},
    ],
    ids=["data", "mute", "two-sounds", "codec", "size", "turned", "cut", "endless", "broken"],
)
def test_a_copy_that_is_not_the_same_video_is_a_fault_of_the_sandbox(made: dict[str, Any]) -> None:
    with pytest.raises(SandboxResultInvalid):
        judged_copy(answer(made))


@pytest.mark.parametrize(
    ("steps", "code"), [({"probe": "TOO_LONG"}, "TOO_LONG"), ({"copy": "VIDEO_FAILED"}, "VIDEO_FAILED")]
)
def test_a_step_that_failed_says_why(steps: dict[str, str], code: str) -> None:
    with pytest.raises(MediaRejected, match=code):
        judged_copy(answer(report(PICTURES, SOUND), **steps))


# ---------------------------------------------------------------------- what the file itself says
def box(label: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", 8 + len(body), label) + body


def track(handler: bytes, *, name: bytes = b"VideoHandler", made_at: int = 0, more: bytes = b"") -> bytes:
    times = struct.pack(">II", made_at, made_at)
    return box(
        b"trak",
        box(b"tkhd", bytes(4), times, bytes(76)),
        box(b"edts", box(b"elst", bytes(20))),
        box(
            b"mdia",
            box(b"mdhd", bytes(4), times, bytes(16)),
            box(b"hdlr", bytes(8), handler, bytes(12), name, b"\x00"),
            box(
                b"minf", box(b"vmhd", bytes(12)), box(b"stbl", box(b"stsd", b"avc1"), box(b"stco", bytes(8)))
            ),
        ),
        more,
    )


PICTURE_TRACK = track(b"vide")
SOUND_TRACK = track(b"soun", name=b"SoundHandler")
NO_WORDS = box(
    b"udta",
    box(b"meta", bytes(4), box(b"hdlr", bytes(8), b"mdirappl", bytes(9)), box(b"ilst")),
)


def film(*tracks: bytes, more: bytes = b"", tail: bytes = b"", made_at: int = 0, head: bytes = b"") -> bytes:
    times = struct.pack(">II", made_at, made_at)
    return b"".join(
        (
            box(b"ftyp", b"isom", bytes(4)),
            head,
            box(b"moov", box(b"mvhd", bytes(4), times, bytes(88)), *tracks, more),
            box(b"free"),
            box(b"mdat", b"pictures and sound"),
            tail,
        )
    )


@pytest.mark.parametrize(
    "data",
    [
        film(PICTURE_TRACK),
        film(PICTURE_TRACK, SOUND_TRACK, more=NO_WORDS),
        # A film of more than 4 GiB would write its length like this.
        film(PICTURE_TRACK)[:-26] + struct.pack(">I4sQ", 1, b"mdat", 34) + b"pictures and sound",
    ],
    ids=["mute", "sound", "long-length"],
)
def test_a_plain_film_is_accepted(data: bytes) -> None:
    require_plain(io.BytesIO(data))


@pytest.mark.parametrize(
    "data",
    [
        PHONE.read_bytes(),
        film(PICTURE_TRACK, more=box(b"udta", box(b"\xa9xyz", b"-06.1754+106.8272/"))),
        film(PICTURE_TRACK, more=box(b"meta", b"words")),
        film(PICTURE_TRACK, more=box(b"uuid", bytes(20))),
        film(track(b"vide", more=box(b"udta", b"words"))),
        film(track(b"vide", name=b"Rumah Budi")),
        film(track(b"vide", made_at=3_850_000_000)),
        film(PICTURE_TRACK, made_at=3_850_000_000),
        film(PICTURE_TRACK, track(b"meta", name=b"VideoHandler")),
        film(PICTURE_TRACK, PICTURE_TRACK),
        film(SOUND_TRACK),
        film(),
        film(PICTURE_TRACK, tail=b"<html>"),
        film(PICTURE_TRACK, tail=box(b"mdat", b"a second film")),
        film(PICTURE_TRACK, head=box(b"free", b"a hidden word")),
        film(PICTURE_TRACK)[:-4],
        film(PICTURE_TRACK)[:40],
        b"",
        b"\x00\x00\x00\x00",
        b"GIF89a" + bytes(40),
    ],
    ids=[
        "phone", "place", "meta", "uuid", "track-words", "track-name", "track-time", "time", "data-track",
        "two-films", "no-picture", "empty-film", "tail", "second", "padding", "cut", "short", "empty", "zero",
        "gif",
    ],
)  # fmt: skip
def test_anything_besides_pictures_and_sound_is_a_fault_of_the_sandbox(data: bytes) -> None:
    with pytest.raises(SandboxResultInvalid):
        require_plain(io.BytesIO(data))


@pytest.mark.parametrize(
    "words",
    [
        b"-06.1754+106.8272+010/",
        b"+06.1754-106.8272/",
        b"$GPRMC,081836,A,0610.52,S",
        b"$GNGGA,081836,0610.52,S",
    ],
)
@pytest.mark.parametrize("at", [0, 99, (1 << 20) - 7])
def test_a_place_written_anywhere_in_it_is_found(words: bytes, at: int) -> None:
    handle = io.BytesIO(bytes(at) + words + bytes(50))
    assert names_a_place(handle)
    assert handle.tell() == 0


def test_numbers_that_are_no_place_are_not_one() -> None:
    assert not names_a_place(io.BytesIO(b"+06.17 -106.8 crf=30.0 1.40+106 x" * 50))
    assert names_a_place(io.BytesIO(PHONE.read_bytes()))

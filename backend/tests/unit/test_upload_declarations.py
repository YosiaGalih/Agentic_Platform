"""Upload declarations: extension, MIME type and kind name one format; size, hash and file name are checked
before any URL is signed (docs/phase-2/DESIGN.md sections 5.1 and 6). Invisible characters are built with
``chr`` so the source stays ASCII (``make unicode-scan``)."""

from __future__ import annotations

from typing import Any

import pytest
from app.core.errors import ValidationFailed
from app.core.text import TextRejected
from app.domains.media.declarations import (
    FORMATS,
    MAX_FILENAME_LENGTH,
    MediaKind,
    clean_filename,
    validate_declaration,
)
from app.domains.media.limits import CLAMAV_MAX_FILE_BYTES, GIB, MIB, MediaLimits

RLO = chr(0x202E)  # right-to-left override
LRI = chr(0x2066)  # left-to-right isolate
ZWSP = chr(0x200B)  # zero width space
ZWJ = chr(0x200D)  # zero width joiner
BOM = chr(0xFEFF)
NUL = chr(0)
SHA = "a" * 64


def declare(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "kind": MediaKind.VIDEO,
        "filename": "Shot 01.mp4",
        "mime_type": "video/mp4",
        "size_bytes": 10 * MIB,
        "sha256": SHA,
        "limits": MediaLimits(),
    }
    values.update(overrides)
    return validate_declaration(**values)


def codes(exc: pytest.ExceptionInfo[ValidationFailed]) -> set[tuple[str, str]]:
    return {(error.field, error.code) for error in exc.value.field_errors or []}


def test_a_valid_video_declaration_is_normalized() -> None:
    declaration = declare()
    assert declaration.kind is MediaKind.VIDEO
    assert declaration.extension == "mp4"
    assert declaration.mime == "video/mp4"
    assert declaration.demuxer == "mov"
    assert declaration.filename == "Shot 01.mp4"
    assert declaration.size_bytes == 10 * MIB


@pytest.mark.parametrize(
    ("kind", "filename", "mime", "canonical", "demuxer"),
    [
        (MediaKind.VIDEO, "a.mov", "video/quicktime", "video/quicktime", "mov"),
        (MediaKind.IMAGE, "a.png", "image/png", "image/png", "png_pipe"),
        (MediaKind.IMAGE, "a.jpg", "image/jpeg", "image/jpeg", "jpeg_pipe"),
        (MediaKind.IMAGE, "a.jpeg", "image/jpeg", "image/jpeg", "jpeg_pipe"),
        (MediaKind.AUDIO, "a.mp3", "audio/mpeg", "audio/mpeg", "mp3"),
        (MediaKind.AUDIO, "a.mp3", "audio/mp3", "audio/mpeg", "mp3"),
        (MediaKind.AUDIO, "a.wav", "audio/x-wav", "audio/wav", "wav"),
        (MediaKind.AUDIO, "a.wav", "audio/vnd.wave", "audio/wav", "wav"),
        (MediaKind.AUDIO, "a.m4a", "audio/x-m4a", "audio/mp4", "mov"),
    ],
)
def test_every_supported_format_and_alias_maps_to_its_canonical_type(
    kind: MediaKind, filename: str, mime: str, canonical: str, demuxer: str
) -> None:
    declaration = declare(kind=kind, filename=filename, mime_type=mime, size_bytes=1)
    assert (declaration.mime, declaration.demuxer) == (canonical, demuxer)


def test_the_format_table_is_closed_and_read_only() -> None:
    assert set(FORMATS) == {"mp4", "mov", "png", "jpg", "jpeg", "mp3", "wav", "m4a"}
    with pytest.raises(TypeError):
        FORMATS["exe"] = FORMATS["mp4"]  # type: ignore[index]


def test_an_upper_case_extension_and_mime_type_are_accepted() -> None:
    declaration = declare(filename="CLIP.MP4", mime_type=" Video/MP4 ")
    assert (declaration.extension, declaration.mime, declaration.filename) == ("mp4", "video/mp4", "CLIP.MP4")


def test_a_video_file_declared_as_an_image_type_is_a_kind_mismatch() -> None:
    with pytest.raises(ValidationFailed) as exc:
        declare(filename="clip.mp4", mime_type="image/png")
    assert ("mime_type", "kind_mismatch") in codes(exc)


def test_a_declared_kind_that_does_not_match_the_extension_is_refused() -> None:
    with pytest.raises(ValidationFailed) as exc:
        declare(kind=MediaKind.IMAGE, filename="clip.mp4", mime_type="video/mp4")
    assert codes(exc) == {("kind", "kind_mismatch")}


def test_another_type_of_the_same_kind_is_a_mime_mismatch() -> None:
    with pytest.raises(ValidationFailed) as exc:
        declare(filename="clip.mp4", mime_type="video/quicktime")
    assert codes(exc) == {("mime_type", "mime_mismatch")}


@pytest.mark.parametrize(
    "filename", ["notes.txt", "setup.exe", "clip.mp4.exe", "no-extension", "clip.", ".mp4x"]
)
def test_unsupported_or_missing_extensions_are_refused(filename: str) -> None:
    with pytest.raises(ValidationFailed) as exc:
        declare(filename=filename)
    assert ("filename", "unsupported_type") in codes(exc)


def test_video_size_limit_is_the_clamav_ceiling() -> None:
    assert declare(size_bytes=CLAMAV_MAX_FILE_BYTES).size_bytes == 2 * GIB - 3
    for too_big in (CLAMAV_MAX_FILE_BYTES + 1, 2 * GIB, 2 * GIB + 1):
        with pytest.raises(ValidationFailed) as exc:
            declare(size_bytes=too_big)
        assert codes(exc) == {("size_bytes", "too_large")}


def test_the_size_limit_follows_the_extension_not_the_declared_kind() -> None:
    # An image is limited to 50 MiB even when the declared kind (wrongly) says VIDEO.
    with pytest.raises(ValidationFailed) as exc:
        declare(kind=MediaKind.VIDEO, filename="big.png", mime_type="image/png", size_bytes=50 * MIB + 1)
    assert codes(exc) == {("kind", "kind_mismatch"), ("size_bytes", "too_large")}


def test_lowered_limits_from_settings_apply() -> None:
    with pytest.raises(ValidationFailed) as exc:
        declare(size_bytes=2 * MIB, limits=MediaLimits(video_max_bytes=MIB))
    assert codes(exc) == {("size_bytes", "too_large")}


@pytest.mark.parametrize("size", [0, -1])
def test_empty_or_negative_sizes_are_invalid(size: int) -> None:
    with pytest.raises(ValidationFailed) as exc:
        declare(size_bytes=size)
    assert codes(exc) == {("size_bytes", "invalid")}


@pytest.mark.parametrize("sha", ["A" * 64, "a" * 63, "a" * 65, "g" * 64, "", " " + "a" * 63, "a" * 64 + "\n"])
def test_malformed_sha256_is_invalid(sha: str) -> None:
    with pytest.raises(ValidationFailed) as exc:
        declare(sha256=sha)
    assert codes(exc) == {("sha256", "invalid")}


def test_every_problem_is_reported_at_once() -> None:
    with pytest.raises(ValidationFailed) as exc:
        declare(filename="clip.mp4", mime_type="audio/mpeg", size_bytes=0, sha256="nope")
    assert codes(exc) == {("mime_type", "kind_mismatch"), ("size_bytes", "invalid"), ("sha256", "invalid")}


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("../../x.mp4", "x.mp4"),
        ("..\\..\\Windows\\x.mp4", "x.mp4"),
        ("/etc/passwd/x.mp4", "x.mp4"),
        ("C:\\Users\\Ana\\Desktop\\Rapat Klien.mp4", "Rapat Klien.mp4"),
        ("  two\r\nlines\t.mp4  ", "two lines .mp4"),
        ("Cafe" + chr(0x0301) + ".mp4", "Caf" + chr(0x00E9) + ".mp4"),  # NFC
        (
            "Keluarga " + chr(0x1F468) + ZWJ + chr(0x1F469) + ".jpg",
            "Keluarga " + chr(0x1F468) + ZWJ + chr(0x1F469) + ".jpg",
        ),
    ],
)
def test_file_names_keep_only_the_base_name_on_one_line(raw: str, clean: str) -> None:
    assert clean_filename(raw) == clean


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("invoice" + RLO + "4pm.exe", "bidi_control_characters"),
        (LRI + "clip.mp4", "bidi_control_characters"),
        ("clip" + ZWSP + ".mp4", "invisible_characters"),
        (BOM + "clip.mp4", "invisible_characters"),
        ("clip" + NUL + ".mp4", "control_characters"),
        ("clip" + chr(0x07) + ".mp4", "control_characters"),
        ("clip" + chr(0xD800) + ".mp4", "control_characters"),
        ("", "too_short"),
        ("   ", "too_short"),
        ("dir/", "too_short"),
        ("..", "too_short"),
        ("a" * (MAX_FILENAME_LENGTH - 3) + ".mp4", "too_long"),
    ],
)
def test_hidden_control_and_degenerate_file_names_are_refused(raw: str, code: str) -> None:
    with pytest.raises(TextRejected) as exc:
        clean_filename(raw)
    assert exc.value.code == code


def test_a_refused_file_name_is_a_field_error() -> None:
    with pytest.raises(ValidationFailed) as exc:
        declare(filename="clip" + RLO + "4pm.mp4")
    assert codes(exc) == {("filename", "bidi_control_characters")}


def test_the_longest_accepted_file_name() -> None:
    name = "a" * (MAX_FILENAME_LENGTH - 4) + ".mp4"
    assert declare(filename=name).filename == name

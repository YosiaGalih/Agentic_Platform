"""What the first bytes of an upload say it is (``app.domains.media.magic``, docs/phase-2/DESIGN.md 6.1)."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.domains.media import magic
from app.domains.media.declarations import FORMATS

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "media"


def ftyp(major: bytes, *compatible: bytes, size: int | None = None) -> bytes:
    body = major + b"\x00\x00\x02\x00" + b"".join(compatible)
    declared = len(body) + 8 if size is None else size
    return declared.to_bytes(4, "big") + b"ftyp" + body + b"\x00\x00\x00\x08free"


def head_of(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()[: magic.RESOURCE_HEADER_BYTES]


WAV = b"RIFF" + (36).to_bytes(4, "little") + b"WAVEfmt " + b"\x00" * 20
ID3_MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 20


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("clip_a.mp4", "mp4"),
        ("clip_rotated.mp4", "mp4"),
        ("music.mp3", "mp3"),
        ("photo.png", "png"),
        ("photo_rotated.jpg", "jpeg"),
    ],
)
def test_the_fixtures_are_sniffed_as_what_they_are(name: str, expected: str) -> None:
    assert magic.sniff(head_of(name)) == expected


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (ftyp(b"qt  ", b"qt  "), "mov"),
        (ftyp(b"M4A ", b"M4A ", b"mp42", b"isom"), "m4a"),
        (ftyp(b"isom", b"isom", b"iso2", b"avc1", b"mp41"), "mp4"),
        (ftyp(b"XAVC", b"XAVC", b"mp42"), "mp4"),  # Sony cameras
        (ftyp(b"abcd", b"qt  "), "mov"),  # an unknown major brand, QuickTime compatible
        (WAV, "wav"),
        (ID3_MP3, "mp3"),
        (b"\xff\xfb\x90\x64" + b"\x00" * 30, "mp3"),  # MPEG-1 layer III, 128 kbit/s, 44.1 kHz
    ],
)
def test_containers_are_named_from_their_magic_bytes(head: bytes, expected: str) -> None:
    assert magic.sniff(head) == expected


@pytest.mark.parametrize(
    "head",
    [
        b"",
        b"<!DOCTYPE html><html>",
        b"GIF89a" + b"\x00" * 30,
        b"%PDF-1.7\n" + b"\x00" * 30,
        b"PK\x03\x04" + b"\x00" * 30,  # zip
        ftyp(b"heic", b"mif1", b"heic"),  # HEIF photos share the container and are not accepted
        ftyp(b"avif", b"mif1", b"avif"),
        ftyp(b"isom", b"isom", size=15),  # an ftyp box too small to be one
        ftyp(b"isom", b"isom", size=257),  # or too large
        b"RIFF\x24\x00\x00\x00AVI LIST" + b"\x00" * 20,  # RIFF, but not WAVE
        b"ID3\x05" + b"\x00" * 30,  # an ID3 version that does not exist
        b"\xff\xf1\x50\x80" + b"\x00" * 30,  # AAC ADTS: a sync word, but not layer III
        b"\xff\xfb\xf0\x64" + b"\x00" * 30,  # bitrate index 1111 is invalid
        b"\xff\xfb\x9c\x64" + b"\x00" * 30,  # sample rate index 11 is reserved
        b"\xff\xd8",  # truncated JPEG marker
    ],
)
def test_anything_else_is_not_named(head: bytes) -> None:
    assert magic.sniff(head) is None


@pytest.mark.parametrize(
    ("extension", "sniffed", "accepted"),
    [
        ("mp4", "mp4", True),
        ("mp4", "mov", True),  # one family: phones name either way
        ("mov", "mp4", True),
        ("m4a", "m4a", True),
        ("m4a", "mp4", True),
        ("MP4", "mp4", True),
        ("jpeg", "jpeg", True),
        ("jpg", "jpeg", True),
        ("png", "png", True),
        ("mp3", "mp3", True),
        ("wav", "wav", True),
        ("mp4", "m4a", False),  # audio declared as video
        ("png", "jpeg", False),
        ("jpg", "png", False),
        ("mp3", "wav", False),
        ("wav", "mp3", False),
        ("mp4", None, False),
        ("gif", "jpeg", False),  # an extension the platform does not accept
    ],
)
def test_the_sniffed_container_must_match_the_declared_extension(
    extension: str, sniffed: str | None, accepted: bool
) -> None:
    assert magic.matches_extension(extension, sniffed) is accepted


def test_every_accepted_extension_has_a_sniffing_rule() -> None:
    assert set(FORMATS) == set(magic.SNIFFED_BY_EXTENSION)


@pytest.mark.parametrize(
    "markup",
    [
        b"<!DOCTYPE html>",
        b"<html>",
        b"<HTML>",
        b"<head>",
        b"<body onload=x>",
        b"<script>",
        b"<ScRiPt",
        b"<iframe src=x>",
        b"<object",
        b"<embed",
        b"<svg xmlns='http://www.w3.org/2000/svg'>",
    ],
)
def test_markup_in_the_resource_header_is_found(markup: bytes) -> None:
    polyglot = ftyp(b"isom", b"isom") + b"\x00" * 100 + markup + b"\x00" * 100
    assert magic.has_markup(polyglot)


def test_markup_past_the_resource_header_is_not_looked_for() -> None:
    late = b"\x00" * magic.RESOURCE_HEADER_BYTES + b"<script>"
    assert not magic.has_markup(late)
    straddling = b"\x00" * (magic.RESOURCE_HEADER_BYTES - 3) + b"<script>"
    assert not magic.has_markup(straddling)


@pytest.mark.parametrize(
    "metadata",
    [
        b'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>',
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/">',
        b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">',
    ],
)
def test_xmp_metadata_is_not_markup(metadata: bytes) -> None:
    assert not magic.has_markup(b"\xff\xd8\xff\xe1" + metadata)


@pytest.mark.parametrize("name", ["clip_a.mp4", "clip_b.mp4", "music.mp3", "photo.png", "photo_rotated.jpg"])
def test_the_fixtures_carry_no_markup(name: str) -> None:
    assert not magic.has_markup(head_of(name))

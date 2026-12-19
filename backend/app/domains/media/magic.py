"""What the first bytes of an upload say it is (docs/phase-2/DESIGN.md section 6.1).

``sniff`` names the container from its magic bytes; the media worker then requires that name to match the
extension the client declared (and the sandbox requires the declared demuxer to read it). ``has_markup``
looks for HTML or SVG in the part of a file a browser reads when it guesses a type (the "resource header" of
the WHATWG MIME Sniffing Standard): a file that a browser could take for a page is rejected even though the
edge serves every stored file with its signed type, ``nosniff`` and a sandboxing CSP.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

# WHATWG MIME Sniffing: the most bytes of a resource a browser reads to determine its type.
RESOURCE_HEADER_BYTES = 1445

# ISO base media file format (ftyp) brands. HEIF/AVIF images share the container and are not accepted.
_QUICKTIME_BRANDS = frozenset({b"qt  "})
_AUDIO_BRANDS = frozenset({b"M4A ", b"M4B "})
_MP4_BRANDS = frozenset(
    {
        *(b"iso" + bytes([digit]) for digit in b"m23456789"),  # isom, iso2 ... iso9
        b"mp41",
        b"mp42",
        b"mp71",
        b"avc1",
        b"M4V ",
        b"M4VH",
        b"M4VP",
        b"MSNV",
        b"XAVC",
        b"3gp4",
        b"3gp5",
        b"3gp6",
        b"3g2a",
        b"mmp4",
        b"CAEP",
    }
)
_MAX_FTYP_BYTES = 256

# Which sniffed containers each declared extension accepts. MP4 and QuickTime are the same family (one
# demuxer reads both, and phones name either way); an M4A may carry an MP4 brand.
SNIFFED_BY_EXTENSION: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "mp4": frozenset({"mp4", "mov"}),
        "mov": frozenset({"mp4", "mov"}),
        "m4a": frozenset({"m4a", "mp4"}),
        "png": frozenset({"png"}),
        "jpg": frozenset({"jpeg"}),
        "jpeg": frozenset({"jpeg"}),
        "mp3": frozenset({"mp3"}),
        "wav": frozenset({"wav"}),
    }
)

# Markup that makes a browser render a page, compared in lower case. XMP metadata (``<?xpacket``,
# ``<x:xmpmeta``, ``<rdf:``), which cameras and editors embed near the start of JPEG and MP4 files, is not
# markup a browser renders, so it is not listed.
_MARKUP = (
    b"<!doctype html",
    b"<html",
    b"<head",
    b"<body",
    b"<script",
    b"<iframe",
    b"<object",
    b"<embed",
    b"<svg",
)


def _iso_bmff(head: bytes) -> str | None:
    if len(head) < 16 or head[4:8] != b"ftyp":
        return None
    size = int.from_bytes(head[0:4], "big")
    if not 16 <= size <= _MAX_FTYP_BYTES:
        return None
    major = head[8:12]
    brands = {major} | {head[offset : offset + 4] for offset in range(16, min(size, len(head)) - 3, 4)}
    if major in _QUICKTIME_BRANDS:
        return "mov"
    if major in _AUDIO_BRANDS:
        return "m4a"
    if brands & _MP4_BRANDS:
        return "mp4"
    if brands & _QUICKTIME_BRANDS:
        return "mov"
    return None


def _mp3_frame(head: bytes) -> bool:
    """An MPEG audio layer III frame header (the file has no ID3 tag)."""
    if len(head) < 4 or head[0] != 0xFF or head[1] & 0xE0 != 0xE0:
        return False
    version = (head[1] >> 3) & 0b11  # 01 is reserved
    layer = (head[1] >> 1) & 0b11  # 01 is layer III; 00 (reserved) is how AAC ADTS frames start
    bitrate = head[2] >> 4  # 1111 is invalid
    sample_rate = (head[2] >> 2) & 0b11  # 11 is reserved
    return version != 0b01 and layer == 0b01 and bitrate != 0b1111 and sample_rate != 0b11


def sniff(head: bytes) -> str | None:
    """The container the bytes start with: mp4, mov, m4a, png, jpeg, mp3 or wav; None for anything else."""
    if (found := _iso_bmff(head)) is not None:
        return found
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if len(head) >= 12 and head[0:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if (len(head) >= 10 and head.startswith(b"ID3") and head[3] in (2, 3, 4)) or _mp3_frame(head):
        return "mp3"
    return None


def matches_extension(extension: str, sniffed: str | None) -> bool:
    return sniffed is not None and sniffed in SNIFFED_BY_EXTENSION.get(extension.lower(), frozenset())


def has_markup(head: bytes) -> bool:
    """True when the resource header contains HTML or SVG markup (a polyglot meant for a browser)."""
    lowered = head[:RESOURCE_HEADER_BYTES].lower()
    return any(marker in lowered for marker in _MARKUP)

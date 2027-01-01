"""What a video that goes out may be made of: pictures, at most one sound, and nothing else.

The sandbox packs the copy (``app.media_sandbox.video_copy``); this side does not take its word for it. An MP4
or QuickTime file is a tree of labelled boxes, and whatever can carry words, a place or another track has a
label of its own. So only the labels a plain film needs are accepted, every time in it must be empty, and the
names of its tracks must be the ones the packer gives. Then the whole file is searched for a place written out
in words, as phones (ISO 6709) and dashboard cameras (NMEA) do."""

from __future__ import annotations

import re
from typing import BinaryIO, Final

from app.domains.media.errors import SandboxResultInvalid

MIB: Final = 1024 * 1024
# The index of ten minutes of film is a few MiB.
_INDEX_LIMIT: Final = 64 * MIB
_PARENTS: Final = frozenset({b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf"})
_LEAVES: Final = frozenset(
    {
        b"mvhd", b"tkhd", b"mdhd", b"hdlr", b"elst", b"vmhd", b"smhd", b"dref", b"tapt", b"stsd", b"stts",
        b"stss", b"stps", b"ctts", b"cslg", b"stsc", b"stsz", b"stco", b"co64", b"sdtp", b"sgpd", b"sbgp",
    }
)  # fmt: skip
_TIMES: Final = frozenset({b"mvhd", b"tkhd", b"mdhd"})
_TRACKS: Final = ([b"vide"], [b"vide", b"soun"])
_NAMES: Final = frozenset({b"VideoHandler", b"SoundHandler", b"DataHandler"})
# What the packer writes into an MP4 that has no words: an empty list of them.
_NO_WORDS: Final = (
    b"\x00\x00\x005meta\x00\x00\x00\x00"
    b"\x00\x00\x00!hdlr\x00\x00\x00\x00\x00\x00\x00\x00mdirappl\x00\x00\x00\x00\x00\x00\x00\x00\x00"
    b"\x00\x00\x00\x08ilst"
)
# -06.1754+106.8272 and $GPRMC, $GNGGA.
_PLACE: Final = re.compile(rb"[+-]\d{2}\.\d{3,}[+-]\d{3}\.\d{3,}|\$G[A-Z](?:RMC|GGA),")
_PLACE_LENGTH: Final = 64
_CHUNK: Final = MIB


def _invalid(detail: str) -> SandboxResultInvalid:
    return SandboxResultInvalid(f"the copy of a video {detail}")


def _head(handle: BinaryIO, at: int, end: int) -> tuple[bytes, int, int]:
    """The label of the box at ``at``, where its content starts, and where it ends."""
    handle.seek(at)
    head = handle.read(16)
    length, label, start = int.from_bytes(head[:4], "big"), head[4:8], at + 8
    if length == 1:
        length, start = int.from_bytes(head[8:16], "big"), at + 16
    if len(head) < 8 or start > at + length or at + length > end:
        raise _invalid("is cut short or broken")
    return label, start, at + length


def _times_are_empty(body: bytes) -> bool:
    wide = body[:1] == b"\x01"
    return not any(body[4 : 20 if wide else 12])


def _read_index(data: bytes, tracks: list[bytes]) -> None:
    """Every box of ``moov``; ``tracks`` collects what each of its tracks holds."""
    at = 0
    while at < len(data):
        length, label = int.from_bytes(data[at : at + 4], "big"), data[at + 4 : at + 8]
        body = data[at + 8 : at + length]
        if length < 8 or len(body) != length - 8:
            raise _invalid("is cut short or broken")
        if label in _PARENTS:
            _read_index(body, tracks)
        elif label == b"udta":
            if body != _NO_WORDS:
                raise _invalid("carries words")
        elif label not in _LEAVES:
            raise _invalid("carries something besides pictures and sound")
        elif label in _TIMES and not _times_are_empty(body):
            raise _invalid("says when it was made")
        elif label == b"hdlr":
            _read_handler(body, tracks)
        at += length


def _read_handler(body: bytes, tracks: list[bytes]) -> None:
    """Version, kind (``mhlr``, ``dhlr`` or nothing), what it handles, 12 empty bytes, and a name that ends
    in a zero or, in QuickTime, starts with its length."""
    kind, handles, name = body[4:8], body[8:12], body[24:].rstrip(b"\x00")
    if name[:1] == bytes([len(name) - 1]) if name else False:
        name = name[1:]
    if name not in _NAMES:
        raise _invalid("names a track")
    if kind != b"dhlr":
        tracks.append(handles)


def require_plain(handle: BinaryIO) -> None:
    """Raises ``SandboxResultInvalid`` for anything that is not one plain film from its first byte to its
    last."""
    end = handle.seek(0, 2)
    at, found, tracks = 0, [], list[bytes]()
    while at < end:
        label, start, stop = _head(handle, at, end)
        found.append(label)
        if label == b"moov":
            if stop - start > _INDEX_LIMIT:
                raise _invalid("has an index that is too large")
            handle.seek(start)
            _read_index(handle.read(stop - start), tracks)
        elif label in (b"free", b"wide") and stop != start:
            raise _invalid("hides something in its padding")
        at = stop
    handle.seek(0)
    if sorted(label for label in found if label not in (b"free", b"wide")) != [b"ftyp", b"mdat", b"moov"]:
        raise _invalid("is not one film")
    if tracks not in _TRACKS:
        raise _invalid("has other tracks than pictures and one sound")


def names_a_place(handle: BinaryIO) -> bool:
    """Whether a place is written out anywhere in it."""
    handle.seek(0)
    kept, found = b"", False
    while not found and (chunk := handle.read(_CHUNK)):
        data = kept + chunk
        found = _PLACE.search(data) is not None
        kept = data[-_PLACE_LENGTH:]
    handle.seek(0)
    return found


__all__ = ["names_a_place", "require_plain"]

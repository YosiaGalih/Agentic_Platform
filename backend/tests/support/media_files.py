"""Media files the tests make themselves: what the fixtures of ``tests/fixtures/media`` cannot be without
breaking the rules a regenerated fixture follows (a picture glued to another one, a header that lies)."""

from __future__ import annotations

import struct
import zlib
from collections.abc import Iterator

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# The boxes on the way from the top of an MP4 to its movie, track and media headers.
_MP4_CONTAINERS = frozenset({b"moov", b"trak", b"mdia"})


def png(width: int, height: int, level: int = 0x80) -> bytes:
    """A grey PNG of ``width`` x ``height`` (``level``: 0 is black, 255 white): 8-bit greyscale, one IDAT."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    rows = (b"\x00" + bytes([level]) * width) * height  # filter type 0 before every row
    return PNG_SIGNATURE + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def claim_duration(mp4: bytes, seconds: float) -> bytes:
    """``mp4`` with its movie, track and media headers claiming ``seconds``. The samples and the edit lists
    are left alone, so the file still plays for as long as it did: only a decode tells the two apart."""
    data = bytearray(mp4)
    movie_timescale: int | None = None

    def boxes(start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
        offset = start
        while offset + 8 <= end:
            size, kind = struct.unpack_from(">I4s", data, offset)
            header = 8
            if size == 1:
                (size,) = struct.unpack_from(">Q", data, offset + 8)
                header = 16
            elif size == 0:
                size = end - offset
            if size < header or offset + size > end:
                raise ValueError("an MP4 box runs past its parent")
            yield kind, offset + header, offset + size
            offset += size

    def write(offset: int, wide: bool, value: int) -> None:
        struct.pack_into(">Q" if wide else ">I", data, offset, value)

    def patch(start: int, end: int) -> None:
        nonlocal movie_timescale
        for kind, body, box_end in boxes(start, end):
            wide = data[body] == 1  # version 1 headers carry 64-bit times
            if kind in _MP4_CONTAINERS:
                patch(body, box_end)
            elif kind in (b"mvhd", b"mdhd"):
                timescale_at, duration_at = (body + 20, body + 24) if wide else (body + 12, body + 16)
                (timescale,) = struct.unpack_from(">I", data, timescale_at)
                if kind == b"mvhd":
                    movie_timescale = timescale
                write(duration_at, wide, round(seconds * timescale))
            elif kind == b"tkhd":
                if movie_timescale is None:
                    raise ValueError("a track header before the movie header")
                write(body + 28 if wide else body + 20, wide, round(seconds * movie_timescale))

    patch(0, len(data))
    if movie_timescale is None:
        raise ValueError("no movie header")
    return bytes(data)

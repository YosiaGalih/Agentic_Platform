"""What a photo that goes out may be made of: a picture, and nothing else.

The sandbox draws the copy (``app.media_sandbox.photo``); this side does not take its word for it. A JPEG is a
row of labelled parts, and everything that can carry words, a place or a second file has a label of its own
(APP1 to APP15, COM) or stands behind the end. So only the parts a baseline picture needs are accepted, in one
scan, and the file must end where the picture does."""

from __future__ import annotations

import re
from typing import BinaryIO

from app.domains.media.errors import SandboxResultInvalid

_START = b"\xff\xd8"
_END = b"\xff\xd9"
_APP0, _SOF0, _SOS = 0xE0, 0xC0, 0xDA
# Quantisation and Huffman tables, and the restart interval.
_TABLES = frozenset({0xDB, 0xC4, 0xDD})
_JFIF = b"JFIF\x00"
_JFIF_LENGTH = 16  # with its own length; anything longer carries a thumbnail
# Inside the scan 0xFF is always followed by 0x00 (a stuffed byte) or a restart marker; anything else ends it.
_MARKER_IN_SCAN = re.compile(rb"\xff[^\x00\xd0-\xd7]")


def _invalid(detail: str) -> SandboxResultInvalid:
    return SandboxResultInvalid(f"photo.jpg {detail}")


def picture_size(handle: BinaryIO) -> tuple[int, int]:
    """Width and height of the picture in ``handle``; raises ``SandboxResultInvalid`` for anything that is
    not one plain baseline JPEG from its first byte to its last."""
    handle.seek(0)
    data = handle.read()
    handle.seek(0)
    if not data.startswith(_START):
        raise _invalid("is not a JPEG")
    at = len(_START)
    size: tuple[int, int] | None = None
    while True:
        head = data[at : at + 4]
        if len(head) < 4 or head[0] != 0xFF:
            raise _invalid("is cut short or broken")
        label, length = head[1], int.from_bytes(head[2:], "big")
        body = data[at + 4 : at + 2 + length]
        if length < 2 or len(body) != length - 2:
            raise _invalid("is cut short or broken")
        if label == _APP0:
            if at != len(_START) or length != _JFIF_LENGTH or not body.startswith(_JFIF):
                raise _invalid("carries something besides its picture")
        elif label == _SOF0:
            if size is not None or len(body) < 6:
                raise _invalid("holds more than one picture")
            size = int.from_bytes(body[3:5], "big"), int.from_bytes(body[1:3], "big")
        elif label not in _TABLES and label != _SOS:
            raise _invalid("carries something besides its picture")
        at += 2 + length
        if label == _SOS:
            break
    end = _MARKER_IN_SCAN.search(data, at)
    if size is None or 0 in size or end is None or data[end.start() :] != _END:
        raise _invalid("does not end where its picture ends")
    return size


__all__ = ["picture_size"]

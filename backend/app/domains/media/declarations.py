"""Upload declarations (docs/phase-2/DESIGN.md sections 5.1, 6 and 6.1): what a client says it will upload.

A declaration is checked before any byte is accepted: the file extension, the declared MIME type and the
declared kind must name the same format, the size must be within that kind's limit, and the SHA-256 must be
well formed. The media worker later checks the bytes against the declaration (size, hash, magic bytes,
ffprobe). The client's file name is kept only as one line of visible text: storage keys never use it.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from app.core.errors import FieldError, ValidationFailed
from app.core.text import TextRejected
from app.domains.media.limits import MediaLimits


class MediaKind(StrEnum):
    VIDEO = "VIDEO"
    IMAGE = "IMAGE"
    AUDIO = "AUDIO"


@dataclass(frozen=True, slots=True)
class FormatSpec:
    kind: MediaKind
    mime: str  # canonical type: signed into the upload URL and served back on download
    demuxer: str  # the only FFmpeg demuxer the sandbox may use for this format (section 6.2)
    aliases: frozenset[str] = frozenset()  # other spellings browsers report for the same format

    def accepts(self, mime: str) -> bool:
        return mime == self.mime or mime in self.aliases


FORMATS: Mapping[str, FormatSpec] = MappingProxyType(
    {
        "mp4": FormatSpec(MediaKind.VIDEO, "video/mp4", "mov"),
        "mov": FormatSpec(MediaKind.VIDEO, "video/quicktime", "mov"),
        "png": FormatSpec(MediaKind.IMAGE, "image/png", "png_pipe"),
        "jpg": FormatSpec(MediaKind.IMAGE, "image/jpeg", "jpeg_pipe"),
        "jpeg": FormatSpec(MediaKind.IMAGE, "image/jpeg", "jpeg_pipe"),
        "mp3": FormatSpec(MediaKind.AUDIO, "audio/mpeg", "mp3", frozenset({"audio/mp3"})),
        "wav": FormatSpec(
            MediaKind.AUDIO, "audio/wav", "wav", frozenset({"audio/x-wav", "audio/wave", "audio/vnd.wave"})
        ),
        "m4a": FormatSpec(MediaKind.AUDIO, "audio/mp4", "mov", frozenset({"audio/x-m4a", "audio/m4a"})),
    }
)

MAX_FILENAME_LENGTH = 255
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_PATH_SEPARATORS = re.compile(r"[/\\]")
_WHITESPACE = re.compile(r"\s+")
# Direction overrides and isolates make a name render differently from what is stored ("Trojan Source").
_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f\u061c")
# Joiners keep emoji sequences and some scripts intact; every other format character is invisible.
_ALLOWED_FORMAT_CHARACTERS = frozenset("\u200c\u200d")


@dataclass(frozen=True, slots=True)
class FileDeclaration:
    kind: MediaKind
    extension: str  # lower case, as the file name has it ("jpeg" stays "jpeg")
    mime: str  # canonical type of the format
    demuxer: str
    size_bytes: int
    sha256: str
    filename: str  # cleaned base name (metadata only)


def clean_filename(value: str) -> str:
    """The base name of a client file name as one line of visible text.

    Client paths are dropped (``../../x.mp4`` becomes ``x.mp4``), line breaks and other whitespace become
    single spaces, and control, invisible or direction-changing characters are rejected (``TextRejected``).
    """
    name = _PATH_SEPARATORS.split(unicodedata.normalize("NFC", value))[-1]
    name = _WHITESPACE.sub(" ", name).strip()
    for char in name:
        if char in _BIDI_CONTROLS:
            raise TextRejected("bidi_control_characters")
        category = unicodedata.category(char)
        if category in ("Cc", "Cs"):
            raise TextRejected("control_characters")
        if category == "Cf" and char not in _ALLOWED_FORMAT_CHARACTERS:
            raise TextRejected("invisible_characters")
    if name in ("", ".", ".."):
        raise TextRejected("too_short")
    if len(name) > MAX_FILENAME_LENGTH:
        raise TextRejected("too_long")
    return name


def max_bytes(kind: MediaKind, limits: MediaLimits) -> int:
    return {
        MediaKind.VIDEO: limits.video_max_bytes,
        MediaKind.IMAGE: limits.image_max_bytes,
        MediaKind.AUDIO: limits.audio_max_bytes,
    }[kind]


def _format_of(filename: str) -> tuple[str, FormatSpec] | None:
    _, dot, extension = filename.rpartition(".")
    extension = extension.lower()
    spec = FORMATS.get(extension) if dot else None
    return (extension, spec) if spec is not None else None


def _mime_error(mime: str, spec: FormatSpec) -> str | None:
    if spec.accepts(mime):
        return None
    kinds = {other.kind for other in FORMATS.values() if other.accepts(mime)}
    return "kind_mismatch" if kinds and spec.kind not in kinds else "mime_mismatch"


def validate_declaration(
    *,
    kind: MediaKind,
    filename: str,
    mime_type: str,
    size_bytes: int,
    sha256: str,
    limits: MediaLimits,
) -> FileDeclaration:
    """Check a declared upload; every problem is reported at once as a field error (400)."""
    errors: list[FieldError] = []
    name = ""
    try:
        name = clean_filename(filename)
    except TextRejected as exc:
        errors.append(FieldError(field="filename", code=exc.code))

    mime = mime_type.strip().lower()
    found = _format_of(name) if name else None
    if name and found is None:
        errors.append(FieldError(field="filename", code="unsupported_type"))
    if found is not None:
        _, spec = found
        if (mime_problem := _mime_error(mime, spec)) is not None:
            errors.append(FieldError(field="mime_type", code=mime_problem))
        if kind != spec.kind:
            errors.append(FieldError(field="kind", code="kind_mismatch"))

    limit_kind = found[1].kind if found is not None else kind
    if size_bytes <= 0:
        errors.append(FieldError(field="size_bytes", code="invalid"))
    elif size_bytes > max_bytes(limit_kind, limits):
        errors.append(FieldError(field="size_bytes", code="too_large"))
    if not _SHA256.match(sha256):
        errors.append(FieldError(field="sha256", code="invalid"))

    if errors or found is None:
        raise ValidationFailed(field_errors=errors)
    extension, spec = found
    return FileDeclaration(
        kind=spec.kind,
        extension=extension,
        mime=spec.mime,
        demuxer=spec.demuxer,
        size_bytes=size_bytes,
        sha256=sha256,
        filename=name,
    )

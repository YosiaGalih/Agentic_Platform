"""The text of a document (docs/phase-9/DESIGN.md section 6): plain, with headings (``# ``) and lists (``-
``), at most 20,000 characters. It is shown as text and never as HTML.

``cut`` divides it into the sections that are searched and shown to the AI. Each one is a piece of the text
exactly as it was approved; the database checks that again (``app.guard_knowledge_section``)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from app.core.errors import FieldError, ValidationFailed
from app.core.text import TextRejected, clean_multi_line, clean_visible_text
from app.domains.kopi.text import clean_name

TITLE_MAX: Final = 120
BODY_MAX: Final = 20_000
SOURCE_MAX: Final = 200
SECTION_MAX: Final = 1_200  # migration 0017_knowledge says the same

_HEADING = re.compile(r"^# .*$", re.MULTILINE)
_BREAKS: Final = ("\n\n", "\n", ". ", " ")  # where a long section may end, the best first


@dataclass(frozen=True)
class Section:
    heading: str  # empty for what stands before the first heading
    text: str


def _pieces(text: str) -> Iterator[str]:
    rest = text.strip()
    while len(rest) > SECTION_MAX:
        end = SECTION_MAX
        for mark in _BREAKS:
            found = rest.rfind(mark, 1, SECTION_MAX + 1)
            if found > 0:
                end = found + (1 if mark == ". " else 0)
                break
        yield rest[:end].rstrip()
        rest = rest[end:].lstrip()
    if rest:
        yield rest


def cut(body: str) -> list[Section]:
    sections: list[Section] = []
    heading, start = "", 0
    for found in [*_HEADING.finditer(body), None]:
        end = len(body) if found is None else found.start()
        sections += [Section(heading, piece) for piece in _pieces(body[start:end])]
        if found is not None:
            heading, start = found.group()[2:].strip(), found.end()
    return sections


def clean_title(value: str) -> str:
    return clean_name(value, field="title", max_length=TITLE_MAX)


def clean_source(value: str | None) -> str | None:
    """Where it comes from, if somebody says so: "rapat 3 Desember", "aturan Shutterstock"."""
    if value is None or not value.strip():
        return None
    return clean_name(value, field="source", max_length=SOURCE_MAX)


def clean_body(value: str) -> str:
    try:
        cleaned = clean_multi_line(value, max_length=BODY_MAX)
        body = clean_visible_text(cleaned, max_length=BODY_MAX, max_lines=BODY_MAX)
        if any(len(found.group()) - 2 > TITLE_MAX for found in _HEADING.finditer(body)):
            raise TextRejected("heading_too_long")
        if not cut(body):
            raise TextRejected("no_text")
    except TextRejected as rejected:
        raise ValidationFailed(field_errors=[FieldError(field="body", code=rejected.code)]) from None
    return body

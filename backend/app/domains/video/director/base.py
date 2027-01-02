"""The boundary to a model: one question in plain data, one text back. The text is untrusted until
``answers`` has read it."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final, Protocol

from app.domains.agents.pricing import TokenUsage


class Call(StrEnum):
    PLAN = "PLAN"
    SYMBOLS = "SYMBOLS"
    SCENE = "SCENE"
    REVIEW = "REVIEW"
    REVISE = "REVISE"
    CAPTION = "CAPTION"  # beside the steps of a version: see ``captions``


def as_json(data: Mapping[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class DirectorRequest:
    """``shared`` is the same for all scenes of a version, so a provider can keep it; ``task`` is this call's
    own."""

    call: Call
    model: str
    effort: str
    timeout_seconds: float
    max_tokens: int
    system: str
    task: Mapping[str, Any]
    shared: Mapping[str, Any] | None = None
    schema: Mapping[str, Any] | None = None
    image: bytes | None = None  # a JPEG

    @property
    def messages(self) -> tuple[str, ...]:
        """The data as JSON documents: a text of the script cannot end the document it is in."""
        parts = (self.task,) if self.shared is None else (self.shared, self.task)
        return tuple(as_json(part) for part in parts)

    @property
    def input_bytes(self) -> int:
        """Everything that is sent, apart from the picture."""
        schema = json.dumps(self.schema) if self.schema is not None else ""
        return len("".join((self.system, *self.messages, schema)).encode())


@dataclass(frozen=True)
class DirectorReply:
    text: str
    usage: TokenUsage
    stop_reason: str | None
    model_id: str
    request_id: str | None = None


# The whole answer took longer than a call may; other failures have the names of ``failure_of``.
ANSWER_TIMEOUT: Final = "answer_timeout"


class DirectorError(Exception):
    """A call without an answer. ``transient``: worth another attempt. ``billable``: it may have been billed,
    so its reservation is not given back."""

    def __init__(
        self,
        code: str,
        *,
        transient: bool,
        status: int | None = None,
        request_id: str | None = None,
        request_sent: bool = True,
    ) -> None:
        self.code = code
        self.transient = transient
        self.status = status
        self.request_id = request_id
        self.request_sent = request_sent
        super().__init__(code)

    @property
    def billable(self) -> bool:
        return self.request_sent and self.status is None


class Director(Protocol):
    name: str

    async def ask(self, request: DirectorRequest) -> DirectorReply: ...

    async def aclose(self) -> None: ...

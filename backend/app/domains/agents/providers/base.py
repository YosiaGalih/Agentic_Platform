"""The model-provider boundary: plain data in, plain data out. Model output is untrusted."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.domains.agents.pricing import TokenUsage


@dataclass(frozen=True)
class PlanRequest:
    model: str
    system_prompt: str
    user_message: str
    tools: tuple[Mapping[str, Any], ...]
    max_tokens: int
    effort: str
    timeout_seconds: float
    refusal_fallback: bool
    snapshot: Mapping[str, Any] = field(default_factory=dict)  # structured brief (scripted provider only)


@dataclass(frozen=True)
class ToolProposal:
    name: str
    input: Any  # raw and untrusted until validated by the tool's model


@dataclass(frozen=True)
class PlanResponse:
    stop_reason: str | None
    text: str
    proposals: tuple[ToolProposal, ...]
    usage: TokenUsage
    model_id: str
    request_id: str | None = None
    fallback_used: bool = False
    # Per-attempt usage (model id, tokens) when the provider reports it, e.g. after a refusal fallback.
    # When present it is the billing source of truth; the top-level usage covers only the last attempt.
    attempts: tuple[tuple[str | None, TokenUsage], ...] = ()


class ProviderError(Exception):
    """A failed model call. ``transient`` errors are retried by the job queue; others fail the run.

    ``request_sent`` is False only when the request provably never left (no connection was made); the
    planner then releases the reservation instead of charging it. When in doubt it stays True.
    """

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


class ModelProvider(Protocol):
    name: str

    async def plan(self, request: PlanRequest) -> PlanResponse: ...

    async def aclose(self) -> None: ...

"""Claude adapter (Anthropic Messages API, official SDK). Used only by the agent worker.

The API key is passed in explicitly from the worker's secret file and never logged: errors are reduced to
a code, the HTTP status and the provider request id. SDK retries are disabled so every attempt goes through
the job queue (bounded, with backoff and a usage-ledger reservation).
"""

from __future__ import annotations

from typing import Any

import anthropic
import httpx2

from app.core.logging import get_logger
from app.domains.agents.pricing import TokenUsage
from app.domains.agents.providers.base import PlanRequest, PlanResponse, ProviderError, ToolProposal

log = get_logger("kbt.agents.claude")

REFUSAL_FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Pinned: the SDK would otherwise honour an inherited ANTHROPIC_BASE_URL and send the key elsewhere.
DEFAULT_BASE_URL = "https://api.anthropic.com"
_TRANSIENT_STATUSES = frozenset({408, 409, 429})
# Failures before any byte of the request left: no connection was made (DNS, TCP, TLS handshake, proxy
# CONNECT) or none came free in the pool. Nothing can have been billed, so the reservation is released.
# Every other transport failure (read/write errors, timeouts mid-request) may have been billed.
_NOT_SENT_ERRORS = (httpx2.ConnectError, httpx2.ProxyError)
_NOT_SENT_TIMEOUTS = (httpx2.ConnectTimeout, httpx2.PoolTimeout)


def _usage(value: Any) -> TokenUsage:
    return TokenUsage(
        input_tokens=int(getattr(value, "input_tokens", 0) or 0),
        output_tokens=int(getattr(value, "output_tokens", 0) or 0),
        cache_read_tokens=int(getattr(value, "cache_read_input_tokens", 0) or 0),
        cache_write_tokens=int(getattr(value, "cache_creation_input_tokens", 0) or 0),
    )


class ClaudeProvider:
    name = "anthropic"

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        base_url: str | None = None,
    ) -> None:
        http_client = (
            anthropic.DefaultAsyncHttpxClient(transport=transport) if transport is not None else None
        )
        self._client = anthropic.AsyncAnthropic(
            api_key=api_key, max_retries=0, http_client=http_client, base_url=base_url or DEFAULT_BASE_URL
        )

    def build_params(self, request: PlanRequest) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            # Stable prefix first (tools, then this system block) so repeated plans hit the prompt cache.
            "system": [
                {"type": "text", "text": request.system_prompt, "cache_control": {"type": "ephemeral"}}
            ],
            "messages": [{"role": "user", "content": request.user_message}],
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": request.effort},
        }
        if request.tools:  # a requester may be offered no tool (tools.offered_tools): then send neither
            params["tools"] = [dict(tool) for tool in request.tools]
            # Opus 5.5 rejects forced tool_choice; strict tools keep arguments schema-valid.
            params["tool_choice"] = {"type": "auto"}
        if request.refusal_fallback:
            params["betas"] = [REFUSAL_FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    async def plan(self, request: PlanRequest) -> PlanResponse:
        try:
            message = await self._client.beta.messages.create(
                **self.build_params(request), timeout=request.timeout_seconds
            )
        except anthropic.APITimeoutError as exc:
            if isinstance(exc.__cause__, _NOT_SENT_TIMEOUTS):
                raise self._failure("connect_timeout", transient=True, request_sent=False) from exc
            raise self._failure("timeout", transient=True) from exc
        except anthropic.APIConnectionError as exc:
            if isinstance(exc.__cause__, _NOT_SENT_ERRORS):
                raise self._failure("connect_failed", transient=True, request_sent=False) from exc
            raise self._failure("connection_error", transient=True) from exc
        except anthropic.APIStatusError as exc:
            status = int(exc.status_code)
            transient = status in _TRANSIENT_STATUSES or status >= 500
            raise self._failure(
                f"http_{status}", transient=transient, status=status, request_id=exc.request_id
            ) from exc

        request_id = getattr(message, "_request_id", None)
        text = "".join(block.text for block in message.content if block.type == "text")
        proposals = tuple(
            ToolProposal(name=block.name, input=block.input)
            for block in message.content
            if block.type == "tool_use"
        )
        iterations = [
            it for it in (message.usage.iterations or []) if it.type in ("message", "fallback_message")
        ]
        return PlanResponse(
            stop_reason=message.stop_reason,
            text=text,
            proposals=proposals,
            usage=_usage(message.usage),
            model_id=message.model,
            request_id=request_id,
            fallback_used=any(it.type == "fallback_message" for it in iterations),
            # The API omits the model on the primary iteration (seen live): that one is the requested model.
            attempts=tuple((getattr(it, "model", None) or request.model, _usage(it)) for it in iterations),
        )

    @staticmethod
    def _failure(
        code: str,
        *,
        transient: bool,
        status: int | None = None,
        request_id: str | None = None,
        request_sent: bool = True,
    ) -> ProviderError:
        log.warning(
            "model_call_failed",
            code=code,
            status=status,
            transient=transient,
            request_sent=request_sent,
            provider_request_id=request_id,
        )
        return ProviderError(
            code, transient=transient, status=status, request_id=request_id, request_sent=request_sent
        )

    async def aclose(self) -> None:
        await self._client.close()

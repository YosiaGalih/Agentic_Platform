"""Claude adapter (Anthropic Messages API, official SDK). Used only by the agent worker.

The client, its secrets and its failures: ``anthropic_client``.
"""

from __future__ import annotations

from typing import Any

import anthropic
import httpx2

from app.core.logging import get_logger
from app.domains.agents.providers.anthropic_client import failure_of, make_client, usage_of
from app.domains.agents.providers.base import PlanRequest, PlanResponse, ProviderError, ToolProposal

log = get_logger("kbt.agents.claude")

REFUSAL_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeProvider:
    name = "anthropic"

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        base_url: str | None = None,
    ) -> None:
        self._client = make_client(api_key, transport=transport, base_url=base_url)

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
        except anthropic.APIError as exc:
            failure = failure_of(exc)
            log.warning(
                "model_call_failed",
                code=failure.code,
                status=failure.status,
                transient=failure.transient,
                request_sent=failure.request_sent,
                provider_request_id=failure.request_id,
            )
            raise ProviderError(
                failure.code,
                transient=failure.transient,
                status=failure.status,
                request_id=failure.request_id,
                request_sent=failure.request_sent,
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
            usage=usage_of(message.usage),
            model_id=message.model,
            request_id=request_id,
            fallback_used=any(it.type == "fallback_message" for it in iterations),
            # The API omits the model on the primary iteration (seen live): that one is the requested model.
            attempts=tuple((getattr(it, "model", None) or request.model, usage_of(it)) for it in iterations),
        )

    async def aclose(self) -> None:
        await self._client.close()

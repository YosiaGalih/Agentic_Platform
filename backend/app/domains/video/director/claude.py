"""The director by way of the Anthropic Messages API. Used only by the agent worker.

An answer can take minutes, so it is streamed; no tools are offered and no other model takes over after a
refusal, so one reservation at the price of one model covers the call."""

from __future__ import annotations

import asyncio
import base64
from typing import Any

import anthropic
import httpx2

from app.core.logging import get_logger
from app.domains.agents.providers.anthropic_client import Failure, failure_of, make_client, usage_of
from app.domains.video.director.base import ANSWER_TIMEOUT, DirectorError, DirectorReply, DirectorRequest

log = get_logger("kbt.video.director")

_CACHED = {"type": "ephemeral"}
_SILENCE_SECONDS = 600.0


def build_params(request: DirectorRequest) -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "text", "text": text} for text in request.messages]
    if request.shared is not None:
        content[0]["cache_control"] = _CACHED
    if request.image is not None:
        data = base64.b64encode(request.image).decode()
        source = {"type": "base64", "media_type": "image/jpeg", "data": data}
        content.insert(0, {"type": "image", "source": source})
    output: dict[str, Any] = {"effort": request.effort}
    if request.schema is not None:
        output["format"] = {"type": "json_schema", "schema": request.schema}
    return {
        "model": request.model,
        "max_tokens": request.max_tokens,
        "system": [{"type": "text", "text": request.system, "cache_control": _CACHED}],
        "messages": [{"role": "user", "content": content}],
        "thinking": {"type": "adaptive"},
        "output_config": output,
    }


class ClaudeDirector:
    name = "anthropic"

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        base_url: str | None = None,
    ) -> None:
        self._client = make_client(api_key, transport=transport, base_url=base_url)

    async def ask(self, request: DirectorRequest) -> DirectorReply:
        params = build_params(request)
        try:
            # The client's own limit is for the time between two pieces; the other is for the whole answer.
            silence = min(_SILENCE_SECONDS, request.timeout_seconds)
            async with (
                asyncio.timeout(request.timeout_seconds),
                self._client.messages.stream(**params, timeout=silence) as stream,
            ):
                message = await stream.get_final_message()
        except (anthropic.APIError, httpx2.RequestError) as exc:
            raise self._failed(request, failure_of(exc)) from None  # the cause may hold the request
        except TimeoutError:
            # The same question would take as long again, and each time the whole answer is paid.
            raise self._failed(request, Failure(ANSWER_TIMEOUT, transient=False)) from None
        except (ValueError, LookupError, TypeError, AssertionError, RuntimeError):  # pieces do not fit
            raise self._failed(request, Failure("stream_cut", transient=True)) from None
        if message.stop_reason is None:
            failure = Failure("stream_cut", transient=True, request_id=stream.request_id)
            raise self._failed(request, failure)
        return DirectorReply(
            text="".join(block.text for block in message.content if block.type == "text"),
            usage=usage_of(message.usage),
            stop_reason=message.stop_reason,
            model_id=message.model,
            request_id=stream.request_id,
        )

    @staticmethod
    def _failed(request: DirectorRequest, failure: Failure) -> DirectorError:
        log.warning(
            "model_call_failed",
            call=request.call.value,
            code=failure.code,
            status=failure.status,
            transient=failure.transient,
            request_sent=failure.request_sent,
            provider_request_id=failure.request_id,
        )
        return DirectorError(
            failure.code,
            transient=failure.transient,
            status=failure.status,
            request_id=failure.request_id,
            request_sent=failure.request_sent,
        )

    async def aclose(self) -> None:
        await self._client.close()

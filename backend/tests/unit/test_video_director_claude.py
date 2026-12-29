"""The Claude director against a mock transport: no network and no real key."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from typing import Any

import httpx2
import pytest
import structlog
from app.core.logging import configure_logging
from app.domains.agents.pricing import TokenUsage
from app.domains.video.director import claude, requests
from app.domains.video.director.base import DirectorError, DirectorRequest
from app.domains.video.director.claude import ClaudeDirector
from app.domains.video.director.requests import Ask, Brief, SceneTask
from app.domains.video.director.schemas import PLAN_SCHEMA
from structlog.testing import CapturingLogger

from tests.unit.video.samples import content

FAKE_KEY = "sk-ant-test-" + "Z" * 40
ASK = Ask(model="claude-opus-5-5", effort="medium", timeout_seconds=30)
BRIEF = Brief(script="Es kopi susu dituang.", purpose="social", format="vertical", seconds=None)
PLAN = requests.plan(ASK, BRIEF)

Event = tuple[str, dict[str, Any]]
START: Event = (
    "message_start",
    {
        "message": {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {
                "input_tokens": 100,
                "output_tokens": 1,
                "cache_creation_input_tokens": 2000,
                "cache_read_input_tokens": 0,
            },
        }
    },
)
THOUGHT: tuple[Event, ...] = (
    (
        "content_block_start",
        {"index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
    ),
    ("content_block_delta", {"index": 0, "delta": {"type": "signature_delta", "signature": "sig"}}),
    ("content_block_stop", {"index": 0}),
)


def words(*parts: str) -> tuple[Event, ...]:
    pieces = [{"index": 1, "delta": {"type": "text_delta", "text": part}} for part in parts]
    return (
        *THOUGHT,
        ("content_block_start", {"index": 1, "content_block": {"type": "text", "text": ""}}),
        *(("content_block_delta", piece) for piece in pieces),
        ("content_block_stop", {"index": 1}),
    )


def ending(stop_reason: str) -> tuple[Event, ...]:
    return (
        (
            "message_delta",
            {"delta": {"stop_reason": stop_reason, "stop_sequence": None}, "usage": {"output_tokens": 700}},
        ),
        ("message_stop", {}),
    )


def stream(*events: Event) -> bytes:
    return "".join(
        f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n" for name, data in events
    ).encode()


def answered(*events: Event) -> httpx2.Response:
    return httpx2.Response(
        200, content=stream(*events), headers={"content-type": "text/event-stream", "request-id": "req_1"}
    )


class Recorder:
    def __init__(self, respond: Callable[[httpx2.Request], httpx2.Response]) -> None:
        self.requests: list[httpx2.Request] = []
        self._respond = respond

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self._respond(request)

    @property
    def body(self) -> dict[str, Any]:
        (request,) = self.requests
        return dict(json.loads(request.content))


async def ask(recorder: Recorder, request: DirectorRequest = PLAN) -> Any:
    director = ClaudeDirector(FAKE_KEY, transport=httpx2.MockTransport(recorder), base_url="https://api.test")
    try:
        return await director.ask(request)
    finally:
        await director.aclose()


async def failure(
    respond: Callable[[httpx2.Request], httpx2.Response], request: DirectorRequest = PLAN
) -> DirectorError:
    recorder = Recorder(respond)
    with pytest.raises(DirectorError) as error:
        await ask(recorder, request)
    assert len(recorder.requests) == 1  # another attempt is a step of the queue, never of the SDK
    return error.value


async def test_the_claude_director_sends_no_tools_streams_and_names_no_fallback() -> None:
    recorder = Recorder(lambda _: answered(START, *words('{"a"', ": 1}"), *ending("end_turn")))
    reply = await ask(recorder)
    body = recorder.body
    assert recorder.requests[0].url.path == "/v1/messages"
    assert body["stream"] is True
    assert not {"tools", "tool_choice", "fallbacks", "betas", "temperature"} & set(body)
    assert "anthropic-beta" not in recorder.requests[0].headers
    assert (body["model"], body["max_tokens"], body["thinking"]) == (
        "claude-opus-5-5",
        16_000,
        {"type": "adaptive"},
    )
    assert body["output_config"] == {
        "effort": "medium",
        "format": {"type": "json_schema", "schema": PLAN_SCHEMA},
    }
    assert body["system"] == [{"type": "text", "text": PLAN.system, "cache_control": {"type": "ephemeral"}}]
    assert reply.text == '{"a": 1}'
    assert (reply.stop_reason, reply.model_id, reply.request_id) == ("end_turn", "claude-opus-5-5", "req_1")
    assert reply.usage == TokenUsage(100, 700, 0, 2000)


async def test_what_scenes_share_is_cached_apart_from_their_task() -> None:
    recorder = Recorder(lambda _: answered(START, *words("{}"), *ending("end_turn")))
    request = requests.scene(ASK, BRIEF, content(), SceneTask(number=1))
    await ask(recorder, request)
    (message,) = recorder.body["messages"]
    shared, task = message["content"]
    assert shared["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in task
    assert [shared["text"], task["text"]] == list(request.messages)
    assert recorder.body["output_config"] == {"effort": "medium"}  # nested data has no schema


async def test_the_review_shows_one_picture_before_the_question() -> None:
    recorder = Recorder(lambda _: answered(START, *words("{}"), *ending("end_turn")))
    await ask(recorder, requests.review(ASK, BRIEF, content().plan, (1,), b"\xff\xd8jpeg"))
    (message,) = recorder.body["messages"]
    assert [part["type"] for part in message["content"]] == ["image", "text"]
    assert message["content"][0]["source"] == {
        "type": "base64",
        "media_type": "image/jpeg",
        "data": "/9hqcGVn",
    }


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
async def test_how_an_answer_ended_is_passed_on(stop_reason: str) -> None:
    reply = await ask(Recorder(lambda _: answered(START, *words("{"), *ending(stop_reason))))
    assert (reply.stop_reason, reply.text) == (stop_reason, "{")


async def test_a_stream_that_ends_early_is_a_transient_error_that_is_paid_for() -> None:
    error = await failure(lambda _: answered(START, *words('{"title"')[:-1]))
    assert (error.code, error.transient, error.billable) == ("stream_cut", True, True)
    empty = await failure(lambda _: answered())
    assert (empty.code, empty.transient, empty.billable) == ("stream_cut", True, True)


@pytest.mark.parametrize(
    ("kind", "transient"),
    [
        ("overloaded_error", True),
        ("api_error", True),
        ("rate_limit_error", True),
        ("invalid_request_error", False),
    ],
)
async def test_an_error_inside_the_stream_is_paid_for(kind: str, transient: bool) -> None:
    broken: Event = ("error", {"error": {"type": kind, "message": "RAHASIA"}})
    error = await failure(lambda _: answered(START, *words("{")[:-1], broken))
    assert (error.code, error.transient, error.status) == (f"stream_{kind}", transient, None)
    assert (error.billable, error.request_id) == (True, "req_1")
    assert "RAHASIA" not in str(error)


@pytest.mark.parametrize(
    ("status", "transient"), [(400, False), (401, False), (413, False), (429, True), (500, True), (529, True)]
)
async def test_an_http_error_is_not_paid_for(status: int, transient: bool) -> None:
    body = {"type": "error", "error": {"type": "x", "message": "boom"}}
    error = await failure(lambda _: httpx2.Response(status, json=body, headers={"request-id": "req_2"}))
    assert (error.code, error.transient, error.status) == (f"http_{status}", transient, status)
    assert (error.billable, error.request_id) == (False, "req_2")


@pytest.mark.parametrize(
    ("raised", "code", "billable"),
    [
        (httpx2.ReadTimeout, "timeout", True),
        (httpx2.ReadError, "connection_error", True),
        (httpx2.ConnectError, "connect_failed", False),
        (httpx2.ConnectTimeout, "connect_timeout", False),
    ],
)
async def test_a_network_failure_says_whether_the_request_left(
    raised: type[httpx2.RequestError], code: str, billable: bool
) -> None:
    def fail(request: httpx2.Request) -> httpx2.Response:
        raise raised("down", request=request)

    error = await failure(fail)
    assert (error.code, error.transient, error.billable) == (code, True, billable)


class _Body(httpx2.AsyncByteStream):
    def __init__(self, then: Callable[[], Any]) -> None:
        self._then = then

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield stream(START)
        await self._then()


def unfinished(then: Callable[[], Any]) -> Callable[[httpx2.Request], httpx2.Response]:
    return lambda _: httpx2.Response(200, stream=_Body(then), headers={"content-type": "text/event-stream"})


async def test_a_connection_lost_in_the_middle_is_paid_for() -> None:
    async def lose() -> None:
        raise httpx2.ReadError("gone")

    error = await failure(unfinished(lose))
    assert (error.code, error.transient, error.billable) == ("connection_error", True, True)


async def test_an_answer_that_takes_too_long_is_paid_and_not_asked_again() -> None:
    """The same question would take as long again, and every time the whole answer is paid."""
    error = await failure(unfinished(lambda: asyncio.sleep(60)), replace(PLAN, timeout_seconds=0.05))
    assert (error.code, error.transient, error.billable) == ("answer_timeout", False, True)


@pytest.mark.parametrize(("whole", "silent"), [(1200, 600), (300, 300)])
async def test_a_silent_connection_is_given_up_before_the_whole_answer_is(
    whole: float, silent: float
) -> None:
    waits: list[dict[str, float]] = []

    def fail(request: httpx2.Request) -> httpx2.Response:
        waits.append(request.extensions["timeout"])
        raise httpx2.ReadTimeout("silent", request=request)

    error = await failure(fail, replace(PLAN, timeout_seconds=whole))
    assert (error.code, error.transient) == ("timeout", True)
    assert waits[0]["read"] == silent


async def test_the_key_and_the_script_reach_no_error_and_no_log(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_logging("DEBUG", json=True)
    caplog.set_level(logging.DEBUG)
    captured = CapturingLogger()
    monkeypatch.setattr(claude, "log", structlog.wrap_logger(captured, processors=[]))
    body = {"type": "error", "error": {"type": "invalid_request_error", "message": BRIEF.script}}
    error = await failure(lambda _: httpx2.Response(400, json=body))
    logged = json.dumps([call.kwargs for call in captured.calls], default=str)
    assert "model_call_failed" in logged
    for secret in (FAKE_KEY, BRIEF.script):
        assert secret not in str(error) + repr(error) + caplog.text + logged


async def test_the_address_is_pinned(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://attacker.test")
    recorder = Recorder(lambda _: answered(START, *words("{}"), *ending("end_turn")))
    director = ClaudeDirector(FAKE_KEY, transport=httpx2.MockTransport(recorder))
    await director.ask(PLAN)
    await director.aclose()
    assert recorder.requests[0].url.host == "api.anthropic.com"


async def test_pieces_that_do_not_fit_together_are_a_cut_stream() -> None:
    lost = [item for item in words("{") if item[0] != "content_block_start"]
    error = await failure(lambda _: answered(START, *lost, *ending("end_turn")))
    assert (error.code, error.transient, error.billable) == ("stream_cut", True, True)

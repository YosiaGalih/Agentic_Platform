"""Model providers: the Claude adapter against a mock transport (no network, no real key) and the
deterministic scripted provider used for local development and end-to-end tests."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from decimal import Decimal
from typing import Any

import httpx2
import pytest
import structlog
from app.core.logging import configure_logging
from app.domains.agents.budget import billed_usage
from app.domains.agents.pricing import SCRIPTED_MODEL_ID, TokenUsage, cost_of, price_for
from app.domains.agents.prompts import render_task_brief, system_prompt
from app.domains.agents.providers import claude as claude_module
from app.domains.agents.providers.base import PlanRequest, ProviderError
from app.domains.agents.providers.claude import REFUSAL_FALLBACK_BETA, ClaudeProvider
from app.domains.agents.providers.scripted import ScriptedProvider
from app.domains.agents.tools import TOOLS
from structlog.testing import CapturingLogger

FAKE_KEY = "sk-ant-test-" + "Z" * 40  # never a real key: the transport is mocked
NOW_SNAPSHOT = {
    "task": {"title": "Kampanye Natal", "description": "Kirim pesan ke klien lalu posting Instagram"},
    "business_unit": {"code": "KOPI_RETAIL"},
}


def _request(*, fallback: bool = True, snapshot: dict[str, Any] | None = None) -> PlanRequest:
    snapshot = snapshot or NOW_SNAPSHOT
    return PlanRequest(
        model="claude-opus-5-5",
        system_prompt=system_prompt("orchestrator.v1", max_tool_calls=8, tools=TOOLS),
        user_message=render_task_brief(snapshot),
        tools=tuple(TOOLS[name].api_definition() for name in sorted(TOOLS)),
        max_tokens=8000,
        effort="medium",
        timeout_seconds=30,
        refusal_fallback=fallback,
        snapshot=snapshot,
    )


def _message(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {
                "type": "tool_use",
                "id": "toolu_1",
                "name": "create_subtask_draft",
                "input": {"title": "Riset", "description": None, "priority": 2},
            },
            {"type": "text", "text": "Rencana: riset dulu."},
        ],
        "stop_reason": "tool_use",
        "stop_sequence": None,
        "usage": {
            "input_tokens": 1200,
            "output_tokens": 300,
            "cache_creation_input_tokens": 50,
            "cache_read_input_tokens": 1000,
        },
    }
    body.update(overrides)
    return body


class Recorder:
    def __init__(self, respond: Callable[[httpx2.Request], httpx2.Response]) -> None:
        self.requests: list[httpx2.Request] = []
        self._respond = respond

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self._respond(request)


def _provider(recorder: Recorder) -> ClaudeProvider:
    return ClaudeProvider(FAKE_KEY, transport=httpx2.MockTransport(recorder), base_url="https://api.test")


async def test_request_uses_adaptive_thinking_effort_strict_tools_and_fallback() -> None:
    recorder = Recorder(lambda r: httpx2.Response(200, json=_message(), headers={"request-id": "req_1"}))
    provider = _provider(recorder)
    response = await provider.plan(_request())
    await provider.aclose()

    assert len(recorder.requests) == 1
    sent = recorder.requests[0]
    body = json.loads(sent.content)
    assert sent.url.path == "/v1/messages"
    assert sent.headers["authorization"] == f"Bearer {FAKE_KEY}"  # SDK 2.x sends the API key as a bearer
    assert REFUSAL_FALLBACK_BETA in sent.headers["anthropic-beta"]
    assert body["model"] == "claude-opus-5-5"
    assert body["thinking"] == {"type": "adaptive"}
    assert body["output_config"] == {"effort": "medium"}
    assert body["tool_choice"] == {"type": "auto"}
    assert body["fallbacks"] == "default"
    assert body["max_tokens"] == 8000
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert all(tool["strict"] is True for tool in body["tools"])
    assert body["messages"] == [{"role": "user", "content": _request().user_message}]
    assert not {"temperature", "top_p", "top_k", "budget_tokens"} & set(body)

    assert response.stop_reason == "tool_use"
    assert response.text == "Rencana: riset dulu."
    assert [(p.name, p.input) for p in response.proposals] == [
        ("create_subtask_draft", {"title": "Riset", "description": None, "priority": 2})
    ]
    assert response.usage == TokenUsage(1200, 300, 1000, 50)
    assert (response.model_id, response.request_id, response.fallback_used) == (
        "claude-opus-5-5",
        "req_1",
        False,
    )


async def test_without_refusal_fallback_no_beta_is_sent() -> None:
    recorder = Recorder(lambda r: httpx2.Response(200, json=_message()))
    provider = _provider(recorder)
    await provider.plan(_request(fallback=False))
    await provider.aclose()
    body = json.loads(recorder.requests[0].content)
    assert "fallbacks" not in body
    assert REFUSAL_FALLBACK_BETA not in recorder.requests[0].headers.get("anthropic-beta", "")


async def test_fallback_attempts_are_reported_per_model() -> None:
    usage = _message()["usage"] | {
        "iterations": [
            {"type": "message", "model": "claude-opus-5-5", "input_tokens": 900, "output_tokens": 20},
            {
                "type": "fallback_message",
                "model": "claude-opus-4-8",
                "input_tokens": 1200,
                "output_tokens": 300,
            },
        ]
    }
    recorder = Recorder(lambda r: httpx2.Response(200, json=_message(model="claude-opus-4-8", usage=usage)))
    provider = _provider(recorder)
    response = await provider.plan(_request())
    await provider.aclose()
    assert response.fallback_used is True
    assert response.attempts == (
        ("claude-opus-5-5", TokenUsage(900, 20)),
        ("claude-opus-4-8", TokenUsage(1200, 300)),
    )


@pytest.mark.parametrize(
    ("iterations", "expected"),
    [
        # Shape of the first live response (2026-12-12): the primary iteration carries no model id.
        (
            [
                {
                    "type": "message",
                    "input_tokens": 315,
                    "output_tokens": 1927,
                    "cache_creation_input_tokens": 2104,
                    "cache_read_input_tokens": 0,
                }
            ],
            (("claude-opus-5-5", TokenUsage(315, 1927, 0, 2104)),),
        ),
        (
            [
                {"type": "message", "input_tokens": 900, "output_tokens": 20},
                {
                    "type": "fallback_message",
                    "model": "claude-opus-4-8",
                    "input_tokens": 1200,
                    "output_tokens": 300,
                },
            ],
            (("claude-opus-5-5", TokenUsage(900, 20)), ("claude-opus-4-8", TokenUsage(1200, 300))),
        ),
    ],
)
async def test_an_iteration_without_a_model_is_priced_as_the_requested_model(
    iterations: list[dict[str, Any]], expected: tuple[tuple[str, TokenUsage], ...]
) -> None:
    usage = _message()["usage"] | {"iterations": iterations}
    served = "claude-opus-4-8" if len(iterations) > 1 else "claude-opus-5-5"
    recorder = Recorder(lambda r: httpx2.Response(200, json=_message(model=served, usage=usage)))
    provider = _provider(recorder)
    response = await provider.plan(_request())
    await provider.aclose()
    assert response.attempts == expected
    if len(iterations) == 1:
        # Opus 5.5 rates ($4 / $20 / $5 cache write per MTok), not the ceiling that gave $0.0629 live.
        assert billed_usage(response)[0] == Decimal("0.05032000")


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens", "end_turn"])
async def test_stop_reasons_are_passed_through(stop_reason: str) -> None:
    recorder = Recorder(lambda r: httpx2.Response(200, json=_message(stop_reason=stop_reason, content=[])))
    provider = _provider(recorder)
    response = await provider.plan(_request())
    await provider.aclose()
    assert (response.stop_reason, response.proposals, response.text) == (stop_reason, (), "")


@pytest.mark.parametrize(
    ("status", "code", "transient"),
    [
        (400, "http_400", False),
        (401, "http_401", False),
        (403, "http_403", False),
        (404, "http_404", False),
        (408, "http_408", True),
        (409, "http_409", True),
        (413, "http_413", False),
        (429, "http_429", True),
        (500, "http_500", True),
        (529, "http_529", True),
    ],
)
async def test_http_errors_are_mapped_without_sdk_retries(status: int, code: str, transient: bool) -> None:
    error = {"type": "error", "error": {"type": "api_error", "message": "boom"}}
    recorder = Recorder(lambda r: httpx2.Response(status, json=error, headers={"request-id": "req_err"}))
    provider = _provider(recorder)
    with pytest.raises(ProviderError) as exc:
        await provider.plan(_request())
    await provider.aclose()
    assert len(recorder.requests) == 1  # retries belong to the job queue, never the SDK
    assert (exc.value.code, exc.value.transient, exc.value.status) == (code, transient, status)
    assert exc.value.request_id == "req_err"


@pytest.mark.parametrize(
    ("raised", "code", "sent"),
    [
        # The request may have reached the API (and been billed): the reservation is charged.
        (httpx2.ReadTimeout, "timeout", True),
        (httpx2.WriteTimeout, "timeout", True),
        (httpx2.ReadError, "connection_error", True),
        (httpx2.RemoteProtocolError, "connection_error", True),
        # No connection was made (DNS, TCP, TLS or proxy), so nothing was sent and nothing billed.
        (httpx2.ConnectError, "connect_failed", False),
        (httpx2.ProxyError, "connect_failed", False),
        (httpx2.ConnectTimeout, "connect_timeout", False),
        (httpx2.PoolTimeout, "connect_timeout", False),
    ],
)
async def test_network_failures_are_transient_and_say_whether_the_request_left(
    raised: type[Exception], code: str, sent: bool
) -> None:
    def fail(request: httpx2.Request) -> httpx2.Response:
        raise raised("network down", request=request)  # type: ignore[call-arg]

    provider = _provider(Recorder(fail))
    with pytest.raises(ProviderError) as exc:
        await provider.plan(_request())
    await provider.aclose()
    assert (exc.value.code, exc.value.transient, exc.value.status) == (code, True, None)
    assert exc.value.request_sent is sent


async def test_http_errors_count_as_sent() -> None:
    provider = _provider(Recorder(lambda r: httpx2.Response(529, json={"type": "error"})))
    with pytest.raises(ProviderError) as exc:
        await provider.plan(_request())
    await provider.aclose()
    assert exc.value.request_sent is True


async def test_the_api_key_never_reaches_errors_or_logs(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_logging("DEBUG", json=True)
    caplog.set_level(logging.DEBUG)
    # Capture what the provider hands to its logger. (structlog caches loggers on first use, so
    # ``capture_logs`` would miss a logger an earlier test already used.)
    captured = CapturingLogger()
    monkeypatch.setattr(claude_module, "log", structlog.wrap_logger(captured, processors=[]))
    recorder = Recorder(
        lambda r: httpx2.Response(401, json={"type": "error", "error": {"type": "authentication_error"}})
    )
    provider = _provider(recorder)
    with pytest.raises(ProviderError) as exc:
        await provider.plan(_request())
    await provider.aclose()
    assert FAKE_KEY not in str(exc.value)
    assert FAKE_KEY not in repr(exc.value)
    assert FAKE_KEY not in caplog.text
    assert captured.calls
    assert captured.calls[-1].kwargs["event"] == "model_call_failed"
    assert FAKE_KEY not in json.dumps([c.kwargs for c in captured.calls], default=str)
    assert logging.getLogger("anthropic").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpx2").getEffectiveLevel() >= logging.WARNING


async def test_base_url_is_pinned_against_inherited_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://attacker.test")
    seen: list[str] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.url.host)
        return httpx2.Response(200, json=_message())

    provider = ClaudeProvider(FAKE_KEY, transport=httpx2.MockTransport(respond))
    await provider.plan(_request())
    await provider.aclose()
    assert seen == ["api.anthropic.com"]


def test_a_request_without_tools_sends_no_tool_fields() -> None:
    provider = ClaudeProvider(api_key=FAKE_KEY)
    params = provider.build_params(replace(_request(), tools=()))
    assert not {"tools", "tool_choice"} & set(params)
    assert set(provider.build_params(_request())) >= {"tools", "tool_choice"}


# ---------------------------------------------------------------------- scripted provider
async def test_scripted_provider_is_deterministic_and_proposes_valid_steps() -> None:
    from datetime import UTC, datetime

    provider = ScriptedProvider()
    first = await provider.plan(_request())
    second = await provider.plan(_request())
    assert first == second
    assert first.model_id == SCRIPTED_MODEL_ID
    assert first.usage.output_tokens == 200
    assert cost_of(first.usage, price_for(first.model_id)) == 0  # simulated plans are free
    assert "bukan Claude" in first.text
    names = [p.name for p in first.proposals]
    assert names == [
        "create_subtask_draft",
        "create_subtask_draft",
        "draft_content_brief",  # "Kampanye"
        "send_client_message",  # "pesan ke klien"
    ]
    for proposal in first.proposals:  # the simulator's output passes the same validation as Claude's
        TOOLS[proposal.name].validate_args(proposal.input, datetime.now(UTC))


async def test_scripted_provider_keywords() -> None:
    provider = ScriptedProvider()
    plain = await provider.plan(_request(snapshot={"task": {"title": "Rapikan arsip"}, "business_unit": {}}))
    assert [p.name for p in plain.proposals] == ["create_subtask_draft", "create_subtask_draft"]
    brief = await provider.plan(_request(snapshot={"task": {"title": "Konten promo"}, "business_unit": {}}))
    assert [p.name for p in brief.proposals][-1] == "draft_content_brief"


CREATIVE = ("draft_creative_brief", "draft_storyboard")


def _creative_snapshot(brief: dict[str, Any] | None, catalog: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "task": {"title": "Video promo Natal", "description": "Buat video pendek."},
        "business_unit": {"code": "STOCK_VIDEO"},
        "creative_project": {
            "id": "p",
            "title": "Promo",
            "description": "",
            "status": "DRAFT",
            "brief": brief,
        },
        "asset_catalog": catalog,
    }


def _asset(n: int, kind: str, duration: str | None) -> dict[str, Any]:
    return {
        "version_id": f"00000000-0000-4000-8000-{n:012d}",
        "kind": kind,
        "title": f"Aset {n}",
        "duration_s": duration,
        "display_width": 1920 if kind != "AUDIO" else None,
        "display_height": 1080 if kind != "AUDIO" else None,
    }


async def test_scripted_provider_drafts_a_brief_until_one_is_approved() -> None:
    from datetime import UTC, datetime

    provider = ScriptedProvider()
    for brief, profile in (
        (None, "landscape_1080p"),
        ({"status": "DRAFT", "profile": "vertical_1080p", "target_duration_seconds": 15}, "vertical_1080p"),
    ):
        response = await provider.plan(
            _request(snapshot=_creative_snapshot(brief, [_asset(1, "VIDEO", "9")]))
        )
        [creative] = [p for p in response.proposals if p.name in CREATIVE]
        assert creative.name == "draft_creative_brief"
        assert creative.input["profile"] == profile
        TOOLS[creative.name].validate_args(creative.input, datetime.now(UTC))


async def test_scripted_provider_storyboards_the_catalog_after_the_brief_is_approved() -> None:
    from datetime import UTC, datetime

    provider = ScriptedProvider()
    brief = {"status": "APPROVED", "profile": "square_1080", "target_duration_seconds": 12}
    catalog = [
        _asset(1, "AUDIO", "60.00"),
        _asset(2, "VIDEO", "3.21"),  # shorter than a scene: used whole
        _asset(3, "IMAGE", None),
        _asset(4, "VIDEO", "0.30"),  # too short for a scene
        _asset(5, "VIDEO", "30.00"),
        _asset(6, "IMAGE", None),  # the target is reached before it
    ]
    response = await provider.plan(_request(snapshot=_creative_snapshot(brief, catalog)))
    [proposal] = [p for p in response.proposals if p.name in CREATIVE]
    assert proposal.name == "draft_storyboard"
    args = TOOLS["draft_storyboard"].validate_args(proposal.input, datetime.now(UTC))
    spec = args.model_dump(mode="json")
    assert spec["profile"] == "square_1080"
    assert [(s["asset_version_id"][-1], s["kind"]) for s in spec["scenes"]] == [
        ("2", "VIDEO"),
        ("3", "IMAGE"),
        ("5", "VIDEO"),
    ]
    assert [s["out_s"] or s["duration_s"] for s in spec["scenes"]] == [3.21, 5.0, 3.79]  # 12 s in all
    assert spec["music"]["asset_version_id"].endswith("1")
    # Nothing it could use: no storyboard, and no proposal that would only fail.
    silent = await provider.plan(_request(snapshot=_creative_snapshot(brief, [_asset(1, "AUDIO", "60")])))
    assert not [p for p in silent.proposals if p.name in CREATIVE]


STOCK = ("create_stock_idea_draft", "draft_stock_metadata")
STOCK_OFFER = ("create_subtask_draft", "create_stock_idea_draft")
KOPI_OFFER = ("create_subtask_draft", "request_hpp_preview", "draft_kopi_daily_summary")


def _stock_snapshot(
    item: dict[str, Any] | None, *, stock_unit: bool = True, title: str = "Klip barista untuk Adobe Stock"
) -> dict[str, Any]:
    return {
        "task": {"title": title, "description": "Siapkan metadata."},
        "business_unit": {"code": "STOCK_VIDEO"},
        "stock_unit": stock_unit,
        "stock_item": item,
    }


async def test_scripted_provider_drafts_stock_metadata_from_what_the_item_says() -> None:
    from datetime import UTC, datetime

    provider = ScriptedProvider()
    item = {
        "id": "00000000-0000-4000-8000-000000000001",
        "content_note": "  -Barista, menuang susu\nke gelas kaca berisi espresso; latte art!  ",
        "idea": {"title": "Latte art pagi", "concept": "Tangan barista.", "shot_notes": None},
    }
    response = await provider.plan(_request(snapshot=_stock_snapshot(item)))
    assert [p.name for p in response.proposals if p.name in STOCK] == ["draft_stock_metadata"]
    [proposal] = [p for p in response.proposals if p.name in STOCK]
    args = TOOLS["draft_stock_metadata"].validate_args(proposal.input, datetime.now(UTC))
    meta = args.model_dump(mode="json")
    assert meta["title"] == "Barista menuang susu ke gelas kaca berisi espresso latte art"
    assert len(meta["title"]) <= 70  # Adobe Stock's limit
    assert len(meta["description"]) <= 150  # Shutterstock's limit
    assert 7 <= len(meta["keywords"]) <= 49  # within both marketplaces' ranges
    assert meta["keywords"][:3] == ["barista", "menuang", "susu"]
    assert meta["categories"] == {"adobe_stock": [], "shutterstock": []}  # it knows no category list
    # Without a note it describes the item from its idea, then from the task.
    for fallback, title in (
        ({"idea": item["idea"]}, "Latte art pagi"),
        ({}, "Klip barista untuk Adobe Stock"),
    ):
        response = await provider.plan(_request(snapshot=_stock_snapshot({"id": item["id"], **fallback})))
        [proposal] = [p for p in response.proposals if p.name in STOCK]
        assert TOOLS[proposal.name].validate_args(proposal.input, datetime.now(UTC)).title == title


async def test_scripted_provider_proposes_a_stock_idea_without_an_item() -> None:
    from datetime import UTC, datetime

    provider = ScriptedProvider()
    asked = _stock_snapshot(None, title="Ide klip barista untuk Adobe Stock")
    response = await provider.plan(_request(snapshot=asked))
    [proposal] = [p for p in response.proposals if p.name in STOCK]
    assert proposal.name == "create_stock_idea_draft"
    idea = TOOLS[proposal.name].validate_args(proposal.input, datetime.now(UTC))
    assert idea.title == "Ide: klip barista untuk Adobe Stock"
    assert "bukan Claude" in idea.rationale
    # Not stock work (or the requester may not draft there): no stock proposal at all.
    other = await provider.plan(_request(snapshot={**asked, "stock_unit": False}))
    assert not [p for p in other.proposals if p.name in STOCK]


async def test_scripted_provider_proposes_a_stock_idea_only_when_the_task_asks_for_one() -> None:
    provider = ScriptedProvider()
    # "video" holds the letters of "ide" and "ideal" starts with them: only the whole word counts.
    for title in ("Rapikan arsip footage", "Video barista untuk Adobe Stock", "Klip ideal untuk arsip"):
        response = await provider.plan(_request(snapshot=_stock_snapshot(None, title=title)))
        assert not [p for p in response.proposals if p.name in STOCK], title
    for title in ("Ide klip musim hujan", "Cari konsep klip barista", "New stock idea: rain"):
        response = await provider.plan(_request(snapshot=_stock_snapshot(None, title=title)))
        assert [p.name for p in response.proposals if p.name in STOCK] == ["create_stock_idea_draft"], title


async def test_scripted_provider_proposes_only_offered_tools() -> None:
    """Like a model: a tool left out of the request cannot be called, the ordinary ones included."""
    provider = ScriptedProvider()
    everything = "Ide konten kampanye: pesan ke klien dan posting Instagram"
    snapshot = _stock_snapshot(None, title=everything)
    for names in (("create_stock_idea_draft",), ("create_subtask_draft",), ("draft_content_brief",), ()):
        response = await provider.plan(_offering(snapshot, names))
        assert {p.name for p in response.proposals} == set(names)
        assert response.stop_reason == ("tool_use" if names else "end_turn")


async def test_scripted_provider_fills_an_automated_run_with_different_ideas() -> None:
    from datetime import UTC, datetime

    snapshot = {
        **_stock_snapshot(None, title="Ide video stock minggu 53"),
        "automation": {
            "key": "stock_weekly_ideas",
            "tools": ["create_stock_idea_draft"],
            "max_proposals": 3,
        },
    }
    response = await ScriptedProvider().plan(_offering(snapshot, ("create_stock_idea_draft",)))
    ideas = [TOOLS[p.name].validate_args(p.input, datetime.now(UTC)) for p in response.proposals]
    assert len({idea.title for idea in ideas}) == 3


CLIENT = ("draft_client_intake", "draft_client_message")
CLIENT_OFFER = ("create_subtask_draft", "draft_content_brief", *CLIENT)


def _client_snapshot(
    project: dict[str, Any] | None, *, title: str = "Pesan klien soal preview"
) -> dict[str, Any]:
    return {
        "task": {"title": title, "description": None},
        "business_unit": {"code": "CLIENT_SERVICES"},
        "client_unit": True,
        "client": {"display_name": "PT Contoh Kopi"},
        "project": project,
        "packages": [{"code": "VIDEO_30S", "name": "Video promosi 30 detik", "unit": "PER_PACKAGE"}],
    }


def _offering(snapshot: dict[str, Any], names: Sequence[str]) -> PlanRequest:
    return replace(_request(snapshot=snapshot), tools=tuple(TOOLS[name].api_definition() for name in names))


async def test_scripted_provider_drafts_an_intake_for_a_client_without_a_project() -> None:
    from datetime import UTC, datetime

    provider = ScriptedProvider()
    snapshot = _client_snapshot(None)
    response = await provider.plan(_offering(snapshot, CLIENT_OFFER))
    # "klien" is in the title, but sending is not offered in Client Services: never proposed.
    assert "send_client_message" not in [p.name for p in response.proposals]
    [proposal] = [p for p in response.proposals if p.name in CLIENT]
    assert proposal.name == "draft_client_intake"
    tool = TOOLS[proposal.name]
    args = tool.validate_args(proposal.input, datetime.now(UTC))
    assert tool.snapshot_rule is not None
    assert tool.snapshot_rule(args, snapshot) is None
    assert [package.code for package in args.suggested_packages] == ["VIDEO_30S"]


async def test_scripted_provider_drafts_a_project_update_with_placeholders_only() -> None:
    from datetime import UTC, datetime

    provider = ScriptedProvider()
    project = {
        "code": "PRJ-2026-0001",
        "title": "Video profil",
        "scope": None,
        "delivery_due": "2027-01-31",
        "videos": [
            {"code": "PRJ-2026-0001-V01", "title": "Video 1", "stage": "REVIEW", "allowance": 2, "used": 1}
        ],
    }
    snapshot = _client_snapshot(project)
    response = await provider.plan(_offering(snapshot, CLIENT_OFFER))
    [proposal] = [p for p in response.proposals if p.name in CLIENT]
    assert proposal.name == "draft_client_message"
    tool = TOOLS[proposal.name]
    args = tool.validate_args(proposal.input, datetime.now(UTC))
    assert args.kind == "PROJECT_UPDATE"
    assert "{{nama_klien}}" in args.text
    assert "{{tenggat}}" in args.text
    assert tool.snapshot_rule is not None
    assert tool.snapshot_rule(args, snapshot) is None
    # A requester who may not draft for clients is offered neither tool: nothing is proposed.
    plain = await provider.plan(_offering(snapshot, ("create_subtask_draft",)))
    assert not [p for p in plain.proposals if p.name in CLIENT or p.name == "send_client_message"]


# ---------------------------------------------------------------------- the simulator reads what is asked
@pytest.mark.parametrize(
    ("title", "automation_max", "ideas"),
    [
        ("Ide klip barista", None, 1),
        ("3 ide klip barista", None, 3),
        ("Dua ide klip barista", None, 2),
        ("Ide klip barista", 3, 3),
        ("Satu ide klip barista", 3, 1),
        ("9 ide klip barista", 3, 3),
        ("9 ide klip barista", None, 5),
        ("0 ide klip barista", None, 1),
    ],
)
async def test_scripted_provider_proposes_as_many_ideas_as_asked(
    title: str, automation_max: int | None, ideas: int
) -> None:
    snapshot = _stock_snapshot(None, title=title)
    if automation_max is not None:
        snapshot["automation"] = {"key": "k", "tools": [], "max_proposals": automation_max}
    response = await ScriptedProvider().plan(_offering(snapshot, STOCK_OFFER))
    titles = [p.input["title"] for p in response.proposals if p.name == "create_stock_idea_draft"]
    assert len(titles) == len(set(titles)) == ideas


@pytest.mark.parametrize(
    ("title", "kind"),
    [
        ("Kabari klien soal proyek", "PROJECT_UPDATE"),
        ("Pengingat tagihan pelunasan", "INVOICE_REMINDER"),
        ("Pengantar preview video pertama", "PREVIEW_COVER"),
    ],
)
async def test_scripted_provider_picks_the_kind_of_message_asked_for(title: str, kind: str) -> None:
    from datetime import UTC, datetime

    project = {"code": "PRJ", "title": "Video", "scope": None, "delivery_due": "2027-01-31", "videos": []}
    snapshot = _client_snapshot(project, title=title)
    response = await ScriptedProvider().plan(_offering(snapshot, CLIENT_OFFER))
    [proposal] = [p for p in response.proposals if p.name == "draft_client_message"]
    assert TOOLS[proposal.name].validate_args(proposal.input, datetime.now(UTC)).kind == kind


def _kopi_menu(title: str, description: str | None = None) -> dict[str, Any]:
    return {
        "task": {"title": title, "description": description},
        "business_unit": {"code": "KOPI_RETAIL"},
        "kopi_unit": True,
        "kopi_catalog": {
            "business_date": "2026-12-24",
            "products": [
                {"code": "KOPI_SUSU", "name": "Kopi Susu", "kind": "RACIK", "groups": [], "options": []},
                {"code": "AMERICANO", "name": "Americano", "kind": "RACIK", "groups": [], "options": []},
            ],
            "items": [{"code": "BIJI", "name": "Biji Kopi"}, {"code": "SUSU", "name": "Susu UHT"}],
            "channels": [],
            "truncated": False,
        },
    }


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Hitung HPP hari ini", {"product_code": "KOPI_SUSU", "cost_changes": [], "new_price": None}),
        ("HPP americano", {"product_code": "AMERICANO", "cost_changes": [], "new_price": None}),
        (
            "HPP Americano bila Biji Kopi naik 10 persen dan Susu UHT turun 5%",
            {
                "product_code": "AMERICANO",
                "cost_changes": [{"item_code": "BIJI", "percent": 10}, {"item_code": "SUSU", "percent": -5}],
                "new_price": None,
            },
        ),
        (
            "Kopi Susu dengan harga jual baru 22000",
            {"product_code": "KOPI_SUSU", "cost_changes": [], "new_price": 22000},
        ),
    ],
)
async def test_scripted_provider_previews_the_product_and_changes_asked_for(
    title: str, expected: dict[str, Any]
) -> None:
    from datetime import UTC, datetime

    response = await ScriptedProvider().plan(_offering(_kopi_menu(title), KOPI_OFFER))
    [proposal] = [p for p in response.proposals if p.name == "request_hpp_preview"]
    args = TOOLS[proposal.name].validate_args(proposal.input, datetime.now(UTC))
    assert args.model_dump(mode="json") == {**expected, "option_codes": []}


@pytest.mark.parametrize(
    ("title", "day"),
    [
        ("Ringkasan hari ini", "2026-12-24"),
        ("Ringkasan kemarin", "2026-12-23"),
        ("Ringkasan untuk 2026-12-20", "2026-12-20"),
        ("Ringkasan untuk 2026-13-45", "2026-12-24"),
    ],
)
async def test_scripted_provider_summarises_the_day_asked_for(title: str, day: str) -> None:
    response = await ScriptedProvider().plan(_offering(_kopi_menu(title), KOPI_OFFER))
    [proposal] = [p for p in response.proposals if p.name == "draft_kopi_daily_summary"]
    assert proposal.input["business_date"] == day


def _with_document(text: str) -> dict[str, Any]:
    return {
        "task": {"title": "Kiriman Instagram suasana sore", "description": None},
        "business_unit": {"code": "KOPI_RETAIL"},
        "marketing": {"products": [], "campaigns": [], "channels": []},
        "company_documents": [{"title": "Gaya bahasa", "heading": "Aturan", "version": 1, "text": text}],
    }


@pytest.mark.parametrize(
    ("text", "caption", "named"),
    [
        ('Sapa pembaca dengan "Sobat Kopi", bukan "kakak".', "Sobat Kopi, ", True),
        ('Setiap teks ditutup dengan "Sampai jumpa di gerai".', " Sampai jumpa di gerai.", True),
        ('Jangan pernah menulis "Gratis ongkir". Hindari "murah".', None, False),
        ('Jangan sapa pembaca dengan "Kakak Cantik".', None, False),
        ('Tutup teks dengan "Satu gelas satu cerita".', None, False),  # a draft may not say a figure
        ("Pakai kalimat pendek.", None, False),
    ],
)
async def test_scripted_provider_follows_a_plain_house_rule_and_never_what_is_ruled_out(
    text: str, caption: str | None, named: bool
) -> None:
    provider = ScriptedProvider()
    plain = (await provider.plan(_request(snapshot=_with_document("")))).proposals
    plan = await provider.plan(_request(snapshot=_with_document(text)))
    (post,) = [proposal for proposal in plan.proposals if proposal.name == "draft_social_post"]
    assert ("Mengikuti dokumen \u201cGaya bahasa\u201d." in plan.text) is named
    if caption is None:
        assert plan.proposals == plain
    else:
        assert caption in post.input["caption"]

"""Agent tools: strict schemas for the model, strict validation by the application, a fixed registry."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from app.domains.agents.canonical import canonical_json, payload_hash
from app.domains.agents.registry import AGENTS, ORCHESTRATOR, check_registry, resolve_model
from app.domains.agents.tools import PROHIBITED_TOOL_NAMES, TOOLS, RiskLevel, ToolArgsInvalid
from app.domains.identity.policy import PERMISSIONS, Permission, PermissionScope

NOW = datetime(2026, 12, 11, 3, 0, tzinfo=UTC)

VALID: dict[str, dict[str, Any]] = {
    "create_subtask_draft": {"title": "Riset referensi", "description": "Detail", "priority": 2},
    "draft_content_brief": {
        "title": "Brief kampanye",
        "objective": "Mengenalkan varian baru.",
        "audience": "Mahasiswa",
        "key_messages": ["Segar", "Lokal"],
        "channels": ["INSTAGRAM", "TIKTOK"],
    },
    "send_client_message": {
        "recipient_name": "Pak Budi",
        "channel": "EMAIL",
        "subject": "Update proyek",
        "body": "Halo Pak,\nDraft video sudah siap ditinjau.",
    },
    "publish_social_post": {
        "channel": "INSTAGRAM",
        "caption": "Kopi baru!",
        "hashtags": ["#KopiBukaTutup", "#kopi_lokal"],
        "scheduled_for": (NOW + timedelta(days=1)).isoformat(),
    },
}


def _reason(tool: str, args: Any) -> str:
    with pytest.raises(ToolArgsInvalid) as exc:
        TOOLS[tool].validate_args(args, NOW)
    return exc.value.reason


# ---------------------------------------------------------------------- registry
def test_registry_grants_only_known_non_prohibited_tools() -> None:
    assert check_registry() == []
    assert not PROHIBITED_TOOL_NAMES & set(TOOLS)
    assert set(ORCHESTRATOR.allowed_tools) == set(TOOLS)
    assert list(AGENTS) == ["orchestrator"]
    assert (ORCHESTRATOR.max_tool_calls, ORCHESTRATOR.max_turns) == (8, 3)


def test_risk_decides_approval_and_every_tool_needs_a_unit_permission() -> None:
    risks = {name: tool.risk for name, tool in TOOLS.items()}
    assert risks == {
        "create_subtask_draft": RiskLevel.LOW,
        "draft_content_brief": RiskLevel.LOW,
        "send_client_message": RiskLevel.MEDIUM,
        "publish_social_post": RiskLevel.HIGH,
    }
    for tool in TOOLS.values():
        assert tool.requires_approval is (tool.risk is not RiskLevel.LOW)
        assert PERMISSIONS[tool.permission].scope is PermissionScope.BUSINESS_UNIT
    assert TOOLS["send_client_message"].permission is Permission.CLIENT_MESSAGES_SEND
    assert TOOLS["publish_social_post"].permission is Permission.SOCIAL_POSTS_PUBLISH


def test_model_alias_resolves_from_settings_only() -> None:
    class FakeSettings:
        agent_model_planner = "claude-opus-5-5"

    assert resolve_model("planner", FakeSettings()) == "claude-opus-5-5"  # type: ignore[arg-type]
    with pytest.raises(KeyError):
        resolve_model("admin", FakeSettings())  # type: ignore[arg-type]


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_schemas_shown_to_the_model_are_strict_and_match_the_validator(name: str) -> None:
    tool = TOOLS[name]
    definition = tool.api_definition()
    assert definition["strict"] is True
    schema = definition["input_schema"]
    assert schema["additionalProperties"] is False
    assert sorted(schema["required"]) == sorted(schema["properties"]) == sorted(tool.args_model.model_fields)
    # The model never chooses the business unit, the requester or a raw URL: scope comes from the run.
    assert not {"business_unit_id", "user_id", "requested_by", "url"} & set(schema["properties"])
    assert 20 <= len(definition["description"]) <= 1024


# ---------------------------------------------------------------------- argument validation
@pytest.mark.parametrize("name", sorted(VALID))
def test_valid_arguments_pass(name: str) -> None:
    args = TOOLS[name].validate_args(VALID[name], NOW)
    summary = TOOLS[name].summarize(args)
    assert 0 < len(summary) <= 300
    assert payload_hash(args.model_dump(mode="json")) == payload_hash(args.model_dump(mode="json"))


def test_normalisation_is_deterministic() -> None:
    args = TOOLS["create_subtask_draft"].validate_args(
        {"priority": 2, "description": "  Detail  ", "title": "  Riset referensi "}, NOW
    )
    assert args.model_dump(mode="json") == {
        "title": "Riset referensi",
        "description": "Detail",
        "priority": 2,
    }
    assert canonical_json({"b": 1, "a": "é"}) == '{"a":"é","b":1}'


@pytest.mark.parametrize(
    ("name", "change", "reason"),
    [
        ("create_subtask_draft", {"business_unit_id": "x"}, "invalid_arguments:extra_forbidden"),
        ("create_subtask_draft", {"priority": "1"}, "invalid_arguments:int_type"),
        ("create_subtask_draft", {"priority": 0}, "invalid_arguments:greater_than_equal"),
        ("create_subtask_draft", {"priority": 6}, "invalid_arguments:less_than_equal"),
        ("create_subtask_draft", {"priority": True}, "invalid_arguments:int_type"),
        ("create_subtask_draft", {"title": "ab"}, "invalid_arguments:too_short"),
        ("create_subtask_draft", {"title": "x" * 201}, "invalid_arguments:too_long"),
        ("create_subtask_draft", {"title": "a" * 1001}, "invalid_arguments:string_too_long"),
        ("create_subtask_draft", {"title": "Bayar\u202eadmin"}, "invalid_arguments:bidi_control_characters"),
        ("create_subtask_draft", {"title": "Ri\x00set"}, "invalid_arguments:control_characters"),
        ("create_subtask_draft", {"title": "Two\nlines"}, "invalid_arguments:control_characters"),
        ("create_subtask_draft", {"description": "x" * 2001}, "invalid_arguments:too_long"),
        (
            "draft_content_brief",
            {"channels": ["INSTAGRAM", "INSTAGRAM"]},
            "invalid_arguments:duplicate_channel",
        ),
        ("draft_content_brief", {"channels": ["TELEGRAM"]}, "invalid_arguments:literal_error"),
        ("draft_content_brief", {"channels": []}, "invalid_arguments:too_short"),
        ("draft_content_brief", {"key_messages": ["a"] * 6}, "invalid_arguments:too_long"),
        ("draft_content_brief", {"objective": "   "}, "invalid_arguments:too_short"),
        ("send_client_message", {"channel": "SMS"}, "invalid_arguments:literal_error"),
        ("send_client_message", {"body": "\u2066hidden\u2069"}, "invalid_arguments:bidi_control_characters"),
        ("send_client_message", {"body": "x" * 2001}, "invalid_arguments:too_long"),
        ("publish_social_post", {"hashtags": ["KopiBukaTutup"]}, "invalid_arguments:invalid_hashtag"),
        ("publish_social_post", {"hashtags": ["#kopi tutup"]}, "invalid_arguments:invalid_hashtag"),
        ("publish_social_post", {"hashtags": ["#kopī"]}, "invalid_arguments:invalid_hashtag"),
        ("publish_social_post", {"hashtags": ["#" + "a" * 51]}, "invalid_arguments:invalid_hashtag"),
        ("publish_social_post", {"hashtags": ["#a"] * 31}, "invalid_arguments:too_long"),
        (
            "publish_social_post",
            {"scheduled_for": "2026-12-12T10:00:00"},
            "invalid_arguments:timezone_required",
        ),
        ("publish_social_post", {"scheduled_for": "tomorrow"}, "invalid_arguments:datetime_parsing"),
        ("publish_social_post", {"scheduled_for": "2026-12-10T10:00:00Z"}, "business_rule:scheduled_in_past"),
        (
            "publish_social_post",
            {"scheduled_for": "2027-06-01T10:00:00Z"},
            "business_rule:scheduled_too_far_ahead",
        ),
        ("publish_social_post", {"caption": "x" * 2201}, "invalid_arguments:too_long"),
    ],
)
def test_invalid_arguments_are_rejected(name: str, change: dict[str, Any], reason: str) -> None:
    assert _reason(name, VALID[name] | change) == reason


@pytest.mark.parametrize("name", sorted(VALID))
def test_missing_arguments_are_rejected(name: str) -> None:
    for field in VALID[name]:
        args = {k: v for k, v in VALID[name].items() if k != field}
        assert _reason(name, args) == "invalid_arguments:missing"


@pytest.mark.parametrize("raw", [None, "title", ["title"], 42])
def test_arguments_must_be_an_object(raw: Any) -> None:
    assert _reason("create_subtask_draft", raw) == "invalid_arguments:not_an_object"


def test_values_that_are_not_json_are_rejected() -> None:
    assert _reason("create_subtask_draft", VALID["create_subtask_draft"] | {"priority": float("nan")}) == (
        "invalid_arguments:not_json"
    )
    assert _reason("create_subtask_draft", VALID["create_subtask_draft"] | {"title": object()}) == (
        "invalid_arguments:not_json"
    )


def test_publish_without_schedule_means_now() -> None:
    args = TOOLS["publish_social_post"].validate_args(
        VALID["publish_social_post"] | {"scheduled_for": None}, NOW
    )
    assert TOOLS["publish_social_post"].summarize(args).startswith("Publikasikan post INSTAGRAM: ")

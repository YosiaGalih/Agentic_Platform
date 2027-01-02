"""Agent tools: strict schemas for the model, strict validation by the application, a fixed registry."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, get_args

import pytest
from app.domains.agents import plan_policy
from app.domains.agents.canonical import canonical_json, payload_hash
from app.domains.agents.providers.base import ToolProposal
from app.domains.agents.registry import AGENTS, ORCHESTRATOR, check_registry, resolve_model
from app.domains.agents.states import PolicyDecision
from app.domains.agents.tools import (
    PROHIBITED_TOOL_NAMES,
    TOOLS,
    RiskLevel,
    StockPlatformName,
    ToolArgsInvalid,
)
from app.domains.identity.policy import PERMISSIONS, Permission, PermissionScope
from app.domains.stock.rules.base import PlatformKey

NOW = datetime(2026, 12, 11, 3, 0, tzinfo=UTC)
CLIP = "6b0e8c2e-4f5a-4c1e-9d0a-2f3b1c4d5e61"
PHOTO = "7c1f9d3f-5a6b-4d2f-8e1b-3a4c2d5e6f72"
SONG = "8d2a0e4a-6b7c-4e3a-9f2c-4b5d3e6f7a83"
VIDEO_SCENE: dict[str, Any] = {
    "asset_version_id": CLIP,
    "kind": "VIDEO",
    "in_s": 1,
    "out_s": 4.5,
    "duration_s": None,
    "fit": "FILL",
    "keep_audio": False,
    "audio_volume": 1,
    "transition": "CUT",
    "transition_s": 0.5,
    "text": None,
}
IMAGE_SCENE: dict[str, Any] = {
    "asset_version_id": PHOTO,
    "kind": "IMAGE",
    "in_s": None,
    "out_s": None,
    "duration_s": 3,
    "fit": "FIT",
    "keep_audio": False,
    "audio_volume": 0,
    "transition": "CROSSFADE",
    "transition_s": 0.5,
    "text": {"content": "Kopi Buka Tutup", "position": "BOTTOM", "size": "M"},
}
MUSIC: dict[str, Any] = {"asset_version_id": SONG, "volume": 0.8, "fade_in_s": 0, "fade_out_s": 1.5}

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
    "draft_creative_brief": {
        "objective": "Mengenalkan kopi susu gula aren ke mahasiswa.",
        "audience": "Mahasiswa",
        "key_messages": ["Segar", "Lokal"],
        "target_duration_seconds": 30,
        "profile": "vertical_1080p",
        "style_notes": None,
    },
    "draft_storyboard": {
        "profile": "landscape_1080p",
        "scenes": [VIDEO_SCENE, IMAGE_SCENE],
        "music": MUSIC,
    },
    "create_stock_idea_draft": {
        "title": "Uap kopi pagi",
        "concept": "Close-up uap naik dari cangkir kopi hitam,\ncahaya pagi dari samping.",
        "shot_notes": None,
        "keywords_seed": ["Kopi", "uap", "kopi"],
        "target_platforms": ["shutterstock", "adobe_stock"],
        "priority": "MEDIUM",
        "rationale": "Klip minuman pagi sering dicari (pengetahuan umum model, bukan data pasar).",
    },
    "draft_stock_metadata": {
        "title": "Uap naik dari cangkir kopi hitam di meja kayu",
        "description": "Close-up uap kopi panas, cahaya pagi dari samping, latar gelap.",
        "keywords": ["Kopi", "uap", "cangkir", "kopi", "pagi"],
        "categories": {"adobe_stock": ["Food"], "shutterstock": []},
    },
    "draft_client_intake": {
        "objective": "Video profil usaha untuk diputar di pameran.",
        "audience": "Calon mitra kafe",
        "key_message": "Kopi lokal, disangrai sendiri.",
        "duration_s": 60,
        "formats": ["vertical_1080p", "landscape_1080p"],
        "deadline_text": "Sebelum pameran akhir Januari",
        "budget_text": None,
        "open_questions": ["Apakah ada logo versi putih?"],
        "suggested_packages": [{"code": "VIDEO_30S", "video_count": 2}],
    },
    "draft_client_message": {
        "kind": "INVOICE_REMINDER",
        "text": "Halo {{nama_klien}},\nInvoice {{nomor_invoice}} sebesar {{jumlah_invoice}} jatuh tempo "
        "{{jatuh_tempo}}.",
    },
    "request_hpp_preview": {
        "product_code": "KOPI_SUSU",
        "option_codes": ["BESAR", "ES", "OAT"],
        "cost_changes": [{"item_code": "SUSU_OAT", "percent": 25}],
        "new_price": 30000,
    },
    "draft_kopi_daily_summary": {
        "business_date": "2026-12-10",
        "text": "Hari ini {{jumlah_pesanan}} pesanan.\nLaba kotor {{laba_kotor}}, laris {{produk_terlaris}}.",
    },
    "draft_social_post": {
        "title": "Teman lembur sore",
        "platform": "instagram",
        "caption": "Sore masih panjang?\nKopi Susu Gula Aren mulai {{harga:KOPI_SUSU}}.",
        "hashtags": ["#KopiBukaTutup", "kopisusu"],
        "picture": "Segelas kopi di meja kerja.",
        "product_code": "KOPI_SUSU",
        "campaign_ref": "K1",
    },
    "draft_content_ideas": {
        "ideas": [
            {"title": "Di balik bar", "sentence": "Barista menyiapkan pesanan pagi."},
            {"title": "Meja favorit", "sentence": "Pelanggan memilih sudut duduknya."},
            {"title": "Kopi Botol 1L", "sentence": "Untuk kulkas kantor."},
        ]
    },
}
STOCK_TOOLS = ("create_stock_idea_draft", "draft_stock_metadata")
CLIENT_TOOLS = ("draft_client_intake", "draft_client_message")
CLIENT_SNAPSHOT: dict[str, Any] = {
    "business_unit": {"code": "CLIENT_SERVICES"},
    "client_unit": True,
    "client": {"display_name": "PT Contoh"},
    "project": None,
    "packages": [{"code": "VIDEO_30S", "name": "Video 30 detik", "unit": "PER_PACKAGE"}],
}
KOPI_TOOLS = ("request_hpp_preview", "draft_kopi_daily_summary")
MARKETING_TOOLS = ("draft_social_post", "draft_content_ideas")
MARKETING_SNAPSHOT: dict[str, Any] = {
    "marketing": {
        "today": "2026-12-11",
        "brand_voice": None,
        "products": [
            {"code": "KOPI_SUSU", "name": "Kopi Susu Gula Aren"},
            {"code": "KOPI_BOTOL_1L", "name": "Kopi Botol 1L"},
        ],
        "promo_channels": [],
        "campaigns": [{"ref": "K1", "id": CLIP, "name": "Lembur", "goal": "Ramai", "running": True}],
    }
}
KOPI_SNAPSHOT: dict[str, Any] = {
    "business_unit": {"code": "KOPI_RETAIL"},
    "kopi_unit": True,
    "kopi_catalog": {
        "business_date": "2026-12-10",
        "products": [
            {
                "code": "KOPI_SUSU",
                "name": "Kopi Susu Gula Aren",
                "kind": "RACIK",
                "options": [
                    {"code": "REGULER", "name": "Reguler", "group": "UKURAN"},
                    {"code": "BESAR", "name": "Besar", "group": "UKURAN"},
                    {"code": "ES", "name": "Es", "group": "SUHU"},
                    {"code": "PANAS", "name": "Panas", "group": "SUHU"},
                    {"code": "OAT", "name": "Oat", "group": "SUSU"},
                    {"code": "EXTRA_SHOT", "name": "Extra Shot", "group": "TAMBAHAN"},
                    {"code": "KURANG_MANIS", "name": "Kurang Manis", "group": "TAMBAHAN"},
                ],
                "groups": [
                    {"code": "UKURAN", "rule": "PILIH_SATU", "max_select": 1},
                    {"code": "SUHU", "rule": "PILIH_SATU", "max_select": 1},
                    {"code": "SUSU", "rule": "PILIH_SATU", "max_select": 1},
                    {"code": "TAMBAHAN", "rule": "TAMBAHAN", "max_select": 1},
                ],
            },
            {"code": "KOPI_BOTOL_1L", "name": "Kopi Botol 1L", "kind": "STOK", "options": [], "groups": []},
        ],
        "items": [{"code": "SUSU_OAT", "name": "Susu Oat"}, {"code": "KOPI", "name": "Kopi"}],
        "channels": [{"code": "LANGSUNG", "name": "Langsung"}],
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
        "draft_creative_brief": RiskLevel.LOW,
        "draft_storyboard": RiskLevel.LOW,
        "create_stock_idea_draft": RiskLevel.LOW,
        "draft_stock_metadata": RiskLevel.LOW,
        "draft_client_intake": RiskLevel.LOW,
        "draft_client_message": RiskLevel.LOW,
        "request_hpp_preview": RiskLevel.LOW,
        "draft_kopi_daily_summary": RiskLevel.LOW,
        "draft_social_post": RiskLevel.LOW,
        "draft_content_ideas": RiskLevel.LOW,
    }
    for tool in TOOLS.values():
        assert tool.requires_approval is (tool.risk is not RiskLevel.LOW)
        assert tool.permissions[0] is tool.permission
        assert all(PERMISSIONS[p].scope is PermissionScope.BUSINESS_UNIT for p in tool.permissions)
    assert TOOLS["send_client_message"].permission is Permission.CLIENT_MESSAGES_SEND
    assert TOOLS["draft_creative_brief"].permissions == (Permission.CREATIVE_EDIT,)
    # A storyboard names assets, so its requester must also be allowed to read them.
    assert TOOLS["draft_storyboard"].permissions == (Permission.CREATIVE_EDIT, Permission.ASSETS_READ)
    # Stock drafts (docs/phase-3/DESIGN.md section 10): metadata describes an item, so it needs reading it.
    assert TOOLS["create_stock_idea_draft"].permissions == (Permission.STOCK_EDIT,)
    assert TOOLS["draft_stock_metadata"].permissions == (Permission.STOCK_EDIT, Permission.STOCK_READ)
    # Client drafts (docs/phase-4/DESIGN.md section 10): only people who may edit the client's work.
    assert all(TOOLS[name].permissions == (Permission.CLIENTS_EDIT,) for name in CLIENT_TOOLS)
    # Kopi drafts (docs/phase-5/DESIGN.md section 10): costs for the preview, reports for the summary.
    assert TOOLS["request_hpp_preview"].permissions == (Permission.KOPI_COSTS_READ,)
    assert TOOLS["draft_kopi_daily_summary"].permissions == (Permission.KOPI_REPORTS_READ,)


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
    # The model never chooses the business unit, the project, the stock item, the requester or a raw URL:
    # scope comes from the run.
    assert not {"business_unit_id", "project_id", "item_id", "user_id", "requested_by", "url"} & set(
        schema["properties"]
    )
    assert 20 <= len(definition["description"]) <= 1024


# Keywords strict tool use does not enforce: limits live in the validator, never only in the schema.
UNENFORCED_KEYWORDS = {
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minItems",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
}


def _schema_nodes(node: Any, path: str = "$") -> list[tuple[str, dict[str, Any]]]:
    if not isinstance(node, dict):
        return []
    found = [(path, node)]
    for key, child in (node.get("properties") or {}).items():
        found += _schema_nodes(child, f"{path}.{key}")
    if "items" in node:
        found += _schema_nodes(node["items"], f"{path}[]")
    for index, option in enumerate(node.get("anyOf") or []):
        found += _schema_nodes(option, f"{path}|{index}")
    return found


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_every_object_in_a_tool_schema_is_closed_and_fully_required(name: str) -> None:
    nodes = _schema_nodes(TOOLS[name].api_definition()["input_schema"])
    for path, node in nodes:
        assert not UNENFORCED_KEYWORDS & set(node), path
        assert not {"$ref", "$defs"} & set(node), path
        types = node.get("type")
        if types == "object" or (isinstance(types, list) and "object" in types):
            assert node["additionalProperties"] is False, path
            assert sorted(node["required"]) == sorted(node["properties"]), path
    if name == "draft_storyboard":  # the nested scene, overlay and music objects were all visited
        assert {"$.scenes[]", "$.music|0"} <= {path for path, _ in nodes}
    if name == "draft_stock_metadata":  # one list of categories per marketplace, all of them required
        assert {"$.categories.adobe_stock", "$.categories.shutterstock"} <= {path for path, _ in nodes}


# ---------------------------------------------------------------------- argument validation
def test_every_tool_has_valid_example_arguments() -> None:
    assert set(VALID) == set(TOOLS)


@pytest.mark.parametrize("name", sorted(VALID))
def test_valid_arguments_pass(name: str) -> None:
    args = TOOLS[name].validate_args(VALID[name], NOW)
    summary = TOOLS[name].summarize(args)
    assert 0 < len(summary) <= 300
    assert payload_hash(args.model_dump(mode="json")) == payload_hash(args.model_dump(mode="json"))


@pytest.mark.parametrize("name", sorted(VALID))
def test_stored_arguments_validate_again_unchanged(name: str) -> None:
    # A step stores the dumped arguments and the executor validates them again before running the tool:
    # the second validation must give the same arguments and the same hash.
    args = TOOLS[name].validate_args(VALID[name], NOW)
    stored = args.model_dump(mode="json")
    again = TOOLS[name].validate_args(stored, NOW)
    assert again == args
    assert payload_hash(again.model_dump(mode="json")) == payload_hash(stored)


def test_creative_summaries_are_deterministic() -> None:
    brief = TOOLS["draft_creative_brief"]
    assert brief.summarize(brief.validate_args(VALID["draft_creative_brief"], NOW)) == (
        "Susun draf brief video (vertical_1080p, 30 detik): Mengenalkan kopi susu gula aren ke mahasiswa."
    )
    storyboard = TOOLS["draft_storyboard"]
    assert storyboard.summarize(storyboard.validate_args(VALID["draft_storyboard"], NOW)) == (
        "Susun draf storyboard (landscape_1080p): 2 adegan, dengan musik"
    )
    silent = storyboard.validate_args(VALID["draft_storyboard"] | {"music": None}, NOW)
    assert storyboard.summarize(silent) == "Susun draf storyboard (landscape_1080p): 2 adegan"


def test_creative_tools_need_a_video_project_in_the_snapshot() -> None:
    project = {"creative_project": {"id": CLIP, "status": "DRAFT"}, "asset_catalog": []}
    for name in ("draft_creative_brief", "draft_storyboard"):
        precondition = TOOLS[name].precondition
        assert precondition is not None
        assert precondition({}) == "no_creative_project"
        assert precondition({"creative_project": None, "asset_catalog": []}) == "no_creative_project"
        assert precondition(project) is None
    assert all(TOOLS[name].precondition is None for name in ("create_subtask_draft", "draft_content_brief"))


def test_marketing_drafts_need_the_marketing_context_and_name_only_what_it_shows() -> None:
    for name in MARKETING_TOOLS:
        tool = TOOLS[name]
        assert tool.permissions == (Permission.MARKETING_EDIT,)
        assert tool.precondition is not None
        assert tool.precondition({}) == tool.precondition({"marketing": None}) == "not_marketing_work"
        assert tool.precondition(MARKETING_SNAPSHOT) is None
        assert tool.snapshot_rule is not None
        assert tool.snapshot_rule(tool.validate_args(VALID[name], NOW), MARKETING_SNAPSHOT) is None
    post = TOOLS["draft_social_post"]

    def shown(**changed: Any) -> str | None:
        assert post.snapshot_rule is not None
        return post.snapshot_rule(
            post.validate_args(VALID["draft_social_post"] | changed, NOW), MARKETING_SNAPSHOT
        )

    assert shown(product_code=None, campaign_ref=None) is None
    assert shown(caption="Kopi Botol 1L untuk kulkas kantor.") is None  # the name's own figure
    assert shown(caption="Ambil 1L saja.") == "figure_in_caption"  # not without the rest of the name
    assert shown(caption="Mulai {{harga:TEH}}.") == "unknown_product"
    assert shown(product_code="kopi_susu") == "unknown_product"
    assert shown(campaign_ref="K2") == "unknown_campaign"
    assert shown(title="Harga {{harga:KOPI_SUSU}}") == "placeholder_in_title"
    assert shown(picture="Papan {harga}") == "placeholder_in_picture"
    for nothing in ("", "   ", "\n"):  # refused like any other answer, never an error of the planner
        with pytest.raises(ToolArgsInvalid, match="invalid_arguments:EMPTY"):
            shown(picture=nothing)
    # No context left at all (never offered then): everything named is unknown.
    assert post.snapshot_rule is not None
    args = post.validate_args(VALID["draft_social_post"], NOW)
    assert post.snapshot_rule(args, {}) == "unknown_product"


def test_the_platforms_a_draft_may_name_are_those_a_person_may_choose() -> None:
    from typing import get_args

    from app.domains.agents.tools import SocialPlatformName
    from app.domains.publishing.platforms import SocialPlatform

    assert set(get_args(SocialPlatformName)) == {platform.value for platform in SocialPlatform}


def test_client_messages_are_never_sent_from_a_client_services_task() -> None:
    # docs/phase-4/DESIGN.md section 10: in Client Services the agent drafts, a person sends.
    send = TOOLS["send_client_message"].precondition
    assert send is not None
    assert send({}) is None  # a snapshot without a unit: the planner's other checks decide
    assert send({"business_unit": {"code": "KOPI_RETAIL"}}) == "kopi_task"  # docs/phase-5/DESIGN.md 10
    assert send(KOPI_SNAPSHOT) == "kopi_task"
    assert send({"business_unit": {"code": "STOCK_VIDEO"}}) is None
    assert send({"business_unit": {"code": "CLIENT_SERVICES"}}) == "client_services_task"
    assert send(CLIENT_SNAPSHOT) == "client_services_task"


def test_client_tools_need_a_client_task_with_a_linked_client() -> None:
    for name in CLIENT_TOOLS:
        precondition = TOOLS[name].precondition
        assert precondition is not None
        assert precondition({}) == "not_a_client_task"  # a snapshot frozen before Phase 4
        assert precondition({"client_unit": False, "client": None}) == "not_a_client_task"
        assert precondition({"client_unit": True, "client": None}) == "no_linked_client"
        assert precondition(CLIENT_SNAPSHOT) is None


def test_suggested_packages_must_be_packages_the_run_was_shown() -> None:
    intake = TOOLS["draft_client_intake"]
    rule = intake.snapshot_rule
    assert rule is not None
    args = intake.validate_args(VALID["draft_client_intake"], NOW)
    assert rule(args, CLIENT_SNAPSHOT) is None
    assert rule(args, CLIENT_SNAPSHOT | {"packages": []}) == "unknown_package"
    assert rule(args, {"client_unit": True}) == "unknown_package"
    other = CLIENT_SNAPSHOT | {"packages": [{"code": "VIDEO_60S", "name": "x", "unit": "PER_PACKAGE"}]}
    assert rule(args, other) == "unknown_package"
    none = intake.validate_args(VALID["draft_client_intake"] | {"suggested_packages": []}, NOW)
    assert rule(none, CLIENT_SNAPSHOT | {"packages": []}) is None


def test_messages_about_project_work_need_a_linked_project() -> None:
    message = TOOLS["draft_client_message"]
    rule = message.snapshot_rule
    assert rule is not None
    project = {"code": "KBT-P-0001", "title": "Video profil", "videos": []}
    for kind in ("INVOICE_REMINDER", "PROJECT_UPDATE", "PREVIEW_COVER"):
        args = message.validate_args(VALID["draft_client_message"] | {"kind": kind}, NOW)
        assert rule(args, CLIENT_SNAPSHOT) == "no_linked_project"
        assert rule(args, CLIENT_SNAPSHOT | {"project": project}) is None
    for kind in ("QUOTE_COVER", "CLARIFICATION"):  # a quote is sent before there is a project
        args = message.validate_args(VALID["draft_client_message"] | {"kind": kind}, NOW)
        assert rule(args, CLIENT_SNAPSHOT) is None
    assert all(
        TOOLS[name].snapshot_rule is None
        for name in TOOLS
        if name not in CLIENT_TOOLS + KOPI_TOOLS + MARKETING_TOOLS
    )


def test_kopi_tools_need_a_kopi_task_with_its_catalog() -> None:
    for name in KOPI_TOOLS:
        precondition = TOOLS[name].precondition
        assert precondition is not None
        assert precondition({}) == "not_a_kopi_task"  # a snapshot frozen before Phase 5
        assert precondition({"kopi_unit": False, "kopi_catalog": None}) == "not_a_kopi_task"
        assert precondition({"kopi_unit": True, "kopi_catalog": None}) == "no_kopi_catalog"
        assert precondition(KOPI_SNAPSHOT) is None


def test_an_hpp_preview_names_only_what_the_run_was_shown() -> None:
    preview = TOOLS["request_hpp_preview"]
    rule = preview.snapshot_rule
    assert rule is not None

    def check(**change: Any) -> str | None:
        assert rule is not None
        return rule(preview.validate_args(VALID["request_hpp_preview"] | change, NOW), KOPI_SNAPSHOT)

    assert check() is None
    assert check(product_code="KOPI_GRATIS") == "unknown_product"
    assert check(option_codes=["JUMBO"]) == "unknown_option"
    # An option of another product: the bottled coffee has no size.
    assert check(product_code="KOPI_BOTOL_1L", option_codes=["BESAR"]) == "unknown_option"
    assert check(product_code="KOPI_BOTOL_1L", option_codes=[]) is None
    assert check(cost_changes=[{"item_code": "EMAS", "percent": 10}]) == "unknown_item"
    assert rule(preview.validate_args(VALID["request_hpp_preview"], NOW), {}) == "no_kopi_catalog"


def test_an_hpp_preview_keeps_to_the_option_group_rules_it_was_shown() -> None:
    """Review I-2: a selection the recipe cannot sell would be stored and could never be filled."""
    preview = TOOLS["request_hpp_preview"]
    rule = preview.snapshot_rule
    assert rule is not None

    def check(options: list[str], snapshot: dict[str, Any] = KOPI_SNAPSHOT) -> str | None:
        assert rule is not None
        args = preview.validate_args(VALID["request_hpp_preview"] | {"option_codes": options}, NOW)
        return rule(args, snapshot)

    assert check([]) is None  # every group keeps its default
    assert check(["ES", "EXTRA_SHOT"]) is None
    assert check(["ES", "PANAS"]) == "option_selection_invalid"  # two in a choose-one group
    assert check(["BESAR", "REGULER"]) == "option_selection_invalid"
    assert check(["EXTRA_SHOT", "KURANG_MANIS"]) == "option_selection_invalid"  # above max_select 1
    # A snapshot without the group rules (frozen before they were shown) cannot vouch for a selection.
    [susu, botol] = KOPI_SNAPSHOT["kopi_catalog"]["products"]
    bare = {k: v for k, v in susu.items() if k != "groups"}
    old = KOPI_SNAPSHOT | {"kopi_catalog": KOPI_SNAPSHOT["kopi_catalog"] | {"products": [bare, botol]}}
    assert check(["ES"], old) == "option_selection_invalid"
    assert check([], old) is None


def test_a_daily_summary_is_for_one_of_the_last_31_business_days() -> None:
    summary = TOOLS["draft_kopi_daily_summary"]
    rule = summary.snapshot_rule
    assert rule is not None
    today = date(2026, 12, 10)
    for offset, expected in ((0, None), (-31, None), (-32, "date_out_of_range"), (1, "date_out_of_range")):
        day = str(today + timedelta(days=offset))
        args = summary.validate_args(VALID["draft_kopi_daily_summary"] | {"business_date": day}, NOW)
        assert rule(args, KOPI_SNAPSHOT) == expected, offset


def test_kopi_summaries_are_deterministic() -> None:
    preview = TOOLS["request_hpp_preview"]
    assert preview.summarize(preview.validate_args(VALID["request_hpp_preview"], NOW)) == (
        "Hitung pratinjau HPP KOPI_SUSU (BESAR, ES, OAT), 1 perubahan biaya, dengan harga baru"
    )
    plain = preview.validate_args(
        {"product_code": "KOPI_BOTOL_1L", "option_codes": [], "cost_changes": [], "new_price": None}, NOW
    )
    assert preview.summarize(plain) == "Hitung pratinjau HPP KOPI_BOTOL_1L"
    summary = TOOLS["draft_kopi_daily_summary"]
    assert summary.summarize(summary.validate_args(VALID["draft_kopi_daily_summary"], NOW)) == (
        "Susun draf ringkasan harian 2026-12-10: Hari ini {{jumlah_pesanan}} pesanan. Laba kotor "
        "{{laba_kotor}}, laris {{produk_terlaris}}."
    )


def test_client_summaries_are_deterministic() -> None:
    intake = TOOLS["draft_client_intake"]
    assert intake.summarize(intake.validate_args(VALID["draft_client_intake"], NOW)) == (
        "Susun draf intake klien (1 paket): Video profil usaha untuk diputar di pameran."
    )
    message = TOOLS["draft_client_message"]
    assert message.summarize(message.validate_args(VALID["draft_client_message"], NOW)) == (
        "Susun draf pesan klien (INVOICE_REMINDER): Halo {{nama_klien}}, Invoice {{nomor_invoice}} sebesar "
        "{{jumlah_invoice}} jatuh tempo {{jatuh_tempo}}."
    )


def test_client_arguments_are_cleaned() -> None:
    intake = TOOLS["draft_client_intake"].validate_args(
        VALID["draft_client_intake"]
        | {
            "objective": "  Video profil usaha untuk diputar di pameran. ",
            "audience": "   ",
            "formats": ["vertical_1080p", "landscape_1080p", "vertical_1080p"],
        },
        NOW,
    )
    assert intake.model_dump(mode="json") == VALID["draft_client_intake"] | {
        "audience": None,
        "formats": ["landscape_1080p", "vertical_1080p"],  # unique, in profile order
    }


def test_the_stock_tools_name_exactly_the_marketplaces() -> None:
    assert set(get_args(StockPlatformName)) == {key.value for key in PlatformKey}


def test_stock_summaries_are_deterministic() -> None:
    idea = TOOLS["create_stock_idea_draft"]
    assert idea.summarize(idea.validate_args(VALID["create_stock_idea_draft"], NOW)) == (
        "Usulkan ide stock (MEDIUM): Uap kopi pagi"
    )
    meta = TOOLS["draft_stock_metadata"]
    assert meta.summarize(meta.validate_args(VALID["draft_stock_metadata"], NOW)) == (
        "Susun draf metadata stock (4 kata kunci): Uap naik dari cangkir kopi hitam di meja kayu"
    )


def test_stock_tools_need_a_stock_task_or_its_item_in_the_snapshot() -> None:
    idea, meta = (TOOLS[name].precondition for name in STOCK_TOOLS)
    assert idea is not None
    assert meta is not None
    item = {"id": CLIP}
    for snapshot, idea_reason, meta_reason in (
        ({}, "not_a_stock_task", "no_stock_item"),  # a snapshot frozen before Phase 3
        ({"stock_unit": False, "stock_item": None}, "not_a_stock_task", "no_stock_item"),
        ({"stock_unit": True, "stock_item": None}, None, "no_stock_item"),
        ({"stock_unit": True, "stock_item": item}, None, None),
    ):
        assert (idea(snapshot), meta(snapshot)) == (idea_reason, meta_reason)


def test_stock_arguments_are_cleaned_like_the_api_cleans_them() -> None:
    idea = TOOLS["create_stock_idea_draft"].validate_args(
        VALID["create_stock_idea_draft"] | {"title": "  Uap kopi pagi ", "shot_notes": "   "}, NOW
    )
    assert idea.model_dump(mode="json") == VALID["create_stock_idea_draft"] | {
        "keywords_seed": ["kopi", "uap"],  # lowercase, unique, in first-seen order
        "target_platforms": ["adobe_stock", "shutterstock"],  # in marketplace order
    }
    meta = TOOLS["draft_stock_metadata"].validate_args(
        VALID["draft_stock_metadata"] | {"categories": {"adobe_stock": ["Food", "Food"], "shutterstock": []}},
        NOW,
    )
    assert meta.model_dump(mode="json") == VALID["draft_stock_metadata"] | {
        "keywords": ["kopi", "uap", "cangkir", "pagi"],
        "categories": {"adobe_stock": ["Food"], "shutterstock": []},
    }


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
        # The model cannot pick the scope: the project and unit come from the run's task.
        ("draft_creative_brief", {"business_unit_id": "x"}, "invalid_arguments:extra_forbidden"),
        ("draft_creative_brief", {"project_id": CLIP}, "invalid_arguments:extra_forbidden"),
        ("draft_creative_brief", {"profile": "4k"}, "invalid_arguments:enum"),
        ("draft_creative_brief", {"target_duration_seconds": 30.0}, "invalid_arguments:int_type"),
        ("draft_creative_brief", {"target_duration_seconds": True}, "invalid_arguments:int_type"),
        ("draft_creative_brief", {"target_duration_seconds": 4}, "invalid_arguments:greater_than_equal"),
        ("draft_creative_brief", {"target_duration_seconds": 181}, "invalid_arguments:less_than_equal"),
        ("draft_creative_brief", {"key_messages": []}, "invalid_arguments:too_short"),
        ("draft_creative_brief", {"key_messages": ["a"] * 6}, "invalid_arguments:too_long"),
        ("draft_creative_brief", {"objective": "x" * 1001}, "invalid_arguments:too_long"),
        ("draft_creative_brief", {"objective": "  "}, "invalid_arguments:too_short"),
        ("draft_creative_brief", {"audience": "Two\nlines"}, "invalid_arguments:control_characters"),
        (
            "draft_creative_brief",
            {"style_notes": "a\u2066b\u2069"},
            "invalid_arguments:bidi_control_characters",
        ),
        ("draft_storyboard", {"business_unit_id": "x"}, "invalid_arguments:extra_forbidden"),
        ("draft_storyboard", {"project_id": CLIP}, "invalid_arguments:extra_forbidden"),
        ("draft_storyboard", {"profile": "4k"}, "invalid_arguments:enum"),
        ("draft_storyboard", {"scenes": []}, "invalid_arguments:too_short"),
        ("draft_storyboard", {"scenes": [VIDEO_SCENE] * 31}, "invalid_arguments:too_long"),
        ("draft_storyboard", {"scenes": [IMAGE_SCENE]}, "invalid_arguments:first_scene_crossfade"),
        (
            "draft_storyboard",
            {"scenes": [VIDEO_SCENE | {"asset_version_id": "../../kbt-media/originals"}]},
            "invalid_arguments:uuid_parsing",
        ),
        (
            "draft_storyboard",
            {"scenes": [VIDEO_SCENE | {"kind": "AUDIO"}]},
            "invalid_arguments:literal_error",
        ),
        ("draft_storyboard", {"scenes": [VIDEO_SCENE | {"keep_audio": 1}]}, "invalid_arguments:bool_type"),
        ("draft_storyboard", {"scenes": [VIDEO_SCENE | {"out_s": "4.5"}]}, "invalid_arguments:decimal_type"),
        (
            "draft_storyboard",
            {"scenes": [VIDEO_SCENE | {"duration_s": 2}]},
            "invalid_arguments:duration_not_allowed",
        ),
        (
            "draft_storyboard",
            {"scenes": [VIDEO_SCENE | {"storage_key": "originals/x"}]},
            "invalid_arguments:extra_forbidden",
        ),
        (
            "draft_storyboard",
            {"scenes": [VIDEO_SCENE | {"text": {"content": "a\u202eb", "position": "TOP", "size": "S"}}]},
            "invalid_arguments:bidi_control_characters",
        ),
        ("draft_storyboard", {"music": MUSIC | {"volume": 1.5}}, "invalid_arguments:less_than_equal"),
        # Stock drafts: the unit and the item come from the run's task; text follows stock/text.py.
        ("create_stock_idea_draft", {"business_unit_id": "x"}, "invalid_arguments:extra_forbidden"),
        ("create_stock_idea_draft", {"task_id": CLIP}, "invalid_arguments:extra_forbidden"),
        ("create_stock_idea_draft", {"title": "x" * 121}, "invalid_arguments:TOO_LONG"),
        ("create_stock_idea_draft", {"title": "  "}, "invalid_arguments:EMPTY"),
        ("create_stock_idea_draft", {"title": "Uap\u202ekopi"}, "invalid_arguments:INVISIBLE_CHARACTER"),
        ("create_stock_idea_draft", {"concept": " \n "}, "invalid_arguments:EMPTY"),
        ("create_stock_idea_draft", {"concept": "x" * 2001}, "invalid_arguments:TOO_LONG"),
        ("create_stock_idea_draft", {"shot_notes": "x" * 2001}, "invalid_arguments:TOO_LONG"),
        (
            "create_stock_idea_draft",
            {"keywords_seed": [f"kata{i}" for i in range(21)]},
            "invalid_arguments:TOO_MANY",
        ),
        ("create_stock_idea_draft", {"keywords_seed": ["kopi, susu"]}, "invalid_arguments:COMMA_NOT_ALLOWED"),
        ("create_stock_idea_draft", {"keywords_seed": ["=1+1"]}, "invalid_arguments:FORMULA_PREFIX"),
        ("create_stock_idea_draft", {"target_platforms": ["etsy"]}, "invalid_arguments:literal_error"),
        ("create_stock_idea_draft", {"priority": "URGENT"}, "invalid_arguments:literal_error"),
        ("create_stock_idea_draft", {"rationale": "x" * 1001}, "invalid_arguments:TOO_LONG"),
        ("create_stock_idea_draft", {"rationale": " "}, "invalid_arguments:EMPTY"),
        ("draft_stock_metadata", {"item_id": CLIP}, "invalid_arguments:extra_forbidden"),
        ("draft_stock_metadata", {"business_unit_id": "x"}, "invalid_arguments:extra_forbidden"),
        ("draft_stock_metadata", {"title": "=cmd|' /C calc'!A0"}, "invalid_arguments:FORMULA_PREFIX"),
        ("draft_stock_metadata", {"title": "  @SUM(A1)"}, "invalid_arguments:FORMULA_PREFIX"),
        ("draft_stock_metadata", {"title": "Kopi, uap"}, "invalid_arguments:COMMA_NOT_ALLOWED"),
        ("draft_stock_metadata", {"title": "x" * 201}, "invalid_arguments:TOO_LONG"),
        ("draft_stock_metadata", {"description": "a\u2066b\u2069"}, "invalid_arguments:INVISIBLE_CHARACTER"),
        ("draft_stock_metadata", {"description": "x" * 201}, "invalid_arguments:TOO_LONG"),
        ("draft_stock_metadata", {"keywords": []}, "invalid_arguments:EMPTY"),
        ("draft_stock_metadata", {"keywords": ["kopi, susu"]}, "invalid_arguments:COMMA_NOT_ALLOWED"),
        ("draft_stock_metadata", {"keywords": [f"kata{i}" for i in range(60)]}, "invalid_arguments:TOO_MANY"),
        ("draft_stock_metadata", {"keywords": ["k" * 51]}, "invalid_arguments:TOO_LONG"),
        (
            "draft_stock_metadata",
            {"categories": {"adobe_stock": [], "shutterstock": [], "etsy": []}},
            "invalid_arguments:extra_forbidden",
        ),
        (
            "draft_stock_metadata",
            {"categories": {"adobe_stock": [f"K{i}" for i in range(6)], "shutterstock": []}},
            "invalid_arguments:TOO_MANY",
        ),
        (
            "draft_stock_metadata",
            {"categories": {"adobe_stock": ["Food, Drink"], "shutterstock": []}},
            "invalid_arguments:COMMA_NOT_ALLOWED",
        ),
        (
            "draft_storyboard",
            {"music": MUSIC | {"url": "https://x.test/a.mp3"}},
            "invalid_arguments:extra_forbidden",
        ),
        # Client drafts: the client, project and unit come from the run's task; no amounts, ever.
        ("draft_client_intake", {"client_id": CLIP}, "invalid_arguments:extra_forbidden"),
        ("draft_client_intake", {"business_unit_id": "x"}, "invalid_arguments:extra_forbidden"),
        ("draft_client_intake", {"objective": "  "}, "invalid_arguments:EMPTY"),
        ("draft_client_intake", {"objective": "x" * 501}, "invalid_arguments:TOO_LONG"),
        ("draft_client_intake", {"objective": "Total Rp 5.000.000"}, "invalid_arguments:MONEY_IN_TEXT"),
        ("draft_client_intake", {"audience": "a\u202eb"}, "invalid_arguments:INVISIBLE_CHARACTER"),
        ("draft_client_intake", {"key_message": "Anggaran 5 juta"}, "invalid_arguments:MONEY_IN_TEXT"),
        ("draft_client_intake", {"budget_text": "Sekitar Rp 10 juta"}, "invalid_arguments:MONEY_IN_TEXT"),
        ("draft_client_intake", {"budget_text": "x" * 101}, "invalid_arguments:TOO_LONG"),
        ("draft_client_intake", {"deadline_text": "Dua\nbaris"}, "invalid_arguments:INVISIBLE_CHARACTER"),
        ("draft_client_intake", {"duration_s": 4}, "invalid_arguments:greater_than_equal"),
        ("draft_client_intake", {"duration_s": 601}, "invalid_arguments:less_than_equal"),
        ("draft_client_intake", {"duration_s": 30.0}, "invalid_arguments:int_type"),
        ("draft_client_intake", {"duration_s": True}, "invalid_arguments:int_type"),
        ("draft_client_intake", {"formats": ["4k"]}, "invalid_arguments:literal_error"),
        ("draft_client_intake", {"open_questions": ["Kapan?"] * 11}, "invalid_arguments:TOO_MANY"),
        ("draft_client_intake", {"open_questions": ["x" * 301]}, "invalid_arguments:TOO_LONG"),
        ("draft_client_intake", {"open_questions": ["Sisa 1.500.000?"]}, "invalid_arguments:MONEY_IN_TEXT"),
        (
            "draft_client_intake",
            {"suggested_packages": [{"code": f"P{i}X", "video_count": 1} for i in range(6)]},
            "invalid_arguments:TOO_MANY",
        ),
        (
            "draft_client_intake",
            {"suggested_packages": [{"code": "VIDEO_30S", "video_count": 0}]},
            "invalid_arguments:greater_than_equal",
        ),
        (
            "draft_client_intake",
            {"suggested_packages": [{"code": "VIDEO_30S", "video_count": 21}]},
            "invalid_arguments:less_than_equal",
        ),
        (
            "draft_client_intake",
            {"suggested_packages": [{"code": "video 30s", "video_count": 1}]},
            "invalid_arguments:INVALID_PACKAGE_CODE",
        ),
        (
            "draft_client_intake",
            {"suggested_packages": [{"code": "VIDEO_30S", "video_count": 1}] * 2},
            "invalid_arguments:DUPLICATE_PACKAGE",
        ),
        (
            "draft_client_intake",
            {"suggested_packages": [{"code": "VIDEO_30S", "video_count": 1, "unit_price": "1"}]},
            "invalid_arguments:extra_forbidden",
        ),
        ("draft_client_message", {"client_id": CLIP}, "invalid_arguments:extra_forbidden"),
        ("draft_client_message", {"invoice_id": CLIP}, "invalid_arguments:extra_forbidden"),
        ("draft_client_message", {"kind": "THANK_YOU"}, "invalid_arguments:literal_error"),
        ("draft_client_message", {"text": " \n "}, "invalid_arguments:EMPTY"),
        ("draft_client_message", {"text": "x" * 2001}, "invalid_arguments:TOO_LONG"),
        ("draft_client_message", {"text": "Total Rp 5.000.000"}, "invalid_arguments:MONEY_IN_TEXT"),
        ("draft_client_message", {"text": "Sandi: {{password}}"}, "invalid_arguments:UNKNOWN_PLACEHOLDER"),
        ("draft_client_message", {"text": "Halo\u2066 klien"}, "invalid_arguments:INVISIBLE_CHARACTER"),
        ("request_hpp_preview", {"product_code": "kopi susu"}, "invalid_arguments:INVALID_CODE"),
        ("request_hpp_preview", {"product_code": "K" * 28}, "invalid_arguments:INVALID_CODE"),
        ("request_hpp_preview", {"option_codes": ["BESAR", "BESAR"]}, "invalid_arguments:DUPLICATE_OPTION"),
        (
            "request_hpp_preview",
            {"option_codes": [f"OPSI_{i}" for i in range(11)]},
            "invalid_arguments:TOO_MANY",
        ),
        ("request_hpp_preview", {"option_codes": ["es"]}, "invalid_arguments:INVALID_CODE"),
        (
            "request_hpp_preview",
            {"cost_changes": [{"item_code": f"BAHAN_{i}", "percent": 5} for i in range(6)]},
            "invalid_arguments:TOO_MANY",
        ),
        (
            "request_hpp_preview",
            {
                "cost_changes": [
                    {"item_code": "SUSU_OAT", "percent": 5},
                    {"item_code": "SUSU_OAT", "percent": 9},
                ]
            },
            "invalid_arguments:DUPLICATE_ITEM",
        ),
        (
            "request_hpp_preview",
            {"cost_changes": [{"item_code": "SUSU_OAT", "percent": 0}]},
            "invalid_arguments:ZERO_PERCENT",
        ),
        (
            "request_hpp_preview",
            {"cost_changes": [{"item_code": "SUSU_OAT", "percent": -51}]},
            "invalid_arguments:greater_than_equal",
        ),
        (
            "request_hpp_preview",
            {"cost_changes": [{"item_code": "SUSU_OAT", "percent": 201}]},
            "invalid_arguments:less_than_equal",
        ),
        (
            "request_hpp_preview",
            {"cost_changes": [{"item_code": "SUSU_OAT", "percent": 10, "avg_cost": "40"}]},
            "invalid_arguments:extra_forbidden",
        ),
        ("request_hpp_preview", {"new_price": 10_000_001}, "invalid_arguments:less_than_equal"),
        ("request_hpp_preview", {"new_price": 0}, "invalid_arguments:greater_than_equal"),
        ("request_hpp_preview", {"new_price": "30000"}, "invalid_arguments:int_type"),
        ("request_hpp_preview", {"price_id": CLIP}, "invalid_arguments:extra_forbidden"),
        ("draft_kopi_daily_summary", {"text": " \n "}, "invalid_arguments:EMPTY"),
        ("draft_kopi_daily_summary", {"text": "x" * 1501}, "invalid_arguments:TOO_LONG"),
        ("draft_kopi_daily_summary", {"text": "Omzet Rp 1.500.000"}, "invalid_arguments:MONEY_IN_TEXT"),
        ("draft_kopi_daily_summary", {"text": "Naik 20%"}, "invalid_arguments:MONEY_IN_TEXT"),
        ("draft_kopi_daily_summary", {"text": "Kirim {{password}}"}, "invalid_arguments:UNKNOWN_PLACEHOLDER"),
        ("draft_kopi_daily_summary", {"text": "Halo\u202e dunia"}, "invalid_arguments:INVISIBLE_CHARACTER"),
        (
            "draft_kopi_daily_summary",
            {"business_date": "kemarin"},
            "invalid_arguments:date_parsing",
        ),
        ("draft_kopi_daily_summary", {"order_id": CLIP}, "invalid_arguments:extra_forbidden"),
    ],
)
def test_invalid_arguments_are_rejected(name: str, change: dict[str, Any], reason: str) -> None:
    assert _reason(name, VALID[name] | change) == reason


@pytest.mark.parametrize("name", sorted(VALID))
def test_missing_arguments_are_rejected(name: str) -> None:
    fields = TOOLS[name].args_model.model_fields
    required = [field for field, info in fields.items() if info.is_required()]
    # Only the storyboard (the API's own model) has an optional field: no music, as if it were null.
    assert sorted(set(fields) - set(required)) == (["music"] if name == "draft_storyboard" else [])
    for field in required:
        args = {k: v for k, v in VALID[name].items() if k != field}
        assert _reason(name, args) == "invalid_arguments:missing"


def test_a_storyboard_without_music_is_the_same_as_null_music() -> None:
    tool = TOOLS["draft_storyboard"]
    without = {k: v for k, v in VALID["draft_storyboard"].items() if k != "music"}
    assert tool.validate_args(without, NOW) == tool.validate_args(
        VALID["draft_storyboard"] | {"music": None}, NOW
    )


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


def test_intake_formats_are_the_render_profiles_in_order() -> None:
    from typing import get_args

    from app.domains.agents.tools import IntakeFormat
    from app.domains.creative.profiles import RenderProfile

    assert list(get_args(IntakeFormat)) == [profile.value for profile in RenderProfile]


def test_a_rule_that_breaks_refuses_the_step_instead_of_losing_the_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The model call is paid for: its record must not roll back because of a mistake in a rule."""

    def broken(*_: Any) -> str | None:
        raise TypeError("secret text of the model")

    class Requester:
        def can_in_business_unit(self, *_: Any) -> bool:
            return True

    tool = replace(TOOLS["create_subtask_draft"], snapshot_rule=broken)
    monkeypatch.setattr(plan_policy, "TOOLS", {tool.name: tool})
    [checked] = plan_policy.evaluate_plan(
        [ToolProposal(tool.name, VALID[tool.name])],
        spec=ORCHESTRATOR,
        actor=Requester(),  # type: ignore[arg-type]
        business_unit_id=uuid.uuid4(),
        now=NOW,
        snapshot={},
    )
    assert (checked.decision, checked.reason) == (PolicyDecision.DENY, "rule_failed")

"""The checklist (docs/phase-3/DESIGN.md section 5.4): deterministic, messages from a fixed table that never
carries metadata text, ``passed`` only with metadata and no FAIL, and clip facts read from the stored probe
by the displayed size."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from app.domains.stock.checklist import MESSAGES, clip_facts, evaluate
from app.domains.stock.rules import RULE_SETS
from app.domains.stock.rules.base import CheckKind, CheckResult, ClipFacts, MetadataFacts, PlatformKey
from app.infrastructure.models import AssetVersion, StockItem

ADOBE = RULE_SETS[PlatformKey.ADOBE_STOCK]
SHUTTERSTOCK = RULE_SETS[PlatformKey.SHUTTERSTOCK]
SECRET_TITLE = "Judul rahasia Xq7"


def _clip(**overrides: Any) -> ClipFacts:
    values: dict[str, Any] = {
        "duration_s": Decimal("12.500"),
        "width": 3840,
        "height": 2160,
        "fps": Decimal("29.97"),
        "video_codec": "h264",
        "size_bytes": 120_000_000,
        "extension": "mov",
        "has_people": False,
        "has_property": False,
        "release_names": (),
        "ai_generated": True,
        "ai_tool": "Dreamer",
    }
    values.update(overrides)
    return ClipFacts(**values)


def _meta(**overrides: Any) -> MetadataFacts:
    values: dict[str, Any] = {
        "title": SECRET_TITLE,
        "description": "Deskripsi rahasia Zr9",
        "keywords": ("judul", "rahasia", "xq7", "kopi", "pagi", "meja"),
        "categories": (),
    }
    values.update(overrides)
    return MetadataFacts(**values)


def test_evaluate_is_deterministic() -> None:
    for rules in (ADOBE, SHUTTERSTOCK):
        assert evaluate(_clip(), _meta(), rules) == evaluate(_clip(), _meta(), rules)


@pytest.mark.parametrize("rules", [ADOBE, SHUTTERSTOCK], ids=["adobe", "shutterstock"])
@pytest.mark.parametrize(
    "clip_overrides",
    [
        {},
        {"duration_s": None, "width": None, "height": None, "fps": None, "video_codec": None},
        {"video_codec": "hevc", "has_people": None},
        {"ai_generated": False, "ai_tool": None, "has_people": True},
    ],
)
@pytest.mark.parametrize(
    "meta_overrides",
    [
        {},
        {"title": f"{SECRET_TITLE}, --ar 16:9 dreamer", "keywords": ("generative ai",)},
        {"description": "d" * 151, "categories": ("Kat Qz5",)},
    ],
)
def test_messages_come_from_the_fixed_table_without_metadata_text(
    rules: Any, clip_overrides: dict[str, Any], meta_overrides: dict[str, Any]
) -> None:
    metadata = _meta(**meta_overrides)
    checklist = evaluate(_clip(**clip_overrides), metadata, rules)
    secrets = ["rahasia", "Xq7", "Zr9", "--ar", "Qz5"]
    for item in checklist.items:
        assert item.message_id in MESSAGES
        assert item.message == MESSAGES[item.message_id].format(**item.params)
        assert all(isinstance(value, (bool, int, str)) for value in item.params.values())
        rendered = " ".join([item.message_id, item.message, *map(str, item.params.values())])
        assert not any(secret.lower() in rendered.lower() for secret in secrets), item


def test_every_message_formats_with_the_params_its_checks_give() -> None:
    assert all(isinstance(text, str) and text for text in MESSAGES.values())


def test_without_metadata_the_checklist_does_not_pass() -> None:
    checklist = evaluate(_clip(), None, ADOBE)
    assert not checklist.passed
    by_code = {item.code: item for item in checklist.items}
    for code in ("TITLE", "KEYWORDS"):
        assert by_code[code].result is CheckResult.FAIL
        assert by_code[code].message_id == "METADATA_MISSING"
    assert by_code["DURATION"].result is CheckResult.PASS


def test_attestations_do_not_fail_the_checklist_and_are_listed() -> None:
    checklist = evaluate(_clip(), _meta(), ADOBE)
    assert checklist.passed
    assert checklist.platform_key is PlatformKey.ADOBE_STOCK
    assert checklist.rule_set_version == ADOBE.version
    assert set(checklist.attestations_required) == {
        "CATEGORY",
        "NOT_UPSCALED",
        "NO_UNRELEASED_MARKS",
        "AI_DISCLOSURE",
        "AI_NO_THIRD_PARTY_NAMES",
        "AI_QUALITY",
        "AI_TOOL_TERMS",
    }
    assert all(item.kind is not CheckKind.AUTO for item in checklist.items if item.code in {"HANDLES"})


def test_one_failure_fails_the_checklist() -> None:
    checklist = evaluate(_clip(video_codec="hevc"), _meta(), ADOBE)
    assert not checklist.passed
    assert [item.code for item in checklist.items if item.result is CheckResult.FAIL] == ["CODEC"]


# --- clip facts from the stored probe ---------------------------------------------------------------------


def _probe(
    *,
    codec: str | None = "h264",
    coded: tuple[int, int] = (1920, 1080),
    display: tuple[int, int] = (1920, 1080),
    rotation: int = 0,
    fps: float | None = 25.0,
) -> dict[str, Any]:
    return {
        "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
        "duration_s": 12.5,
        "stream_count": 1,
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": codec,
                "width": coded[0],
                "height": coded[1],
                "fps": fps,
                "channels": None,
                "sample_rate": None,
                "attached_pic": False,
            }
        ],
        "display_width": display[0],
        "display_height": display[1],
        "rotation": rotation,
        "fps": fps,
        "has_audio": False,
        "hdr": False,
        "warnings": [],
    }


def _version(probe: dict[str, Any] | None, *, display: tuple[int, int] | None = (1920, 1080)) -> AssetVersion:
    return AssetVersion(
        id=uuid.uuid4(),
        size_bytes=123_456,
        extension="mp4",
        probe=probe,
        duration_seconds=Decimal("12.500"),
        display_width=None if display is None else display[0],
        display_height=None if display is None else display[1],
    )


def _item(**overrides: Any) -> StockItem:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "has_identifiable_people": False,
        "has_identifiable_property": True,
        "release_names": ["Merek KBT"],
        "ai_generated": True,
        "ai_tool": "Dreamer",
    }
    values.update(overrides)
    return StockItem(**values)


def test_clip_facts_read_the_version_and_the_item() -> None:
    facts = clip_facts(_item(), _version(_probe()))
    assert facts == ClipFacts(
        duration_s=Decimal("12.500"),
        width=1920,
        height=1080,
        fps=Decimal("25"),
        video_codec="h264",
        size_bytes=123_456,
        extension="mp4",
        has_people=False,
        has_property=True,
        release_names=("Merek KBT",),
        ai_generated=True,
        ai_tool="Dreamer",
    )


def test_a_rotated_clip_is_judged_by_its_displayed_size() -> None:
    probe = _probe(coded=(1920, 1080), display=(1080, 1920), rotation=90)
    facts = clip_facts(_item(), _version(probe, display=(1080, 1920)))
    assert (facts.width, facts.height) == (1080, 1920)
    resolution = next(i for i in evaluate(facts, _meta(), ADOBE).items if i.code == "RESOLUTION")
    assert resolution.result is CheckResult.PASS
    assert resolution.params["orientation"] == "vertical"


def test_a_probe_without_fps_or_codec_fails_the_codec_and_does_not_crash() -> None:
    facts = clip_facts(_item(), _version(_probe(codec=None, fps=None)))
    assert facts.fps is None
    assert facts.video_codec is None
    codec = next(i for i in evaluate(facts, _meta(), ADOBE).items if i.code == "CODEC")
    assert codec.result is CheckResult.FAIL


@pytest.mark.parametrize("probe", [None, {"format_name": "broken"}, {**_probe(), "streams": "x"}])
def test_a_missing_or_unreadable_probe_gives_unknown_facts(probe: dict[str, Any] | None) -> None:
    facts = clip_facts(_item(), _version(probe))
    assert facts.video_codec is None
    assert facts.fps is None
    assert not evaluate(facts, _meta(), ADOBE).passed


def test_unattested_facts_stay_unknown() -> None:
    facts = clip_facts(
        _item(has_identifiable_people=None, has_identifiable_property=None, release_names=None, ai_tool=None),
        _version(_probe()),
    )
    unknown = (facts.has_people, facts.has_property, facts.release_names, facts.ai_tool)
    assert unknown == (None, None, (), None)

"""Marketplace rule sets (docs/phase-3/DESIGN.md section 6): exact values, boundaries on both sides, AI
checks only for AI clips, and the category fallback when the official lists could not be confirmed."""

from __future__ import annotations

import dataclasses
import re
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from app.domains.stock.checklist import evaluate
from app.domains.stock.rules import RULE_SETS, UnknownRuleSet, rule_set
from app.domains.stock.rules.base import (
    CheckKind,
    CheckResult,
    ClipFacts,
    MetadataFacts,
    PlatformKey,
    RuleSet,
)

ADOBE = RULE_SETS[PlatformKey.ADOBE_STOCK]
SHUTTERSTOCK = RULE_SETS[PlatformKey.SHUTTERSTOCK]
# The shipped Shutterstock rule set has no confirmed category list; the category rules are tested on a copy.
SHUTTERSTOCK_WITH_LIST = dataclasses.replace(SHUTTERSTOCK, categories=("Food and Drink", "Nature", "Objects"))

PASS, FAIL = CheckResult.PASS, CheckResult.FAIL
TEN_KEYWORDS = ("kopi", "hitam", "meja", "kayu", "pagi", "cangkir", "uap", "kafe", "minuman", "panas")


def clip(**overrides: Any) -> ClipFacts:
    values: dict[str, Any] = {
        "duration_s": Decimal("10.000"),
        "width": 1920,
        "height": 1080,
        "fps": Decimal("25"),
        "video_codec": "h264",
        "size_bytes": 50_000_000,
        "extension": "mp4",
        "has_people": False,
        "has_property": False,
        "release_names": (),
        "ai_generated": False,
        "ai_tool": None,
    }
    values.update(overrides)
    return ClipFacts(**values)


def meta(**overrides: Any) -> MetadataFacts:
    values: dict[str, Any] = {
        "title": "Kopi hitam di meja kayu",
        "description": "Secangkir kopi hitam panas di meja kayu pada pagi hari",
        "keywords": TEN_KEYWORDS,
        "categories": (),
    }
    values.update(overrides)
    return MetadataFacts(**values)


def result(
    rules: RuleSet, code: str, clip_facts: ClipFacts, metadata: MetadataFacts | None = None
) -> CheckResult:
    checklist = evaluate(clip_facts, meta() if metadata is None else metadata, rules)
    found = [item for item in checklist.items if item.code == code]
    assert len(found) == 1, f"{code} appears {len(found)} times"
    return found[0].result


def codes(rules: RuleSet, clip_facts: ClipFacts) -> set[str]:
    return {item.code for item in evaluate(clip_facts, meta(), rules).items}


def _keywords(count: int) -> tuple[str, ...]:
    return tuple(f"kata{i}" for i in range(count))


# --- registry ---------------------------------------------------------------------------------------------


def test_both_marketplaces_have_a_current_rule_set() -> None:
    assert set(RULE_SETS) == {PlatformKey.ADOBE_STOCK, PlatformKey.SHUTTERSTOCK}
    assert PlatformKey.ADOBE_STOCK.value == "adobe_stock"
    assert PlatformKey.SHUTTERSTOCK.value == "shutterstock"


@pytest.mark.parametrize("key", list(PlatformKey))
def test_version_names_the_platform_and_the_verification_date(key: PlatformKey) -> None:
    rules = RULE_SETS[key]
    assert rules.platform_key is key
    assert re.fullmatch(r"[a-z_]{3,30}\.video\.\d{4}-\d{2}-\d{2}", rules.version)
    assert rules.version == f"{key.value}.video.{rules.verified_at.isoformat()}"
    assert rules.verified_at == date(2026, 12, 19)
    assert rules.sources
    assert all(source.startswith("https://") for source in rules.sources)
    assert len({check.code for check in rules.checks}) == len(rules.checks)


def test_a_pinned_version_can_be_read_back_and_an_unknown_one_is_refused() -> None:
    assert rule_set(PlatformKey.ADOBE_STOCK, ADOBE.version) is ADOBE
    assert rule_set(PlatformKey.SHUTTERSTOCK, SHUTTERSTOCK.version) is SHUTTERSTOCK
    with pytest.raises(UnknownRuleSet):
        rule_set(PlatformKey.ADOBE_STOCK, "adobe_stock.video.2020-01-01")
    with pytest.raises(UnknownRuleSet):
        rule_set(PlatformKey.SHUTTERSTOCK, ADOBE.version)


def test_unconfirmed_category_lists_fall_back_as_the_design_says() -> None:
    # Adobe: the category is chosen in the portal, so it is an attestation and the CSV column stays empty.
    assert ADOBE.categories is None
    assert ADOBE.enableable is True
    category = next(item for item in evaluate(clip(), meta(), ADOBE).items if item.code == "CATEGORY")
    assert (category.kind, category.result) == (CheckKind.ATTEST, CheckResult.ATTEST_REQUIRED)
    # Shutterstock needs the list (the column is required): without a confirmed one it cannot be enabled.
    assert SHUTTERSTOCK.categories is None
    assert SHUTTERSTOCK.enableable is False
    assert result(SHUTTERSTOCK, "CATEGORIES", clip(), meta(categories=("Nature",))) is FAIL


# --- Adobe Stock --------------------------------------------------------------------------------------------


def _limited(rules: RuleSet, limit: str, count: int) -> MetadataFacts:
    """Metadata at ``count`` of the measure ``limit`` names (characters, keywords or categories)."""
    if limit.startswith("title"):
        return meta(title="t" * count)
    if limit.startswith("description"):
        return meta(description="d" * count)
    if limit.startswith("keywords"):
        return meta(keywords=_keywords(count))
    return meta(categories=tuple((rules.categories or ())[:count]))


LIMIT_CHECKS = {
    "title_max": "TITLE",
    "description_max": "DESCRIPTION",
    "keywords_min": "KEYWORDS",
    "keywords_max": "KEYWORDS",
    "categories_min": "CATEGORIES",
    "categories_max": "CATEGORIES",
}


def test_each_rule_set_states_its_metadata_limits() -> None:
    # What the agent is told (docs/phase-3/DESIGN.md section 10): the limits of each marketplace.
    assert dict(ADOBE.metadata_limits) == {"title_max": 70, "keywords_min": 5, "keywords_max": 49}
    assert dict(SHUTTERSTOCK.metadata_limits) == {
        "description_max": 150,
        "keywords_min": 7,
        "keywords_max": 50,
        "categories_min": 1,
        "categories_max": 2,
    }


@pytest.mark.parametrize("rules", [ADOBE, SHUTTERSTOCK_WITH_LIST], ids=["adobe", "shutterstock"])
def test_the_stated_limits_are_the_ones_the_checks_enforce(rules: RuleSet) -> None:
    for limit, value in rules.metadata_limits.items():
        code = LIMIT_CHECKS[limit]
        beyond = value + 1 if limit.endswith("_max") else value - 1
        assert result(rules, code, clip(), _limited(rules, limit, value)) is PASS, limit
        assert result(rules, code, clip(), _limited(rules, limit, beyond)) is FAIL, limit


@pytest.mark.parametrize(
    ("duration", "expected"),
    [("4.999", FAIL), ("5.000", PASS), ("60.000", PASS), ("60.001", FAIL), (None, FAIL)],
)
def test_adobe_duration(duration: str | None, expected: CheckResult) -> None:
    value = None if duration is None else Decimal(duration)
    assert result(ADOBE, "DURATION", clip(duration_s=value)) is expected


@pytest.mark.parametrize(
    ("codec", "expected"), [("h264", PASS), ("prores", PASS), ("hevc", FAIL), ("vp9", FAIL), (None, FAIL)]
)
def test_adobe_codec(codec: str | None, expected: CheckResult) -> None:
    assert result(ADOBE, "CODEC", clip(video_codec=codec)) is expected


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [
        (1920, 1080, PASS),
        (3840, 2160, PASS),
        (4096, 2304, PASS),
        (1280, 720, FAIL),
        (4097, 2304, FAIL),
        (4096, 2305, FAIL),
        (1919, 1080, FAIL),
        (1080, 1920, PASS),
        (2160, 3840, PASS),
        (1079, 1920, FAIL),
        (1080, 1080, FAIL),
        (None, None, FAIL),
        (1920, None, FAIL),
    ],
)
def test_adobe_resolution(width: int | None, height: int | None, expected: CheckResult) -> None:
    assert result(ADOBE, "RESOLUTION", clip(width=width, height=height)) is expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("a" * 70, PASS),
        ("a" * 71, FAIL),
        ("Sunset, beach", FAIL),
        ("Generative AI sunset", FAIL),
        ("Sunset ai generated", FAIL),
        ("AI-Generated sunset", FAIL),
        ("sunset --ar 16:9", FAIL),
        ("--v 6 sunset", FAIL),
        ("Kopi pagi - dua cangkir", PASS),
        ("Gaming chair at a desk", PASS),
    ],
)
def test_adobe_title(title: str, expected: CheckResult) -> None:
    assert result(ADOBE, "TITLE", clip(), meta(title=title)) is expected


def test_adobe_title_may_not_name_the_ai_tool_in_any_case() -> None:
    ai_clip = clip(ai_generated=True, ai_tool="Dreamer Pro")
    assert result(ADOBE, "TITLE", ai_clip, meta(title="Ocean waves by DREAMER pro")) is FAIL
    assert result(ADOBE, "TITLE", ai_clip, meta(title="Ocean waves at dawn")) is PASS


def test_the_ai_tool_is_matched_as_whole_words() -> None:
    ai_clip = clip(ai_generated=True, ai_tool="Sora")
    assert result(ADOBE, "TITLE", ai_clip, meta(title="Sorak penonton di stadion")) is PASS
    assert result(ADOBE, "TITLE", ai_clip, meta(title="Ombak buatan sora")) is FAIL


@pytest.mark.parametrize(("count", "expected"), [(4, FAIL), (5, PASS), (49, PASS), (50, FAIL)])
def test_adobe_keyword_count(count: int, expected: CheckResult) -> None:
    assert result(ADOBE, "KEYWORDS", clip(), meta(keywords=_keywords(count))) is expected


@pytest.mark.parametrize("bad", ["generative ai", "ai-generated", "--ar", "dreamer pro"])
def test_adobe_title_rules_apply_to_each_keyword(bad: str) -> None:
    ai_clip = clip(ai_generated=True, ai_tool="Dreamer Pro")
    assert result(ADOBE, "KEYWORDS", ai_clip, meta(keywords=(*TEN_KEYWORDS, bad))) is FAIL


def test_adobe_filename_fits_for_every_package_extension() -> None:
    assert result(ADOBE, "FILENAME", clip(extension="mp4")) is PASS
    assert result(ADOBE, "FILENAME", clip(extension="mov")) is PASS


def test_adobe_ai_attestations_appear_only_for_ai_clips() -> None:
    ai_codes = {"AI_DISCLOSURE", "AI_NO_THIRD_PARTY_NAMES", "AI_QUALITY", "AI_TOOL_TERMS"}
    ai_items = [
        item
        for item in evaluate(clip(ai_generated=True, ai_tool="Dreamer"), meta(), ADOBE).items
        if item.code in ai_codes
    ]
    assert {item.code for item in ai_items} == ai_codes
    attested = {(CheckKind.ATTEST, CheckResult.ATTEST_REQUIRED)}
    assert {(item.kind, item.result) for item in ai_items} == attested
    assert not ai_codes & codes(ADOBE, clip())


def test_adobe_attestations_for_every_clip() -> None:
    items = {item.code: item for item in evaluate(clip(), meta(), ADOBE).items}
    for code in ("NOT_UPSCALED", "NO_UNRELEASED_MARKS"):
        assert (items[code].kind, items[code].result) == (CheckKind.ATTEST, CheckResult.ATTEST_REQUIRED)
    for code in ("TOP10_TITLE_TERMS", "HANDLES"):
        assert (items[code].kind, items[code].result) == (CheckKind.INFO, CheckResult.INFO)


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        ({"has_people": True}, FAIL),
        ({"has_property": True}, FAIL),
        ({"has_people": True, "release_names": ("Model Budi",)}, PASS),
        ({"has_people": True, "ai_generated": True, "ai_tool": "Dreamer"}, PASS),
        ({}, PASS),
    ],
)
def test_adobe_releases(facts: dict[str, Any], expected: CheckResult) -> None:
    assert result(ADOBE, "RELEASES", clip(**facts)) is expected


def test_top10_title_terms_is_information_only() -> None:
    covered = evaluate(clip(), meta(title="Kopi hitam", keywords=TEN_KEYWORDS), ADOBE)
    missing = evaluate(clip(), meta(title="Teh hijau", keywords=TEN_KEYWORDS), ADOBE)
    covered_item = next(item for item in covered.items if item.code == "TOP10_TITLE_TERMS")
    missing_item = next(item for item in missing.items if item.code == "TOP10_TITLE_TERMS")
    assert covered_item.result is missing_item.result is CheckResult.INFO
    assert covered_item.message_id != missing_item.message_id
    assert covered.passed
    assert missing.passed


# --- both rule sets ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("rules", [ADOBE, SHUTTERSTOCK_WITH_LIST], ids=["adobe", "shutterstock"])
@pytest.mark.parametrize(
    "facts",
    [
        {"has_people": None},
        {"has_property": None},
        {"ai_generated": True, "ai_tool": None},
    ],
    ids=["people", "property", "ai_tool"],
)
def test_unattested_content_facts_fail(rules: RuleSet, facts: dict[str, Any]) -> None:
    checklist = evaluate(clip(**facts), meta(categories=("Nature",)), rules)
    item = next(item for item in checklist.items if item.code == "CONTENT_FACTS")
    assert item.result is FAIL
    assert item.message_id == "CONTENT_FACTS.missing"
    assert not checklist.passed


# --- Shutterstock -----------------------------------------------------------------------------------------


def test_shutterstock_refuses_ai_clips_whatever_else_passes() -> None:
    passing_meta = meta(categories=("Nature",))
    assert evaluate(clip(), passing_meta, SHUTTERSTOCK_WITH_LIST).passed
    checklist = evaluate(clip(ai_generated=True, ai_tool="Dreamer"), passing_meta, SHUTTERSTOCK_WITH_LIST)
    item = next(item for item in checklist.items if item.code == "AI_NOT_ACCEPTED")
    assert (item.kind, item.result) == (CheckKind.AUTO, FAIL)
    assert not checklist.passed
    assert [i.code for i in checklist.items if i.result is FAIL] == ["AI_NOT_ACCEPTED"]


@pytest.mark.parametrize(("length", "expected"), [(1, PASS), (150, PASS), (151, FAIL)])
def test_shutterstock_description(length: int, expected: CheckResult) -> None:
    assert result(SHUTTERSTOCK_WITH_LIST, "DESCRIPTION", clip(), meta(description="d" * length)) is expected


@pytest.mark.parametrize(("count", "expected"), [(6, FAIL), (7, PASS), (50, PASS), (51, FAIL)])
def test_shutterstock_keyword_count(count: int, expected: CheckResult) -> None:
    assert result(SHUTTERSTOCK_WITH_LIST, "KEYWORDS", clip(), meta(keywords=_keywords(count))) is expected


@pytest.mark.parametrize(
    ("categories", "expected"),
    [
        ((), FAIL),
        (("Nature",), PASS),
        (("Nature", "Objects"), PASS),
        (("Nature", "Objects", "Food and Drink"), FAIL),
        (("Nature", "Nature"), FAIL),
        (("Coffee",), FAIL),
        (("nature",), FAIL),
    ],
)
def test_shutterstock_categories(categories: tuple[str, ...], expected: CheckResult) -> None:
    assert result(SHUTTERSTOCK_WITH_LIST, "CATEGORIES", clip(), meta(categories=categories)) is expected


@pytest.mark.parametrize(("size", "expected"), [(4_000_000_000, PASS), (4_000_000_001, FAIL)])
def test_shutterstock_file_size(size: int, expected: CheckResult) -> None:
    assert result(SHUTTERSTOCK_WITH_LIST, "FILE_SIZE", clip(size_bytes=size)) is expected


@pytest.mark.parametrize(("duration", "expected"), [("4.999", FAIL), ("5.000", PASS), ("60.001", FAIL)])
def test_shutterstock_duration(duration: str, expected: CheckResult) -> None:
    assert result(SHUTTERSTOCK_WITH_LIST, "DURATION", clip(duration_s=Decimal(duration))) is expected


def test_shutterstock_attestations_and_reminder() -> None:
    items = {item.code: item for item in evaluate(clip(), meta(), SHUTTERSTOCK_WITH_LIST).items}
    for code in ("RELEASES", "NOT_UPSCALED", "NO_UNRELEASED_MARKS"):
        assert (items[code].kind, items[code].result) == (CheckKind.ATTEST, CheckResult.ATTEST_REQUIRED)
    assert (items["SUBMIT_WINDOW"].kind, items["SUBMIT_WINDOW"].result) == (CheckKind.INFO, CheckResult.INFO)
    assert "CODEC" not in items
    assert "RESOLUTION" not in items

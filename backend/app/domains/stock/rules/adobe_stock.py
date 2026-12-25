"""Adobe Stock video rules as verified on 2026-12-19 (docs/phase-3/DESIGN.md section 6).

The numbered category list could not be confirmed from the official page (the session's network refused
helpx.adobe.com on 2026-12-20), so per the design's fallback the category is chosen in the portal:
``CATEGORY`` is an attestation and the CSV ``Category`` column stays empty.
"""

from __future__ import annotations

from datetime import date
from types import MappingProxyType

from app.domains.stock.rules.base import (
    PACKAGE_NAME_LENGTH,
    Check,
    CheckKind,
    CheckResult,
    ClipFacts,
    MetadataFacts,
    Outcome,
    Param,
    PlatformKey,
    RuleSet,
    attest,
    content_facts,
    duration,
    info,
    is_ai,
    keyword_count,
    require,
    title_text_problem,
    words,
)

VERIFIED_AT = date(2026, 12, 19)
SOURCES = (
    "https://helpx.adobe.com/stock/contributor/submit-your-content/submit-videos/technical-requirements-for-video-submissions.html",
    "https://helpx.adobe.com/stock/contributor/submit-your-content/csv-requirements-content.html",
    "https://helpx.adobe.com/stock/contributor/submit-your-content/submit-generative-ai-content/generative-ai-content-guidelines.html",
    "https://helpx.adobe.com/stock/contributor/content-policies-guidelines/metadata/tips-effective-titles-keywords.html",
    "https://helpx.adobe.com/stock/contributor/help/categories.html",
)
CODECS = frozenset({"h264", "prores"})
LANDSCAPE_MIN = (1920, 1080)
LANDSCAPE_MAX = (4096, 2304)
VERTICAL_MIN = (1080, 1920)
TITLE_MAX = 70
KEYWORDS_MIN, KEYWORDS_MAX = 5, 49
FILENAME_MAX = 30


def _codec(clip: ClipFacts, _: MetadataFacts | None, __: RuleSet) -> Outcome:
    if clip.video_codec is None:
        return Outcome(CheckResult.FAIL, "unknown")
    if clip.video_codec in CODECS:
        return Outcome(CheckResult.PASS, "ok")
    return Outcome(CheckResult.FAIL, "unsupported", {"codec": clip.video_codec})


def _resolution(clip: ClipFacts, _: MetadataFacts | None, __: RuleSet) -> Outcome:
    if clip.width is None or clip.height is None:
        return Outcome(CheckResult.FAIL, "unknown")
    width, height = clip.width, clip.height
    vertical = height > width
    params: dict[str, Param] = {
        "width": width,
        "height": height,
        "orientation": "vertical" if vertical else "landscape",
    }
    if vertical:
        fits = width >= VERTICAL_MIN[0] and height >= VERTICAL_MIN[1]
    else:
        fits = (
            LANDSCAPE_MIN[0] <= width <= LANDSCAPE_MAX[0] and LANDSCAPE_MIN[1] <= height <= LANDSCAPE_MAX[1]
        )
    return Outcome(CheckResult.PASS if fits else CheckResult.FAIL, "ok" if fits else "out_of_range", params)


def _title(clip: ClipFacts, meta: MetadataFacts | None, _: RuleSet) -> Outcome:
    title = require(meta).title
    params: dict[str, Param] = {"length": len(title), "max": TITLE_MAX}
    if len(title) > TITLE_MAX:
        return Outcome(CheckResult.FAIL, "too_long", params)
    reason = title_text_problem(title, clip.ai_tool)
    if reason is not None:
        return Outcome(CheckResult.FAIL, reason, params)
    return Outcome(CheckResult.PASS, "ok", params)


def _filename(clip: ClipFacts, _: MetadataFacts | None, __: RuleSet) -> Outcome:
    length = PACKAGE_NAME_LENGTH + 1 + len(clip.extension)
    fits = length <= FILENAME_MAX
    return Outcome(
        CheckResult.PASS if fits else CheckResult.FAIL,
        "ok" if fits else "too_long",
        {"length": length, "max": FILENAME_MAX},
    )


def _releases(clip: ClipFacts, _: MetadataFacts | None, __: RuleSet) -> Outcome:
    if clip.has_people is None or clip.has_property is None:
        return Outcome(CheckResult.FAIL, "facts_missing")
    if not (clip.has_people or clip.has_property) or clip.ai_generated:
        return Outcome(CheckResult.PASS, "not_needed")
    if clip.release_names:
        return Outcome(CheckResult.PASS, "ok", {"count": len(clip.release_names)})
    return Outcome(CheckResult.FAIL, "missing")


def _category(_: ClipFacts, meta: MetadataFacts | None, rules: RuleSet) -> Outcome:
    chosen = require(meta).categories
    if len(chosen) > 1:
        return Outcome(CheckResult.FAIL, "too_many")
    if chosen and (rules.categories is None or chosen[0] not in rules.categories):
        return Outcome(CheckResult.FAIL, "unknown")
    return Outcome(CheckResult.PASS, "ok")


def _top10_title_terms(_: ClipFacts, meta: MetadataFacts | None, __: RuleSet) -> Outcome:
    metadata = require(meta)
    title_words = sorted({word for word in words(metadata.title) if len(word) >= 3})
    keyword_words = set(words(" ".join(metadata.keywords[:10])))
    covered = sum(1 for word in title_words if word in keyword_words)
    params: dict[str, Param] = {"covered": covered, "total": len(title_words)}
    return Outcome(CheckResult.INFO, "covered" if covered == len(title_words) else "not_covered", params)


def _rule_set(categories: tuple[str, ...] | None) -> RuleSet:
    category = (
        attest("CATEGORY")
        if categories is None
        else Check("CATEGORY", CheckKind.AUTO, _category, needs_metadata=True)
    )
    return RuleSet(
        platform_key=PlatformKey.ADOBE_STOCK,
        version=f"{PlatformKey.ADOBE_STOCK.value}.video.{VERIFIED_AT.isoformat()}",
        verified_at=VERIFIED_AT,
        sources=SOURCES,
        categories=categories,
        enableable=True,
        checks=(
            content_facts(),
            duration(5, 60),
            Check("CODEC", CheckKind.AUTO, _codec),
            Check("RESOLUTION", CheckKind.AUTO, _resolution),
            Check("TITLE", CheckKind.AUTO, _title, needs_metadata=True),
            keyword_count(KEYWORDS_MIN, KEYWORDS_MAX, text_rules=True),
            Check("FILENAME", CheckKind.AUTO, _filename),
            Check("RELEASES", CheckKind.AUTO, _releases),
            category,
            attest("NOT_UPSCALED"),
            attest("NO_UNRELEASED_MARKS"),
            attest("AI_DISCLOSURE", applies=is_ai),
            attest("AI_NO_THIRD_PARTY_NAMES", applies=is_ai),
            attest("AI_QUALITY", applies=is_ai),
            attest("AI_TOOL_TERMS", applies=is_ai),
            info("TOP10_TITLE_TERMS", _top10_title_terms, needs_metadata=True),
            info("HANDLES"),
        ),
        metadata_limits=MappingProxyType(
            {"title_max": TITLE_MAX, "keywords_min": KEYWORDS_MIN, "keywords_max": KEYWORDS_MAX}
        ),
    )


ADOBE_STOCK_2026_12_19 = _rule_set(categories=None)

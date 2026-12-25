"""Shutterstock footage rules as verified on 2026-12-19 (docs/phase-3/DESIGN.md section 6).

Shutterstock refuses AI-generated content, so an AI clip fails here whatever else it passes. Its CSV needs
one or two categories, but the official category list could not be confirmed (the session's network refused
submit.shutterstock.com on 2026-12-20): until a verified list ships in a new rule set version, ``categories``
is None, ``CATEGORIES`` fails and the marketplace cannot be enabled.
"""

from __future__ import annotations

from datetime import date
from types import MappingProxyType

from app.domains.stock.rules.base import (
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
    keyword_count,
    require,
)

VERIFIED_AT = date(2026, 12, 19)
SOURCES = (
    "https://submit.shutterstock.com/help/en/articles/10594637-what-are-the-technical-requirements-for-video",
    "https://submit.shutterstock.com/help/en/articles/10617486-how-do-i-include-existing-metadata-with-my-content-submission",
    "https://submit.shutterstock.com/help/en/articles/10617392-how-do-i-upload-content-via-ftps",
    "https://submit.shutterstock.com/help/en/articles/10594622-content-policy-updates-ai-generated-content",
    "https://submit.shutterstock.com/help/en/articles/10617427-content-publishing-standards-contextual-metadata",
)
FILE_SIZE_MAX = 4_000_000_000
DESCRIPTION_MAX = 150
CATEGORIES_MIN, CATEGORIES_MAX = 1, 2
KEYWORDS_MIN, KEYWORDS_MAX = 7, 50


def _ai_not_accepted(clip: ClipFacts, _: MetadataFacts | None, __: RuleSet) -> Outcome:
    return Outcome(CheckResult.FAIL, "ai") if clip.ai_generated else Outcome(CheckResult.PASS, "ok")


def _file_size(clip: ClipFacts, _: MetadataFacts | None, __: RuleSet) -> Outcome:
    fits = clip.size_bytes <= FILE_SIZE_MAX
    reason = "ok" if fits else "too_large"
    return Outcome(CheckResult.PASS if fits else CheckResult.FAIL, reason, {"max_gb": 4})


def _description(_: ClipFacts, meta: MetadataFacts | None, __: RuleSet) -> Outcome:
    length = len(require(meta).description)
    fits = 1 <= length <= DESCRIPTION_MAX
    params: dict[str, Param] = {"length": length, "max": DESCRIPTION_MAX}
    return Outcome(CheckResult.PASS if fits else CheckResult.FAIL, "ok" if fits else "too_long", params)


def _categories(_: ClipFacts, meta: MetadataFacts | None, rules: RuleSet) -> Outcome:
    if rules.categories is None:
        return Outcome(CheckResult.FAIL, "list_unverified")
    chosen = require(meta).categories
    params: dict[str, Param] = {"count": len(chosen), "min": CATEGORIES_MIN, "max": CATEGORIES_MAX}
    if not CATEGORIES_MIN <= len(chosen) <= CATEGORIES_MAX:
        return Outcome(CheckResult.FAIL, "count", params)
    if len(set(chosen)) != len(chosen):
        return Outcome(CheckResult.FAIL, "duplicate", params)
    if any(category not in rules.categories for category in chosen):
        return Outcome(CheckResult.FAIL, "unknown", params)
    return Outcome(CheckResult.PASS, "ok", params)


def _rule_set(categories: tuple[str, ...] | None) -> RuleSet:
    return RuleSet(
        platform_key=PlatformKey.SHUTTERSTOCK,
        version=f"{PlatformKey.SHUTTERSTOCK.value}.video.{VERIFIED_AT.isoformat()}",
        verified_at=VERIFIED_AT,
        sources=SOURCES,
        categories=categories,
        enableable=categories is not None,
        checks=(
            content_facts(),
            Check("AI_NOT_ACCEPTED", CheckKind.AUTO, _ai_not_accepted),
            duration(5, 60),
            Check("FILE_SIZE", CheckKind.AUTO, _file_size),
            Check("DESCRIPTION", CheckKind.AUTO, _description, needs_metadata=True),
            keyword_count(KEYWORDS_MIN, KEYWORDS_MAX, text_rules=False),
            Check("CATEGORIES", CheckKind.AUTO, _categories, needs_metadata=True),
            attest("RELEASES"),
            attest("NOT_UPSCALED"),
            attest("NO_UNRELEASED_MARKS"),
            info("SUBMIT_WINDOW"),
        ),
        metadata_limits=MappingProxyType(
            {
                "description_max": DESCRIPTION_MAX,
                "keywords_min": KEYWORDS_MIN,
                "keywords_max": KEYWORDS_MAX,
                "categories_min": CATEGORIES_MIN,
                "categories_max": CATEGORIES_MAX,
            }
        ),
    )


SHUTTERSTOCK_2026_12_19 = _rule_set(categories=None)

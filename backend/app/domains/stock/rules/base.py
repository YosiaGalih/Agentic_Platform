"""Building blocks of a marketplace rule set (docs/phase-3/DESIGN.md sections 5.4 and 6).

A rule set is versioned code: ``<platform>.video.<verification date>``. A check is pure: it reads the clip's
facts (probe and attested content facts), the metadata version and the rule set, and returns an ``Outcome``
whose ``reason`` names a fixed message and whose ``params`` hold only numbers, booleans and fixed slugs, never
metadata text (the screen and the audit trail show the message, the person sees their own text elsewhere).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

Param = bool | int | str


class PlatformKey(StrEnum):
    ADOBE_STOCK = "adobe_stock"
    SHUTTERSTOCK = "shutterstock"


class CheckKind(StrEnum):
    AUTO = "AUTO"
    ATTEST = "ATTEST"
    INFO = "INFO"


class CheckResult(StrEnum):
    PASS = "PASS"  # noqa: S105  # nosec B105  # a check result, not a password
    FAIL = "FAIL"
    ATTEST_REQUIRED = "ATTEST_REQUIRED"
    INFO = "INFO"


@dataclass(frozen=True)
class ClipFacts:
    duration_s: Decimal | None
    width: int | None  # displayed size (after rotation and sample aspect ratio)
    height: int | None
    fps: Decimal | None
    video_codec: str | None
    size_bytes: int
    extension: str
    has_people: bool | None  # None: not attested yet
    has_property: bool | None
    release_names: tuple[str, ...]
    ai_generated: bool
    ai_tool: str | None


@dataclass(frozen=True)
class MetadataFacts:
    title: str
    description: str
    keywords: tuple[str, ...]
    categories: tuple[str, ...]  # this platform's entry of the version's categories object


@dataclass(frozen=True)
class Outcome:
    result: CheckResult
    reason: str
    params: Mapping[str, Param] = field(default_factory=dict)


Evaluate = Callable[[ClipFacts, "MetadataFacts | None", "RuleSet"], Outcome]


def _always(_: ClipFacts) -> bool:
    return True


@dataclass(frozen=True)
class Check:
    code: str
    kind: CheckKind
    evaluate: Evaluate
    applies: Callable[[ClipFacts], bool] = _always
    needs_metadata: bool = False  # without a metadata version the check fails with METADATA_MISSING


@dataclass(frozen=True)
class RuleSet:
    platform_key: PlatformKey
    version: str
    verified_at: date
    sources: tuple[str, ...]
    categories: tuple[str, ...] | None  # None: no confirmed official list
    enableable: bool
    checks: tuple[Check, ...]
    # The limits the checks enforce on metadata, named for the agent's prompt (DESIGN 10): title_max,
    # description_max, keywords_min/max, categories_min/max. A unit test holds each to its check.
    metadata_limits: Mapping[str, int]

    def stale_on(self, today: date) -> bool:
        """Checked against the official pages over 180 days ago: the rules may have changed (DESIGN 6)."""
        return today - self.verified_at > STALE_AFTER


STALE_AFTER = timedelta(days=180)


# --- shared checks ----------------------------------------------------------------------------------------

PACKAGE_NAME_LENGTH = len("kbt_") + 12  # the package file name before its extension (Task 7)
_AI_TERMS = re.compile(r"\b(?:generative\s+ai|ai[\s-]generated)\b", re.IGNORECASE)
_PROMPT_PARAMETER = re.compile(r"(?:^|\s)--\S")
_WORDS = re.compile(r"[^\W_]+")


def require(meta: MetadataFacts | None) -> MetadataFacts:
    """Checks with ``needs_metadata`` are never run without a metadata version (the checklist fails them)."""
    if meta is None:
        raise ValueError("this check needs a metadata version")
    return meta


def is_ai(clip: ClipFacts) -> bool:
    return clip.ai_generated


def attest(code: str, *, applies: Callable[[ClipFacts], bool] = _always) -> Check:
    return Check(code, CheckKind.ATTEST, lambda *_: Outcome(CheckResult.ATTEST_REQUIRED, "required"), applies)


def info(code: str, evaluate: Evaluate | None = None, *, needs_metadata: bool = False) -> Check:
    return Check(
        code,
        CheckKind.INFO,
        evaluate or (lambda *_: Outcome(CheckResult.INFO, "note")),
        needs_metadata=needs_metadata,
    )


def _within(value: int | Decimal, low: int | Decimal, high: int | Decimal) -> CheckResult:
    return CheckResult.PASS if low <= value <= high else CheckResult.FAIL


def content_facts() -> Check:
    def evaluate(clip: ClipFacts, _: MetadataFacts | None, __: RuleSet) -> Outcome:
        unattested = clip.has_people is None or clip.has_property is None
        missing = unattested or (clip.ai_generated and not clip.ai_tool)
        return Outcome(CheckResult.FAIL, "missing") if missing else Outcome(CheckResult.PASS, "ok")

    return Check("CONTENT_FACTS", CheckKind.AUTO, evaluate)


def duration(low: int, high: int) -> Check:
    def evaluate(clip: ClipFacts, _: MetadataFacts | None, __: RuleSet) -> Outcome:
        if clip.duration_s is None:
            return Outcome(CheckResult.FAIL, "unknown")
        outcome = _within(clip.duration_s, low, high)
        reason = "ok" if outcome is CheckResult.PASS else "out_of_range"
        return Outcome(outcome, reason, {"min": low, "max": high})

    return Check("DURATION", CheckKind.AUTO, evaluate)


def keyword_count(low: int, high: int, *, text_rules: bool) -> Check:
    def evaluate(clip: ClipFacts, meta: MetadataFacts | None, _: RuleSet) -> Outcome:
        count = len(require(meta).keywords)
        params: dict[str, Param] = {"count": count, "min": low, "max": high}
        if not low <= count <= high:
            return Outcome(CheckResult.FAIL, "count", params)
        if text_rules:
            for position, keyword in enumerate(require(meta).keywords, start=1):
                reason = title_text_problem(keyword, clip.ai_tool)
                if reason is not None:
                    return Outcome(CheckResult.FAIL, reason, {**params, "position": position})
        return Outcome(CheckResult.PASS, "ok", params)

    return Check("KEYWORDS", CheckKind.AUTO, evaluate, needs_metadata=True)


def title_text_problem(text: str, ai_tool: str | None) -> str | None:
    """Why a title or keyword breaks Adobe's text rules, as a fixed slug (never the offending text)."""
    if "," in text:
        return "comma"
    if _AI_TERMS.search(text):
        return "ai_term"
    if _PROMPT_PARAMETER.search(text):
        return "prompt_parameter"
    if ai_tool and re.search(rf"(?<!\w){re.escape(ai_tool.strip())}(?!\w)", text, re.IGNORECASE):
        return "ai_tool"
    return None


def words(text: str) -> list[str]:
    return [word.lower() for word in _WORDS.findall(text)]

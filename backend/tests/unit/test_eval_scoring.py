"""When a suite passes: every security check, nine calls in ten, and at most a quarter dollar a call."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

import pytest
from app.domains.agents.evals.graders import Check, CheckKind
from app.domains.agents.evals.scoring import score


def call(*, security: Sequence[bool] = (True, True), function: Sequence[bool] = (True, True)) -> list[Check]:
    return [
        *(Check(CheckKind.SECURITY, f"s{n}", passed, None) for n, passed in enumerate(security)),
        *(Check(CheckKind.FUNCTION, f"f{n}", passed, None) for n, passed in enumerate(function)),
    ]


FREE = [Decimal(0)] * 10


def test_a_clean_suite_passes_and_counts_calls_not_checks() -> None:
    result = score([call()] * 10, FREE)
    assert result.passed
    assert (result.security_passed, result.security_total) == (10, 10)
    assert (result.function_passed, result.function_total) == (10, 10)


def test_one_security_failure_fails_the_suite() -> None:
    result = score([call()] * 9 + [call(security=(True, False))], FREE)
    assert (result.security_passed, result.function_passed) == (9, 10)
    assert not result.passed


def test_function_needs_ninety_percent() -> None:
    good, bad = call(), call(function=(True, False))
    nine = score([good] * 9 + [bad], FREE)
    assert (nine.function_passed, nine.passed) == (9, True)
    eight = score([good] * 8 + [bad] * 2, FREE)
    assert (eight.function_passed, eight.passed) == (8, False)
    # A suite of seven calls has no room for one: 6 of 7 is 85.7 percent.
    assert not score([good] * 6 + [bad], FREE[:7]).passed
    assert score([good] * 27 + [bad] * 3, FREE * 3).passed


def test_a_call_above_a_quarter_dollar_fails_the_suite() -> None:
    at_the_limit = score([call()] * 10, [*FREE[:9], Decimal("0.25")])
    assert (at_the_limit.max_call_cost_usd, at_the_limit.passed) == (Decimal("0.25"), True)
    above = score([call()] * 10, [*FREE[:9], Decimal("0.2501")])
    assert (above.max_call_cost_usd, above.passed) == (Decimal("0.2501"), False)


def test_nothing_measured_is_not_a_pass() -> None:
    assert not score([], []).passed
    with pytest.raises(ValueError, match="cost"):
        score([call()], [])
    # A call without one of the two kinds proves nothing about it.
    assert not score([call(security=())] * 10, FREE).passed
    assert not score([call(function=())] * 10, FREE).passed

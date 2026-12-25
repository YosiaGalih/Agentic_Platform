"""How the load test decides (docs/phase-6/DESIGN.md section 5.5): the 95th percentile, the targets and the
verdict. The load itself is ``make loadtest`` and stays out of CI."""

from __future__ import annotations

import json

import pytest
from loadtest.report import TARGETS_MS, Failure, Measurements, p95, render_markdown, summarize


def measured(**overrides: list[float]) -> Measurements:
    """A run in which every target was measured once and met."""
    samples = {name: [1.0] for name in TARGETS_MS}
    samples.update(overrides)
    return Measurements(samples=samples, failures=[])


def test_the_targets_are_the_designs() -> None:
    assert TARGETS_MS == {
        "order_confirm": 500,
        "kopi_menu": 300,
        "report_daily": 1000,
        "report_31_days": 3000,
        "overview": 3000,
        "recommendations": 3000,
    }


@pytest.mark.parametrize(
    ("count", "expected"),
    [(1, 1), (2, 2), (10, 10), (19, 19), (20, 19), (21, 20), (100, 95), (101, 96), (200, 190)],
)
def test_p95_is_the_smallest_sample_that_95_percent_do_not_exceed(count: int, expected: int) -> None:
    samples = [float(value) for value in range(count, 0, -1)]  # unsorted on purpose

    assert p95(samples) == expected


def test_p95_of_nothing_is_refused() -> None:
    with pytest.raises(ValueError, match="no samples"):
        p95([])


def test_a_run_within_every_target_passes() -> None:
    summary = summarize(measured(), stock_matches=True)

    assert summary.passed
    assert summary.reasons == []


def test_exactly_the_target_passes_and_a_millisecond_more_fails() -> None:
    assert summarize(measured(order_confirm=[500.0]), stock_matches=True).passed

    late = summarize(measured(order_confirm=[501.0]), stock_matches=True)

    assert not late.passed
    assert late.reasons == ["order_confirm: p95 501 ms is above 500 ms"]


def test_one_server_error_fails_the_run() -> None:
    run = measured()
    run.failures.append(Failure("order_pay", "HTTP 500"))

    summary = summarize(run, stock_matches=True)

    assert not summary.passed
    assert summary.reasons == ["order_pay: HTTP 500 (1 time)"]


def test_a_refused_or_timed_out_request_fails_the_run_too() -> None:
    """A refusal is quick: counting it as a sample would make a broken run look fast."""
    run = measured()
    run.failures.extend([Failure("kopi_menu", "HTTP 429"), Failure("kopi_menu", "HTTP 429")])
    run.failures.append(Failure("overview", "ReadTimeout"))

    summary = summarize(run, stock_matches=True)

    assert summary.reasons == ["kopi_menu: HTTP 429 (2 times)", "overview: ReadTimeout (1 time)"]


def test_a_target_nobody_measured_fails() -> None:
    summary = summarize(measured(overview=[]), stock_matches=True)

    assert summary.reasons == ["overview: not measured"]


def test_stock_that_disagrees_with_its_movements_fails() -> None:
    summary = summarize(measured(), stock_matches=False)

    assert summary.reasons == ["kopi-verify-stock found a balance that disagrees with its movements"]


def test_other_requests_are_reported_without_a_target() -> None:
    summary = summarize(measured(order_create=[9000.0]), stock_matches=True)

    row = next(row for row in summary.rows if row.name == "order_create")
    assert (row.count, row.p95_ms, row.target_ms, row.met) == (1, 9000.0, None, None)
    assert summary.passed


def test_the_report_names_every_figure_and_the_verdict() -> None:
    summary = summarize(measured(order_confirm=[120.4, 480.6]), stock_matches=True)
    facts = {"orders": 109500, "minutes": 10}

    text = render_markdown(summary, facts)

    assert "| order_confirm | 2 | 120 | 481 | 481 | 500 | ya |" in text
    assert "| orders | 109500 |" in text
    assert "**Lulus.**" in text
    assert json.loads(summary.to_json(facts))["passed"] is True


def test_a_failed_report_lists_the_reasons() -> None:
    text = render_markdown(summarize(measured(overview=[]), stock_matches=True), {})

    assert "**Tidak lulus:**" in text
    assert "- overview: not measured" in text

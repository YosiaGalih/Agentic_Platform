"""The most a call of the video director can cost, at the price of the model it is made with
(docs/phase-7/DESIGN.md section 6)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from app.domains.agents.pricing import (
    CEILING,
    PRICES,
    SCRIPTED_DIRECTOR_MODEL_ID,
    TokenUsage,
    cost_of,
    price_for,
    worst_case_cost,
    worst_case_cost_for,
)


def test_the_reservation_uses_the_price_of_the_model() -> None:
    # 40,000 bytes at most as many tokens, plus 1,000 of overhead: 41,000 x 5 + 24,000 x 20 per million.
    assert worst_case_cost_for("claude-opus-5-5", input_bytes=40_000, max_output_tokens=24_000) == Decimal(
        "0.68500000"
    )
    half = worst_case_cost_for("claude-sonnet-5-5", input_bytes=40_000, max_output_tokens=24_000)
    assert half == Decimal("0.34250000")


def test_an_unknown_model_is_priced_at_the_ceiling() -> None:
    assert worst_case_cost_for("claude-unknown", input_bytes=0, max_output_tokens=1_000) == worst_case_cost(
        1_000, 1_000, attempts=1
    )


def test_a_picture_counts_as_the_most_tokens_a_picture_can_be() -> None:
    without = worst_case_cost_for("claude-opus-5-5", input_bytes=0, max_output_tokens=1)
    with_one = worst_case_cost_for("claude-opus-5-5", input_bytes=0, max_output_tokens=1, images=1)
    assert with_one - without == Decimal("0.02500000")  # 5,000 tokens as a cache write


@pytest.mark.parametrize("model", sorted(PRICES))
def test_the_bill_never_exceeds_the_reservation(model: str) -> None:
    reserved = worst_case_cost_for(model, input_bytes=9_000, max_output_tokens=4_000, images=1)
    for split in ((15_000, 0, 0), (0, 15_000, 0), (0, 0, 15_000)):
        usage = TokenUsage(
            input_tokens=split[0],
            cache_write_tokens=split[1],
            cache_read_tokens=split[2],
            output_tokens=4_000,
        )
        assert cost_of(usage, price_for(model)) <= reserved


def test_the_simulator_costs_nothing_and_the_cheaper_model_leaves_the_ceiling_alone() -> None:
    assert worst_case_cost_for(SCRIPTED_DIRECTOR_MODEL_ID, input_bytes=99_999, max_output_tokens=40_000) == 0
    assert (CEILING.input, CEILING.output) == (Decimal("5"), Decimal("25"))

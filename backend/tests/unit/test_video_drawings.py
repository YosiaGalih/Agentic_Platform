"""Which shared drawings are asked for next and how much room they have
(docs/phase-7/DESIGN.md section 5.1)."""

from __future__ import annotations

import json

import pytest
from app.domains.video.drawings import next_batch
from app.domains.video.limits import MAX_OUTPUT_TOKENS
from app.domains.video.plan import VideoPlan
from app.media_sandbox.scene.model import MAX_SYMBOLS, SymbolSet, canonical_json
from app.media_sandbox.scene.rules import MAX_SYMBOLS_BYTES

from tests.unit.video.samples import BEAN, plan

BYTES_PER_TOKEN = 2.4  # measured on drawings (docs/phase-7/DESIGN.md section 6)


def many(count: int, *changed: int) -> VideoPlan:
    return plan(
        symbols=[
            {"id": f"s{n}", "description": "Benda", "change": "lebih besar" if n in changed else None}
            for n in range(count)
        ],
        scenes=[{"description": "Semua di meja", "seconds": 6, "uses": []}],
    )


def drawn(*numbers: int, size: int = 0) -> str:
    """Drawings of about ``size`` bytes each."""
    paths = [{"type": "path", "d": "M0 0" + " L1 1" * 90, "fill": "ink"}] * (size // 500)
    layers = [*BEAN["layers"], {"shapes": paths}]
    data = {"symbols": {f"s{n}": {"layers": layers} for n in numbers}}
    return canonical_json(SymbolSet.model_validate_json(json.dumps(data))).decode()


def test_a_few_at_a_time_in_the_order_of_the_plan() -> None:
    ten = many(10)
    first, second, third = (next_batch(ten, seen) for seen in (None, drawn(*range(4)), drawn(*range(8))))
    assert [batch.names for batch in (first, second, third)] == [
        ("s0", "s1", "s2", "s3"),
        ("s4", "s5", "s6", "s7"),
        ("s8", "s9"),
    ]
    assert [batch.last for batch in (first, second, third)] == [False, False, True]
    assert next_batch(many(4), None).last


def test_only_what_was_asked_to_change_is_drawn_again() -> None:
    batch = next_batch(many(9, 1, 7), drawn(*range(9)))
    assert (batch.names, batch.last) == (("s1", "s7"), True)


@pytest.mark.parametrize("count", [1, 4, 5, 9, 12, MAX_SYMBOLS])
@pytest.mark.parametrize("wasteful", [False, True])
def test_however_large_the_first_are_the_last_still_have_room(count: int, wasteful: bool) -> None:
    whole, used, seen = many(count), 0, 0
    drawings: dict[int, int] = {}
    while seen < count:
        batch = next_batch(whole, _of(drawings))
        assert 1_500 * len(batch.names) <= batch.characters <= batch.most
        each = (batch.most if wasteful else batch.characters) // len(batch.names) - 160
        drawings |= {seen + n: each for n in range(len(batch.names))}
        seen += len(batch.names)
        used = len((_of(drawings) or "").encode())
        assert batch.last is (seen == count)
    assert used <= MAX_SYMBOLS_BYTES


def _of(sizes: dict[int, int]) -> str | None:
    if not sizes:
        return None
    merged = {}
    for number, size in sizes.items():
        merged |= json.loads(drawn(number, size=size))["symbols"]
    return canonical_json(SymbolSet.model_validate_json(json.dumps({"symbols": merged}))).decode()


@pytest.mark.parametrize("count", range(1, MAX_SYMBOLS + 1))
def test_an_answer_leaves_most_of_its_length_for_thinking(count: int) -> None:
    room = next_batch(many(count), None).characters / BYTES_PER_TOKEN
    assert room <= MAX_OUTPUT_TOKENS["SYMBOLS"] / 4

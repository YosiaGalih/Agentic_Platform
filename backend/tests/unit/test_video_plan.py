"""The plan of a video: how the scenes are divided, and every way a plan can be wrong
(docs/phase-7/DESIGN.md section 5.2)."""

from __future__ import annotations

from typing import Any

import pytest
from app.domains.video.plan import VideoPlan, plan_problems, shown_text
from pydantic import ValidationError

from tests.unit.video.samples import plan


def scenes(*seconds: float, **extra: Any) -> list[dict[str, Any]]:
    return [{"description": "Biji kopi jatuh", "seconds": value, **extra} for value in seconds]


def codes(value: VideoPlan, seconds: int | None = None) -> list[str]:
    return [problem.code for problem in plan_problems(value, seconds=seconds)]


def test_a_plan_within_the_limits_has_no_problems() -> None:
    assert plan_problems(plan(), seconds=None) == []
    assert plan_problems(plan(), seconds=12) == []


def test_a_plan_outside_the_limits_lists_every_problem() -> None:
    wrong = plan(
        palette={"ink": "#20150F"},
        symbols=[{"id": "cup", "description": "Cangkir"}, {"id": "cup", "description": "Lagi"}],
        scenes=[
            {"description": "Terlalu singkat", "seconds": 1, "uses": ["cup"]},
            {"description": "", "seconds": 14, "uses": ["hat", "cup"]},
        ],
    )
    found = plan_problems(wrong, seconds=30)
    assert [(problem.code, problem.where) for problem in found] == [
        ("PALETTE_SIZE", "palette"),
        ("SYMBOL_TWICE", "symbols"),
        ("SCENE_SECONDS", "scenes[1]"),
        ("SCENE_EMPTY", "scenes[2]"),
        ("SCENE_SECONDS", "scenes[2]"),
        ("SYMBOL_UNKNOWN", "scenes[2]"),
        ("TOTAL_SECONDS", "scenes"),
    ]
    assert "hat" in found[5].detail
    assert found[-1].detail == "15 seconds together, allowed are 27 to 33; 30 were asked for"


@pytest.mark.parametrize(
    ("count", "seconds", "expected"),
    [(0, 5, ["SCENE_COUNT"]), (13, 4, ["SCENE_COUNT"]), (12, 5, []), (1, 5, []), (1, 4, ["TOTAL_SECONDS"])],
)
def test_the_number_of_scenes_and_the_shortest_video(count: int, seconds: int, expected: list[str]) -> None:
    assert codes(plan(scenes=scenes(*[seconds] * count))) == expected


@pytest.mark.parametrize(("total", "allowed"), [(26.9, False), (27.0, True), (33.0, True), (33.1, False)])
def test_the_length_may_differ_a_tenth_from_what_was_asked(total: float, allowed: bool) -> None:
    value = plan(
        scenes=scenes(*[9.0] * 2, round(total - 18.0, 1)) if total < 30.1 else scenes(12.0, 12.0, total - 24)
    )
    assert (codes(value, 30) == []) is allowed


def test_no_plan_is_longer_than_a_minute() -> None:
    assert codes(plan(scenes=scenes(*[12.0] * 5, 2.0))) == ["TOTAL_SECONDS"]
    assert codes(plan(scenes=scenes(*[12.0] * 5, 2.0)), 60) == ["TOTAL_SECONDS"]  # 62 is within a tenth of 60


def test_lengths_are_kept_with_one_decimal() -> None:
    value = plan(scenes=scenes(2.34, 3.06))
    assert [scene.seconds for scene in value.scenes] == [2.3, 3.1]
    assert value.seconds == 5.4


def test_a_plan_survives_storage() -> None:
    value = plan(omitted="Bagian sejarah kopi.")
    assert VideoPlan.model_validate(value.model_dump(mode="json")) == value


@pytest.mark.parametrize(
    "wrong",
    [
        {"palette": {"warna ku": "#FFFFFF"}},
        {"palette": {"ink": "red"}},
        {"scenes": [{"description": "x", "seconds": float("nan")}]},
        {"scenes": [{"description": "x", "seconds": 4, "uses": ["not a name"]}]},
        {"command": "rm -rf"},
    ],
)
def test_a_plan_of_another_shape_is_refused(wrong: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        plan(**wrong)


def test_shown_text_holds_nothing_invisible_and_is_cut_at_a_word() -> None:
    hidden = "Kopi\u200b \u202epagi\x00\n\n  hangat\ufe0f"
    assert shown_text(hidden, 50) == "Kopi pagi hangat"
    assert shown_text("Kopi pagi yang hangat", 14) == "Kopi pagi…"
    assert shown_text("K" * 30, 10) == "K" * 9 + "…"

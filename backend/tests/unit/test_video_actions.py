"""What a revision does to a finished version: scenes that no action names stay as they are, byte for byte
(docs/phase-7/DESIGN.md section 5.3)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from app.domains.video.actions import (
    Action,
    Revision,
    action_problems,
    apply,
    parse_actions,
    symbol_colours,
)
from app.domains.video.content import VersionContent, document
from app.media_sandbox.scene.rules import document_problems
from app.media_sandbox.scene.timeline import timeline

from tests.unit.video.samples import content, scene, symbols

UBAH = {
    "action": "UBAH",
    "scene": 2,
    "description": "Cangkir dari dekat",
    "change": "lebih dekat",
    "uses": ["cup"],
}
TAMBAH = {"action": "TAMBAH", "after": 0, "description": "Judul", "seconds": 3, "uses": []}


def actions(*items: dict[str, Any]) -> tuple[Action, ...]:
    return parse_actions(json.dumps({"actions": list(items)}))


def revise(*items: dict[str, Any], base: VersionContent | None = None) -> Revision:
    base = base or content()
    chosen = actions(*items)
    assert action_problems(base, chosen, purpose="social") == []
    return apply(base, chosen)


def codes(*items: dict[str, Any]) -> list[str]:
    return [problem.code for problem in action_problems(content(), actions(*items), purpose="social")]


def sources(revision: Revision) -> list[tuple[str, int | None]]:
    return [(item.action, item.source) for item in revision.scenes]


def test_scenes_that_no_action_names_keep_their_fingerprint() -> None:
    base = content()
    revision = revise(UBAH)
    assert sources(revision) == [("TETAP", 1), ("UBAH", 2), ("TETAP", 3)]
    assert [item.data for item in revision.scenes] == [base.scenes[0], None, base.scenes[2]]
    assert (revision.rewrite, revision.redraw, revision.review) == ((2,), (), (2,))
    assert revision.plan.scenes[1].description == "Cangkir dari dekat"
    assert revision.plan.scenes[1].change == "lebih dekat"
    assert revision.symbols == base.symbols


def test_what_was_changed_before_is_not_changed_again() -> None:
    first = revise(UBAH)
    base = VersionContent(first.plan, first.symbols, tuple(item.data or scene() for item in first.scenes))
    second = revise({"action": "UBAH_DURASI", "scene": 1, "seconds": 6}, base=base)
    assert [item.change for item in second.plan.scenes] == [None, None, None]


def test_scenes_are_removed_added_and_moved_by_their_old_numbers() -> None:
    revision = revise(
        {"action": "HAPUS", "scene": 1},
        {"action": "PINDAH", "scene": 3, "after": 0},
        {**TAMBAH, "after": 2, "description": "Penutup"},
        {**TAMBAH, "after": 2, "description": "Alamat"},
    )
    assert sources(revision) == [("TETAP", 3), ("TETAP", 2), ("TAMBAH", None), ("TAMBAH", None)]
    assert [item.description for item in revision.plan.scenes[2:]] == ["Penutup", "Alamat"]
    assert revision.rewrite == (3, 4)


@pytest.mark.parametrize(
    ("moves", "expected"),
    [
        ([(2, 0), (3, 0)], [2, 3, 1]),
        ([(1, 3), (2, 3)], [3, 1, 2]),
        ([(3, 1), (1, 3)], [3, 1, 2]),
    ],
)
def test_scenes_moved_to_one_place_keep_the_order_they_were_named_in(
    moves: list[tuple[int, int]], expected: list[int]
) -> None:
    revision = revise(*({"action": "PINDAH", "scene": number, "after": after} for number, after in moves))
    assert [source for _, source in sources(revision)] == expected


@pytest.mark.parametrize(
    "items", [[{"action": "HAPUS", "scene": 1}], [TAMBAH], [{"action": "PINDAH", "scene": 1, "after": 3}]]
)
def test_removing_or_adding_the_first_scene_keeps_a_valid_opening(items: list[dict[str, Any]]) -> None:
    revision = revise(*items)
    filled = VersionContent(
        revision.plan,
        revision.symbols,
        tuple(
            item.data or scene({"type": "rect", "x": 0, "y": 0, "w": 9, "h": 9, "fill": "ink"})
            for item in revision.scenes
        ),
    )
    whole = document(filled, format="vertical", purpose="social", simulated=False)
    assert document_problems(whole) == []
    first, *others = timeline(whole.scenes).entries
    assert (first.kind, first.overlap) == ("cut", 0)
    assert {entry.kind for entry in others} == {"fade"}


def test_a_new_length_keeps_the_drawing() -> None:
    revision = revise({"action": "UBAH_DURASI", "scene": 3, "seconds": 6.04})
    assert revision.scenes[2].data == content().scenes[2]
    assert revision.plan.scenes[2].seconds == 6.0
    assert (revision.rewrite, revision.review) == ((), ())


def test_a_colour_change_rewrites_no_scene_and_needs_no_review() -> None:
    base = content()
    revision = revise({"action": "UBAH_WARNA", "name": "leaf", "color": "#0A7F8C"})
    assert revision.plan.palette["leaf"] == "#0A7F8C"
    assert [item.data for item in revision.scenes] == list(base.scenes)
    assert (revision.rewrite, revision.redraw, revision.review) == ((), (), ())
    assert list(revision.plan.palette) == list(base.plan.palette)


def test_a_symbol_takes_another_colour_without_being_drawn_again() -> None:
    revision = revise(
        {
            "action": "UBAH_SIMBOL",
            "symbol": "cup",
            "recolor": [{"from": "leaf", "to": "#D42E3C"}],
            "change": None,
        }
    )
    drawn = json.loads(revision.symbols)["symbols"]
    assert drawn["cup"]["layers"][0]["shapes"][0]["fill"] == "#D42E3C"
    assert drawn["cup"]["layers"][1] == json.loads(symbols())["symbols"]["cup"]["layers"][1]
    assert drawn["bean"] == json.loads(symbols())["symbols"]["bean"]
    assert (revision.rewrite, revision.redraw, revision.review) == ((), (), ())


def test_a_reshaped_symbol_marks_the_scenes_that_use_it_for_review() -> None:
    revision = revise({"action": "UBAH_SIMBOL", "symbol": "bean", "recolor": [], "change": "lebih gemuk"})
    assert revision.redraw == ("bean",)
    assert revision.rewrite == ()
    assert revision.review == (2, 3)  # scene 2 shows the cup, and the cup holds a bean
    assert next(item for item in revision.plan.symbols if item.id == "bean").change == "lebih gemuk"


def test_colours_of_a_symbol_are_found_in_gradients_strokes_shadows_and_tints() -> None:
    fancy = {
        "layers": [
            {
                "shadow": {"dx": 0, "dy": 4, "blur": 8, "color": "ink/0.4"},
                "shapes": [
                    {
                        "type": "rect",
                        "x": 0,
                        "y": 0,
                        "w": 9,
                        "h": 9,
                        "fill": {
                            "type": "linear",
                            "from": [0, 0],
                            "to": [0, 9],
                            "stops": [[0, "sun"], [1, "#abcdef"]],
                        },
                        "stroke": {"paint": "leaf/0.5", "width": 2},
                    },
                    {"type": "symbol", "id": "bean", "x": 0, "y": 0, "tint": {"ink": "cream"}},
                ],
            }
        ]
    }
    base = content()
    base = VersionContent(base.plan, symbols(cup=fancy), base.scenes)
    assert symbol_colours(base)["cup"] == ("#ABCDEF", "cream", "ink", "leaf", "sun")
    revision = revise(
        {
            "action": "UBAH_SIMBOL",
            "symbol": "cup",
            "recolor": [
                {"from": "leaf", "to": "sun"},
                {"from": "#ABCDEF", "to": "leaf"},
                {"from": "ink", "to": "#000000"},
            ],
            "change": None,
        },
        base=base,
    )
    layer = json.loads(revision.symbols)["symbols"]["cup"]["layers"][0]
    assert layer["shadow"]["color"] == "#000000/0.4"
    assert layer["shapes"][0]["fill"]["stops"] == [
        [0, "sun"],
        [1, "leaf"],
    ]  # each colour once, not in a chain
    assert layer["shapes"][0]["stroke"]["paint"] == "sun/0.5"
    assert layer["shapes"][1]["tint"] == {"ink": "cream"}  # which colour of the bean is meant stays


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ([], ["NO_ACTION"]),
        ([{**UBAH, "scene": 4}], ["SCENE_UNKNOWN"]),
        ([{**TAMBAH, "after": 4}], ["SCENE_UNKNOWN"]),
        ([{"action": "PINDAH", "scene": 2, "after": 2}], ["SCENE_UNKNOWN"]),
        ([UBAH, {"action": "HAPUS", "scene": 2}], ["SCENE_TWICE"]),
        ([UBAH, UBAH], ["SCENE_TWICE"]),
        ([{**UBAH, "uses": ["hat"]}], ["SYMBOL_UNKNOWN"]),
        ([{**UBAH, "description": " "}], ["SCENE_EMPTY"]),
        ([{"action": "HAPUS", "scene": n} for n in (1, 2, 3)], ["SCENE_COUNT"]),
        ([{**TAMBAH, "seconds": 2}] * 10, ["SCENE_COUNT"]),
        ([{**TAMBAH, "seconds": 12}] * 5, ["TOTAL_SECONDS"]),
        ([{"action": "HAPUS", "scene": 1}, {"action": "HAPUS", "scene": 2}], ["TOTAL_SECONDS"]),
        ([{"action": "UBAH_DURASI", "scene": 1, "seconds": 13}], ["SCENE_SECONDS"]),
        ([{"action": "UBAH_SIMBOL", "symbol": "hat", "recolor": [], "change": "x"}], ["SYMBOL_UNKNOWN"]),
        ([{"action": "UBAH_SIMBOL", "symbol": "cup", "recolor": [], "change": None}], ["NO_CHANGE"]),
        (
            [
                {
                    "action": "UBAH_SIMBOL",
                    "symbol": "cup",
                    "recolor": [{"from": "sun", "to": "ink"}],
                    "change": None,
                }
            ],
            ["COLOUR_UNKNOWN"],
        ),
        (
            [
                {
                    "action": "UBAH_SIMBOL",
                    "symbol": "cup",
                    "recolor": [{"from": "leaf", "to": "red"}],
                    "change": None,
                }
            ],
            ["COLOUR_UNKNOWN"],
        ),
        (
            [{"action": "UBAH_WARNA", "name": f"new{n}", "color": "#FFFFFF"} for n in range(11)],
            ["PALETTE_SIZE"],
        ),
    ],
)
def test_actions_that_cannot_be_done_are_named(items: list[dict[str, Any]], expected: list[str]) -> None:
    assert codes(*items) == expected


def test_a_problem_never_repeats_the_words_of_a_scene() -> None:
    secret = "RAHASIA"
    found = action_problems(
        content(), actions({**UBAH, "scene": 9, "description": secret, "change": secret}), purpose="social"
    )
    assert [problem.code for problem in found] == ["SCENE_UNKNOWN"]
    assert secret not in str(found)

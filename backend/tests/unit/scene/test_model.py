"""The typed scene data (docs/phase-7/SCENE_FORMAT.md): what a model may write, and nothing else."""

from __future__ import annotations

import json
import random
from typing import Any

import pytest
from app.media_sandbox.scene.model import (
    SceneData,
    SceneDocument,
    canonical_json,
    fingerprint,
)
from pydantic import ValidationError

from tests.unit.scene.samples import document, layer, load_scene, load_symbols, rect, scene, text


def refused(data: dict[str, Any]) -> str:
    with pytest.raises(ValidationError) as caught:
        load_scene(data)
    return str(caught.value)


@pytest.mark.parametrize("bad", ["Infinity", "NaN", "10000.01", "-10000.01", '"5"', "true", "null", "[1]"])
def test_a_number_outside_the_format_is_refused(bad: str) -> None:
    raw = json.dumps(scene(layer(rect(x=123456)))).replace("123456", bad)
    with pytest.raises(ValidationError):
        SceneData.model_validate_json(raw)


def test_numbers_at_the_edge_of_the_format_are_accepted() -> None:
    load_scene(scene(layer(rect(x=10_000, y=-10_000))))


@pytest.mark.parametrize(
    "data",
    [
        scene(script="alert(1)"),
        scene(layer(rect(), href="https://example.com")),
        scene(layer(rect(file="/etc/passwd"))),
        scene(layer(rect(), anim={"colour": [[0, 1]]})),
        scene(camera={"tilt": 3}),
        scene(transition={"kind": "fade", "seconds": 0.5, "sound": "x"}),
        scene(layer({"type": "image", "src": "x"})),
    ],
)
def test_an_unknown_field_or_shape_is_refused_everywhere(data: dict[str, Any]) -> None:
    refused(data)


def test_key_frames_go_forward_in_time_and_there_are_at_most_24() -> None:
    def moving(keys: list[Any]) -> dict[str, Any]:
        return scene(layer(rect(), anim={"x": keys}))

    load_scene(moving([[0, 0], [1, 50, "back"], [1, 60, "hold"]]))
    load_scene(moving([[i / 10, i] for i in range(24)]))
    refused(moving([[i / 10, i] for i in range(25)]))
    refused(moving([[1, 0], [0.5, 10]]))
    refused(moving([[-0.1, 0], [0.5, 10]]))
    refused(moving([[0, 0, "wobble"]]))
    refused(moving([]))


@pytest.mark.parametrize(
    ("colour", "accepted"),
    [
        ("leaf", True),
        ("leaf/0.4", True),
        ("leaf/1", True),
        ("#A1b2C3", True),
        ("#A1b2C380", True),
        ("#A1b2C3/0.25", True),
        ("leaf/1.5", False),
        ("leaf/", False),
        ("#12345", False),
        ("rgb(1,2,3)", False),
        ("url(http://x)", False),
        ("", False),
    ],
)
def test_a_colour_is_a_name_or_six_digits_with_an_optional_opacity(colour: str, accepted: bool) -> None:
    if accepted:
        load_scene(scene(layer(rect(fill=colour))))
    else:
        refused(scene(layer(rect(fill=colour))))


def test_gradients_need_ordered_stops() -> None:
    def filled(stops: list[Any]) -> dict[str, Any]:
        return scene(layer(rect(fill={"type": "linear", "from": [0, 0], "to": [0, 100], "stops": stops})))

    load_scene(filled([[0, "leaf"], [0.5, "ink"], [1, "sun/0.5"]]))
    refused(filled([[0, "leaf"]]))
    refused(filled([[0.5, "leaf"], [0, "ink"]]))
    refused(filled([[0, "leaf"], [1.1, "ink"]]))
    refused(filled([[i / 8, "leaf"] for i in range(9)]))


def test_a_shape_that_would_draw_nothing_is_refused() -> None:
    bare = {"type": "ellipse", "x": 0, "y": 0, "rx": 5, "ry": 5}
    assert "fill or a stroke" in refused(scene(layer(bare)))
    assert "stroke" in refused(scene(layer(rect(draw=[[0, 0], [1, 1]]))))
    load_scene(scene(layer({**bare, "stroke": {"paint": "ink", "width": 4}, "draw": [[0, 0], [1, 1]]})))


def test_a_path_is_one_drawing_or_a_morph_with_the_same_commands() -> None:
    def shape(**extra: Any) -> dict[str, Any]:
        return scene(layer({"type": "path", "fill": "leaf", **extra}))

    load_scene(shape(d="M0 0 L10 0 L10 10 Z"))
    load_scene(shape(morph=[[0, "M0 0 L10 0 Z"], [1, "M5 5 l20 0 z", "back"]]))
    refused(shape())
    refused(shape(d="M0 0 L10 0 Z", morph=[[0, "M0 0 L10 0 Z"]]))
    assert "same commands" in refused(shape(morph=[[0, "M0 0 L10 0 Z"], [1, "M0 0 C1 1 2 2 3 3 Z"]]))
    refused(shape(d="M0 0 L10"))
    refused(shape(d="M0 0 " + "L1 1 " * 800))  # over 4,000 characters


def test_particles_and_repeats_name_what_they_copy() -> None:
    dots = {"type": "particles", "count": 120, "area": [0, 0, 500, 500], "size": [4, 9], "seed": 7}
    load_scene(scene(layer({**dots, "fill": "sun"})))
    refused(scene(layer({**dots, "count": 121, "fill": "sun"})))
    refused(scene(layer({**dots, "count": 0, "fill": "sun"})))
    refused(scene(layer(dots)))
    refused(scene(layer({**dots, "fill": "sun", "symbol": "bean"})))
    refused(scene(layer({**dots, "fill": "sun", "size": [9, 4]})))

    row = {"type": "repeat", "of": rect(), "count": 5, "layout": "row", "step": [40, 0]}
    load_scene(scene(layer(row)))
    load_scene(scene(layer({"type": "repeat", "of": rect(), "count": 8, "layout": "ring", "radius": 90})))
    load_scene(
        scene(layer({**row, "layout": "grid", "columns": 3, "jitter": {"x": 4, "rotate": 10}, "seed": 3}))
    )
    load_scene(
        scene(layer({"type": "repeat", "of": rect(), "count": 9, "layout": "scatter", "area": [0, 0, 9, 9]}))
    )
    refused(scene(layer({**row, "count": 201})))
    refused(scene(layer({**row, "layout": "scatter"})))  # needs its area
    refused(scene(layer({**row, "layout": "grid"})))  # needs its columns
    refused(scene(layer({**row, "of": row})))
    refused(scene(layer({**row, "of": text()})))


def test_a_text_has_at_most_80_characters() -> None:
    load_scene(scene(layer(text(text="a" * 80))))
    refused(scene(layer(text(text="a" * 81))))
    refused(scene(layer(text(text=" "))))
    refused(scene(layer(text(font="comic"))))


def test_blur_and_transitions_have_their_bounds() -> None:
    load_scene(scene(layer(rect(), blur=120)))
    refused(scene(layer(rect(), blur=120.5)))
    refused(scene(layer(rect(), shadow={"dx": 0, "dy": 9, "blur": 121, "color": "ink"})))
    for seconds, accepted in ((0.3, True), (1.2, True), (0.29, False), (1.21, False)):
        data = scene(transition={"kind": "fade", "seconds": seconds})
        load_scene(data) if accepted else refused(data)
    load_scene(scene(transition={"kind": "cut"}))
    refused(scene(transition={"kind": "fade"}))


def test_a_document_has_1_to_12_scenes_of_2_to_12_seconds_and_4_to_14_colours() -> None:
    document(*[scene()] * 12, seconds=2)
    refused: tuple[dict[str, Any], ...] = (
        {"scenes": []},
        {"scenes": [{"seconds": 2, "data": scene()}] * 13},
        {"scenes": [{"seconds": 1.9, "data": scene()}] * 3},
        {"scenes": [{"seconds": 12.1, "data": scene()}]},
        {"scenes": [{"seconds": 10.1, "data": scene()}] * 6},  # 60.6 seconds
        {"scenes": [{"seconds": 4.9, "data": scene()}]},
        {"palette": {"a": "#000000", "b": "#000000", "c": "#000000"}},
        {"palette": {f"c{i}": "#000000" for i in range(15)}},
        {"palette": {"a": "red", "b": "#000000", "c": "#000000", "d": "#000000"}},
        {"version": 2},
        {"format": "cinema"},
    )
    for bad in refused:
        with pytest.raises(ValidationError):
            document(**bad)


def test_the_same_data_has_the_same_fingerprint_whatever_the_key_order_or_number_format() -> None:
    first = SceneData.model_validate_json(
        '{"background":"cream","layers":[{"shapes":[{"type":"rect","x":1,"y":2,"w":3,"h":4,"fill":"leaf"}]}]}'
    )
    second = SceneData.model_validate_json(
        '{"layers":[{"opacity":1,"shapes":[{"fill":"leaf","h":4.0,"w":3.0,"y":2,"x":1.0,"type":"rect"}]}],'
        '"background":"cream"}'
    )
    assert fingerprint(first) == fingerprint(second)
    third = load_scene(scene(layer(rect(x=1, y=2, w=3, h=4.01))))
    assert fingerprint(first) != fingerprint(third)


def test_the_stored_form_is_short() -> None:
    data = load_scene(scene(layer(rect(x=5, y=2.5, w=30, h=40))))
    assert canonical_json(data) == (
        b'{"background":"cream","layers":[{"shapes":[{"fill":"leaf","h":40,"type":"rect","w":30,"x":5,"y":2.5}]}]}'
    )


def test_the_stored_form_reads_back_as_the_same_data() -> None:
    data = load_scene(
        scene(
            layer(
                rect(fill={"type": "radial", "at": [5, 5], "r": 9, "stops": [[0, "sun"], [1, "sun/0"]]}),
                {"type": "path", "stroke": {"paint": "ink", "width": 3}, "morph": [[0, "M0 0 L1 1"]]},
                text(reveal="words", at=0.4),
                anim={"rotate": [[0, -5], [2, 5, "bounce"]]},
                wiggle={"rotate": [2, 0.5], "x": [3, 1, 0.2]},
                follow={"d": "M0 0 C1 1 2 2 3 3", "at": [[0, 0], [2, 1]], "turn": True},
                clip={"type": "ellipse", "x": 5, "y": 5, "rx": 50, "ry": 50},
            ),
            camera={"zoom": [[0, 1], [3, 1.2]]},
        )
    )
    again = SceneData.model_validate_json(canonical_json(data))
    assert again == data
    assert canonical_json(again) == canonical_json(data)
    symbols = load_symbols({"bean": {"layers": [layer(rect())], "variants": {"dark": {"hide": []}}}})
    assert type(symbols).model_validate_json(canonical_json(symbols)) == symbols
    whole = document()
    assert SceneDocument.model_validate_json(canonical_json(whole)) == whole


def test_random_json_never_raises_anything_but_a_validation_error() -> None:
    generator = random.Random(20261229)
    words = ["type", "rect", "path", "layers", "shapes", "x", "d", "M0 0", "morph", "fill", "leaf", "anim"]

    def anything(depth: int) -> Any:
        kind = generator.randrange(7 if depth else 4)
        if kind == 0:
            return generator.choice([0, 1.5, -3, 1e308, True, None])
        if kind in (1, 2):
            return generator.choice(words)
        if kind == 3:
            return generator.choice(["", "\x00", "a" * 5000, "\u202e"])
        if kind == 4:
            return [anything(depth - 1) for _ in range(generator.randrange(4))]
        return {generator.choice(words): anything(depth - 1) for _ in range(generator.randrange(5))}

    for _ in range(3000):
        layers = [anything(4) for _ in range(2)]
        try:
            load_scene({"background": "cream", "layers": layers})
        except ValidationError:
            continue

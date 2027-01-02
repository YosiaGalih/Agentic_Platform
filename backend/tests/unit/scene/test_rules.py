"""Rules across the parts of scene data: names, counts, nesting, size, and what a stock video may show."""

from __future__ import annotations

from typing import Any

import pytest
from app.media_sandbox.scene import rules
from app.media_sandbox.scene.model import Purpose, SceneData, canonical_json
from pydantic import ValidationError

from tests.unit.scene.samples import PALETTE, document, layer, load_scene, load_symbols, rect, scene, text

BEAN = {"layers": [layer(rect(), rect(fill="ink"), name="body"), layer(rect(), name="crack")]}


def problems(
    data: dict[str, Any], symbols: dict[str, Any] | None = None, purpose: Purpose = "social"
) -> list[tuple[str, str]]:
    found = rules.scene_problems(
        load_scene(data), palette=PALETTE, symbols=load_symbols(symbols or {}).symbols, purpose=purpose
    )
    return [(problem.code, problem.where) for problem in found]


def symbol_problems(symbols: dict[str, Any], purpose: Purpose = "social") -> list[tuple[str, str]]:
    found = rules.symbol_problems(load_symbols(symbols).symbols, palette=PALETTE, purpose=purpose)
    return [(problem.code, problem.where) for problem in found]


def use(symbol: str = "bean", **extra: Any) -> dict[str, Any]:
    return {"type": "symbol", "id": symbol, "x": 5, "y": 5, **extra}


def test_an_ordinary_scene_has_no_problems() -> None:
    symbols = {"bean": {**BEAN, "variants": {"plain": {"hide": ["crack"]}}}}
    data = scene(
        layer(rect(), use(variant="plain", tint={"leaf": "sun"}, start=0.5), name="cup"),
        layer(rect(), attach="cup"),
        layer(text()),
    )
    assert problems(data, symbols) == []
    assert symbol_problems(symbols) == []


def test_an_unknown_colour_symbol_variant_tint_or_attach_target_is_named() -> None:
    symbols = {"bean": BEAN}
    assert problems(scene(layer(rect(fill="teal")))) == [("NAME_UNKNOWN", "layers[0].shapes[0].fill")]
    assert problems(scene(background="teal")) == [("NAME_UNKNOWN", "background")]
    gradient = {"type": "linear", "from": [0, 0], "to": [1, 1], "stops": [[0, "leaf"], [1, "teal/0.5"]]}
    assert problems(scene(layer(rect(fill=gradient)))) == [("NAME_UNKNOWN", "layers[0].shapes[0].fill")]
    assert problems(scene(layer(use("cup"))), symbols) == [("NAME_UNKNOWN", "layers[0].shapes[0]")]
    assert problems(scene(layer(use(variant="wet"))), symbols) == [("NAME_UNKNOWN", "layers[0].shapes[0]")]
    assert problems(scene(layer(use(tint={"teal": "sun"}))), symbols) == [
        ("NAME_UNKNOWN", "layers[0].shapes[0]")
    ]
    assert problems(scene(layer(rect(), attach="cup"))) == [("NAME_UNKNOWN", "layers[0]")]
    assert symbol_problems({"bean": {**BEAN, "variants": {"plain": {"show": ["skin"]}}}}) == [
        ("NAME_UNKNOWN", "symbols.bean.variants.plain")
    ]


def test_a_layer_may_not_follow_itself_or_a_layer_that_follows_another() -> None:
    data = scene(
        layer(rect(), name="a", attach="b"), layer(rect(), name="b", attach="c"), layer(rect(), name="c")
    )
    assert problems(data) == [("NAME_UNKNOWN", "layers[0]")]
    assert problems(scene(layer(rect(), name="a", attach="a"))) == [("NAME_UNKNOWN", "layers[0]")]


def test_a_symbol_that_contains_itself_is_refused() -> None:
    assert ("SYMBOL_CYCLE", "symbols.a") in symbol_problems(
        {"a": {"layers": [layer(use("b"))]}, "b": {"layers": [layer(use("a"))]}}
    )
    chain = {f"s{i}": {"layers": [layer(use(f"s{i + 1}"))]} for i in range(3)} | {
        "s3": {"layers": [layer(rect())]}
    }
    assert symbol_problems({name: chain[name] for name in ("s1", "s2", "s3")}) == []
    assert symbol_problems(chain) == [("TOO_DEEP", "symbols.s0")]


def test_repeats_particles_and_symbols_multiply_the_drawn_shapes() -> None:
    symbols = {"bean": BEAN}  # draws 3 shapes
    rows = {"type": "repeat", "of": use(), "count": 200, "layout": "row", "step": [1, 0]}
    beans = {"type": "particles", "count": 100, "area": [0, 0, 9, 9], "size": [5, 9], "symbol": "bean"}
    exact = [rows] * 7 + [beans] * 2 + [rect()] * 200  # 4,200 + 600 + 200
    assert rules.drawn_shapes(load_scene(scene(layer(*exact))), load_symbols(symbols).symbols) == 5000
    assert problems(scene(layer(*exact)), symbols) == []
    assert problems(scene(layer(*exact, rect())), symbols) == [("TOO_MANY_DRAWN", "layers")]


def test_a_layer_that_draws_nothing_still_counts() -> None:
    """Going through it takes as long: symbols full of empty layers would otherwise be without a limit."""
    empty = {"layers": [layer(name=f"n{i}") for i in range(10)]}
    crowd = {"type": "repeat", "of": use("empty"), "count": 200, "layout": "row", "step": [1, 0]}
    symbols = {"empty": empty}
    assert rules.drawn_shapes(load_scene(scene(layer(crowd))), load_symbols(symbols).symbols) == 2000
    assert problems(scene(layer(*[crowd] * 3)), symbols) == [("TOO_MANY_DRAWN", "layers")]


def test_the_counts_are_exact() -> None:
    small = {"type": "rect", "w": 1, "h": 1, "fill": "ink"}
    assert problems(scene(layer(*[small] * 400))) == []
    assert problems(scene(layer(*[small] * 401))) == [("TOO_MANY_SHAPES", "layers")]
    assert problems(scene(layer(*[text()] * 8))) == []
    assert problems(scene(layer(*[text()] * 9))) == [("TOO_MANY_TEXTS", "layers")]
    dots = {"type": "particles", "count": 100, "area": [0, 0, 9, 9], "size": [5, 9], "fill": "sun"}
    assert problems(scene(layer(*[dots] * 4))) == []
    assert problems(scene(layer(*[dots] * 4, {**dots, "count": 1}))) == [("TOO_MANY_PARTICLES", "layers")]


def test_layers_nest_five_levels() -> None:
    def nested(levels: int) -> dict[str, Any]:
        inner = layer(rect())
        for _ in range(levels - 1):
            inner = {"layers": [inner]}
        return scene(inner)

    assert problems(nested(5)) == []
    assert problems(nested(6)) == [("TOO_DEEP", "layers")]


def test_the_size_limits_are_counted_on_the_stored_form() -> None:
    line = "M0 0" + "L1 1" * 990
    data = scene(layer(*[{"type": "path", "d": line, "fill": "ink"}] * 6))
    size = len(canonical_json(load_scene(data)))
    padding = rules.MAX_SCENE_BYTES - size
    assert 0 < padding < 4000
    exact = scene(layer(*[{"type": "path", "d": line, "fill": "ink"}] * 6, name="n"))
    assert len(canonical_json(load_scene(exact))) <= rules.MAX_SCENE_BYTES
    assert problems(exact) == []
    assert problems(scene(layer(*[{"type": "path", "d": line, "fill": "ink"}] * 7))) == [
        ("TOO_LARGE", "layers")
    ]
    many = {f"s{i}": {"layers": [layer(*[{"type": "path", "d": line, "fill": "ink"}] * 4)]} for i in range(4)}
    assert symbol_problems(many) == [("TOO_LARGE", "symbols")]
    del many["s3"]
    assert symbol_problems(many) == []


def test_a_text_in_a_stock_video_is_refused_also_inside_a_symbol() -> None:
    assert problems(scene(layer(text())), purpose="stock") == [("TEXT_NOT_ALLOWED", "layers[0].shapes[0]")]
    sign = {"sign": {"layers": [layer(text())]}}
    assert symbol_problems(sign, purpose="stock") == [
        ("TEXT_NOT_ALLOWED", "symbols.sign.layers[0].shapes[0]")
    ]
    assert symbol_problems(sign) == []


def test_a_text_inside_a_symbol_counts_towards_the_texts_of_the_scene() -> None:
    sign = {"sign": {"layers": [layer(text())]}}
    assert problems(scene(layer(*[use("sign")] * 8)), sign) == []
    assert problems(scene(layer(*[use("sign")] * 9)), sign) == [("TOO_MANY_TEXTS", "layers")]


def test_an_emoji_is_refused_and_named_while_accents_and_curly_quotes_pass() -> None:
    assert problems(scene(layer(text(text="Café \u201csegar\u201d \u2013 50%, ya!")))) == []
    found = rules.scene_problems(
        load_scene(scene(layer(text(text="Kopi \u2615 pagi")))), palette=PALETTE, symbols={}, purpose="social"
    )
    assert [problem.code for problem in found] == ["GLYPH_MISSING"]
    assert "U+2615" in found[0].detail


@pytest.mark.parametrize("code_point", [0x200B, 0x202E, 0x00AD, 0xFEFF, 0x00A0, 0x0007, 0x2028])
def test_an_invisible_character_is_refused(code_point: int) -> None:
    assert problems(scene(layer(text(text=f"Ha{chr(code_point)}lo")))) == [
        ("GLYPH_MISSING", "layers[0].shapes[0]")
    ]


def test_a_document_names_the_scene_of_each_problem() -> None:
    whole = document(scene(), scene(layer(rect(fill="teal"))), scene(layer(use("bean"))))
    found = [(problem.code, problem.where) for problem in rules.document_problems(whole)]
    assert found == [
        ("NAME_UNKNOWN", "scenes[1].layers[0].shapes[0].fill"),
        ("NAME_UNKNOWN", "scenes[2].layers[0].shapes[0]"),
    ]


def test_a_validation_error_becomes_a_short_list_without_the_data() -> None:
    raw = scene(layer(*[rect(w="SECRET-SCRIPT")] * 60, {"type": "image"}))
    with pytest.raises(ValidationError) as caught:
        load_scene(raw)
    found = rules.problems_of(caught.value)
    assert found[0] == rules.Problem("SHAPE_INVALID", "layers[0].shapes[0].w", found[0].detail)
    assert len(found) == rules.MAX_PROBLEMS
    assert not any("SECRET" in problem.detail for problem in found)
    assert SceneData.model_validate(load_scene(scene())) == load_scene(scene())


def test_a_mistake_inside_a_list_is_not_also_a_list_that_is_too_short() -> None:
    raw = {**scene(), "layers": [layer(rect(fill="#fff"))]}
    with pytest.raises(ValidationError) as caught:
        load_scene(raw)
    assert {problem.where for problem in rules.problems_of(caught.value)} == {"layers[0].shapes[0].fill"}
    with pytest.raises(ValidationError) as caught:
        load_scene({**scene(), "layers": []})
    assert [problem.where for problem in rules.problems_of(caught.value)] == ["layers"]

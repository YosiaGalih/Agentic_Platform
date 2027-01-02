"""The drawing program: every element of scene data in the place and at the time the data says."""

from __future__ import annotations

import random
from typing import Any

import pytest
from app.media_sandbox.scene.draw import Painter, Picture
from app.media_sandbox.scene.glyphs import DRAWABLE
from app.media_sandbox.scene.lettering import FACES, covered_characters
from app.media_sandbox.scene.model import SceneDocument
from app.media_sandbox.scene.rules import document_problems

from tests.unit.scene.references import REFERENCES, thumbnails
from tests.unit.scene.samples import document, layer, text

RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)
WHITE, BLACK = (255, 255, 255), (0, 0, 0)
COLOURS = {"red": "#FF0000", "green": "#00FF00", "blue": "#0000FF", "white": "#FFFFFF", "black": "#000000"}


def painter(
    *layers: dict[str, Any],
    symbols: dict[str, Any] | None = None,
    simulated: bool = False,
    kind: str = "square",
    **extra: Any,
) -> Painter:
    data = {"background": "white", "layers": list(layers), **extra}
    return Painter(
        document(
            data, data, palette=COLOURS, symbols=symbols or {}, simulated=simulated, format=kind, seconds=4
        )
    )


def draw(*layers: dict[str, Any], t: float = 0, **extra: Any) -> Picture:
    return painter(*layers, **extra).still(0, t)


def box(
    x: float, y: float, w: float = 100, h: float = 100, fill: str = "red", **extra: Any
) -> dict[str, Any]:
    return {"type": "rect", "x": x, "y": y, "w": w, "h": h, "fill": fill, **extra}


def near(found: tuple[int, int, int], wanted: tuple[int, int, int], by: int = 2) -> bool:
    return all(abs(a - b) <= by for a, b in zip(found, wanted, strict=True))


# ---------------------------------------------------------------- the picture
@pytest.mark.parametrize(
    ("kind", "size"), [("vertical", (1080, 1920)), ("landscape", (1920, 1080)), ("square", (1080, 1080))]
)
def test_a_picture_has_the_size_of_its_format(kind: str, size: tuple[int, int]) -> None:
    drawn = painter(layer(box(0, 0)), kind=kind)
    assert drawn.size == size
    assert len(drawn.frame(0)) == size[0] * size[1] * 4
    picture = drawn.still(0, 0)
    assert picture.at(50, 50) == RED
    assert picture.at(size[0] - 1, size[1] - 1) == WHITE


def test_a_frame_is_blue_green_red_and_opaque() -> None:
    first = painter(layer(box(0, 0))).frame(0)[:4]
    assert tuple(first) == (0, 0, 255, 255)


def test_each_shape_draws_where_the_data_puts_it() -> None:
    picture = draw(
        layer(
            box(100, 100, r=20),
            {"type": "ellipse", "x": 400, "y": 150, "rx": 50, "ry": 25, "fill": "green"},
            {"type": "path", "d": "M600 100 h100 v100 h-100 z", "fill": "blue"},
            {
                "type": "wave",
                "x": 800,
                "y": 0,
                "w": 100,
                "h": 200,
                "level": 100,
                "amount": 0,
                "fill": "black",
            },
            {"type": "path", "d": "M100 400 L300 400", "stroke": {"paint": "red", "width": 20}},
        )
    )
    assert picture.at(150, 150) == RED
    assert picture.at(101, 101) == WHITE  # the rounded corner
    assert [picture.at(400, y) for y in (120, 130, 170, 180)] == [WHITE, GREEN, GREEN, WHITE]
    assert [picture.at(x, 150) for x in (598, 602, 698, 702)] == [WHITE, BLUE, BLUE, WHITE]
    assert [picture.at(850, y) for y in (90, 110, 190, 210)] == [WHITE, BLACK, BLACK, WHITE]
    assert [picture.at(200, y) for y in (388, 392, 408, 412)] == [WHITE, RED, RED, WHITE]


def test_gradients_run_between_their_points() -> None:
    linear = {"type": "linear", "from": [100, 0], "to": [300, 0], "stops": [[0, "black"], [1, "white"]]}
    radial = {"type": "radial", "at": [600, 200], "r": 100, "stops": [[0, "red"], [1, "red/0"]]}
    picture = draw(
        layer(
            {"type": "rect", "x": 0, "y": 100, "w": 400, "h": 100, "fill": linear},
            {"type": "rect", "x": 500, "y": 100, "w": 200, "h": 200, "fill": radial},
        )
    )
    shades = [picture.at(x, 150)[0] for x in (50, 200, 350)]
    assert shades[0] == 0
    assert 120 <= shades[1] <= 135
    assert shades[2] == 255
    assert near(picture.at(600, 200), RED)
    assert near(picture.at(502, 102), WHITE)


def test_the_opacity_of_colour_shape_and_layer_multiply() -> None:
    picture = draw(layer(box(0, 0, fill="black/0.5"), box(200, 0, fill="black/0.5", opacity=0.5), opacity=1))
    assert near(picture.at(50, 50), (127, 127, 127))
    assert near(picture.at(250, 50), (191, 191, 191))


def test_a_faded_layer_fades_as_one_picture() -> None:
    picture = draw(layer(box(0, 0, 200, fill="black"), box(100, 0, 200, fill="black"), opacity=0.5))
    assert {picture.at(x, 50) for x in (50, 150, 250)} == {picture.at(50, 50)}
    assert near(picture.at(150, 50), (127, 127, 127))


# ---------------------------------------------------------------- layers
def test_a_layer_moves_turns_and_grows_around_its_pivot() -> None:
    picture = draw(layer(box(0, 0, 100, 20), x=300, y=300, rotate=90, scale=2, pivot=[0, 0]))
    assert picture.at(280, 400) == RED
    assert picture.at(320, 400) == WHITE
    turned = draw(layer(box(100, 100), pivot=[150, 150], rotate=45))
    assert turned.at(150, 82) == RED
    assert turned.at(102, 102) == WHITE


def test_key_frames_replace_the_fixed_value() -> None:
    moving = painter(layer(box(0, 0), x=700, anim={"x": [[0, 0], [1, 500, "linear"]]}))
    assert moving.still(0, 0).at(50, 50) == RED
    assert moving.still(0, 0.5).at(260, 50) == RED
    assert moving.still(0, 0.5).at(50, 50) == WHITE
    assert moving.still(0, 3).at(550, 50) == RED


def test_wiggle_adds_to_the_position() -> None:
    shaken = painter(layer(box(200, 200), wiggle={"x": [100, 1, 0]}))
    assert shaken.still(0, 0.25).at(390, 250) == RED
    assert shaken.still(0, 0.75).at(110, 250) == RED


def test_a_hidden_layer_is_not_drawn() -> None:
    assert draw(layer(box(0, 0), hidden=True)).at(50, 50) == WHITE


def test_a_clip_cuts_shapes_and_child_layers() -> None:
    clip = {"type": "ellipse", "x": 200, "y": 200, "rx": 50, "ry": 50}
    picture = draw(layer(box(100, 100, 100, 200), clip=clip, layers=[layer(box(200, 100, 100, 200, "blue"))]))
    assert picture.at(170, 200) == RED
    assert picture.at(230, 200) == BLUE
    assert picture.at(110, 110) == WHITE
    assert picture.at(290, 290) == WHITE


@pytest.mark.parametrize(
    ("blend", "wanted"),
    [("normal", RED), ("multiply", BLACK), ("screen", (255, 0, 255)), ("add", (255, 0, 255))],
)
def test_a_blend_mixes_with_what_is_behind(blend: str, wanted: tuple[int, int, int]) -> None:
    assert draw(layer(box(0, 0, 300, 300, "blue")), layer(box(0, 0), blend=blend)).at(50, 50) == wanted


def test_follow_moves_a_layer_along_an_outline_and_turns_it() -> None:
    route = {"d": "M100 100 L500 100 L500 500", "at": [[0, 0], [2, 1, "linear"]], "turn": True}
    on_the_way = painter(layer(box(-50, -10, 100, 20), follow=route))
    assert on_the_way.still(0, 0.5).at(300, 100) == RED
    assert on_the_way.still(0, 0.5).at(300, 130) == WHITE
    assert on_the_way.still(0, 1.5).at(500, 340) == RED  # now it lies along the second stretch
    assert on_the_way.still(0, 1.5).at(540, 300) == WHITE


def test_attach_draws_a_layer_in_the_moving_space_of_another() -> None:
    cup = layer(box(0, 0), name="cup", anim={"x": [[0, 0], [1, 500, "linear"]]})
    steam = layer(box(0, 200, fill="blue"), attach="cup", x=20)
    picture = painter(steam, cup).still(0, 1)
    assert picture.at(610, 250) == BLUE
    assert picture.at(510, 250) == WHITE


# ---------------------------------------------------------------- effects
def test_a_shadow_falls_beside_its_layer_and_only_there() -> None:
    shadow = {"dx": 0, "dy": 60, "blur": 8, "color": "black"}
    picture = draw(layer(box(300, 300), shadow=shadow))
    assert picture.at(350, 350) == RED
    assert near(picture.at(350, 440), BLACK, by=6)
    assert picture.at(350, 299 - 40) == WHITE
    assert picture.at(700, 700) == WHITE
    plain = draw(layer(box(300, 300)))
    assert picture.at(310, 310) == plain.at(310, 310)


def test_the_shadow_of_a_turned_layer_still_falls_down() -> None:
    shadow = {"dx": 0, "dy": 60, "blur": 2, "color": "black"}
    picture = draw(layer(box(-50, -50), x=500, y=500, rotate=90, shadow=shadow))
    assert picture.at(500, 590) == BLACK
    assert picture.at(410, 500) == WHITE


@pytest.mark.parametrize("size", [100, 600])
def test_a_blur_softens_edges_and_keeps_the_middle(size: int) -> None:
    for blurred in (
        draw(layer(box(200, 200, size, size, "black"), blur=10)),
        draw(layer(box(200, 200, size, size, "black", blur=10))),
    ):
        middle = 200 + size // 2
        assert near(blurred.at(middle, middle), BLACK, by=6)
        assert 90 <= blurred.at(200, middle)[0] <= 165  # the edge is half there
        assert 1 <= 255 - blurred.at(188, middle)[0] <= 120
        assert blurred.at(120, middle) == WHITE


def test_draw_shows_only_the_first_part_of_an_outline() -> None:
    line = {"type": "path", "d": "M100 100 L500 100", "stroke": {"paint": "red", "width": 20}}
    growing = painter(layer({**line, "draw": [[0, 0], [2, 1, "linear"]]}))
    assert growing.still(0, 0).at(105, 100) == WHITE
    assert growing.still(0, 1).at(250, 100) == RED
    assert growing.still(0, 1).at(350, 100) == WHITE
    assert growing.still(0, 3).at(450, 100) == RED


def test_dashes_leave_gaps() -> None:
    line = {
        "type": "path",
        "d": "M100 100 L900 100",
        "stroke": {"paint": "red", "width": 4, "dash": [50, 50]},
    }
    picture = draw(layer(line))
    assert [picture.at(x, 100) for x in (120, 175, 220, 275)] == [RED, WHITE, RED, WHITE]


def test_a_morph_turns_one_outline_into_another() -> None:
    small, large = "M100 100 h50 v50 h-50 z", "M100 100 h400 v400 h-400 z"
    growing = painter(
        layer({"type": "path", "fill": "red", "morph": [[0, small], [2, large, "linear"]]}),
    )
    assert growing.still(0, 0).at(200, 200) == WHITE
    assert growing.still(0, 1).at(300, 300) == RED
    assert growing.still(0, 1).at(400, 400) == WHITE
    assert growing.still(0, 3).at(450, 450) == RED


# ---------------------------------------------------------------- symbols and copies
def test_a_symbol_is_placed_turned_grown_and_flipped() -> None:
    symbols = {"flag": {"layers": [layer(box(0, 0, 100, 20))]}}
    use = {"type": "symbol", "id": "flag", "x": 400, "y": 400}
    assert draw(layer(use), symbols=symbols).at(490, 410) == RED
    assert draw(layer({**use, "flip": True}), symbols=symbols).at(310, 410) == RED
    assert draw(layer({**use, "rotate": 90}), symbols=symbols).at(390, 490) == RED
    assert draw(layer({**use, "scale": 3}), symbols=symbols).at(690, 450) == RED


def test_a_tint_changes_the_symbol_and_nothing_else() -> None:
    symbols = {
        "outer": {"layers": [layer({"type": "symbol", "id": "inner"}, box(0, 100, fill="red/0.5"))]},
        "inner": {"layers": [layer(box(0, 0))]},
    }
    picture = draw(
        layer({"type": "symbol", "id": "outer", "tint": {"red": "blue"}}, box(300, 0)), symbols=symbols
    )
    assert picture.at(50, 50) == BLUE
    assert near(picture.at(50, 150), (127, 127, 255))
    assert picture.at(350, 50) == RED


def test_a_variant_shows_and_hides_named_layers() -> None:
    face = {
        "layers": [layer(box(0, 0), name="open"), layer(box(200, 0, fill="blue"), name="shut", hidden=True)],
        "variants": {"tired": {"show": ["shut"], "hide": ["open"]}},
    }
    use = {"type": "symbol", "id": "face"}
    plain = draw(layer(use), symbols={"face": face})
    tired = draw(layer({**use, "variant": "tired"}), symbols={"face": face})
    assert (plain.at(50, 50), plain.at(250, 50)) == (RED, WHITE)
    assert (tired.at(50, 50), tired.at(250, 50)) == (WHITE, BLUE)


def test_start_delays_the_movements_inside_a_symbol() -> None:
    symbols = {"runner": {"layers": [layer(box(0, 0), anim={"x": [[0, 0], [1, 500, "linear"]]})]}}
    late = painter(layer({"type": "symbol", "id": "runner", "start": 1}), symbols=symbols)
    assert late.still(0, 1).at(50, 50) == RED
    assert late.still(0, 2).at(550, 50) == RED


def test_a_faded_symbol_fades_as_one_picture() -> None:
    symbols = {
        "pair": {"layers": [layer(box(0, 0, 200, fill="black")), layer(box(100, 0, 200, fill="black"))]}
    }
    picture = draw(layer({"type": "symbol", "id": "pair", "opacity": 0.5}), symbols=symbols)
    assert near(picture.at(150, 50), (127, 127, 127))


def test_copies_stand_in_rows_grids_and_rings() -> None:
    small = {"type": "rect", "x": -10, "y": -10, "w": 20, "h": 20, "fill": "red"}

    def copies(**extra: Any) -> Picture:
        return draw(layer({"type": "repeat", "of": small, "x": 200, "y": 200, **extra}))

    row = copies(layout="row", count=3, step=[100, 10])
    assert [row.at(x, y) for x, y in ((200, 200), (300, 210), (400, 220), (500, 230))] == [RED] * 3 + [WHITE]
    grid = copies(layout="grid", count=5, step=[100, 100], columns=3)
    assert [grid.at(x, y) for x, y in ((400, 200), (200, 300), (300, 300), (400, 300))] == [RED] * 3 + [WHITE]
    ring = copies(layout="ring", count=4, radius=150)
    assert [ring.at(x, y) for x, y in ((200, 50), (350, 200), (200, 350), (50, 200))] == [RED] * 4
    long = {"type": "rect", "x": -2, "y": -40, "w": 4, "h": 40, "fill": "red"}
    turned = draw(
        layer(
            {"type": "repeat", "of": long, "x": 200, "y": 200, "layout": "ring", "count": 4, "radius": 50}
            | {"turn": True}
        )
    )
    assert turned.at(280, 200) == RED  # the copy on the right points outwards
    assert turned.at(200, 120) == RED


def test_scattered_copies_stay_in_their_area_and_in_the_same_place() -> None:
    dot = {"type": "ellipse", "rx": 4, "ry": 4, "fill": "red"}
    pile = {"type": "repeat", "of": dot, "layout": "scatter", "count": 150, "area": [100, 100, 200, 200]}
    first, again = draw(layer(pile)), draw(layer(pile))
    assert first.pixels() == again.pixels()
    assert draw(layer({**pile, "seed": 2})).pixels() != first.pixels()
    red = [(x, y) for x in range(0, 1080, 4) for y in range(0, 1080, 4) if first.at(x, y) == RED]
    assert len(red) > 60
    assert all(95 <= x <= 305 and 95 <= y <= 305 for x, y in red)


@pytest.mark.parametrize("motion", ["drift", "fall", "rise", "burst"])
def test_particles_move_and_stay_the_same_for_the_same_time(motion: str) -> None:
    group = {
        "type": "particles",
        "count": 60,
        "area": [200, 200, 600, 600],
        "motion": motion,
        "size": [10, 20],
        "fill": "red",
        "at": 0.5,
    }
    flying = painter(layer(group))
    assert flying.still(0, 0.4).pixels() == draw(layer(box(0, 0, opacity=0))).pixels()  # not there yet
    early, late = flying.still(0, 1.0).pixels(), flying.still(0, 1.5).pixels()
    assert early != late
    assert flying.still(0, 1.0).pixels() == early


# ---------------------------------------------------------------- text
def test_every_character_of_the_list_is_in_all_fonts_and_nothing_else_is() -> None:
    common = frozenset.intersection(*(covered_characters(name) for name in FACES))
    assert len(FACES) == 7
    assert common >= DRAWABLE
    hidden = {character for character in common - DRAWABLE if character.isprintable()}
    assert all(0x300 <= ord(character) < 0x370 for character in hidden)  # combining marks only


def _black(picture: Picture) -> list[tuple[int, int]]:
    return [(x, y) for x in range(0, 1080, 4) for y in range(0, 1080, 4) if picture.at(x, y)[0] < 128]


def test_text_stands_on_its_baseline_and_keeps_to_its_side() -> None:
    def written(**extra: Any) -> list[tuple[int, int]]:
        return _black(draw(layer(text(text="HHHH", x=540, y=540, size=100, fill="black", **extra))))

    left, centre, right = written(align="left"), written(), written(align="right")
    assert min(x for x, _ in left) >= 536
    assert max(x for x, _ in right) <= 544
    assert abs(min(x for x, _ in centre) + max(x for x, _ in centre) - 1080) <= 12
    assert all(440 <= y <= 540 for _, y in centre)


def test_a_long_text_breaks_into_lines() -> None:
    words = text(
        text="satu dua tiga empat lima", y=300, size=100, fill="black", max_width=500, line_height=1.5
    )
    rows = {y for _, y in _black(draw(layer(words)))}
    assert max(rows) - min(rows) > 280  # three lines
    two = _black(draw(layer(text(text="A\nB", y=300, size=100, fill="black"))))
    assert {y > 312 for _, y in two} == {True, False}


@pytest.mark.parametrize("reveal", ["words", "rise", "letters", "type", "fade", "pop"])
def test_a_text_appears_at_its_time_and_ends_where_a_still_text_stands(reveal: str) -> None:
    shown = painter(layer(text(text="Kopi susu", fill="black", reveal=reveal, at=0.5)))
    assert _black(shown.still(0, 0.4)) == []
    assert _black(shown.still(0, 3.5)) == _black(draw(layer(text(text="Kopi susu", fill="black"))))


def test_the_texts_of_a_moment_come_with_their_place_size_and_state() -> None:
    symbols = {"sign": {"layers": [layer(text(text="Buka", x=0, y=0, size=50, fill="blue"))]}}
    shown = painter(
        layer(text(text="Halo", x=300, y=300, size=60, fill="black", reveal="fade", at=1), opacity=0.5),
        layer({"type": "symbol", "id": "sign", "x": 600, "y": 700, "scale": 2}),
        symbols=symbols,
    )
    early, late = shown.texts(0, 1.1), shown.texts(0, 2.5)
    assert [item.where for item in late] == ["layers[0].shapes[0]", "layers[1].shapes[0]"]
    assert [item.settled for item in early] == [False, True]
    assert [item.settled for item in late] == [True, True]
    hello, sign = late
    assert (hello.size, sign.size) == (60, 100)
    assert (hello.opacity, sign.opacity) == (0.5, 1)
    assert (hello.colour, sign.colour) == (BLACK, BLUE)
    assert hello.box[0] < 300 < hello.box[2]
    assert hello.box[1] < 260
    assert 300 <= hello.box[3] < 330
    assert abs((sign.box[0] + sign.box[2]) / 2 - 600) < 6


# ---------------------------------------------------------------- scenes
def test_the_camera_zooms_into_the_middle_and_the_background_stays() -> None:
    picture = draw(layer(box(490, 490)), camera={"zoom": 2, "x": 50})
    assert picture.at(445, 540) == RED
    assert picture.at(545, 540) == WHITE
    assert picture.at(5, 5) == WHITE


@pytest.mark.parametrize("kind", ["fade", "slide_up", "slide_left", "circle", "wipe"])
def test_each_transition_shows_both_scenes_halfway(kind: str) -> None:
    first = {"background": "red", "layers": [layer(box(0, 0, 1, 1))]}
    second = {**first, "background": "blue", "transition": {"kind": kind, "seconds": 1}}
    drawn = Painter(document(first, second, palette=COLOURS, format="square", seconds=3))
    assert drawn.frame_count == 180
    before, middle, after = (drawn.picture(frame) for frame in (89, 105, 121))
    assert before.at(540, 540) == RED
    assert after.at(540, 540) == BLUE
    seen = {middle.at(x, y) for x in (5, 540, 1075) for y in (5, 540, 1075)}
    if kind == "fade":
        assert len(seen) == 1
        assert near(seen.pop(), (127, 0, 127), by=4)
    else:
        assert seen == {RED, BLUE}


def test_the_same_frame_has_the_same_pixels_twice_and_in_any_order() -> None:
    def fresh() -> Painter:
        return painter(
            layer(box(100, 100), anim={"x": [[0, 0], [3, 400]]}, shadow={"blur": 20, "color": "black"}),
            layer({"type": "particles", "count": 40, "area": [0, 0, 1080, 1080], "fill": "blue"}),
        )

    one, other = fresh(), fresh()
    forwards = [one.frame(index) for index in (0, 31, 62)]
    backwards = [other.frame(index) for index in (62, 31, 0)]
    assert forwards == backwards[::-1]


def test_simulated_pictures_carry_the_mark_and_real_ones_do_not() -> None:
    plain = painter(layer(box(0, 0)))
    marked = painter(layer(box(0, 0)), simulated=True)
    assert plain.frame(0) != marked.frame(0)
    assert plain.still(0, 0).pixels() != marked.still(0, 0).pixels()
    assert plain.texts(0, 0) == marked.texts(0, 0) == []


# ---------------------------------------------------------------- everything together
def _anything(generator: random.Random) -> SceneDocument:
    def number(low: float, high: float) -> float:
        return round(generator.uniform(low, high), 2)

    def moving(low: float, high: float) -> Any:
        if generator.random() < 0.5:
            return number(low, high)
        return [
            [0, number(low, high)],
            [number(0.1, 3), number(low, high), generator.choice(["back", "bounce"])],
        ]

    def paint() -> Any:
        colour = generator.choice([*COLOURS, "#8040C0", "red/0.4"])
        if generator.random() < 0.6:
            return colour
        stops = [[0, colour], [generator.choice([0, 1]), "white/0"]]
        if generator.random() < 0.5:
            return {"type": "linear", "from": [0, 0], "to": [number(0, 50), 0], "stops": stops}
        return {"type": "radial", "at": [0, 0], "r": number(0.01, 300), "stops": stops}

    def shape(level: int) -> dict[str, Any]:
        kind = generator.choice(
            ["rect", "ellipse", "path", "morph", "wave", "text", "particles", "repeat", "symbol"]
        )
        drawn: dict[str, Any] = {
            "fill": paint(),
            "opacity": moving(0, 1),
            "blur": generator.choice([0, 0, 3, 60]),
        }
        if generator.random() < 0.3:
            drawn |= {
                "stroke": {"paint": paint(), "width": number(0.1, 60), "dash": [9, 5]},
                "draw": moving(0, 1),
            }
        x, y = number(-500, 1500), number(-500, 1500)
        match kind:
            case "rect":
                return {
                    "type": kind,
                    "x": x,
                    "y": y,
                    "w": number(0, 900),
                    "h": number(0, 900),
                    "r": 30,
                    **drawn,
                }
            case "ellipse":
                return {"type": kind, "x": x, "y": y, "rx": number(0, 400), "ry": number(0, 400), **drawn}
            case "path":
                return {"type": kind, "d": f"M{x} {y} q 90 -90 200 0 a50 20 30 1 0 90 90 z m 5 5", **drawn}
            case "morph":
                return {"type": "path", "morph": [[0, f"M{x} {y} l9 9"], [2, "M0 0 l900 9"]], **drawn}
            case "wave":
                return {
                    "type": kind,
                    "x": x,
                    "y": y,
                    "w": 300,
                    "h": 300,
                    "level": moving(-9000, 9000),
                    **drawn,
                }
            case "text":
                reveal = generator.choice(["none", "words", "rise", "letters", "type", "fade", "pop"])
                return text(
                    text="Ayo ngopi!\n\nYa?", x=x, y=y, size=number(8, 800), reveal=reveal, fill="black"
                )
            case "particles":
                made = {"fill": paint()} if generator.random() < 0.7 else {"symbol": "bean"}
                motion = generator.choice(["drift", "fall", "rise", "burst"])
                return {
                    "type": kind,
                    "count": 20,
                    "area": [x, y, number(0, 900), 0],
                    "motion": motion,
                    **made,
                }
            case "repeat" if level == 0:
                inner = shape(1)
                while inner["type"] in ("text", "particles", "repeat"):
                    inner = shape(1)
                layout = generator.choice(["row", "grid", "ring", "scatter"])
                return {
                    "type": kind, "of": inner, "count": 6, "layout": layout, "step": [50, 5], "columns": 2,
                    "radius": 90, "area": [0, 0, 300, 0], "jitter": {"x": 9, "rotate": 40, "scale": 1},
                }  # fmt: skip
            case _:
                return {
                    "type": "symbol",
                    "id": "bean",
                    "x": x,
                    "y": y,
                    "scale": moving(-3, 3),
                    "rotate": moving(0, 900),
                }

    def some_layer(level: int) -> dict[str, Any]:
        extra: dict[str, Any] = {"x": number(-300, 300), "scale": number(-2, 2), "rotate": number(-900, 900)}
        if generator.random() < 0.4:
            extra["blur"] = generator.choice([0.1, 5, 120])
        if generator.random() < 0.4:
            extra["shadow"] = {
                "dx": 40,
                "dy": -40,
                "blur": generator.choice([0, 5, 120]),
                "color": "black/0.5",
            }
        if generator.random() < 0.3:
            extra["blend"] = generator.choice(["multiply", "screen", "overlay", "add", "soft_light"])
        if generator.random() < 0.3:
            extra["clip"] = {"type": "rect", "w": number(0, 900), "h": 500}
        if generator.random() < 0.3:
            extra["follow"] = {
                "d": generator.choice(["M0 0", "M0 0 L500 500 M1 1 L2 2"]),
                "at": moving(-1, 2),
            }
        extra["opacity"] = generator.choice([1, 1, 0.5, 0])
        children = [some_layer(level + 1)] if level < 3 and generator.random() < 0.5 else []
        return layer(*[shape(0) for _ in range(generator.randrange(4))], layers=children, **extra)

    bean = {
        "layers": [layer({"type": "ellipse", "rx": 50, "ry": 30, "fill": "black"}, box(0, 0), opacity=0.9)]
    }
    scenes = [
        {
            "background": paint(),
            "layers": [some_layer(0) for _ in range(3)],
            "camera": {"zoom": moving(0, 3)},
            "transition": {"kind": generator.choice(["fade", "circle", "wipe"]), "seconds": 0.6},
        }
        for _ in range(2)
    ]
    return document(*scenes, palette=COLOURS, symbols={"bean": bean}, format="square")


@pytest.mark.parametrize("part", range(4))
def test_every_scene_the_rules_accept_can_be_drawn(part: int) -> None:
    generator = random.Random(f"scene-{part}")
    drawn = 0
    while drawn < 20:
        data = _anything(generator)
        if document_problems(data):
            continue
        drawn += 1
        whole = Painter(data)
        for frame in (0, 95, 170):
            assert len(whole.frame(frame)) == 1080 * 1080 * 4
        whole.texts(0, 1)


def test_a_symbol_the_document_does_not_have_is_an_error() -> None:
    with pytest.raises(ValueError, match="rule"):
        painter(layer({"type": "symbol", "id": "ghost"}))


@pytest.mark.parametrize("name", ["social", "stock"])
def test_reference_scenes_match_their_stored_thumbnails(name: str) -> None:
    """Catches a change in how data is drawn. A new version of the library may differ by a hair, not by more.
    After a change that is meant, look at the pictures and run ``python -m tests.unit.scene.references``."""
    drawn = thumbnails(name)
    stored = (REFERENCES / f"{name}.bgra").read_bytes()
    assert len(drawn) == len(stored)
    assert sum(abs(a - b) for a, b in zip(drawn, stored, strict=True)) / len(drawn) <= 2

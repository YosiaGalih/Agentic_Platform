"""What is checked in the finished pictures: texts that cannot be read, scenes that show or do nothing, and
scenes that take too long to draw."""

from __future__ import annotations

from typing import Any

import pytest
import skia
from app.media_sandbox.scene.draw import Drawn, Painter
from app.media_sandbox.scene.measure import Finding, Measured, measure

from tests.unit.scene.samples import document, layer, rect, scene, text

COLOURS = {"ink": "#111111", "paper": "#FFFFFF", "grey": "#8A8A8A", "sun": "#FFB300"}
MOVING = {"anim": {"rotate": [[0, 0], [4, 90]]}, "pivot": [500, 900]}


def moving_box() -> dict[str, Any]:
    """Keeps a scene from being reported as motionless."""
    return layer(rect(x=450, y=850, w=100, h=100, fill="sun"), **MOVING)


def look(*layers: dict[str, Any], symbols: dict[str, Any] | None = None, **extra: Any) -> Measured:
    data = {"background": extra.pop("background", "paper"), "layers": list(layers)}
    return measure(
        Painter(document(data, data, palette=COLOURS, symbols=symbols or {}, seconds=4, format="vertical")),
        0,
        **extra,
    )


def codes(*layers: dict[str, Any], **extra: Any) -> list[str]:
    return [finding.code for finding in look(*layers, **extra).findings]


def words(**extra: Any) -> dict[str, Any]:
    return text(
        **{"text": "Kopi buka", "x": 540, "y": 600, "size": 80, "fill": "ink", "align": "center", **extra}
    )


def test_a_readable_text_over_a_moving_picture_has_no_findings() -> None:
    measured = look(moving_box(), layer(words()))
    assert measured.findings == ()
    assert [picture.size for picture in measured.pictures] == [(1080, 1920)] * 3
    assert measured.frame_ms >= 0


@pytest.mark.parametrize(
    "place",
    [{"y": 120}, {"y": 1700}, {"x": 230}, {"x": 850}],
)
def test_a_text_outside_the_safe_area_is_found(place: dict[str, Any]) -> None:
    measured = look(moving_box(), layer(words(**place)))
    assert [(item.code, item.where) for item in measured.findings] == [
        ("TEXT_OUTSIDE_SAFE_AREA", "layers[1].shapes[0]")
    ]


def test_a_few_pixels_from_a_slow_camera_are_no_finding() -> None:
    assert codes(moving_box(), layer(words(y=212))) == []


def test_the_letters_count_and_not_the_empty_space_of_the_line() -> None:
    assert (
        codes(moving_box(), layer(words(y=225))) == []
    )  # the font leaves more room above than the letters use


def test_a_text_is_judged_where_it_comes_to_rest() -> None:
    enters = {"anim": {"x": [[0, -900], [1, 0]]}}
    assert codes(moving_box(), layer(words(), **enters)) == []
    leaves = {"anim": {"x": [[0, 0], [1, 300]]}}
    assert codes(moving_box(), layer(words(), **leaves)) == ["TEXT_OUTSIDE_SAFE_AREA"]


def test_a_text_that_waits_outside_the_picture_is_not_judged() -> None:
    waits = {"anim": {"x": [[0, -1200], [2, -1200], [2.4, 0]]}}
    assert codes(moving_box(), layer(words(), **waits)) == []


def test_the_size_counts_as_it_is_drawn() -> None:
    assert codes(moving_box(), layer(words(size=36))) == ["TEXT_TOO_SMALL"]
    assert codes(moving_box(), layer(words(size=40))) == []
    half = {"scale": 0.5, "pivot": [540, 600]}
    assert codes(moving_box(), layer(words(size=70), **half)) == ["TEXT_TOO_SMALL"]
    camera = {"zoom": 1.2}
    data = {"background": "paper", "layers": [moving_box(), layer(words(size=36))], "camera": camera}
    assert measure(Painter(document(data, data, palette=COLOURS, seconds=4)), 0).findings == ()


def test_a_text_that_is_folded_or_shrunk_away_is_not_there_to_be_read() -> None:
    folded = {"anim": {"scale_x": [[0, 0], [2, 0], [2.4, 1]]}, "pivot": [540, 600]}
    assert codes(moving_box(), layer(words(), **folded)) == []
    shrunk = {"anim": {"scale": [[0, 0], [2, 0], [2.4, 1]]}, "pivot": [540, 600]}
    assert codes(moving_box(), layer(words(), **shrunk)) == []


def test_a_text_that_blends_into_the_picture_is_found() -> None:
    assert codes(moving_box(), layer(words(fill="grey"))) == ["TEXT_LOW_CONTRAST"]
    behind = layer(rect(x=0, y=400, w=1080, h=400, fill="ink"))
    assert codes(moving_box(), behind, layer(words(fill="ink"))) == ["TEXT_LOW_CONTRAST"]
    assert codes(moving_box(), behind, layer(words(fill="paper"))) == []


def test_a_small_dark_corner_behind_a_text_is_no_finding() -> None:
    corner = layer(rect(x=330, y=500, w=60, h=60, fill="ink"))
    assert codes(moving_box(), corner, layer(words())) == []


def test_a_text_behind_something_is_found() -> None:
    cover = layer(rect(x=0, y=400, w=1080, h=400, fill="paper"))
    assert codes(moving_box(), layer(words()), cover) == ["TEXT_LOW_CONTRAST"]


def test_each_text_is_reported_once_for_each_problem() -> None:
    found = look(moving_box(), layer(words(y=120, size=30, fill="grey"), words()))
    assert [(item.code, item.where) for item in found.findings] == [
        ("TEXT_OUTSIDE_SAFE_AREA", "layers[1].shapes[0]"),
        ("TEXT_TOO_SMALL", "layers[1].shapes[0]"),
        ("TEXT_LOW_CONTRAST", "layers[1].shapes[0]"),
    ]
    assert all(item.detail for item in found.findings)


def test_a_sign_that_is_part_of_a_symbol_is_not_judged() -> None:
    sign = {
        "layers": [layer(rect(x=-60, y=-20, w=120, h=40, fill="ink"), words(x=0, y=8, size=24, fill="sun"))]
    }
    use = layer({"type": "symbol", "id": "sign", "x": 540, "y": 120})
    assert codes(moving_box(), use, symbols={"sign": sign}) == []


def test_a_scene_that_shows_only_its_background_is_empty() -> None:
    assert codes(layer(rect(x=2000, y=0, w=100, h=100, fill="sun"))) == ["SCENE_EMPTY"]
    assert codes(layer(rect(fill="paper"))) == ["SCENE_EMPTY"]


def test_a_scene_in_which_nothing_moves_is_found() -> None:
    assert codes(layer(rect(fill="sun"))) == ["SCENE_STATIC"]
    barely = {"anim": {"x": [[0, 0], [4, 0.2]]}}
    assert codes(layer(rect(fill="sun"), **barely)) == ["SCENE_STATIC"]
    assert codes(moving_box()) == []


class SlowPainter(Painter):
    """Every shape takes ``seconds`` by its own clock."""

    def __init__(self, seconds: float, *layers: dict[str, Any]) -> None:
        super().__init__(
            document(scene(*layers, background="paper"), palette=COLOURS, seconds=5, format="vertical")
        )
        self.seconds, self.now, self.drawn = seconds, 0.0, 0

    def _drawn(self, canvas: skia.Canvas, shape: Drawn, look: Any) -> None:
        self.now += self.seconds
        self.drawn += 1
        super()._drawn(canvas, shape, look)

    def measured(self) -> Measured:
        return measure(self, 0, clock=lambda: self.now)


def test_a_scene_that_takes_too_long_to_draw_is_found() -> None:
    slow = SlowPainter(0.9, moving_box()).measured()
    assert slow.findings == (Finding("SCENE_TOO_HEAVY", "", "900 ms per picture, at most 800"),)
    assert slow.frame_ms == 900
    assert SlowPainter(0.7, moving_box()).measured().findings == ()


def test_a_picture_that_never_ends_is_left_unfinished() -> None:
    """One such scene would use up the time of all scenes, and nobody would learn which one it was."""
    crowd = {"type": "repeat", "of": rect(x=450, y=850, w=9, h=9, fill="sun"), "count": 200}
    painter = SlowPainter(1.0, layer({**crowd, "layout": "row", "step": [1, 0]}))
    slow = painter.measured()
    assert slow.findings == (Finding("SCENE_TOO_HEAVY", "", "more than 2400 ms per picture, at most 800"),)
    assert painter.drawn == 3
    assert slow.frame_ms == 3000
    assert [picture.size for picture in slow.pictures] == [(1080, 1920)] * 3
    assert painter.still(0, 0).size == (1080, 1920)  # the next picture is drawn to its end
    assert painter.drawn == 203


def test_soft_full_pictures_in_their_hundreds_end_in_seconds() -> None:
    soft = rect(x=0, y=0, w=1080, h=1920, fill="sun/0.1", blur=2)
    crowd = {"type": "repeat", "of": soft, "count": 200, "layout": "row", "step": [2, 2]}
    assert "SCENE_TOO_HEAVY" in codes(*[layer(crowd)] * 5)


@pytest.mark.parametrize("scale", [60, 3000])
def test_a_blur_wider_than_the_picture_needs_no_more_room(scale: int) -> None:
    """The memory of the sandbox is limited: without room for one blur the whole video would fail."""
    measured = look(moving_box(), layer(rect(x=0, y=0, w=100, h=100, fill="grey"), blur=100, scale=scale))
    assert [finding.code for finding in measured.findings] == []

"""The strict reader of SVG path data: a fixed grammar in, absolute commands out."""

from __future__ import annotations

import random

import pytest
from app.media_sandbox.scene.path import MAX_PATH_CHARACTERS, PathError, parse_path


def test_absolute_commands_are_read_as_written() -> None:
    assert parse_path("M10,20 L30 40 C1 2 3 4 5 6 Q7 8 9 10 Z") == (
        ("M", 10.0, 20.0),
        ("L", 30.0, 40.0),
        ("C", 1.0, 2.0, 3.0, 4.0, 5.0, 6.0),
        ("Q", 7.0, 8.0, 9.0, 10.0),
        ("Z",),
    )


def test_relative_commands_smooth_curves_and_packed_arc_flags_become_absolute_commands() -> None:
    assert parse_path("m10 10 5 5h10v-5z l1 1") == (
        ("M", 10.0, 10.0),
        ("L", 15.0, 15.0),
        ("L", 25.0, 15.0),
        ("L", 25.0, 10.0),
        ("Z",),
        ("L", 11.0, 11.0),  # after closing, the pen is back at the start of the outline
    )
    assert parse_path("M0 0C0 10 10 10 10 0S20-10 20 0")[2] == ("C", 10.0, -10.0, 20.0, -10.0, 20.0, 0.0)
    assert parse_path("M0 0S5 5 10 0")[1] == ("C", 0.0, 0.0, 5.0, 5.0, 10.0, 0.0)
    assert parse_path("M0 0Q5 5 10 0T20 0")[2] == ("Q", 15.0, -5.0, 20.0, 0.0)
    assert parse_path("M0 0a5 5 0 0110 0")[1] == ("A", 5.0, 5.0, 0.0, 0.0, 1.0, 10.0, 0.0)
    assert parse_path("M0 0a-5 5 0 1,0 10 0")[1] == ("A", 5.0, 5.0, 0.0, 1.0, 0.0, 10.0, 0.0)
    assert parse_path("M.5.5L-.5-1e1") == (("M", 0.5, 0.5), ("L", -0.5, -10.0))


@pytest.mark.parametrize(
    "data",
    [
        "",
        " ",
        "L1 1",
        "M0",
        "M0 0L",
        "M0 0 L1",
        "M0 0 X1 1",
        "M0 0 5",
        "M0 0 Z 5 5",
        "M0 0 A1 1 0 2 0 5 5",
        "M0 0 A1 1 0 1 5 5",
        "M1e999 0",
        "M20000 0",
        "M9000 0 l2000 0",
        "M0 0;alert(1)",
        "M0 0 L1 1 url(x)",
        "M0 0,,1 1",
        "M0 0 L1 1,",
        "M0x10 0",
        "M0 0 L\u0661 1",
        "Mnan nan",
    ],
)
def test_a_malformed_path_is_refused(data: str) -> None:
    with pytest.raises(PathError):
        parse_path(data)


def test_the_length_limit_is_exact() -> None:
    data = "M0 0" + "L1 1" * 999
    assert len(data) == MAX_PATH_CHARACTERS == 4000
    assert len(parse_path(data)) == 1000
    with pytest.raises(PathError):
        parse_path(data + " ")


def test_random_text_never_raises_anything_but_a_path_error() -> None:
    generator = random.Random(20261229)
    alphabet = "MmLlHhVvCcSsQqTtAaZz0123456789.,-+eE  \n01"
    accepted = 0
    for _ in range(20_000):
        data = "M0 0" + "".join(generator.choice(alphabet) for _ in range(generator.randrange(1, 40)))
        try:
            commands = parse_path(data)
        except PathError:
            continue
        accepted += 1
        assert commands[0][0] == "M"
        assert all(abs(value) <= 10_000 for command in commands for value in command[1:])
    assert accepted > 100

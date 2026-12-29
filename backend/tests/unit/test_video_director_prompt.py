"""The prompt says what the program does: every field, every choice and every limit it names is read from the
code here, so that a change on one side only is noticed."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

import pytest
from app.domains.video.actions import Actions
from app.domains.video.director.base import Call
from app.domains.video.director.requests import system_prompt
from app.media_sandbox.scene import measure, model, path, rules
from app.media_sandbox.scene.model import SceneData, SymbolSet
from app.media_sandbox.scene.rules import symbol_problems

EXAMPLE = re.compile(r'^\{"layers":.*\}$', re.MULTILINE)


def words(value: Any) -> Iterator[str]:
    """The names of all fields and all choices of a schema."""
    if isinstance(value, dict):
        if isinstance(value.get("properties"), dict):
            yield from value["properties"]
        for key in ("enum", "const"):
            if key in value:
                yield from [value[key]] if key == "const" else value[key]
        for item in value.values():
            yield from words(item)
    elif isinstance(value, list):
        for item in value:
            yield from words(item)


def test_the_format_names_every_field_and_every_choice() -> None:
    text = system_prompt(Call.SCENE) + system_prompt(Call.SYMBOLS)
    known = {word for data in (SceneData, SymbolSet) for word in words(data.model_json_schema(by_alias=True))}
    assert {"scale_x", "soft_light", "scatter", "serif-black", "cut", "variants"} <= known
    assert sorted(word for word in known if not re.search(rf'["`]{re.escape(word)}["`]', text)) == []


def test_the_example_can_be_drawn() -> None:
    (example,) = EXAMPLE.findall(system_prompt(Call.SYMBOLS))
    made = SymbolSet.model_validate_json(f'{{"symbols":{{"cup":{example}}}}}')
    names = ("clay", "clay-light", "clay-dark", "ink", "cream", "coffee-dark")
    assert symbol_problems(made.symbols, palette=dict.fromkeys(names, "#102030"), purpose="stock") == []


@pytest.mark.parametrize(
    ("call", "sentence"),
    [
        (Call.PLAN, f"1 to {model.MAX_SCENES} scenes"),
        (Call.PLAN, f"each {model.MIN_SCENE_SECONDS:g} to {model.MAX_SCENE_SECONDS:g} seconds"),
        (Call.PLAN, f"together {model.MIN_VIDEO_SECONDS:g} to {model.MAX_VIDEO_SECONDS:g} seconds"),
        (Call.SCENE, f"at most {model.MAX_KEY_FRAMES}, with t going forward"),
        (Call.SCENE, f'"blur": 0 to {model.MAX_BLUR:g}'),
        (Call.SCENE, f"At most {model.MAX_TEXT_CHARACTERS} characters"),
        (Call.SCENE, f'"count": 1 to {model.MAX_GROUP_PARTICLES}'),
        (Call.SCENE, f'"count": 2 to {model.MAX_REPEATS}'),
        (Call.SCENE, f"{model.MIN_TRANSITION_SECONDS} to {model.MAX_TRANSITION_SECONDS}"),
        (Call.SCENE, f"At most {path.MAX_PATH_CHARACTERS:,} characters per path"),
        (Call.SCENE, f"nest at most {rules.MAX_LAYER_LEVELS} levels"),
        (Call.SCENE, f"at most {rules.MAX_SYMBOL_LEVELS} levels deep"),
        (Call.SCENE, f"{rules.MAX_TEXTS} texts per scene"),
        (Call.SCENE, f"{rules.MAX_SHAPES} shapes and {rules.MAX_PARTICLES} particles"),
        (Call.SCENE, f"{rules.MAX_DRAWN:,} shapes per picture"),
        (Call.SCENE, "x from 90 to 990 and y from 160 to 1640"),
        (Call.REVISE, f"1 to {model.MAX_SCENES} scenes of"),
    ],
)
def test_the_prompt_names_the_limits_of_the_program(call: Call, sentence: str) -> None:
    assert sentence in " ".join(system_prompt(call).split())


def test_limits_that_leave_room_stay_below_those_of_the_program() -> None:
    scene, symbols = (" ".join(system_prompt(call).split()) for call in (Call.SCENE, Call.SYMBOLS))
    assert "Limits: 24,000 characters" in scene
    assert rules.MAX_SCENE_BYTES > 24_000
    assert "at most 45,000 characters" in symbols
    assert rules.MAX_SYMBOLS_BYTES > 45_000
    assert "At least 44 pixels high" in scene
    assert measure.MIN_TEXT_SIZE < 44


def test_every_action_is_explained() -> None:
    text = system_prompt(Call.REVISE)
    known = {name for name in words(Actions.model_json_schema(by_alias=True)) if name.isupper()}
    assert len(known) == 7
    assert [name for name in known if f'"action":"{name}"' not in text] == []

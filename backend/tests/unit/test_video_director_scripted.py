"""The free simulator: it answers every call without a model, the same way every time, with data that passes
every rule and every look at the pictures."""

from __future__ import annotations

import itertools
from typing import Any, get_args

import pytest
from app.core.config import ConfigurationError, WorkerSettings
from app.domains.agents.pricing import SCRIPTED_DIRECTOR_MODEL_ID, TokenUsage
from app.domains.video.content import NO_SYMBOLS, VersionContent, document
from app.domains.video.director import answers, requests
from app.domains.video.director.base import Director
from app.domains.video.director.claude import ClaudeDirector
from app.domains.video.director.factory import build_director, engine_for
from app.domains.video.director.requests import Ask, Brief, SceneTask
from app.domains.video.director.scripted import ScriptedDirector
from app.domains.video.drawings import next_batch
from app.media_sandbox.scene.draw import Painter
from app.media_sandbox.scene.measure import measure
from app.media_sandbox.scene.model import Format, Purpose
from app.media_sandbox.scene.rules import document_problems

ASK = Ask(model=SCRIPTED_DIRECTOR_MODEL_ID, effort="medium", timeout_seconds=60)
SCRIPT = (
    "Pagi hari di kedai kopi. Barista menuang susu ke gelas! Es kopi susu siap diminum. "
    "Datang ke Kopi Buka Tutup, buka jam 07.00."
)
KINDS = [
    (kind, purpose)
    for kind, purpose in itertools.product(get_args(Format), get_args(Purpose))
    if (kind, purpose) != ("square", "stock")
]


async def make(brief: Brief, director: Director | None = None) -> VersionContent:
    director = director or ScriptedDirector()
    plan = answers.plan(await director.ask(requests.plan(ASK, brief)), seconds=brief.seconds)
    batch = next_batch(plan, None)
    symbols = answers.symbols(
        await director.ask(requests.symbols(ASK, brief, plan, batch)),
        VersionContent(plan, NO_SYMBOLS, ()),
        batch,
        purpose=brief.purpose,
    )
    content = VersionContent(plan, symbols, ())
    scenes = [
        answers.scene(
            await director.ask(requests.scene(ASK, brief, content, SceneTask(number=number))),
            content,
            purpose=brief.purpose,
        )
        for number in range(1, len(plan.scenes) + 1)
    ]
    return VersionContent(plan, symbols, tuple(scenes))


async def revise(
    brief: Brief, base: VersionContent, instruction: str, number: int | None = None
) -> list[str]:
    reply = await ScriptedDirector().ask(requests.revise(ASK, brief, base, instruction, number=number))
    revision = answers.revision(reply, base, purpose=brief.purpose)
    return [f"{item.action.value}:{item.source}" for item in revision.scenes] + list(revision.redraw)


@pytest.mark.parametrize(("kind", "purpose"), KINDS)
async def test_the_scripted_director_splits_sentences_and_passes_every_rule(
    kind: Format, purpose: Purpose
) -> None:
    content = await make(Brief(script=SCRIPT, purpose=purpose, format=kind, seconds=None))
    assert content.plan.title.startswith("Simulasi: Pagi hari")
    assert [scene.description.split(" ")[0] for scene in content.plan.scenes] == [
        "Pagi",
        "Barista",
        "Es",
        "Datang",
    ]
    whole = document(content, format=kind, purpose=purpose, simulated=True)
    assert document_problems(whole) == []
    painter = Painter(whole)
    for index in range(len(content.scenes)):
        assert measure(painter, index, clock=lambda: 0.0).findings == ()
    has_text = any('"type":"text"' in scene for scene in content.scenes)
    assert has_text is (purpose == "social")


@pytest.mark.parametrize("seconds", [None, 5, 12, 23, 60])
@pytest.mark.parametrize(
    "script", ["Hanya satu kalimat pendek", SCRIPT, "Kalimat ke sekian di sini. " * 40, "🎬 " * 10]
)
async def test_any_script_becomes_a_plan_of_the_length_that_was_asked(
    script: str, seconds: int | None
) -> None:
    content = await make(Brief(script=script, purpose="social", format="vertical", seconds=seconds))
    if seconds is not None:
        assert abs(content.plan.seconds - seconds) <= 0.5
    if script.count(".") > 12:
        assert content.plan.omitted is not None


async def test_the_simulator_always_answers_the_same_and_costs_nothing() -> None:
    brief = Brief(script=SCRIPT, purpose="social", format="square", seconds=20)
    assert await make(brief) == await make(brief)
    reply = await ScriptedDirector().ask(requests.plan(ASK, brief))
    assert (reply.usage, reply.model_id, reply.stop_reason) == (
        TokenUsage(),
        SCRIPTED_DIRECTOR_MODEL_ID,
        "end_turn",
    )


async def test_the_review_of_the_simulator_finds_nothing() -> None:
    brief = Brief(script=SCRIPT, purpose="social", format="vertical", seconds=None)
    content = await make(brief)
    reply = await ScriptedDirector().ask(requests.review(ASK, brief, content.plan, (1, 2), b"jpeg"))
    assert answers.notes(reply, (1, 2)) == ()


@pytest.mark.parametrize(
    ("instruction", "number", "expected"),
    [
        ("Hapus adegan 2", None, ["TETAP:1", "TETAP:3", "TETAP:4"]),
        (
            "Tolong tambahkan adegan di akhir tentang promo",
            None,
            ["TETAP:1", "TETAP:2", "TETAP:3", "TETAP:4", "TAMBAH:None"],
        ),
        ("Pindahkan adegan 1 ke setelah adegan 3", None, ["TETAP:2", "TETAP:3", "TETAP:1", "TETAP:4"]),
        ("Adegan 2 jadi 7 detik", None, ["TETAP:1", "TETAP:2", "TETAP:3", "TETAP:4"]),
        ("Ganti warna hijau", None, ["TETAP:1", "TETAP:2", "TETAP:3", "TETAP:4"]),
        ("Gambar ulang gelasnya lebih bulat", None, ["TETAP:1", "TETAP:2", "TETAP:3", "TETAP:4", "cup"]),
        ("Buat lebih ceria", 3, ["TETAP:1", "TETAP:2", "UBAH:3", "TETAP:4"]),
        ("Adegan 4 lebih cepat", None, ["TETAP:1", "TETAP:2", "TETAP:3", "UBAH:4"]),
        ("Lebih ceria", None, ["UBAH:1", "TETAP:2", "TETAP:3", "TETAP:4"]),
    ],
)
async def test_plain_requests_become_actions(
    instruction: str, number: int | None, expected: list[str]
) -> None:
    brief = Brief(script=SCRIPT, purpose="social", format="vertical", seconds=None)
    base = await make(brief)
    assert await revise(brief, base, instruction, number) == expected


async def test_a_changed_scene_says_what_was_asked_for() -> None:
    brief = Brief(script=SCRIPT, purpose="social", format="vertical", seconds=None)
    base = await make(brief)
    task = SceneTask(number=2, current=base.scenes[1], change="Langsung segar!")
    made = answers.scene(
        await ScriptedDirector().ask(requests.scene(ASK, brief, base, task)), base, purpose="social"
    )
    assert "Langsung segar!" in made
    assert made != base.scenes[1]


async def test_a_symbol_drawn_again_looks_different_and_still_fits() -> None:
    brief = Brief(script=SCRIPT, purpose="social", format="vertical", seconds=None)
    base = await make(brief)
    cup = base.plan.symbols[0]
    changed = base.plan.model_copy(update={"symbols": (cup.model_copy(update={"change": "lebih bulat"}),)})
    batch = next_batch(changed, base.symbols)
    request = requests.symbols(ASK, brief, changed, batch, drawn=base.symbols)
    again = answers.symbols(await ScriptedDirector().ask(request), base, batch, purpose="social")
    assert again != base.symbols


def settings(**extra: Any) -> WorkerSettings:
    return WorkerSettings(
        app_env="test",
        database_url="postgresql://w:x@localhost/kbt",
        audit_hmac_keys=f"k1:{'a' * 64}",
        **extra,
    )


async def test_the_provider_setting_chooses_the_director() -> None:
    simulated = build_director(settings())
    assert isinstance(simulated, ScriptedDirector)
    assert engine_for(simulated.name, settings()) == Ask(SCRIPTED_DIRECTOR_MODEL_ID, "medium", 1200)
    real = settings(
        agent_provider="anthropic", anthropic_api_key="sk-ant-test", video_model="claude-sonnet-5-5"
    )
    director = build_director(real)
    assert isinstance(director, ClaudeDirector)
    assert engine_for(director.name, real).model == "claude-sonnet-5-5"
    await director.aclose()
    with pytest.raises(ConfigurationError):
        build_director(settings(agent_provider="anthropic"))

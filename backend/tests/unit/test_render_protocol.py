"""The render and QA steps of the spool protocol (docs/phase-2/DESIGN.md sections 6.3, 7 and 8): the sandbox
checks the rules of the storyboard again on the numbers it receives, and refuses overlay text it would not
draw as it is."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from app.media_sandbox.protocol import (
    JobEnvelope,
    QaStep,
    QaThresholds,
    RenderInput,
    RenderScene,
    RenderStep,
    RenderText,
    StepResult,
    music_played_ms,
    timeline_ms,
)
from pydantic import ValidationError

from tests.support.render_steps import clip, crossfade, photo, qa, render, render_step, scene, song

JOB_ID = uuid.UUID("0d9b1f43-8f6e-4a43-9d38-6a3bb2a6c002")


def probe(source: str = "render.mp4", kind: str = "VIDEO") -> dict[str, Any]:
    return {"op": "probe", "input": source, "demuxer": "mov", "expected_kind": kind}


def decode(source: str = "render.mp4", kind: str = "VIDEO") -> dict[str, Any]:
    return {"op": "decode", "input": source, "demuxer": "mov", "kind": kind, "timeout_s": 120}


def parse(*steps: dict[str, Any]) -> JobEnvelope:
    document = {"version": 1, "job_id": str(JOB_ID), "steps": list(steps), "limits": {}}
    return JobEnvelope.model_validate_json(json.dumps(document))


def test_a_render_job_is_accepted() -> None:
    step = parse(render()).steps[0]
    assert isinstance(step, RenderStep)
    assert [s.input for s in step.scenes] == ["clip.mp4", "photo.png"]
    assert timeline_ms(step.scenes) == 3500  # 2000 + 2000 - the 500 ms they share


def test_a_render_with_music_is_accepted() -> None:
    step = render_step(
        render(
            inputs=[clip(), photo(), song()],
            music={"input": "song.mp3", "volume_pct": 30, "fade_in_ms": 1000, "fade_out_ms": 2000},
        )
    )
    assert step.music is not None
    assert music_played_ms(60_000, timeline_ms(step.scenes)) == 3500


def test_the_music_played_is_the_timeline_or_the_whole_track_in_hundredths() -> None:
    assert music_played_ms(60_000, 3500) == 3500
    assert music_played_ms(2_047, 3500) == 2_040
    assert music_played_ms(2_000, 2_000) == 2_000


def test_a_render_is_a_job_of_its_own() -> None:
    with pytest.raises(ValidationError, match="job of its own"):
        parse(render(), render())
    with pytest.raises(ValidationError, match="job of its own"):
        parse(probe("clip.mp4"), render())


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"inputs": [clip(), clip()], "scenes": [scene()]}, "listed twice"),
        ({"inputs": [clip(), photo(), song()]}, "every input"),
        ({"scenes": [scene(), crossfade("missing.png")]}, "needs a video or image input"),
        (
            {"inputs": [clip(), photo(), song()], "scenes": [scene(), crossfade("song.mp3")]},
            "needs a video or image input",
        ),
        ({"scenes": [scene(), crossfade("photo.png", start_ms=500)]}, "image from its start"),
        ({"scenes": [scene(start_ms=9000), crossfade("photo.png")]}, "past the end"),
        (
            {"scenes": [scene(), crossfade("photo.png", length_ms=1000), crossfade("clip.mp4")]},
            "not longer than its crossfades",
        ),
        ({"scenes": [scene(length_ms=500), crossfade("photo.png")]}, "not longer than its crossfades"),
        ({"scenes": [crossfade("clip.mp4"), scene("photo.png")]}, "first scene"),
        (
            {
                "inputs": [clip(duration_ms=900_000), photo()],
                "scenes": [scene(length_ms=100_000), scene("photo.png", length_ms=100_000)],
            },
            "more than 180000 ms",
        ),
        (
            {
                "inputs": [clip(), photo(), song(duration_ms=3000)],
                "music": {"input": "song.mp3", "volume_pct": 30, "fade_in_ms": 2000, "fade_out_ms": 1500},
            },
            "fades do not fit",
        ),
        (
            {
                "inputs": [clip(), photo()],
                "music": {"input": "clip.mp4", "volume_pct": 30, "fade_in_ms": 0, "fade_out_ms": 0},
            },
            "needs an audio input",
        ),
    ],
)
def test_timelines_that_break_the_storyboard_rules_are_refused(
    overrides: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        render_step(render(**overrides))


@pytest.mark.parametrize(
    "changes",
    [
        {"transition_ms": 300},  # a cut has no transition
        {"transition": "CROSSFADE", "transition_ms": 100},  # shorter than 250 ms
        {"transition": "CROSSFADE", "transition_ms": 2500},  # longer than 2 s
        {"length_ms": 400},
        {"length_ms": 180_001},
        {"audio_volume_pct": 101},
        {"audio_volume_pct": -1},
        {"start_ms": -1},
        {"fit": "STRETCH"},
        {"length_ms": 2000.5},
        {"length_ms": "2000"},  # strict: numbers are numbers
        {"expression": "between(t,1,2)"},  # extra fields are refused
    ],
)
def test_scene_values_are_bounded(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RenderScene.model_validate(scene(**changes))


@pytest.mark.parametrize(
    "overrides",
    [
        {"profile": "uhd_2160p"},
        {"timeout_s": 59},
        {"timeout_s": 7201},
        {"scenes": [scene() for _ in range(31)], "inputs": [clip()]},
        {"inputs": [], "scenes": [scene()]},
        {"scenes": []},
    ],
)
def test_render_step_values_are_bounded(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        render_step(render(**overrides))


@pytest.mark.parametrize(
    ("description", "message"),
    [
        (clip(display_width=None), "display size"),
        (clip(duration_ms=None), "decoded duration"),
        (photo(has_audio=True), "has no audio"),
        (song(has_audio=False), "has audio"),
        (clip(demuxer="png_pipe"), "does not read VIDEO"),
        (photo(display_width=8193), "less than or equal"),
        (clip(duration_ms=900_001), "less than or equal"),
        (clip(name="../clip.mp4"), "should match pattern"),
    ],
)
def test_inputs_are_described_for_their_kind(description: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        RenderInput.model_validate(description)


def test_a_clip_without_sound_and_audio_without_pictures_are_inputs() -> None:
    assert RenderInput.model_validate(clip(has_audio=False)).has_audio is False
    assert RenderInput.model_validate(song()).display_width is None


@pytest.mark.parametrize(
    "content",
    [
        "Halo: it's [test] %{pts} ; \\ end",
        "Kopi Buka Tutup\nmulai 08.00",
        "%{localtime} %{eif:1:d} %{e:t} ${HOME} `id` $(id)",
        "Ünïcödé, 咖啡, кофе, قهوة",
        "Teh " + chr(0x1F375),  # an emoji
        chr(0x1F469) + chr(0x200D) + chr(0x1F4BB),  # a joined emoji sequence keeps its joiner
        "x" * 120,
    ],
)
def test_overlay_text_is_accepted_as_written(content: str) -> None:
    text = RenderText.model_validate({"content": content, "position": "BOTTOM", "size": "M"})
    assert text.content == content


@pytest.mark.parametrize(
    "content",
    [
        "",
        "   ",
        "x" * 121,
        "one\ntwo\nthree",  # two lines at most
        "tab\there",
        "carriage\rreturn",
        "nul" + chr(0),
        "bell" + chr(7),
        "override " + chr(0x202E) + "txet",  # bidi override
        "isolate " + chr(0x2066) + "x" + chr(0x2069),
        "zero" + chr(0x200B) + "width",
        "line" + chr(0x2028) + "separator",
        "paragraph" + chr(0x2029),
        "soft" + chr(0x00AD) + "hyphen",
        "tag" + chr(0xE0041),
        "bom" + chr(0xFEFF),
    ],
)
def test_overlay_text_with_hidden_or_control_characters_is_refused(content: str) -> None:
    with pytest.raises(ValidationError):
        RenderText.model_validate({"content": content, "position": "TOP", "size": "S"})


def test_a_qa_job_reads_the_render_after_a_probe_and_a_decode() -> None:
    job = parse(probe(), decode(), qa(still_ms=1500))
    step = job.steps[2]
    assert isinstance(step, QaStep)
    assert step.thresholds == QaThresholds()  # section 8 defaults
    assert (step.thresholds.black_max_pct, step.thresholds.freeze_max_pct) == (50, 50)
    assert (step.thresholds.loudness_min_lufs, step.thresholds.loudness_max_lufs) == (-23, -9)
    assert step.thresholds.duration_tolerance_ms == 100


@pytest.mark.parametrize(
    "steps",
    [
        [qa()],
        [probe(), qa()],
        [decode(), qa()],
        [probe(), decode("other.mp4"), qa()],
        [probe(kind="IMAGE"), decode(kind="IMAGE"), qa()],
        [probe(), decode(), qa(demuxer="mp3")],
    ],
)
def test_qa_needs_an_earlier_probe_and_decode_of_its_video(steps: list[dict[str, Any]]) -> None:
    with pytest.raises(ValidationError):
        parse(*steps)


@pytest.mark.parametrize(
    "overrides",
    [
        {"still_ms": 3501},  # longer than the video
        {"expected_duration_ms": 499},
        {"expected_duration_ms": 180_001},
        {"thresholds": {"loudness_min_lufs": -9, "loudness_max_lufs": -23}},
        {"thresholds": {"black_max_pct": 101}},
        {"thresholds": {"duration_tolerance_ms": 1001}},
        {"profile": "cinema"},
    ],
)
def test_qa_values_are_bounded(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        QaStep.model_validate(qa(**overrides))


def test_results_of_render_and_qa_steps() -> None:
    for op in ("render", "qa"):
        result = StepResult.model_validate({"op": op, "ok": True, "code": "OK"})
        assert result.op == op
    with pytest.raises(ValidationError):
        StepResult.model_validate({"op": "publish", "ok": True, "code": "OK"})

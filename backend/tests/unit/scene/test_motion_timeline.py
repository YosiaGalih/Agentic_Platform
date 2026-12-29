"""Key frames over time, and the order of the scenes in frames."""

from __future__ import annotations

import pytest
from app.media_sandbox.scene.model import KeyFrame
from app.media_sandbox.scene.motion import EASES, ease, value_at
from app.media_sandbox.scene.timeline import Shown, at, still_times, timeline

from tests.unit.scene.samples import document, scene


@pytest.mark.parametrize("name", sorted(EASES))
def test_the_ease_curves_start_at_zero_and_end_at_one(name: str) -> None:
    assert ease(name, 0.0) == pytest.approx(0, abs=1e-9)
    assert ease(name, 1.0) == pytest.approx(1, abs=1e-9)
    assert ease(name, -3) == ease(name, 0)
    assert ease(name, 9) == ease(name, 1)


def test_a_value_holds_before_the_first_and_after_the_last_key_and_eases_between() -> None:
    track = (KeyFrame(1, 10), KeyFrame(2, 20, "linear"), KeyFrame(3, 40, "hold"), KeyFrame(3, 50, "linear"))
    assert value_at(7.5, 99) == 7.5
    assert [value_at(track, t) for t in (0, 1, 1.5, 2, 2.9, 3, 9)] == [10, 10, 15, 20, 20, 50, 50]
    assert value_at((KeyFrame(0, 0), KeyFrame(1, 1, "back")), 0.8) > 1


def test_the_video_lasts_exactly_as_long_as_its_scenes() -> None:
    fade = {"kind": "fade", "seconds": 0.5}
    plan = timeline(document(scene(transition=fade), scene(transition=fade), scene(), seconds=2.5).scenes)
    assert plan.frame_count == 225
    assert plan.seconds == 7.5
    assert [(entry.start, entry.frames, entry.kind, entry.overlap) for entry in plan.entries] == [
        (0, 75, "cut", 0),  # nothing comes before the first scene
        (75, 75, "fade", 15),
        (150, 75, "cut", 0),
    ]


def test_uneven_lengths_do_not_drift() -> None:
    plan = timeline(document(*[scene()] * 7, seconds=2.35).scenes)
    assert plan.frame_count == round(7 * 2.35 * 30)
    assert plan.entries[-1].start + plan.entries[-1].frames == plan.frame_count


def test_a_transition_shows_the_scene_before_running_on_under_the_new_one() -> None:
    plan = timeline(document(scene(), scene(transition={"kind": "wipe", "seconds": 1}), seconds=3).scenes)
    assert at(plan, 89) == (Shown(0, 89 / 30, "cut", 1.0),)
    first, second = at(plan, 105)
    assert (first.scene, first.t, first.progress) == (0, 3.5, 1.0)
    assert (second.scene, second.kind, second.t) == (1, "wipe", 0.5)
    assert 0.4 < second.progress < 0.6
    assert len(at(plan, 120)) == 1
    assert at(plan, plan.frame_count - 1)[0].scene == 1


def test_a_scene_shorter_than_its_transition_still_ends() -> None:
    plan = timeline(document(*[scene(transition={"kind": "fade", "seconds": 1.2})] * 3, seconds=2).scenes)
    assert all(entry.overlap < entry.frames for entry in plan.entries)


def test_stills_come_after_the_transition_and_before_the_end() -> None:
    entry = timeline(
        document(scene(), scene(transition={"kind": "fade", "seconds": 1}), seconds=4).scenes
    ).entries[1]
    times = still_times(entry)
    assert len(times) == 3
    assert times == tuple(sorted(times))
    assert times[0] > 1
    assert times[-1] < 4

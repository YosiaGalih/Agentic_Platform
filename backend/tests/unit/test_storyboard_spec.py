"""Storyboards without a database (docs/phase-2/DESIGN.md section 7): the shape every writer's input must
have, the canonical hash, and the fit with a project's catalog. Model output (Task 10) goes through the
same checks, so each rule is tested from the outside: the error code and the field it names."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any

import pytest
from app.domains.creative.catalog import CatalogEntry
from app.domains.creative.storyboard import (
    StoryboardInvalid,
    StoryboardSpec,
    spec_document,
    storyboard_hash,
    validate_storyboard,
)
from app.domains.media.limits import MediaLimits
from pydantic import ValidationError

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)
ZERO_WIDTH_SPACE = "\u200b"
PROJECT = uuid.UUID("00000000-0000-4000-8000-0000000000aa")
CLIP = uuid.UUID("00000000-0000-4000-8000-000000000001")
OTHER_CLIP = uuid.UUID("00000000-0000-4000-8000-000000000002")
PHOTO = uuid.UUID("00000000-0000-4000-8000-000000000003")
SONG = uuid.UUID("00000000-0000-4000-8000-000000000004")
RENDERED = uuid.UUID("00000000-0000-4000-8000-000000000005")
LIMITS = MediaLimits()


def video(version: uuid.UUID = CLIP, **fields: Any) -> dict[str, Any]:
    scene: dict[str, Any] = {
        "asset_version_id": str(version),
        "kind": "VIDEO",
        "fit": "FILL",
        "keep_audio": True,
        "audio_volume": 0.8,
        "transition": "CUT",
        "transition_s": 0.5,
    }
    scene.update(fields)
    return scene


def image(version: uuid.UUID = PHOTO, duration_s: Any = 3, **fields: Any) -> dict[str, Any]:
    scene = video(version, kind="IMAGE", duration_s=duration_s, keep_audio=False, fit="FIT")
    scene.update(fields)
    return scene


def body(*scenes: dict[str, Any], **fields: Any) -> dict[str, Any]:
    document: dict[str, Any] = {"profile": "vertical_1080p", "scenes": list(scenes) or [video()]}
    document.update(fields)
    return document


def music(version: uuid.UUID = SONG, **fields: Any) -> dict[str, Any]:
    track: dict[str, Any] = {"asset_version_id": str(version), "volume": 0.3, "fade_in_s": 1, "fade_out_s": 2}
    track.update(fields)
    return track


def errors_of(document: Any) -> list[tuple[str, str]]:
    with pytest.raises(ValidationError) as caught:
        StoryboardSpec.model_validate(document)
    return [(".".join(str(part) for part in error["loc"]), error["type"]) for error in caught.value.errors()]


# ---------------------------------------------------------------------- shape
def test_a_storyboard_is_read_into_hundredths_and_cleaned_text() -> None:
    spec = StoryboardSpec.model_validate(
        body(
            video(
                in_s=1, out_s=4.005, text={"content": "  Kopi\r\nbaru  ", "position": "BOTTOM", "size": "L"}
            ),
            image(duration_s=2.994, transition="CROSSFADE", transition_s=1.125),
            music=music(),
        )
    )

    first, second = spec.scenes
    assert (first.in_s, first.out_s, first.audio_volume) == (
        Decimal("1.00"),
        Decimal("4.01"),
        Decimal("0.80"),
    )
    assert first.text is not None
    assert first.text.content == "Kopi\nbaru"
    assert (second.duration_s, second.transition_s) == (Decimal("2.99"), Decimal("1.13"))
    assert spec.music is not None
    assert spec.music.fade_out_s == Decimal("2.00")
    assert spec_document(spec)["scenes"][0]["out_s"] == 4.01  # stored and returned as JSON numbers


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        (body(unknown=1), ("unknown", "extra_forbidden")),
        (body(video(speed=2)), ("scenes.0.speed", "extra_forbidden")),
        (body(music=music(loop=True)), ("music.loop", "extra_forbidden")),
        (body(*[video()] * 31), ("scenes", "too_long")),
        ({"profile": "vertical_1080p", "scenes": []}, ("scenes", "too_short")),
        (body(profile="4k_2160p"), ("profile", "enum")),
        (body(video(kind="AUDIO")), ("scenes.0.kind", "literal_error")),
        (body(video(asset_version_id="klip-1")), ("scenes.0.asset_version_id", "uuid_parsing")),
        (body(video(in_s=4, out_s=4)), ("scenes.0", "out_not_after_in")),
        (body(video(in_s=5, out_s=4)), ("scenes.0", "out_not_after_in")),
        (body(video(out_s=0)), ("scenes.0", "out_not_after_in")),
        (body(video(duration_s=3)), ("scenes.0", "duration_not_allowed")),
        (body(image(duration_s=None)), ("scenes.0", "duration_required")),
        (body(image(in_s=0)), ("scenes.0", "trim_not_allowed")),
        (body(video(transition="CROSSFADE")), ("scenes", "first_scene_crossfade")),
        (body(image(duration_s=60.01)), ("scenes.0.duration_s", "less_than_equal")),
        (body(image(duration_s=0.49)), ("scenes.0.duration_s", "greater_than_equal")),
        (body(video(transition_s=0.2)), ("scenes.0.transition_s", "greater_than_equal")),
        (body(video(transition_s=2.01)), ("scenes.0.transition_s", "less_than_equal")),
        (body(video(audio_volume=1.01)), ("scenes.0.audio_volume", "less_than_equal")),
        (body(video(in_s=-0.01)), ("scenes.0.in_s", "greater_than_equal")),
        (body(video(out_s=600.01)), ("scenes.0.out_s", "less_than_equal")),
        (body(video(out_s=1e308)), ("scenes.0.out_s", "less_than_equal")),
        (body(video(out_s=10**40)), ("scenes.0.out_s", "less_than_equal")),
        (body(video(audio_volume=float("nan"))), ("scenes.0.audio_volume", "finite_number")),
        (body(video(audio_volume=float("inf"))), ("scenes.0.audio_volume", "finite_number")),
        (body(video(audio_volume=True)), ("scenes.0.audio_volume", "decimal_type")),
        (body(video(audio_volume="0.5")), ("scenes.0.audio_volume", "decimal_type")),
        (body(video(keep_audio="true")), ("scenes.0.keep_audio", "bool_type")),
        (body(video(keep_audio=1)), ("scenes.0.keep_audio", "bool_type")),
        (body(music=music(fade_in_s=5.01)), ("music.fade_in_s", "less_than_equal")),
    ],
)
def test_a_storyboard_of_the_wrong_shape_is_refused(
    document: dict[str, Any], expected: tuple[str, str]
) -> None:
    assert expected in errors_of(document)


@pytest.mark.parametrize(
    ("content", "code"),
    [
        ("Satu\nDua\nTiga", "too_many_lines"),
        ("x" * 121, "too_long"),
        ("   ", "too_short"),
        (f"Diskon{BIDI}05", "bidi_control_characters"),
        (f"Kopi{ZERO_WIDTH_SPACE}baru", "invisible_characters"),
        ("Kopi\tbaru", "control_characters"),
        ("Kopi\rbaru", "control_characters"),
        ("Kopi\u2028baru", "control_characters"),  # LINE SEPARATOR
    ],
)
def test_overlay_text_is_short_visible_text(content: str, code: str) -> None:
    text = {"content": content, "position": "TOP", "size": "M"}

    assert errors_of(body(video(text=text))) == [("scenes.0.text.content", code)]


def test_overlay_text_keeps_two_lines_joiners_and_metacharacters() -> None:
    content = "Halo: it's [test] %{pts} ; \\ end\nKopi \U0001f468\u200d\U0001f373"  # joiner keeps the emoji
    spec = StoryboardSpec.model_validate(
        body(video(text={"content": content, "position": "TOP", "size": "S"}))
    )

    assert spec.scenes[0].text is not None
    assert spec.scenes[0].text.content == content


def test_numbers_and_booleans_from_json_are_as_strict_as_from_python() -> None:
    def json_errors(document: dict[str, Any]) -> list[str]:
        with pytest.raises(ValidationError) as caught:
            StoryboardSpec.model_validate_json(json.dumps(document))
        return [error["type"] for error in caught.value.errors()]

    assert json_errors(body(video(audio_volume="0.5"))) == ["decimal_type"]
    assert json_errors(body(video(audio_volume=True))) == ["decimal_type"]
    assert json_errors(body(video(keep_audio="true"))) == ["bool_type"]
    assert StoryboardSpec.model_validate_json(json.dumps(body())).scenes[0].audio_volume == Decimal("0.80")


# ---------------------------------------------------------------------- hash
def test_the_hash_is_the_same_for_the_same_timeline() -> None:
    spec = StoryboardSpec.model_validate(body(video(in_s=1.5, out_s=4), image(text=None), music=music()))
    reordered = {
        "music": dict(reversed(list(music(fade_in_s=1.0).items()))),
        "scenes": [
            dict(reversed(list(video(in_s=1.50, out_s=4.0).items()))),
            {key: value for key, value in image().items() if key != "text"},
        ],
        "profile": "vertical_1080p",
    }
    same = StoryboardSpec.model_validate(reordered)
    stored = StoryboardSpec.model_validate(json.loads(json.dumps(spec_document(spec))))

    assert storyboard_hash(same) == storyboard_hash(spec) == storyboard_hash(stored)
    assert stored == spec
    assert len(storyboard_hash(spec)) == 64


def test_any_change_changes_the_hash() -> None:
    base = storyboard_hash(StoryboardSpec.model_validate(body(video(in_s=1.5))))
    changed = [
        body(video(in_s=1.51)),
        body(video(in_s=1.5, fit="FIT")),
        body(video(in_s=1.5, text={"content": "Halo", "position": "TOP", "size": "S"})),
        body(video(in_s=1.5), profile="square_1080"),
        body(video(in_s=1.5), music=music()),
    ]

    hashes = {storyboard_hash(StoryboardSpec.model_validate(document)) for document in changed}
    assert base not in hashes
    assert len(hashes) == len(changed)


# ---------------------------------------------------------------------- fit with the catalog
def entry(version: uuid.UUID, kind: str = "VIDEO", **fields: Any) -> CatalogEntry:
    values: dict[str, Any] = {
        "asset_id": uuid.uuid5(version, "asset"),
        "version_id": version,
        "kind": kind,
        "title": f"{kind.title()} {version.hex[-2:]}",
        "duration_s": {"VIDEO": Decimal("12.5"), "AUDIO": Decimal("95.25")}.get(kind),
        "display_width": None if kind == "AUDIO" else 1920,
        "display_height": None if kind == "AUDIO" else 1080,
        "has_audio": kind != "IMAGE",
        "size_bytes": 1000,
        "source": "OWN",
        "bound_project_id": None,
        "ready": True,
        "archived": False,
    }
    values.update(fields)
    return CatalogEntry(**values)


CATALOG = {
    CLIP: entry(CLIP),
    OTHER_CLIP: entry(OTHER_CLIP, duration_s=Decimal("8.345")),
    PHOTO: entry(PHOTO, "IMAGE"),
    SONG: entry(SONG, "AUDIO"),
}


def check(
    document: dict[str, Any], catalog: dict[uuid.UUID, CatalogEntry] | None = None, **limits: int
) -> Any:
    spec = StoryboardSpec.model_validate(document)
    return validate_storyboard(
        spec, CATALOG if catalog is None else catalog, project_id=PROJECT, limits=MediaLimits(**limits)
    )


def problems(
    document: dict[str, Any], catalog: dict[uuid.UUID, CatalogEntry] | None = None, **limits: int
) -> Any:
    with pytest.raises(StoryboardInvalid) as caught:
        check(document, catalog, **limits)
    assert (caught.value.status_code, caught.value.code) == (409, "STORYBOARD_INVALID")
    return [(error.field, error.code) for error in caught.value.field_errors or []]


def test_a_fitting_storyboard_gets_its_timings_total_and_input_size() -> None:
    checked = check(
        body(
            video(),  # the whole clip: 12.50
            video(OTHER_CLIP, in_s=2),  # 2.00 to the end, rounded down: 8.34
            image(duration_s=3, transition="CROSSFADE", transition_s=1),
            video(in_s=1, out_s=2.5, transition="CROSSFADE", transition_s=0.25),  # the first clip again
            music=music(),
        )
    )

    assert [(t.start_s, t.length_s) for t in checked.timings] == [
        (Decimal("0.00"), Decimal("12.50")),
        (Decimal("2.00"), Decimal("6.34")),
        (Decimal("0.00"), Decimal("3.00")),
        (Decimal("1.00"), Decimal("1.50")),
    ]
    assert checked.total_duration_s == Decimal("22.09")  # 23.34 minus 1.25 of crossfades
    assert checked.input_bytes == 4000  # each version once: two clips, the photo and the song


def test_trims_stay_inside_the_clip() -> None:
    assert check(body(video(out_s=12.5))).total_duration_s == Decimal("12.50")
    assert problems(body(video(out_s=12.51))) == [("scenes.0.out_s", "beyond_asset_duration")]
    assert problems(body(video(in_s=12.5))) == [("scenes.0.in_s", "beyond_asset_duration")]
    assert problems(body(video(in_s=12.1))) == [("scenes.0", "scene_too_short")]
    assert problems(body(video(in_s=3, out_s=3.49))) == [("scenes.0", "scene_too_short")]
    assert check(body(video(in_s=3, out_s=3.5))).total_duration_s == Decimal("0.50")


def test_the_video_lasts_at_most_180_seconds_once_crossfades_overlap() -> None:
    scenes = [image(duration_s=60), image(duration_s=60), image(duration_s=40)]

    assert problems(body(*scenes, image(duration_s=21))) == [("scenes", "total_too_long")]
    overlapped = body(*scenes, image(duration_s=21, transition="CROSSFADE", transition_s=1))
    assert check(overlapped).total_duration_s == Decimal("180.00")
    overlapped = body(*scenes, image(duration_s=21, transition="CROSSFADE", transition_s=0.99))
    assert problems(overlapped) == [("scenes", "total_too_long")]


def test_a_scene_is_longer_than_the_crossfades_into_and_out_of_it() -> None:
    def middle(length: float, fade_in: float, fade_out: float) -> dict[str, Any]:
        return body(
            image(),
            image(duration_s=length, transition="CROSSFADE", transition_s=fade_in),
            image(transition="CROSSFADE", transition_s=fade_out),
        )

    assert check(middle(2, 1, 0.75)).total_duration_s == Decimal("6.25")
    assert problems(middle(2, 1, 1)) == [("scenes.1", "crossfade_too_long")]
    assert problems(middle(1, 0.5, 0.5)) == [("scenes.1", "crossfade_too_long")]
    # The first and last scenes have one neighbour each.
    assert problems(body(image(duration_s=1), image(transition="CROSSFADE", transition_s=1))) == [
        ("scenes.0", "crossfade_too_long")
    ]


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"archived": True}, "asset_archived"),
        ({"ready": False}, "asset_not_ready"),
        ({"duration_s": None}, "asset_not_ready"),
        ({"bound_project_id": uuid.uuid4()}, "asset_bound_to_other_project"),
    ],
)
def test_only_usable_assets_of_the_catalog_fit(changes: dict[str, Any], code: str) -> None:
    catalog = {**CATALOG, CLIP: entry(CLIP, **changes)}

    assert problems(body(image(), video(CLIP)), catalog) == [("scenes.1.asset_version_id", code)]


def test_client_material_fits_its_own_project_and_unknown_versions_fit_nowhere() -> None:
    catalog = {**CATALOG, CLIP: entry(CLIP, source="CLIENT_PROVIDED", bound_project_id=PROJECT)}

    assert check(body(video(CLIP)), catalog).total_duration_s == Decimal("12.50")
    assert problems(body(video(uuid.uuid4()))) == [("scenes.0.asset_version_id", "asset_not_in_project")]


def test_the_kind_of_every_input_matches() -> None:
    assert problems(body(video(PHOTO))) == [("scenes.0.kind", "kind_mismatch")]
    assert problems(body(image(CLIP))) == [("scenes.0.kind", "kind_mismatch")]
    assert problems(body(video(SONG))) == [("scenes.0.kind", "kind_mismatch")]
    assert problems(body(music=music(CLIP))) == [("music.asset_version_id", "kind_mismatch")]
    assert problems(body(music=music(uuid.uuid4()))) == [("music.asset_version_id", "asset_not_in_project")]
    # Selection refuses render outputs; one in the catalog all the same is no input of any kind.
    rendered = {**CATALOG, RENDERED: entry(RENDERED, "RENDER_OUTPUT", duration_s=Decimal("30"))}
    for document in (body(video(RENDERED)), body(image(RENDERED))):
        assert problems(document, rendered) == [("scenes.0.kind", "kind_mismatch")]
    assert problems(body(music=music(RENDERED)), rendered) == [("music.asset_version_id", "kind_mismatch")]


def test_music_fades_fit_the_music_actually_played() -> None:
    short_song = {**CATALOG, SONG: entry(SONG, "AUDIO", duration_s=Decimal("2.999"))}

    assert check(body(music=music(fade_in_s=5, fade_out_s=5))).total_duration_s == Decimal("12.50")
    assert problems(body(image(duration_s=4), music=music(fade_in_s=2, fade_out_s=2.01))) == [
        ("music", "fades_too_long")
    ]
    assert check(body(image(duration_s=4), music=music(fade_in_s=2, fade_out_s=2))).total_duration_s == 4
    assert problems(body(music=music(fade_in_s=1.5, fade_out_s=1.5)), short_song) == [
        ("music", "fades_too_long")
    ]
    assert problems(body(music=music()), {**CATALOG, SONG: entry(SONG, "AUDIO", duration_s=None)}) == [
        ("music.asset_version_id", "asset_not_ready")
    ]


def test_the_inputs_fit_the_render_limit_counting_each_version_once() -> None:
    assert check(body(video(), video(in_s=2)), render_max_input_bytes=1000).input_bytes == 1000
    assert problems(body(video(), image()), render_max_input_bytes=1999) == [("scenes", "inputs_too_large")]


def test_every_problem_is_reported_at_once() -> None:
    document = body(
        video(uuid.uuid4()),
        video(out_s=13),
        image(CLIP),
        image(duration_s=1, transition="CROSSFADE", transition_s=1),
        music=music(PHOTO),
    )

    assert problems(document) == [
        ("scenes.0.asset_version_id", "asset_not_in_project"),
        ("scenes.1.out_s", "beyond_asset_duration"),
        ("scenes.2.kind", "kind_mismatch"),
        ("scenes.3", "crossfade_too_long"),
        ("music.asset_version_id", "kind_mismatch"),
    ]

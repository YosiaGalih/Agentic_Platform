"""The pure parts of a render job (``app.domains.media.render``): the plan the worker builds from a checked
storyboard, how long it lets the sandbox work, and how it checks the sandbox's results again
(docs/phase-2/DESIGN.md sections 5.2, 6.3 and 8). The sandbox must be assumed compromised: a result that
contradicts itself, its plan or the worker's own copy of the video is ``SANDBOX_RESULT_INVALID``."""

from __future__ import annotations

import hashlib
import io
import re
import uuid
from decimal import Decimal
from typing import Any

import pytest
from app.domains.creative.catalog import CatalogEntry
from app.domains.creative.storyboard import StoryboardInvalid, StoryboardSpec, validate_storyboard
from app.domains.media.errors import MediaRejected, SandboxResultInvalid
from app.domains.media.limits import MediaLimits
from app.domains.media.render import (
    RENDER_NAMESPACE,
    QaFailed,
    RenderPlan,
    RenderTarget,
    Source,
    StoredInput,
    _milliseconds,
    _percent,
    accepted_render,
    build_plan,
    judged_output,
    qa_step_of,
    qa_steps,
    qa_wait_seconds,
    render_timeout,
    still_ms,
    storyboard_failure,
)
from app.domains.media.spool import SandboxRun, SpoolFile
from app.media_sandbox.protocol import (
    JobEnvelope,
    JobResult,
    QaStep,
    SandboxLimits,
    StepResult,
)
from app.media_sandbox.qa import Boxes, QaReport

PROJECT = uuid.UUID("0b6f2d0e-4f7c-4c55-9c39-6f1a3e5c2d11")
UNIT = uuid.UUID("5f0c1d2e-3a4b-4c5d-8e6f-7a8b9c0d1e2f")
CLIP, PHOTO, SONG = (uuid.uuid4() for _ in range(3))
# The storage key rule of the database (migration 0003).
KEY = re.compile(r"\A[a-z0-9-]+(/[a-z0-9-]+)*(\.[a-z0-9]{2,5})?\Z")


def entry(version_id: uuid.UUID, kind: str, **changes: Any) -> CatalogEntry:
    values: dict[str, Any] = {
        "asset_id": uuid.uuid5(version_id, "asset"),
        "version_id": version_id,
        "kind": kind,
        "title": f"{kind} kedai",
        "duration_s": None if kind == "IMAGE" else Decimal("2.000"),
        "display_width": None if kind == "AUDIO" else (64 if kind == "IMAGE" else 320),
        "display_height": None if kind == "AUDIO" else (48 if kind == "IMAGE" else 240),
        "has_audio": kind != "IMAGE",
        "size_bytes": {"VIDEO": 1000, "IMAGE": 200, "AUDIO": 300}[kind],
        "source": "OWN",
        "bound_project_id": None,
        "ready": True,
        "archived": False,
    }
    values.update(changes)
    return CatalogEntry(**values)


CATALOG = {CLIP: entry(CLIP, "VIDEO"), PHOTO: entry(PHOTO, "IMAGE"), SONG: entry(SONG, "AUDIO")}


def stored(version_id: uuid.UUID, extension: str, **changes: Any) -> StoredInput:
    values: dict[str, Any] = {
        "version_id": version_id,
        "extension": extension,
        "storage_key": f"{UNIT}/{CATALOG[version_id].asset_id}/{version_id}/original.{extension}",
        "size_bytes": CATALOG[version_id].size_bytes,
        "sha256": hashlib.sha256(version_id.bytes).hexdigest(),
    }
    values.update(changes)
    return StoredInput(**values)


STORED = {CLIP: stored(CLIP, "mp4"), PHOTO: stored(PHOTO, "png"), SONG: stored(SONG, "mp3")}


def spec(**changes: Any) -> StoryboardSpec:
    document: dict[str, Any] = {
        "profile": "vertical_1080p",
        "scenes": [
            {
                "asset_version_id": str(CLIP),
                "kind": "VIDEO",
                "fit": "FILL",
                "keep_audio": True,
                "audio_volume": 0.8,
                "transition": "CUT",
                "transition_s": 0.5,
                "text": {"content": "Halo: it's [test] %{pts} ; 100%", "position": "TOP", "size": "M"},
            },
            {
                "asset_version_id": str(PHOTO),
                "kind": "IMAGE",
                "duration_s": 1.5,
                "fit": "FIT",
                "keep_audio": False,
                "audio_volume": 0,
                "transition": "CROSSFADE",
                "transition_s": 0.5,
            },
            {
                "asset_version_id": str(CLIP),
                "kind": "VIDEO",
                "in_s": 0.5,
                "out_s": 2,
                "fit": "FIT",
                "keep_audio": True,
                "audio_volume": 0.35,
                "transition": "CROSSFADE",
                "transition_s": 0.5,
            },
        ],
        "music": {"asset_version_id": str(SONG), "volume": 0.5, "fade_in_s": 0.3, "fade_out_s": 0.5},
    }
    document.update(changes)
    return StoryboardSpec.model_validate(document)


def plan_of(storyboard: StoryboardSpec | None = None) -> RenderPlan:
    storyboard = storyboard or spec()
    checked = validate_storyboard(storyboard, CATALOG, project_id=PROJECT, limits=MediaLimits())
    return build_plan(storyboard, checked, CATALOG, STORED)


# ------------------------------------------------------------------------------------------- the plan
def test_each_input_is_named_once_in_the_order_it_is_first_used() -> None:
    plan = plan_of()
    inputs = plan.step.inputs

    assert [item.name for item in inputs] == ["input-1.mp4", "input-2.png", "input-3.mp3"]
    assert [item.kind for item in inputs] == ["VIDEO", "IMAGE", "AUDIO"]
    assert [item.demuxer for item in inputs] == ["mov", "png_pipe", "mp3"]
    # Described from what was recorded when each file was accepted, never from the file.
    assert [(item.display_width, item.display_height) for item in inputs] == [
        (320, 240),
        (64, 48),
        (None, None),
    ]
    assert [item.duration_ms for item in inputs] == [2000, None, 2000]
    assert [item.has_audio for item in inputs] == [True, False, True]
    assert plan.sources == (
        Source(CLIP, "input-1.mp4", STORED[CLIP].storage_key or "", 1000, STORED[CLIP].sha256),
        Source(PHOTO, "input-2.png", STORED[PHOTO].storage_key or "", 200, STORED[PHOTO].sha256),
        Source(SONG, "input-3.mp3", STORED[SONG].storage_key or "", 300, STORED[SONG].sha256),
    )
    assert plan.input_bytes == 1500  # the clip used twice is copied once


def test_seconds_and_volumes_reach_the_sandbox_as_exact_whole_numbers() -> None:
    plan = plan_of()
    scenes = plan.step.scenes

    assert [
        (scene.input, scene.start_ms, scene.length_ms, scene.transition, scene.transition_ms)
        for scene in scenes
    ] == [
        ("input-1.mp4", 0, 2000, "CUT", 0),
        ("input-2.png", 0, 1500, "CROSSFADE", 500),
        ("input-1.mp4", 500, 1500, "CROSSFADE", 500),
    ]
    assert [(scene.fit, scene.keep_audio, scene.audio_volume_pct) for scene in scenes] == [
        ("FILL", True, 80),
        ("FIT", False, 0),
        ("FIT", True, 35),
    ]
    assert plan.step.music is not None
    assert (plan.step.music.input, plan.step.music.volume_pct) == ("input-3.mp3", 50)
    assert (plan.step.music.fade_in_ms, plan.step.music.fade_out_ms) == (300, 500)
    # 2 + 1.5 + 1.5 seconds, two crossfades of half a second; the photo alone between them for 0.5 s.
    assert (plan.total_ms, plan.still_ms) == (4000, 500)
    assert type(plan.step.profile) is str
    assert plan.step.profile == "vertical_1080p"


def test_text_is_handed_over_as_written() -> None:
    # Drawn as text by the sandbox (section 7); the worker neither escapes nor interprets it.
    text = plan_of().step.scenes[0].text
    assert text is not None
    assert (text.content, text.position, text.size) == ("Halo: it's [test] %{pts} ; 100%", "TOP", "M")


@pytest.mark.parametrize(
    "changed",
    [
        pytest.param(stored(PHOTO, "mp4"), id="an original of another kind"),
        pytest.param(stored(PHOTO, "exe"), id="an extension that is not an upload format"),
        pytest.param(stored(PHOTO, "png", storage_key=None), id="no stored original"),
    ],
)
def test_an_input_that_is_not_a_stored_original_of_its_kind_is_a_bug(changed: StoredInput) -> None:
    checked = validate_storyboard(spec(), CATALOG, project_id=PROJECT, limits=MediaLimits())
    with pytest.raises(ValueError, match="stored original of its kind"):
        build_plan(spec(), checked, CATALOG, {**STORED, PHOTO: changed})


def test_seconds_with_more_than_three_decimals_are_refused_never_rounded() -> None:
    assert _milliseconds(Decimal("1.234")) == 1234
    assert _percent(Decimal("0.35")) == 35
    with pytest.raises(ValueError, match="more than three decimals"):
        _milliseconds(Decimal("1.2345"))
    with pytest.raises(ValueError, match="unknown"):
        _milliseconds(None)
    with pytest.raises(ValueError, match="more than two decimals"):
        _percent(Decimal("0.355"))


def test_stills_count_only_the_time_they_are_alone_on_screen() -> None:
    photo = {
        "asset_version_id": str(PHOTO),
        "kind": "IMAGE",
        "duration_s": 3,
        "fit": "FIT",
        "keep_audio": False,
        "audio_volume": 0,
        "transition": "CUT",
        "transition_s": 0.5,
    }
    alone = plan_of(spec(scenes=[photo], music=None))
    assert (alone.total_ms, alone.still_ms) == (3000, 3000)
    between_cuts = plan_of(spec(scenes=[spec().scenes[0].model_dump(mode="json"), photo], music=None))
    assert between_cuts.still_ms == 3000
    assert still_ms(between_cuts.step) == 3000


@pytest.mark.parametrize(
    ("total_ms", "timeout"),
    [
        (500, 120),  # never under two minutes
        (12_000, 120),
        (13_000, 125),  # a minute plus five times the timeline
        (180_000, 960),  # the longest storyboard: 16 minutes
        (10_000_000, 7200),  # never above the sandbox's ceiling
    ],
)
def test_the_render_may_take_five_times_the_timeline_plus_a_minute(total_ms: int, timeout: int) -> None:
    assert render_timeout(total_ms) == timeout


def test_the_qa_job_probes_decodes_judges_and_previews_the_video() -> None:
    plan = plan_of()
    steps = qa_steps(plan)
    envelope = JobEnvelope(version=1, job_id=uuid.uuid4(), steps=steps, limits=SandboxLimits())

    assert [step.op for step in envelope.steps] == ["probe", "decode", "qa", "derivatives"]
    assert {(step.input, step.demuxer) for step in steps} == {("render.mp4", "mov")}
    qa = steps[2]
    assert isinstance(qa, QaStep)
    assert (qa.profile, qa.expected_duration_ms, qa.still_ms) == ("vertical_1080p", 4000, 500)
    # probe 60 + decode 60 + QA 120 + thumbnail and preview 600 each + a minute.
    assert qa_wait_seconds(steps) == 60 + 60 + 120 + 1200 + 60


def test_the_qa_report_is_judged_against_the_jobs_own_qa_step() -> None:
    steps = qa_steps(plan_of())

    assert qa_step_of(steps) is steps[2]
    with pytest.raises(ValueError, match="no QA step"):  # a bug: the worker buries the job (RENDER_ERROR)
        qa_step_of(steps[:2] + steps[3:])


def test_the_longest_storyboard_fits_the_default_sandbox_timeout() -> None:
    longest = 3600  # MEDIA_SANDBOX_TIMEOUT_SECONDS
    assert render_timeout(180_000) + 60 <= longest
    photo = {
        "asset_version_id": str(PHOTO),
        "kind": "IMAGE",
        "duration_s": 30,
        "fit": "FIT",
        "keep_audio": False,
        "audio_volume": 0,
        "transition": "CUT",
        "transition_s": 0.5,
    }
    plan = plan_of(spec(scenes=[photo] * 6, music=None))
    assert plan.total_ms == 180_000
    assert qa_wait_seconds(qa_steps(plan)) <= longest


# ------------------------------------------------------------------------------- storyboard failures
def test_an_input_that_changed_since_the_request_is_asset_unavailable() -> None:
    for changed in (
        entry(PHOTO, "IMAGE", archived=True),
        entry(PHOTO, "IMAGE", ready=False),
        entry(PHOTO, "IMAGE", bound_project_id=uuid.uuid4()),
    ):
        with pytest.raises(StoryboardInvalid) as raised:
            validate_storyboard(spec(), {**CATALOG, PHOTO: changed}, project_id=PROJECT, limits=MediaLimits())
        assert storyboard_failure(raised.value) == "ASSET_UNAVAILABLE"
    with pytest.raises(StoryboardInvalid) as raised:
        validate_storyboard(
            spec(), {CLIP: CATALOG[CLIP], SONG: CATALOG[SONG]}, project_id=PROJECT, limits=MediaLimits()
        )
    assert storyboard_failure(raised.value) == "ASSET_UNAVAILABLE"  # taken out of the selection


def test_a_storyboard_beyond_lowered_limits_is_storyboard_invalid() -> None:
    with pytest.raises(StoryboardInvalid) as raised:
        validate_storyboard(
            spec(), CATALOG, project_id=PROJECT, limits=MediaLimits(render_max_input_bytes=1000)
        )
    assert storyboard_failure(raised.value) == "STORYBOARD_INVALID"


# ------------------------------------------------------------------------------------- ids and keys
def test_a_render_stores_under_keys_derived_from_it() -> None:
    render_id, project_id = uuid.uuid4(), uuid.uuid4()
    first = RenderTarget(
        render_id, UNIT, project_id, uuid.uuid4(), "vertical_1080p", "QUEUED", uuid.uuid4(), None
    )
    again = RenderTarget(
        render_id, UNIT, project_id, uuid.uuid4(), "vertical_1080p", "QA", uuid.uuid4(), None
    )
    output_asset = uuid.uuid4()
    later = RenderTarget(
        uuid.uuid4(), UNIT, project_id, uuid.uuid4(), "vertical_1080p", "QUEUED", uuid.uuid4(), output_asset
    )

    # Every attempt of a render writes the same keys; the first render of a project names its output asset.
    assert first.version_id == again.version_id == uuid.uuid5(RENDER_NAMESPACE, f"version/{render_id}")
    assert first.output_asset_id == uuid.uuid5(RENDER_NAMESPACE, f"output-asset/{project_id}")
    assert later.output_asset_id == output_asset
    assert first.prefix == f"{UNIT}/{first.output_asset_id}/{first.version_id}"
    for name in ("output.mp4", "thumb.jpg", "preview.mp4"):
        assert KEY.match(f"{first.prefix}/{name}")


def test_a_qa_failure_is_a_final_outcome_with_its_report() -> None:
    failed = QaFailed("QA_TOO_MUCH_BLACK", None)
    assert isinstance(failed, MediaRejected)
    assert (failed.code, failed.report) == ("QA_TOO_MUCH_BLACK", None)


# ------------------------------------------------------------------------------------ render results
ONE_CLIP = spec(scenes=[spec().scenes[0].model_dump(mode="json")], music=None)
MP4_HEAD = (24).to_bytes(4, "big") + b"ftypisom" + (512).to_bytes(4, "big") + b"isomiso2" + b"\x00" * 64


def render_run(report: dict[str, Any], output: bytes = MP4_HEAD, ok: bool = True) -> SandboxRun:
    step = StepResult(
        op="render",
        ok=ok,
        code="OK" if ok else "RENDER_FAILED",
        report=report,
        outputs=({"name": "render.mp4", "size": len(output)},) if ok else (),  # type: ignore[arg-type]
    )
    result = JobResult(
        version=1, job_id=uuid.uuid4(), code="OK", steps=(step,), tool_versions={"ffmpeg": "9.1"}
    )
    outputs = {"render.mp4": SpoolFile("render.mp4", len(output), io.BytesIO(output))} if ok else {}
    return SandboxRun(result, outputs)


def test_a_render_is_accepted_when_its_report_is_its_plan() -> None:
    step = plan_of(ONE_CLIP).step
    # One clip of 2 s at 30 frames a second, rendered in one segment.
    output = accepted_render(render_run({"frames": 60, "segments": 1}), step)
    assert output.name == "render.mp4"
    assert output.handle.tell() == 0


@pytest.mark.parametrize(
    ("report", "output"),
    [
        pytest.param({"frames": 61, "segments": 1}, MP4_HEAD, id="frames the plan does not make"),
        pytest.param({"frames": 60, "segments": 2}, MP4_HEAD, id="segments the plan does not make"),
        pytest.param({"frames": 60, "segments": 1, "path": "/etc"}, MP4_HEAD, id="more than the report"),
        pytest.param({"frames": 60, "segments": 1}, b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, id="not an MP4"),
        pytest.param(
            {"frames": 60, "segments": 1}, MP4_HEAD + b"<html><script>", id="markup meant for a browser"
        ),
    ],
)
def test_a_render_result_that_is_not_its_plan_is_a_broken_sandbox(
    report: dict[str, Any], output: bytes
) -> None:
    with pytest.raises(SandboxResultInvalid):
        accepted_render(render_run(report, output), plan_of(ONE_CLIP).step)


# ---------------------------------------------------------------------------------------- QA results
QA_STEP = qa_steps(plan_of())[2]
assert isinstance(QA_STEP, QaStep)
OWN_BOXES = Boxes(("ftyp", "moov", "mdat"), "isom", complete=True)
PROBE = {
    "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
    "duration_s": 4.0,
    "stream_count": 2,
    "streams": [
        {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920, "fps": 30.0},
        {"index": 1, "codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": 48000},
    ],
    "display_width": 1080,
    "display_height": 1920,
    "rotation": 0,
    "fps": 30.0,
    "has_audio": True,
    "hdr": False,
    "reasons": [],
    "warnings": [],
}
DECODE = {"duration_s": 4.0, "frames": 120, "reasons": []}
QA = {
    "format": {
        "container": "mov,mp4,m4a,3gp,3g2,mj2",
        "video_streams": 1,
        "audio_streams": 1,
        "other_streams": 0,
        "video_codec": "h264",
        "video_profile": "High",
        "pixel_format": "yuv420p",
        "width": 1080,
        "height": 1920,
        "square_pixels": True,
        "frame_rate": "30/1",
        "nominal_frame_rate": "30/1",
        "audio_codec": "aac",
        "sample_rate": 48000,
        "channels": 2,
    },
    "boxes": ["ftyp", "moov", "mdat"],
    "duration_ms": 4000,
    "expected_duration_ms": 4000,
    "still_ms": 500,
    "analysis": {"black_ms": 0, "frozen_ms": 500, "loudness_lufs": -16.5},
    "failures": [],
    "warnings": [],
}


def qa_result(
    probe: dict[str, Any] | None = None,
    decode: dict[str, Any] | None = None,
    qa: dict[str, Any] | None = None,
    failed: dict[str, str] | None = None,
) -> JobResult:
    """The QA job's result: every step OK unless ``failed`` names a step and its code."""
    failed = failed or {}
    reports = {"probe": probe or PROBE, "decode": decode or DECODE, "qa": qa or QA, "derivatives": {}}
    steps = []
    for op, report in reports.items():
        code = failed.get(op, "OK")
        outputs: tuple[Any, ...] = ()
        if op == "derivatives" and code == "OK":
            outputs = ({"name": "thumb.jpg", "size": 10}, {"name": "preview.mp4", "size": 10})
        steps.append(StepResult(op=op, ok=code == "OK", code=code, report=report, outputs=outputs))  # type: ignore[arg-type]
    return JobResult(
        version=1, job_id=uuid.uuid4(), code="OK", steps=tuple(steps), tool_versions={"ffmpeg": "9.1"}
    )


def test_a_video_that_passed_qa_is_accepted_with_its_decoded_duration() -> None:
    report, qa = judged_output(
        qa_result(decode={**DECODE, "duration_s": 3.989}, qa={**QA, "duration_ms": 3989}), QA_STEP, OWN_BOXES
    )

    assert (report.display_width, report.display_height, report.duration_s) == (1080, 1920, 3.989)
    assert qa == QaReport.model_validate({**QA, "duration_ms": 3989})


def test_a_video_whose_probe_or_decode_failed_failed_qa() -> None:
    for step, code in (("probe", "NO_VIDEO_STREAM"), ("decode", "DECODE_FAILED")):
        with pytest.raises(QaFailed) as raised:
            judged_output(qa_result(failed={step: code}), QA_STEP, OWN_BOXES)
        assert (raised.value.code, raised.value.report) == (code, None)


def test_a_qa_failure_keeps_its_report_without_the_error_excerpt() -> None:
    failing = {**QA, "analysis": {**QA["analysis"], "black_ms": 3000}, "failures": ["QA_TOO_MUCH_BLACK"]}
    with pytest.raises(QaFailed) as raised:
        judged_output(
            qa_result(qa={**failing, "error": "stderr of the analysis"}, failed={"qa": "QA_TOO_MUCH_BLACK"}),
            QA_STEP,
            OWN_BOXES,
        )

    assert raised.value.code == "QA_TOO_MUCH_BLACK"
    assert raised.value.report == QaReport.model_validate(failing)


def test_derivatives_that_could_not_be_made_fail_the_render_not_its_qa() -> None:
    with pytest.raises(MediaRejected) as raised:
        judged_output(qa_result(failed={"derivatives": "PREVIEW_FAILED"}), QA_STEP, OWN_BOXES)
    assert not isinstance(raised.value, QaFailed)
    assert raised.value.code == "PREVIEW_FAILED"


@pytest.mark.parametrize(
    ("probe", "decode", "qa", "boxes"),
    [
        pytest.param(
            {},
            {},
            {"analysis": {"black_ms": 4000, "frozen_ms": 0, "loudness_lufs": -16.5}},
            OWN_BOXES,
            id="a black video said to pass",
        ),
        pytest.param(
            {},
            {},
            {"analysis": {"black_ms": 0, "frozen_ms": 3000, "loudness_lufs": -16.5}},
            OWN_BOXES,
            id="a frozen video said to pass",
        ),
        pytest.param(
            {},
            {},
            {"analysis": {"black_ms": 0, "frozen_ms": 0, "loudness_lufs": -40.0}},
            OWN_BOXES,
            id="a warning left out",
        ),
        pytest.param({}, {}, {"warnings": ["QA_LOUDNESS_OUT_OF_RANGE"]}, OWN_BOXES, id="a warning made up"),
        pytest.param(
            {}, {}, {}, Boxes(("ftyp", "mdat", "moov"), "isom", complete=True), id="boxes of another file"
        ),
        pytest.param(
            {},
            {},
            {"boxes": ["ftyp", "mdat", "moov"]},
            Boxes(("ftyp", "mdat", "moov"), "isom", complete=True),
            id="not faststart",
        ),
        pytest.param({}, {"duration_s": 3.5}, {}, OWN_BOXES, id="a duration that is not the decoded one"),
        pytest.param({}, {"duration_s": 3.5}, {"duration_ms": 3500}, OWN_BOXES, id="shorter than the plan"),
        pytest.param({}, {}, {"expected_duration_ms": 3500}, OWN_BOXES, id="judged against another plan"),
        pytest.param({}, {}, {"still_ms": 4000}, OWN_BOXES, id="judged with other stills"),
        pytest.param(
            {"display_width": 1920, "display_height": 1080}, {}, {}, OWN_BOXES, id="not the profile's size"
        ),
        pytest.param(
            {}, {}, {"format": {**QA["format"], "video_codec": "hevc"}}, OWN_BOXES, id="another codec"
        ),
        pytest.param({}, {}, {"format": None}, OWN_BOXES, id="no format"),
        pytest.param({}, {}, {"command": "rm -rf"}, OWN_BOXES, id="a report beyond the protocol"),
        pytest.param({"display_width": 99_999}, {}, {}, OWN_BOXES, id="a probe beyond the limits"),
        pytest.param({}, {"command": "rm"}, {}, OWN_BOXES, id="a decode report beyond the protocol"),
    ],
)
def test_a_qa_result_that_does_not_follow_from_its_measures_is_a_broken_sandbox(
    probe: dict[str, Any], decode: dict[str, Any], qa: dict[str, Any], boxes: Boxes
) -> None:
    result = qa_result(probe={**PROBE, **probe}, decode={**DECODE, **decode}, qa={**QA, **qa})
    with pytest.raises(SandboxResultInvalid):
        judged_output(result, QA_STEP, boxes)

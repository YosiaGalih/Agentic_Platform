"""Spool protocol between the media dispatcher and the sandbox (docs/phase-2/DESIGN.md section 4): only well
formed version-1 jobs with safe names, known demuxers and limits at or below the section 6 ceilings pass."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from app.domains.media.declarations import FORMATS
from app.domains.media.limits import MediaLimits
from app.media_sandbox.protocol import (
    DEMUXER_KINDS,
    JobEnvelope,
    JobLayout,
    JobResult,
    OutputFile,
    SandboxLimits,
    StepResult,
)
from pydantic import ValidationError

JOB_ID = uuid.UUID("0d9b1f43-8f6e-4a43-9d38-6a3bb2a6c001")


def probe(**overrides: Any) -> dict[str, Any]:
    return {"op": "probe", "input": "original", "demuxer": "mov", "expected_kind": "VIDEO", **overrides}


def decode(**overrides: Any) -> dict[str, Any]:
    step = {"op": "decode", "input": "original", "demuxer": "mov", "kind": "VIDEO", "timeout_s": 60}
    return {**step, **overrides}


def envelope(*steps: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    return {
        "version": 1,
        "job_id": str(JOB_ID),
        "steps": list(steps) or [probe()],
        "limits": {},
        **overrides,
    }


def parse(document: dict[str, Any]) -> JobEnvelope:
    return JobEnvelope.model_validate_json(json.dumps(document))


def test_a_full_ingest_job_is_accepted() -> None:
    job = parse(
        envelope(
            probe(),
            decode(),
            {"op": "derivatives", "input": "original", "demuxer": "mov", "kind": "VIDEO"},
        )
    )
    assert job.job_id == JOB_ID
    assert [step.op for step in job.steps] == ["probe", "decode", "derivatives"]
    assert job.limits == SandboxLimits()


@pytest.mark.parametrize(
    "document",
    [
        envelope(extra="field"),
        envelope(version=2),
        envelope(version="1"),
        envelope(job_id="not-a-uuid"),
        envelope(steps=[]),
        envelope(steps=[probe()] * 5),
        {key: value for key, value in envelope().items() if key != "limits"},
        envelope(probe(unexpected=True)),
        envelope({"op": "shell", "input": "original", "demuxer": "mov"}),
        envelope(decode(timeout_s=7201)),
        envelope(decode(timeout_s="60")),
        envelope({key: value for key, value in decode().items() if key != "kind"}),
    ],
    ids=[
        "extra field",
        "other version",
        "version as text",
        "job id",
        "no step",
        "five steps",
        "no limits",
        "extra step field",
        "unknown op",
        "decode too long",
        "timeout as text",
        "decode without a kind",
    ],
)
def test_malformed_jobs_are_refused(document: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        parse(document)


@pytest.mark.parametrize(
    "name",
    [
        "../a",
        "..",
        "a..b",
        "/etc/passwd",
        "in/original",
        "a b",
        "Original.mp4",
        ".hidden",
        "-flag",
        "clip.mp4\n",
        "a" * 65,
        "",
        "file:clip",
        "clip;rm",
    ],
)
def test_unsafe_input_names_are_refused(name: str) -> None:
    with pytest.raises(ValidationError):
        parse(envelope(probe(input=name)))


@pytest.mark.parametrize("name", ["original", "original.mp4", "a", "clip_01-b.mov", "a" * 64])
def test_safe_names(name: str) -> None:
    assert parse(envelope(probe(input=name))).steps[0].input == name


@pytest.mark.parametrize(
    "demuxer", ["concat", "hls", "image2", "lavfi", "tcp", "http", "MOV", "mov ", "png", "matroska"]
)
def test_only_pinned_demuxers(demuxer: str) -> None:
    with pytest.raises(ValidationError):
        parse(envelope(probe(demuxer=demuxer)))


def test_the_demuxers_are_those_of_the_upload_formats() -> None:
    assert set(DEMUXER_KINDS) == {spec.demuxer for spec in FORMATS.values()}
    for spec in FORMATS.values():
        assert spec.kind.value in DEMUXER_KINDS[spec.demuxer]


@pytest.mark.parametrize(
    ("demuxer", "kind"),
    [("png_pipe", "VIDEO"), ("mov", "IMAGE"), ("mp3", "VIDEO"), ("wav", "IMAGE"), ("jpeg_pipe", "AUDIO")],
)
def test_the_kind_must_match_the_demuxer(demuxer: str, kind: str) -> None:
    with pytest.raises(ValidationError, match="does not read"):
        parse(envelope(probe(demuxer=demuxer, expected_kind=kind)))
    with pytest.raises(ValidationError, match="does not read"):
        parse(
            envelope(
                probe(),
                {"op": "derivatives", "input": "original", "demuxer": demuxer, "kind": kind},
            )
        )
    with pytest.raises(ValidationError, match="does not read"):
        parse(envelope(decode(demuxer=demuxer, kind=kind)))


def test_derivatives_need_an_earlier_probe_of_the_same_input_and_kind() -> None:
    derivatives = {"op": "derivatives", "input": "original", "demuxer": "mov", "kind": "VIDEO"}
    with pytest.raises(ValidationError, match="earlier probe"):
        parse(envelope(derivatives, probe()))
    with pytest.raises(ValidationError, match="earlier probe"):
        parse(envelope(probe(input="other"), derivatives))
    with pytest.raises(ValidationError, match="two kinds"):
        parse(envelope(probe(expected_kind="AUDIO"), derivatives))


def test_a_decode_reads_its_input_as_the_kind_it_was_probed_as() -> None:
    assert parse(envelope(decode())).steps[0].kind == "VIDEO"  # a decode needs no probe
    assert parse(envelope(probe(), decode())).steps[1].kind == "VIDEO"
    with pytest.raises(ValidationError, match="two kinds"):
        parse(envelope(probe(expected_kind="AUDIO"), decode()))


def test_one_input_is_read_with_one_demuxer() -> None:
    with pytest.raises(ValidationError, match="two demuxers"):
        parse(envelope(probe(), decode(demuxer="mp3", kind="AUDIO")))


def test_the_default_limits_are_the_media_ceilings() -> None:
    ceilings = MediaLimits()
    limits = SandboxLimits()
    assert limits.video_max_seconds == ceilings.video_max_seconds
    assert limits.video_max_long_side == ceilings.video_max_long_side
    assert limits.video_max_short_side == ceilings.video_max_short_side
    assert limits.video_max_fps == ceilings.video_max_fps
    assert limits.video_max_audio_streams == ceilings.video_max_audio_streams
    assert ceilings.video_max_video_streams == 1
    assert limits.image_max_side == ceilings.image_max_side
    assert limits.image_max_pixels == ceilings.image_max_pixels
    assert limits.audio_max_seconds == ceilings.audio_max_seconds


@pytest.mark.parametrize(
    "field",
    [
        "video_max_seconds",
        "video_max_long_side",
        "video_max_short_side",
        "video_max_fps",
        "video_max_audio_streams",
        "image_max_side",
        "image_max_pixels",
        "audio_max_seconds",
    ],
)
def test_a_job_can_lower_the_limits_but_never_raise_them(field: str) -> None:
    ceiling = getattr(SandboxLimits(), field)
    assert getattr(parse(envelope(limits={field: ceiling - 1})).limits, field) == ceiling - 1
    with pytest.raises(ValidationError):
        parse(envelope(limits={field: ceiling + 1}))


def scene_stills(**overrides: Any) -> dict[str, Any]:
    return {"op": "scene_stills", "input": "scene.json", "timeout_s": 300, **overrides}


def scene_video(**overrides: Any) -> dict[str, Any]:
    step = {"op": "scene_video", "input": "scene.json", "profile": "vertical_1080p", "timeout_s": 900}
    return {**step, **overrides}


@pytest.mark.parametrize("step", [scene_stills(), scene_video()])
def test_a_scene_document_is_drawn_in_a_job_of_its_own(step: dict[str, Any]) -> None:
    assert parse(envelope(step)).steps[0].op == step["op"]
    for steps in ([probe(), step], [step, probe()], [step, step]):
        with pytest.raises(ValidationError, match="a job of its own"):
            parse(envelope(*steps))


@pytest.mark.parametrize(
    "step",
    [
        scene_stills(input="../scene.json"),
        scene_stills(timeout_s=29),
        scene_stills(timeout_s=1801),
        scene_stills(profile="vertical_1080p"),
        scene_video(profile="vertical_4k"),
        scene_video(timeout_s=59),
        scene_video(timeout_s=7201),
        scene_video(script="print(1)"),
    ],
)
def test_a_scene_step_takes_a_file_a_known_size_and_a_time_limit_only(step: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        parse(envelope(step))


def test_results_round_trip_and_refuse_unsafe_values() -> None:
    result = JobResult(
        version=1,
        job_id=JOB_ID,
        code="OK",
        steps=(
            StepResult(
                op="derivatives",
                ok=True,
                code="OK",
                outputs=(OutputFile(name="thumb.jpg", size=1234),),
            ),
        ),
        tool_versions={"ffmpeg": "9.1"},
    )
    assert JobResult.model_validate_json(result.model_dump_json()) == result
    bad_results: list[dict[str, Any]] = [
        {"op": "probe", "ok": False, "code": "has space"},
        {"op": "probe", "ok": False, "code": "lower"},
        {"op": "probe", "ok": False, "code": "A" * 61},
        {"op": "derivatives", "ok": True, "code": "OK", "outputs": [{"name": "../x", "size": 1}]},
        {"op": "derivatives", "ok": True, "code": "OK", "outputs": [{"name": "x", "size": 5 * 1024**3}]},
        {"op": "derivatives", "ok": True, "code": "OK", "outputs": [{"name": "x", "size": 1}] * 5},
        {"op": "probe", "ok": True, "code": "OK", "extra": 1},
    ]
    for bad in bad_results:
        with pytest.raises(ValidationError):
            StepResult.model_validate_json(json.dumps(bad))
    with pytest.raises(ValidationError):
        JobResult.model_validate({**result.model_dump(mode="json"), "tool_versions": {"ffmpeg": "9.1 extra"}})


def test_the_job_layout() -> None:
    layout = JobLayout.of(Path("/spool"), JOB_ID)
    assert str(layout.directory) == f"/spool/jobs/{JOB_ID}"
    assert str(layout.job_file).endswith("/job.json")
    assert str(layout.result_file).endswith("/result.json")
    assert str(layout.claim_file).endswith("/claim")
    assert str(layout.input("original")) == f"/spool/jobs/{JOB_ID}/in/original"
    assert str(layout.output("thumb.jpg")) == f"/spool/jobs/{JOB_ID}/out/thumb.jpg"

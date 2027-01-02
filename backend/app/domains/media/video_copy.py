"""How the copy of a video that goes out is made and what is accepted as one (docs/phase-10/DESIGN.md
section 6; the job itself: ``app.domains.media.copies``).

The sandbox packs it. The worker reads both probes against the limits again: the copy must be the same film
(codec, size, turn, length) with at most one sound and no other track. Then it reads the file itself: a plain
film and nothing else, without a place written out anywhere in it and without pictures it holds but does not
show (``app.domains.media.container``)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from pydantic import ValidationError

from app.domains.media.container import MIB, hidden_seconds, names_a_place, require_plain
from app.domains.media.copies import CopyMaker
from app.domains.media.declarations import FORMATS, MediaKind
from app.domains.media.errors import MediaRejected, SandboxResultInvalid
from app.domains.media.jobs import MediaJobKind
from app.domains.media.sandbox_jobs import RESULT_SLACK_SECONDS
from app.domains.media.spool import SandboxRun, SpoolFile
from app.media_sandbox import video_copy
from app.media_sandbox.limits import PROBE_LIMITS
from app.media_sandbox.probe import ProbeReport, check_probe
from app.media_sandbox.protocol import VIDEO_COPY_OUTPUT, JobResult, ProbeStep, SandboxLimits, VideoCopyStep

VIDEO_INPUT: Final = "video"
# A trim on a phone hides what it cuts and keeps it in the file. The copy leaves most of that out, but a film
# starts at a whole picture, and those are up to a few seconds apart.
HIDDEN_LIMIT_S: Final = 3.0


def copy_steps(extension: str) -> tuple[ProbeStep, VideoCopyStep]:
    """The sandbox job of a video stored with ``extension``: its probe, then the copy of the same kind."""
    spec = FORMATS.get(extension)
    if spec is None or spec.kind is not MediaKind.VIDEO:
        raise MediaRejected("VIDEO_SOURCE_INVALID")
    return (
        ProbeStep.model_validate(
            {"op": "probe", "input": VIDEO_INPUT, "demuxer": spec.demuxer, "expected_kind": "VIDEO"}
        ),
        VideoCopyStep.model_validate({"op": "video_copy", "input": VIDEO_INPUT, "container": extension}),
    )


def _report(raw: object) -> ProbeReport:
    details: Mapping[str, Any] = raw if isinstance(raw, dict) else {}
    try:
        report = ProbeReport.model_validate(
            {name: value for name, value in details.items() if name not in ("reasons", "warnings")}
        )
    except ValidationError:
        raise SandboxResultInvalid("the probe of a video does not follow the protocol") from None
    if check_probe(report, "VIDEO", SandboxLimits()):
        raise SandboxResultInvalid("a passed video fails the limits")
    return report


def judged_copy(result: JobResult) -> tuple[int, int]:
    """How large the copy is shown. Raises ``MediaRejected`` with the code of a step that failed,
    ``SandboxResultInvalid`` when a passed copy is another film."""
    probed, made = result.steps
    for step in (probed, made):
        if not step.ok:
            raise MediaRejected(step.code)
    copy = _report(made.report.get("output"))
    if not video_copy.is_same_film(_report(probed.report), copy):
        raise SandboxResultInvalid("the copy of a video is another film")
    if copy.display_width is None or copy.display_height is None:
        raise SandboxResultInvalid("a passed video has no size")
    return copy.display_width, copy.display_height


def accepted_copy(run: SandboxRun) -> tuple[SpoolFile, tuple[int, int]]:
    """The copy of a job that passed (the worker's own copy of the output), and how large it is shown."""
    size = judged_copy(run.result)
    output = run.outputs[VIDEO_COPY_OUTPUT]  # the spool accepts no other output of a copy that passed
    require_plain(output.handle)
    if names_a_place(output.handle):
        # Nothing is wrong with the sandbox: this video says it where no copy can leave it out.
        raise MediaRejected("VIDEO_PLACE_LEFT")
    if hidden_seconds(output.handle) > HIDDEN_LIMIT_S:
        raise MediaRejected("VIDEO_HIDES_PICTURES")
    return output, size


VIDEO: Final = CopyMaker(
    kind="VIDEO",
    job=MediaJobKind.COPY_VIDEO,
    input=VIDEO_INPUT,
    # The copy is probed as well.
    wait_seconds=2 * PROBE_LIMITS.timeout_s + video_copy.COPY_LIMITS.timeout_s + RESULT_SLACK_SECONDS,
    # The sandbox's output and the worker's private copy of it, each about as large as the video.
    room=lambda size: 2 * (size + 16 * MIB),
    steps=copy_steps,
    accepted=accepted_copy,
    extension=lambda extension: extension,
    content_type=lambda extension: FORMATS[extension].mime,
)

__all__ = ["VIDEO", "copy_steps", "judged_copy"]

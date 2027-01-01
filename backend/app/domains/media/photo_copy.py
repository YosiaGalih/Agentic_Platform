"""How the copy of a photo that goes out is made and what is accepted as one (docs/phase-8/DESIGN.md
section 8; the job itself: ``app.domains.media.copies``).

The sandbox draws it. The worker reads the probe against the limits again, and the copy must be one plain
baseline JPEG and nothing else (``app.domains.media.jpeg``), of exactly the size the probe asks for, with
nothing that looks like a web page."""

from __future__ import annotations

from typing import Final

from pydantic import ValidationError

from app.domains.media import magic
from app.domains.media.copies import CopyMaker
from app.domains.media.declarations import FORMATS, MediaKind
from app.domains.media.errors import MediaRejected, SandboxResultInvalid
from app.domains.media.jobs import MediaJobKind
from app.domains.media.jpeg import picture_size
from app.domains.media.sandbox_jobs import RESULT_SLACK_SECONDS, head_of
from app.domains.media.spool import SandboxRun, SpoolFile
from app.media_sandbox import photo
from app.media_sandbox.limits import PROBE_LIMITS
from app.media_sandbox.probe import ProbeReport, check_probe
from app.media_sandbox.protocol import PHOTO_OUTPUT, JobResult, PhotoCopyStep, ProbeStep, SandboxLimits

PHOTO_INPUT: Final = "photo"
# The sandbox's output and the worker's private copy of it.
PHOTO_ROOM_BYTES: Final = 2 * photo.OUTPUT_LIMIT_BYTES


def copy_steps(extension: str) -> tuple[ProbeStep, PhotoCopyStep]:
    """The sandbox job of a photo stored with ``extension``: its probe, then the copy."""
    spec = FORMATS.get(extension)
    if spec is None or spec.kind is not MediaKind.IMAGE:
        raise MediaRejected("PHOTO_SOURCE_INVALID")
    common = {"input": PHOTO_INPUT, "demuxer": spec.demuxer}
    return (
        ProbeStep.model_validate({"op": "probe", **common, "expected_kind": "IMAGE"}),
        PhotoCopyStep.model_validate({"op": "photo_copy", **common}),
    )


def judged_copy(result: JobResult) -> tuple[int, int]:
    """The size the copy must have, from the probe as this side reads it. Raises ``MediaRejected`` with the
    code of a step that failed, ``SandboxResultInvalid`` when a passed probe fails the limits."""
    probed, made = result.steps
    if not probed.ok:
        raise MediaRejected(probed.code)
    if not made.ok:
        raise MediaRejected(made.code)
    details = {name: value for name, value in probed.report.items() if name not in ("reasons", "warnings")}
    try:
        report = ProbeReport.model_validate(details)
    except ValidationError:
        raise SandboxResultInvalid("the probe of the photo does not follow the protocol") from None
    if check_probe(report, "IMAGE", SandboxLimits()):
        raise SandboxResultInvalid("a passed photo fails the limits")
    if report.display_width is None or report.display_height is None:
        raise SandboxResultInvalid("a passed photo has no size")
    return photo.copy_size(report.display_width, report.display_height)


def accepted_copy(run: SandboxRun) -> tuple[SpoolFile, tuple[int, int]]:
    """The copy of a job that passed (the worker's own copy of the output), and its size."""
    size = judged_copy(run.result)
    output = run.outputs[PHOTO_OUTPUT]  # the spool accepts no other output of a copy that passed
    if picture_size(output.handle) != size:
        raise SandboxResultInvalid("photo.jpg is not of the size its photo asks for")
    if magic.has_markup(head_of(output.handle)):
        raise SandboxResultInvalid("photo.jpg looks like a web page")
    return output, size


PHOTO: Final = CopyMaker(
    kind="PHOTO",
    job=MediaJobKind.COPY_PHOTO,
    input=PHOTO_INPUT,
    wait_seconds=PROBE_LIMITS.timeout_s + photo.COPY_LIMITS.timeout_s + RESULT_SLACK_SECONDS,
    room=lambda _size: PHOTO_ROOM_BYTES,
    steps=copy_steps,
    accepted=accepted_copy,
    extension=lambda _extension: "jpg",
    content_type=lambda _extension: "image/jpeg",
)

__all__ = ["PHOTO", "copy_steps", "judged_copy"]

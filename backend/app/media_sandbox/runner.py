"""The sandbox process: ``python -m app.media_sandbox.runner`` (service ``media-sandbox``).

It watches ``<spool>/jobs/*/job.json``, claims one job at a time (``claim``, created with ``O_CREAT|O_EXCL``),
validates the job, runs its steps in order and writes ``result.json`` atomically (temporary file, rename). A
step that fails stops the job: later steps are reported as ``SKIPPED``. Every job gets a result, even an
invalid one (``JOB_INVALID``) or one that hit an unexpected error (``SANDBOX_ERROR``), so the dispatcher never
waits for nothing. A client preview (Phase 4) re-encodes a probed version with its watermarks
(``app.media_sandbox.preview``), a scene document (Phase 7) is drawn by a program of its own
(``app.media_sandbox.scene_step``), and music is put under a finished video
(``app.media_sandbox.soundtrack``). A decode after a probe of the same input gets at most three times the
probed duration (at least a minute) within the job's own cap: software decoding runs faster than real time, so
a slower decode is a decoder stuck on hostile input, and it must not hold the sandbox for the whole cap. After
a decode, the derivatives of a video are timed by the decoded duration, not by the one the headers claim.

Nothing the job file says is trusted beyond its validated fields: input files must be regular files (not
links) inside ``in/``; outputs are written under fixed names into ``out/`` and reported only if they are
regular files with a single link, created by this run.

The dispatcher removes a job's directory whenever it stops waiting for the job (its timeout, a lost lease, a
restart). The runner watches the directory it claimed (``JobWatch``): between steps, and about once a second
while a tool runs, so the tool of an abandoned job is stopped at once and no result is written. Without that,
an abandoned decode held the sandbox until its limit while every upload claimed meanwhile timed out. A job
directory that vanishes, or a result that cannot be written, is logged and never stops the sandbox.
"""

from __future__ import annotations

import contextlib
import errno
import functools
import json
import math
import os
import re
import signal
import stat
import sys
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType, MappingProxyType
from typing import Any

from pydantic import ValidationError

from app.media_sandbox import (
    commands,
    derivatives,
    photo,
    preview,
    qa,
    render,
    scene_step,
    soundtrack,
    video_copy,
)
from app.media_sandbox.decode import DecodeReport, check_decode, parse_progress
from app.media_sandbox.files import OutputInvalid, fresh_output, is_directory, is_regular, written_output
from app.media_sandbox.limits import (
    DERIVATIVE_LIMITS,
    PROBE_LIMITS,
    VERSION_LIMITS,
    Execute,
    decode_limits,
    failure_code,
    run_process,
    stderr_excerpt,
)
from app.media_sandbox.probe import ProbeReport, check_probe, parse_probe, probe_argv, warnings
from app.media_sandbox.protocol import (
    JOB_FILE,
    JOBS_DIR,
    MAX_JOB_FILE_BYTES,
    MAX_RESULT_FILE_BYTES,
    PROTOCOL_VERSION,
    DecodeStep,
    DerivativesStep,
    JobEnvelope,
    JobLayout,
    JobResult,
    OutputFile,
    PhotoCopyStep,
    PreviewStep,
    ProbeStep,
    QaStep,
    RenderStep,
    SandboxLimits,
    SceneStillsStep,
    SceneVideoStep,
    SoundtrackStep,
    StepResult,
    VideoCopyStep,
)

POLL_INTERVAL_SECONDS = 0.5
HEARTBEAT_INTERVAL_SECONDS = 5.0
DECODE_MIN_TIMEOUT_SECONDS = 60
DECODE_TIME_FACTOR = 3
# Where renders write their filtergraphs and overlay texts: the sandbox's own tmpfs, which the dispatcher
# cannot reach (``app.media_sandbox.render``).
DEFAULT_SCRATCH_DIR = Path("/tmp")  # noqa: S108  # nosec B108  # the container's private tmpfs
_VERSION = re.compile(r"^(?:ffmpeg|ffprobe) version (\S{1,64})")
_TOOL_VERSION = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}$")
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC

Check = Callable[[], None]
# Builds the tools of one job from the job's check, which ``run_process`` calls about once a second while a
# tool runs (``main`` adds the heartbeat to it).
Executor = Callable[[Check], Execute]


class JobInvalid(Exception):
    pass


class JobAbandoned(Exception):
    """The dispatcher no longer waits for the job: its directory was emptied, removed or replaced."""


def _log(event: str, **fields: Any) -> None:
    record = {"ts": datetime.now(UTC).isoformat(), "event": event, **fields}
    print(json.dumps(record, sort_keys=True), flush=True)  # the sandbox logs JSON lines to stdout


def job_id_of(directory: Path) -> uuid.UUID | None:
    """The job id a directory is named after, in canonical form; ``None`` for any other name."""
    try:
        job_id = uuid.UUID(directory.name)
    except ValueError:
        return None
    return job_id if str(job_id) == directory.name else None


def _os_error(exc: OSError) -> str:
    """An OS error for the log: its errno name (``ENOSPC``), else its class."""
    return errno.errorcode.get(exc.errno or 0, type(exc).__name__)


def _nothing() -> None:
    return None


class JobWatch:
    """Whether the dispatcher still waits for a claimed job.

    The directory is opened once, right after the claim. The job is abandoned once its job file is gone
    from that directory (``SpoolClient.remove`` empties a directory before it removes it) or the directory's
    name no longer leads to it. Use it as a context manager: it holds the directory open."""

    def __init__(self, directory: Path) -> None:
        self._path = directory
        self._fd = os.open(directory, _DIRECTORY_FLAGS)
        info = os.fstat(self._fd)
        self._identity = (info.st_dev, info.st_ino)

    def __enter__(self) -> JobWatch:
        return self

    def __exit__(self, *exc_info: object) -> None:
        os.close(self._fd)

    def abandoned(self) -> bool:
        try:
            os.stat(JOB_FILE, dir_fd=self._fd, follow_symlinks=False)
            named = os.stat(self._path, follow_symlinks=False)
        except OSError:
            return True
        return (named.st_dev, named.st_ino) != self._identity

    def check(self) -> None:
        """Raise ``JobAbandoned`` once nobody waits for the job."""
        if self.abandoned():
            raise JobAbandoned()


def read_job(layout: JobLayout, job_id: uuid.UUID) -> JobEnvelope:
    try:
        # O_NONBLOCK: opening a FIFO planted as job.json must not hang the sandbox (fstat refuses it below).
        descriptor = os.open(layout.job_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as exc:
        raise JobInvalid("job.json cannot be opened") from exc
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise JobInvalid("job.json is not a regular file")
        data = os.read(descriptor, MAX_JOB_FILE_BYTES + 1)
    finally:
        os.close(descriptor)
    if len(data) > MAX_JOB_FILE_BYTES:
        raise JobInvalid("job.json is too large")
    try:
        envelope = JobEnvelope.model_validate_json(data)
    except ValidationError as exc:
        raise JobInvalid("job.json does not match the protocol") from exc
    if envelope.job_id != job_id:
        raise JobInvalid("job.json names another job")
    return envelope


def _step_result(op: str, code: str, report: Mapping[str, Any] | None = None, **extra: Any) -> StepResult:
    return StepResult.model_validate(
        {"op": op, "ok": code == "OK", "code": code, "report": dict(report or {}), **extra}
    )


def _probe(
    step: ProbeStep, source: Path, limits: SandboxLimits, execute: Execute
) -> tuple[StepResult, ProbeReport | None]:
    run = execute(probe_argv(source, step.demuxer, step.expected_kind), PROBE_LIMITS)
    failure = failure_code(run, "PROBE")
    if failure is None:
        try:
            raw = json.loads(run.stdout)
        except ValueError:
            failure = "PROBE_FAILED"
        else:
            if not isinstance(raw, dict):
                failure = "PROBE_FAILED"
    if failure is not None:
        return _step_result("probe", failure, {"error": stderr_excerpt(run.stderr)}), None
    report = parse_probe(raw, step.expected_kind)
    reasons = check_probe(report, step.expected_kind, limits)
    details = {**report.model_dump(mode="json"), "reasons": reasons, "warnings": warnings(report)}
    return _step_result("probe", reasons[0] if reasons else "OK", details), (None if reasons else report)


def decode_timeout(step: DecodeStep, report: ProbeReport | None) -> int:
    """The job's cap, lowered to ``DECODE_TIME_FACTOR`` times the probed duration (at least a minute)."""
    if report is None or not report.duration_s:
        return step.timeout_s
    scaled = max(DECODE_MIN_TIMEOUT_SECONDS, math.ceil(DECODE_TIME_FACTOR * report.duration_s))
    return min(step.timeout_s, scaled)


def _decode(
    step: DecodeStep, source: Path, report: ProbeReport | None, limits: SandboxLimits, execute: Execute
) -> tuple[StepResult, DecodeReport | None]:
    argv = commands.decode_argv(source, step.demuxer, commands.max_pixels(step.kind, limits))
    run = execute(argv, decode_limits(decode_timeout(step, report)))
    failure = failure_code(run, "DECODE")
    # Section 8: a decode passes only with no error at all (ffmpeg logs at the "error" level only).
    if failure is None and run.stderr.strip():
        failure = "DECODE_FAILED"
    if failure is not None:
        return _step_result("decode", failure, {"error": stderr_excerpt(run.stderr)}), None
    decoded = parse_progress(run.stdout)
    if decoded is None:
        return _step_result("decode", "DECODE_FAILED", {"error": "no final progress report"}), None
    reasons = check_decode(decoded, step.kind, step.demuxer, limits)
    details = {**decoded.model_dump(mode="json"), "reasons": reasons}
    return _step_result("decode", reasons[0] if reasons else "OK", details), (None if reasons else decoded)


def _derivatives(
    step: DerivativesStep,
    source: Path,
    layout: JobLayout,
    report: ProbeReport,
    limits: SandboxLimits,
    execute: Execute,
) -> StepResult:
    builders = []
    if step.kind in ("VIDEO", "IMAGE"):
        builders.append((derivatives.THUMBNAIL_NAME, derivatives.thumbnail_argv))
    if step.kind == "VIDEO":
        builders.append((derivatives.PREVIEW_NAME, derivatives.preview_argv))
    budget = commands.max_pixels(step.kind, limits)
    outputs: list[OutputFile] = []
    try:
        for name, build in builders:
            target = fresh_output(layout, name)
            run = execute(build(source, target, step.demuxer, report, budget), DERIVATIVE_LIMITS)
            failure = failure_code(run, "DERIVATIVE")
            if failure is not None:
                return _step_result(
                    "derivatives", failure, {"output": name, "error": stderr_excerpt(run.stderr)}
                )
            output = written_output(target)
            if output.size > derivatives.MAX_OUTPUT_BYTES[name]:
                return _step_result(
                    "derivatives", "DERIVATIVE_TOO_LARGE", {"output": name, "size": output.size}
                )
            outputs.append(output)
    except (OutputInvalid, FileNotFoundError) as exc:
        return _step_result("derivatives", "OUTPUT_INVALID", {"error": str(exc)[:200]})
    return _step_result("derivatives", "OK", outputs=tuple(o.model_dump() for o in outputs))


def process_job_dir(
    job_dir: Path,
    *,
    execute: Execute,
    tool_versions: Mapping[str, str] = MappingProxyType({}),
    check: Check = _nothing,
    scratch_root: Path = DEFAULT_SCRATCH_DIR,
) -> JobResult:
    """Run one claimed job and return its result (the caller writes it). ``job_dir`` must be named after a job
    id; ``execute`` runs one argv under limits (``limits.run_process`` in the container, a fake in tests).
    ``check`` runs before every step (and between the processes of a render) and raises ``JobAbandoned`` once
    nobody waits for the job. ``scratch_root`` holds the private files of a render."""
    job_id = job_id_of(job_dir)
    if job_id is None:
        raise ValueError("a job directory is named after its job id")
    layout = JobLayout(job_dir)
    versions = dict(tool_versions)
    try:
        envelope = read_job(layout, job_id)
    except JobInvalid as exc:
        _log("sandbox.job_invalid", job_id=str(job_id), reason=str(exc))
        return JobResult(version=PROTOCOL_VERSION, job_id=job_id, code="JOB_INVALID", tool_versions=versions)

    results: list[StepResult] = []
    probes: dict[str, ProbeReport] = {}
    decodes: dict[str, DecodeReport] = {}
    for step in envelope.steps:
        check()
        if results and not results[-1].ok:
            results.append(_step_result(step.op, "SKIPPED"))
            continue
        if isinstance(step, RenderStep):  # the only step of its job (JobEnvelope)
            results.append(
                render.run_render(step, layout, envelope.limits, execute, check, scratch_root=scratch_root)
            )
            continue
        source = layout.input(step.input)
        inputs = [source, *([layout.input(step.music)] if isinstance(step, SoundtrackStep) else [])]
        if not (is_directory(layout.input_dir) and all(is_regular(path) for path in inputs)):
            results.append(_step_result(step.op, "INPUT_MISSING"))
            continue
        if isinstance(step, ProbeStep):
            result, report = _probe(step, source, envelope.limits, execute)
            if report is not None:
                probes[step.input] = report
        elif isinstance(step, DecodeStep):
            probed = probes.get(step.input)
            result, decoded = _decode(step, source, probed, envelope.limits, execute)
            if decoded is not None:
                decodes[step.input] = decoded
            if probed is not None and decoded is not None and step.kind != "IMAGE":
                probes[step.input] = probed.model_copy(update={"duration_s": decoded.duration_s})
        elif isinstance(step, QaStep):
            # The envelope guarantees an earlier probe and decode of this input; both passed, or this step was
            # skipped.
            result = qa.run_qa(step, source, decodes.get(step.input), envelope.limits, execute)
        elif isinstance(step, SceneStillsStep | SceneVideoStep):  # the only step of its job (JobEnvelope)
            result = scene_step.run_scene_step(step, source, layout, execute)
        elif isinstance(step, SoundtrackStep):  # the only step of its job (JobEnvelope)
            result = soundtrack.run_soundtrack(step, layout, envelope.limits, execute)
        elif isinstance(step, PreviewStep):
            # The envelope makes a preview the step after the probe of its version, which passed.
            result = preview.run_preview(
                step, layout, probes[step.input], envelope.limits, execute, check, scratch_root=scratch_root
            )
        elif isinstance(step, PhotoCopyStep):
            # The envelope makes a copy the step after the probe of its photo, which passed.
            result = photo.run_photo_copy(step, source, layout, probes[step.input], envelope.limits, execute)
        elif isinstance(step, VideoCopyStep):
            # And a copy of a video the step after the probe of its video.
            result = video_copy.run_video_copy(
                step, source, layout, probes[step.input], envelope.limits, execute
            )
        else:
            # The envelope guarantees an earlier probe of this input; it passed, or this step was skipped.
            result = _derivatives(step, source, layout, probes[step.input], envelope.limits, execute)
        results.append(result)
    return JobResult(
        version=PROTOCOL_VERSION, job_id=job_id, code="OK", steps=tuple(results), tool_versions=versions
    )


def write_result(layout: JobLayout, result: JobResult) -> None:
    data = result.model_dump_json().encode()
    if len(data) > MAX_RESULT_FILE_BYTES:
        trimmed = [step.model_copy(update={"report": {}}) for step in result.steps]
        data = result.model_copy(update={"steps": tuple(trimmed)}).model_dump_json().encode()
    temporary = layout.directory / f".result.{os.getpid()}.tmp"
    descriptor = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o660
    )
    try:
        os.write(descriptor, data)
    finally:
        os.close(descriptor)
    os.replace(temporary, layout.result_file)


def claim(layout: JobLayout) -> bool:
    """Take the job: ``claim`` is created exclusively, so one sandbox runs it. False when another sandbox was
    faster, or when the job cannot be claimed (its directory went away, for one)."""
    try:
        descriptor = os.open(
            layout.claim_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o660
        )
    except FileExistsError:
        return False
    except OSError as exc:
        _log("sandbox.claim_failed", job_id=layout.directory.name, error=_os_error(exc))
        return False
    try:
        with contextlib.suppress(OSError):  # who took the job and when, for people reading the spool
            os.write(descriptor, f"{os.getpid()} {datetime.now(UTC).isoformat()}\n".encode())
    finally:
        os.close(descriptor)
    return True


def pending_jobs(spool: Path) -> list[JobLayout]:
    """Unclaimed jobs with a job file, oldest first. Links, oddly named entries and entries removed while they
    are listed are ignored."""
    jobs_dir = spool / JOBS_DIR
    if not is_directory(jobs_dir):
        return []
    try:
        entries = list(os.scandir(jobs_dir))
    except OSError:
        return []
    found = []
    for entry in entries:
        directory = Path(entry.path)
        if job_id_of(directory) is None or not entry.is_dir(follow_symlinks=False):
            continue
        layout = JobLayout(directory)
        if (
            not is_regular(layout.job_file)
            or os.path.lexists(layout.claim_file)
            or os.path.lexists(layout.result_file)
        ):
            continue
        try:
            found.append((entry.stat(follow_symlinks=False).st_mtime, layout))
        except OSError:
            continue
    return [layout for _, layout in sorted(found, key=lambda item: item[0])]


def _results_of(
    layout: JobLayout,
    job_id: uuid.UUID,
    *,
    execute: Execute,
    check: Check,
    tool_versions: Mapping[str, str],
    scratch_root: Path,
) -> JobResult:
    try:
        return process_job_dir(
            layout.directory,
            execute=execute,
            tool_versions=tool_versions,
            check=check,
            scratch_root=scratch_root,
        )
    except JobAbandoned:
        raise
    except Exception as exc:  # noqa: BLE001 - every claimed job gets a result, whatever went wrong
        _log("sandbox.job_error", job_id=str(job_id), error=type(exc).__name__)
        return JobResult(
            version=PROTOCOL_VERSION,
            job_id=job_id,
            code="SANDBOX_ERROR",
            tool_versions=dict(tool_versions),
        )


def _elapsed_ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def run_once(
    spool: Path,
    *,
    executor: Executor,
    tool_versions: Mapping[str, str],
    scratch_root: Path = DEFAULT_SCRATCH_DIR,
) -> uuid.UUID | None:
    """Claim and run the oldest pending job; returns its id, or ``None`` when there was nothing to do.

    A job the dispatcher abandons (``JobWatch``) is dropped as soon as the check sees it: the running tool is
    stopped, no later step runs and no result is written. A result that cannot be written is only logged; the
    dispatcher times the job out."""
    for layout in pending_jobs(spool):
        job_id = job_id_of(layout.directory)
        if job_id is None or not claim(layout):
            continue  # another sandbox was faster, or the job is gone
        started = time.monotonic()
        try:
            watch = JobWatch(layout.directory)
        except OSError:
            _log("sandbox.job_abandoned", job_id=str(job_id), duration_ms=_elapsed_ms(started))
            return job_id
        with watch:
            try:
                result = _results_of(
                    layout,
                    job_id,
                    execute=executor(watch.check),
                    check=watch.check,
                    tool_versions=tool_versions,
                    scratch_root=scratch_root,
                )
                watch.check()
                write_result(layout, result)
            except JobAbandoned:
                _log("sandbox.job_abandoned", job_id=str(job_id), duration_ms=_elapsed_ms(started))
                return job_id
            except OSError as exc:
                _log("sandbox.result_not_written", job_id=str(job_id), error=_os_error(exc))
                return job_id
        _log(
            "sandbox.job_done",
            job_id=str(job_id),
            code=result.code,
            steps=[f"{step.op}:{step.code}" for step in result.steps],
            duration_ms=_elapsed_ms(started),
        )
        return job_id
    return None


def detect_tool_versions(execute: Execute) -> dict[str, str]:
    versions = {}
    for name, binary in (("ffmpeg", commands.FFMPEG), ("ffprobe", commands.FFPROBE)):
        run = execute(commands.version_argv(binary), VERSION_LIMITS)
        first_line = run.stdout.decode("ascii", errors="replace").splitlines()[:1]
        match = _VERSION.match(first_line[0]) if first_line and run.succeeded else None
        if match is None or not _TOOL_VERSION.match(match[1]):
            raise RuntimeError(f"{name} -version did not report a version")
        versions[name] = match[1]
    return versions


class _Heartbeat:
    def __init__(self, path: str | None) -> None:
        self.path = path
        self.last = 0.0

    def __call__(self) -> None:
        now = time.monotonic()
        if self.path and now - self.last >= HEARTBEAT_INTERVAL_SECONDS:
            Path(self.path).touch()
            self.last = now


def main() -> int:
    spool = Path(os.environ.get("MEDIA_SPOOL_DIR", "/spool"))
    scratch_root = Path(os.environ.get("SANDBOX_SCRATCH_DIR", str(DEFAULT_SCRATCH_DIR)))
    heartbeat = _Heartbeat(os.environ.get("SANDBOX_HEARTBEAT_FILE"))
    os.umask(0o007)  # outputs are shared with the dispatcher through the spool group, nobody else
    stopping = False

    def stop(signum: int, frame: FrameType | None) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def executor(check: Check) -> Execute:
        """The tools of one job: every tick touches the heartbeat, then stops the tool if the job was
        abandoned."""

        def tick() -> None:
            heartbeat()
            check()

        return functools.partial(run_process, on_tick=tick)

    tool_versions = detect_tool_versions(functools.partial(run_process, on_tick=heartbeat))
    _log("sandbox.started", spool=str(spool), tools=tool_versions, protocol=PROTOCOL_VERSION)
    while not stopping:
        heartbeat()
        if run_once(spool, executor=executor, tool_versions=tool_versions, scratch_root=scratch_root) is None:
            time.sleep(POLL_INTERVAL_SECONDS)
    _log("sandbox.stopped")
    return 0


if __name__ == "__main__":  # pragma: no cover - the container entry point
    with contextlib.suppress(KeyboardInterrupt):
        sys.exit(main())

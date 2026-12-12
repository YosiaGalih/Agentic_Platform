"""The sandbox process: ``python -m app.media_sandbox.runner`` (service ``media-sandbox``).

It watches ``<spool>/jobs/*/job.json``, claims one job at a time (``claim``, created with ``O_CREAT|O_EXCL``),
validates the job, runs its steps in order and writes ``result.json`` atomically (temporary file, rename).
A step that fails stops the job: later steps are reported as ``SKIPPED``. Every job gets a result, even an
invalid one (``JOB_INVALID``) or one that hit an unexpected error (``SANDBOX_ERROR``), so the dispatcher never
waits for nothing. A decode after a probe of the same input gets at most three times the probed duration (at
least a minute) within the job's own cap: software decoding runs faster than real time, so a slower decode is
a decoder stuck on hostile input, and it must not hold the sandbox for the whole cap. After a decode, the
derivatives of a video are timed by the decoded duration, not by the one the headers claim.

Nothing the job file says is trusted beyond its validated fields: input files must be regular files (not
links) inside ``in/``; outputs are written under fixed names into ``out/`` and reported only if they are
regular files with a single link, created by this run.
"""

from __future__ import annotations

import contextlib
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
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType, MappingProxyType
from typing import Any

from pydantic import ValidationError

from app.media_sandbox import commands, derivatives
from app.media_sandbox.decode import DecodeReport, check_decode, parse_progress
from app.media_sandbox.limits import (
    DERIVATIVE_LIMITS,
    PROBE_LIMITS,
    VERSION_LIMITS,
    CompletedRun,
    Execute,
    decode_limits,
    run_process,
)
from app.media_sandbox.probe import ProbeReport, check_probe, parse_probe, probe_argv, warnings
from app.media_sandbox.protocol import (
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
    ProbeStep,
    SandboxLimits,
    StepResult,
)

POLL_INTERVAL_SECONDS = 0.5
HEARTBEAT_INTERVAL_SECONDS = 5.0
DECODE_MIN_TIMEOUT_SECONDS = 60
DECODE_TIME_FACTOR = 3
_ADDRESS = re.compile(r" @ 0x[0-9a-f]+")
_UNPRINTABLE = re.compile(r"[^\x20-\x7e]")
_VERSION = re.compile(r"^(?:ffmpeg|ffprobe) version (\S{1,64})")
_TOOL_VERSION = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}$")


class JobInvalid(Exception):
    pass


class _OutputInvalid(Exception):
    pass


def _log(event: str, **fields: Any) -> None:
    record = {"ts": datetime.now(UTC).isoformat(), "event": event, **fields}
    print(json.dumps(record, sort_keys=True), flush=True)  # the sandbox logs JSON lines to stdout


def _excerpt(stderr: bytes) -> str:
    """The first error line, printable ASCII only and short: it ends up in logs and reports."""
    for line in stderr.decode("ascii", errors="replace").splitlines():
        cleaned = _UNPRINTABLE.sub("?", _ADDRESS.sub("", line)).strip()
        if cleaned:
            return cleaned[:200]
    return ""


def job_id_of(directory: Path) -> uuid.UUID | None:
    """The job id a directory is named after, in canonical form; ``None`` for any other name."""
    try:
        job_id = uuid.UUID(directory.name)
    except ValueError:
        return None
    return job_id if str(job_id) == directory.name else None


def _is_regular(path: Path) -> bool:
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except FileNotFoundError:
        return False


def _is_directory(path: Path) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except FileNotFoundError:
        return False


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


def _failed_run(run: CompletedRun, prefix: str) -> str | None:
    if run.timed_out:
        return f"{prefix}_TIMEOUT"
    if run.stdout_overflow:
        return f"{prefix}_OUTPUT_TOO_LARGE"
    if not run.succeeded:
        return f"{prefix}_FAILED"
    return None


def _probe(
    step: ProbeStep, source: Path, limits: SandboxLimits, execute: Execute
) -> tuple[StepResult, ProbeReport | None]:
    run = execute(probe_argv(source, step.demuxer, step.expected_kind), PROBE_LIMITS)
    failure = _failed_run(run, "PROBE")
    if failure is None:
        try:
            raw = json.loads(run.stdout)
        except ValueError:
            failure = "PROBE_FAILED"
        else:
            if not isinstance(raw, dict):
                failure = "PROBE_FAILED"
    if failure is not None:
        return _step_result("probe", failure, {"error": _excerpt(run.stderr)}), None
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
    failure = _failed_run(run, "DECODE")
    # Section 8: a decode passes only with no error at all (ffmpeg logs at the "error" level only).
    if failure is None and run.stderr.strip():
        failure = "DECODE_FAILED"
    if failure is not None:
        return _step_result("decode", failure, {"error": _excerpt(run.stderr)}), None
    decoded = parse_progress(run.stdout)
    if decoded is None:
        return _step_result("decode", "DECODE_FAILED", {"error": "no final progress report"}), None
    reasons = check_decode(decoded, step.kind, step.demuxer, limits)
    details = {**decoded.model_dump(mode="json"), "reasons": reasons}
    return _step_result("decode", reasons[0] if reasons else "OK", details), (None if reasons else decoded)


def _fresh_output(layout: JobLayout, name: str) -> Path:
    if not _is_directory(layout.output_dir):
        raise _OutputInvalid("out/ is not a directory")
    target = layout.output(name)
    if os.path.lexists(target):
        raise _OutputInvalid(f"{name} already exists")
    return target


def _written_output(target: Path) -> OutputFile:
    info = os.lstat(target)  # never follows a link
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size == 0:
        raise _OutputInvalid(f"{target.name} is not a regular file of its own")
    return OutputFile(name=target.name, size=info.st_size)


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
            target = _fresh_output(layout, name)
            run = execute(build(source, target, step.demuxer, report, budget), DERIVATIVE_LIMITS)
            failure = _failed_run(run, "DERIVATIVE")
            if failure is not None:
                return _step_result("derivatives", failure, {"output": name, "error": _excerpt(run.stderr)})
            output = _written_output(target)
            if output.size > derivatives.MAX_OUTPUT_BYTES[name]:
                details = {"output": name, "size": output.size}
                return _step_result("derivatives", "DERIVATIVE_TOO_LARGE", details)
            outputs.append(output)
    except (_OutputInvalid, FileNotFoundError) as exc:
        return _step_result("derivatives", "OUTPUT_INVALID", {"error": str(exc)[:200]})
    return _step_result("derivatives", "OK", outputs=tuple(o.model_dump() for o in outputs))


def process_job_dir(
    job_dir: Path,
    *,
    execute: Execute,
    tool_versions: Mapping[str, str] = MappingProxyType({}),
) -> JobResult:
    """Run one claimed job and return its result (the caller writes it). ``job_dir`` must be named after a job
    id; ``execute`` runs one argv under limits (``limits.run_process`` in the container, a fake in tests)."""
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
    for step in envelope.steps:
        if results and not results[-1].ok:
            results.append(_step_result(step.op, "SKIPPED"))
            continue
        source = layout.input(step.input)
        if not (_is_directory(layout.input_dir) and _is_regular(source)):
            results.append(_step_result(step.op, "INPUT_MISSING"))
            continue
        if isinstance(step, ProbeStep):
            result, report = _probe(step, source, envelope.limits, execute)
            if report is not None:
                probes[step.input] = report
        elif isinstance(step, DecodeStep):
            probed = probes.get(step.input)
            result, decoded = _decode(step, source, probed, envelope.limits, execute)
            if probed is not None and decoded is not None and step.kind != "IMAGE":
                probes[step.input] = probed.model_copy(update={"duration_s": decoded.duration_s})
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
    try:
        descriptor = os.open(layout.claim_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o660)
    except FileExistsError:
        return False
    try:
        os.write(descriptor, f"{os.getpid()} {datetime.now(UTC).isoformat()}\n".encode())
    finally:
        os.close(descriptor)
    return True


def pending_jobs(spool: Path) -> list[JobLayout]:
    """Unclaimed jobs with a job file, oldest first. Links and oddly named entries are ignored."""
    jobs_dir = spool / JOBS_DIR
    if not _is_directory(jobs_dir):
        return []
    found = []
    for entry in os.scandir(jobs_dir):
        directory = Path(entry.path)
        if job_id_of(directory) is None or not entry.is_dir(follow_symlinks=False):
            continue
        layout = JobLayout(directory)
        if (
            _is_regular(layout.job_file)
            and not os.path.lexists(layout.claim_file)
            and not os.path.lexists(layout.result_file)
        ):
            found.append((entry.stat(follow_symlinks=False).st_mtime, layout))
    return [layout for _, layout in sorted(found, key=lambda item: item[0])]


def run_once(spool: Path, *, execute: Execute, tool_versions: Mapping[str, str]) -> uuid.UUID | None:
    """Claim and run the oldest pending job; returns its id, or ``None`` when there was nothing to do."""
    for layout in pending_jobs(spool):
        job_id = job_id_of(layout.directory)
        if job_id is None or not claim(layout):
            continue  # another sandbox was faster
        started = time.monotonic()
        try:
            result = process_job_dir(layout.directory, execute=execute, tool_versions=tool_versions)
        except Exception as exc:  # noqa: BLE001 - every claimed job gets a result, whatever went wrong
            _log("sandbox.job_error", job_id=str(job_id), error=type(exc).__name__)
            result = JobResult(
                version=PROTOCOL_VERSION,
                job_id=job_id,
                code="SANDBOX_ERROR",
                tool_versions=dict(tool_versions),
            )
        write_result(layout, result)
        _log(
            "sandbox.job_done",
            job_id=str(job_id),
            code=result.code,
            steps=[f"{step.op}:{step.code}" for step in result.steps],
            duration_ms=round((time.monotonic() - started) * 1000),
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
    heartbeat = _Heartbeat(os.environ.get("SANDBOX_HEARTBEAT_FILE"))
    os.umask(0o007)  # outputs are shared with the dispatcher through the spool group, nobody else
    stopping = False

    def stop(signum: int, frame: FrameType | None) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    execute: Execute = functools.partial(run_process, on_tick=heartbeat)
    tool_versions = detect_tool_versions(execute)
    _log("sandbox.started", spool=str(spool), tools=tool_versions, protocol=PROTOCOL_VERSION)
    while not stopping:
        heartbeat()
        if run_once(spool, execute=execute, tool_versions=tool_versions) is None:
            time.sleep(POLL_INTERVAL_SECONDS)
    _log("sandbox.stopped")
    return 0


if __name__ == "__main__":  # pragma: no cover - the container entry point
    with contextlib.suppress(KeyboardInterrupt):
        sys.exit(main())

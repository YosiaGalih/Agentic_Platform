"""The media worker's side of the sandbox spool (docs/phase-2/DESIGN.md section 4; the protocol is in
``app.media_sandbox.protocol``).

The sandbox runs untrusted media through FFmpeg and must be assumed compromised. It shares the spool with the
media worker through the group ``kbt-media-spool``, and the layout gives it no more than the protocol needs::

    <root>/                   root:spool  3770  sticky: nobody renames or removes another user's entries
    <root>/jobs/              root:spool  3770
    <root>/jobs/<id>/         worker      3770  the sandbox adds ``claim`` and ``result.json``, nothing else
    <root>/jobs/<id>/in/      worker      2750  read-only for the sandbox; inputs are 0640
    <root>/jobs/<id>/out/     worker      3770  the sandbox writes its outputs here
    <root>/jobs/<id>/private/ worker      0700  copies of the outputs, out of the sandbox's reach
    <root>/sandbox-heartbeat  sandbox           touched every few seconds while the sandbox runs

The worker never follows a name the sandbox could have changed: directories are opened once with
``O_DIRECTORY|O_NOFOLLOW`` and files relative to them with ``O_NOFOLLOW``. Inputs are written, hashed, scanned
and stored through the descriptor that created them. An output is accepted only as a regular file with a
single link, of the size the result declares and within a cap; its bytes are then copied into ``private/``, so
what the worker checks and stores is exactly what it validated, whatever the sandbox does to its own file
later. A result that breaks the protocol in any way is ``SandboxResultInvalid``: nothing the sandbox produced
is used.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import stat
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import BinaryIO

from pydantic import ValidationError

from app.core.logging import get_logger
from app.domains.media.errors import SandboxResultInvalid, SandboxUnavailable, SpoolFull
from app.media_sandbox import derivatives, photo, video_copy
from app.media_sandbox import preview as client_preview
from app.media_sandbox.protocol import (
    CLAIM_FILE,
    INPUT_DIR,
    JOB_FILE,
    JOBS_DIR,
    MAX_RESULT_FILE_BYTES,
    MAX_STILLS_BYTES,
    OUTPUT_DIR,
    PHOTO_OUTPUT,
    PREVIEW_OUTPUT,
    RENDER_OUTPUT,
    RESULT_FILE,
    STILLS_OUTPUT,
    VIDEO_COPY_OUTPUT,
    DerivativesStep,
    JobEnvelope,
    JobResult,
    PhotoCopyStep,
    PreviewStep,
    RenderStep,
    SceneStillsStep,
    SceneVideoStep,
    SoundtrackStep,
    VideoCopyStep,
)
from app.media_sandbox.render import OUTPUT_LIMIT_BYTES

log = get_logger("kbt.media.spool")

HEARTBEAT_FILE = "sandbox-heartbeat"
HEARTBEAT_MAX_AGE_SECONDS = 30.0
CLAIM_TIMEOUT_SECONDS = 30.0  # the sandbox polls every 0.5 s and works on one job at a time
POLL_SECONDS = 0.25
DEFAULT_RESERVE_BYTES = 512 * 1024 * 1024  # never fill the spool to the last byte
PRIVATE_DIR = "private"

JOB_DIR_MODE = 0o3770
INPUT_DIR_MODE = 0o2750
OUTPUT_DIR_MODE = 0o3770
PRIVATE_DIR_MODE = 0o700
FILE_MODE = 0o640

# The outputs a successful derivatives step must report, by kind. A successful render reports its video alone.
EXPECTED_OUTPUTS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "VIDEO": frozenset({derivatives.THUMBNAIL_NAME, derivatives.PREVIEW_NAME}),
        "IMAGE": frozenset({derivatives.THUMBNAIL_NAME}),
        "AUDIO": frozenset(),
    }
)
RENDER_OUTPUTS = frozenset({RENDER_OUTPUT})
PREVIEW_OUTPUTS = frozenset({PREVIEW_OUTPUT})  # a client preview (Phase 4) reports its file alone
PHOTO_OUTPUTS = frozenset({PHOTO_OUTPUT})  # and the copy of a photo that goes out (Phase 8)
VIDEO_COPY_OUTPUTS = frozenset({VIDEO_COPY_OUTPUT})  # and the copy of a video that goes out (Phase 10)
STILLS_OUTPUTS = frozenset({STILLS_OUTPUT})  # and so do the drawings of a scene document (Phase 7)
# The most each output may weigh: the derivatives' own caps, and the render's (``-fs``).
MAX_OUTPUT_BYTES: Mapping[str, int] = MappingProxyType(
    {
        **derivatives.MAX_OUTPUT_BYTES,
        RENDER_OUTPUT: OUTPUT_LIMIT_BYTES,
        PREVIEW_OUTPUT: client_preview.OUTPUT_LIMIT_BYTES,
        STILLS_OUTPUT: MAX_STILLS_BYTES,
        PHOTO_OUTPUT: photo.OUTPUT_LIMIT_BYTES,
        VIDEO_COPY_OUTPUT: video_copy.OUTPUT_LIMIT_BYTES,
    }
)
# Room a job with derivatives needs besides its input: the derivatives and their private copies. A render
# job sizes its own room (``app.domains.media.render``).
OUTPUT_ALLOWANCE_BYTES = 2 * sum(derivatives.MAX_OUTPUT_BYTES.values())

_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
# The spool and its jobs directory: sticky (the sandbox cannot rename or delete what the worker made in them)
# and setgid (what the worker makes in them belongs to the spool group, which the sandbox is in).
_SPOOL_DIRECTORY_BITS = stat.S_ISVTX | stat.S_ISGID
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_CREATE_FLAGS = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
_TEMPORARY_JOB_FILE = ".job.json.tmp"
_COPY_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class SpoolFile:
    name: str
    size: int
    handle: BinaryIO  # the worker's own copy, positioned at 0; read it, never reopen a name


@dataclass(frozen=True)
class SandboxRun:
    result: JobResult
    outputs: Mapping[str, SpoolFile]


@dataclass
class Workspace:
    """One job directory, created and owned by the worker. Close it with ``SpoolClient.remove``."""

    job_id: uuid.UUID
    dir_fd: int
    in_fd: int
    out_fd: int
    private_fd: int
    files: list[BinaryIO] = field(default_factory=list)

    def create_input(self, name: str) -> BinaryIO:
        """A new, empty input file, open for writing and reading (0640: the sandbox may only read it)."""
        fd = os.open(name, _CREATE_FLAGS, 0o600, dir_fd=self.in_fd)
        os.fchmod(fd, FILE_MODE)
        return self.keep(os.fdopen(fd, "w+b"))

    def keep(self, handle: BinaryIO) -> BinaryIO:
        """Close ``handle`` with the workspace."""
        self.files.append(handle)
        return handle

    def close(self) -> None:
        for handle in self.files:
            with contextlib.suppress(OSError):
                handle.close()
        self.files.clear()
        for fd in (self.private_fd, self.out_fd, self.in_fd, self.dir_fd):
            with contextlib.suppress(OSError):
                os.close(fd)


def _exists(name: str, dir_fd: int) -> bool:
    try:
        os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def _make_directory(name: str, mode: int, *, dir_fd: int) -> int:
    os.mkdir(name, 0o700, dir_fd=dir_fd)
    fd = os.open(name, _DIRECTORY_FLAGS, dir_fd=dir_fd)
    os.fchmod(fd, mode)  # explicit: mkdir modes pass through the umask, which drops the shared bits
    return fd


def _read_result_bytes(fd: int) -> bytes:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_RESULT_FILE_BYTES:
        raise SandboxResultInvalid("result.json is not a regular file within the size limit")
    chunks = []
    remaining = MAX_RESULT_FILE_BYTES + 1
    while remaining > 0:
        chunk = os.read(fd, min(65_536, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    data = b"".join(chunks)
    if len(data) > MAX_RESULT_FILE_BYTES:
        raise SandboxResultInvalid("result.json is too large")
    return data


def _copy_exactly(source: int, target: BinaryIO, size: int) -> None:
    """Copy the first ``size`` bytes of ``source``, never more, and rewind the copy."""
    copied = 0
    while copied < size:
        chunk = os.pread(source, min(_COPY_CHUNK, size - copied), copied)
        if not chunk:
            raise SandboxResultInvalid("an output shrank while it was copied")
        target.write(chunk)
        copied += len(chunk)
    target.flush()
    target.seek(0)


def _log_cleanup_error(function: object, path: str, error: BaseException) -> None:
    log.warning("spool_cleanup_incomplete", entry=os.path.basename(path), error=type(error).__name__)


class SpoolClient:
    def __init__(
        self,
        root: Path,
        *,
        timeout_s: float,
        reserve_bytes: int = DEFAULT_RESERVE_BYTES,
        claim_timeout_s: float = CLAIM_TIMEOUT_SECONDS,
        poll_s: float = POLL_SECONDS,
    ) -> None:
        self.root = root
        self._jobs = root / JOBS_DIR
        self._timeout_s = timeout_s
        self._reserve_bytes = reserve_bytes
        self._claim_timeout_s = claim_timeout_s
        self._poll_s = poll_s

    # ------------------------------------------------------------------ health and space
    def sandbox_alive(self) -> bool:
        """The sandbox touched its heartbeat file in the spool recently (it is running and not stuck)."""
        try:
            info = os.stat(self.root / HEARTBEAT_FILE, follow_symlinks=False)
        except OSError:
            return False
        return stat.S_ISREG(info.st_mode) and time.time() - info.st_mtime < HEARTBEAT_MAX_AGE_SECONDS

    def ensure_space(self, bytes_needed: int) -> None:
        """Refuse (``SpoolFull``, retried later) before anything is copied when the spool cannot hold it."""
        try:
            stats = os.statvfs(self.root)
        except OSError:
            raise SandboxUnavailable("SPOOL_UNAVAILABLE") from None
        if stats.f_bavail * stats.f_frsize < bytes_needed + self._reserve_bytes:
            raise SpoolFull("SPOOL_FULL")

    def permission_problems(self) -> tuple[str, ...]:
        """Where the spool is weaker than the layout the sandbox's confinement relies on: the spool and its
        jobs directory are directories owned by root (or by this worker, never by the sandbox), sticky and
        setgid, and closed to others. A volume made before that layout keeps its old modes (see the
        MEDIA_OPERATIONS runbook)."""
        problems: list[str] = []
        for label, path in (("SPOOL", self.root), ("SPOOL_JOBS", self._jobs)):
            try:
                info = os.stat(path, follow_symlinks=False)
            except OSError:
                problems.append(f"{label}_MISSING")
                continue
            if not stat.S_ISDIR(info.st_mode):
                problems.append(f"{label}_NOT_A_DIRECTORY")
                continue
            if info.st_uid not in (0, os.geteuid()):
                problems.append(f"{label}_OWNER")
            if info.st_mode & _SPOOL_DIRECTORY_BITS != _SPOOL_DIRECTORY_BITS:
                problems.append(f"{label}_NOT_STICKY_SETGID")
            if info.st_mode & stat.S_IRWXO:
                problems.append(f"{label}_OPEN_TO_OTHERS")
        return tuple(problems)

    # ------------------------------------------------------------------ workspaces
    def open_workspace(self) -> Workspace:
        job_id = uuid.uuid4()
        opened: list[int] = []
        try:
            jobs_fd = os.open(self._jobs, _DIRECTORY_FLAGS)
        except OSError:
            raise SandboxUnavailable("SPOOL_UNAVAILABLE") from None
        try:
            dir_fd = _make_directory(str(job_id), JOB_DIR_MODE, dir_fd=jobs_fd)
            opened.append(dir_fd)
            for name, mode in (
                (INPUT_DIR, INPUT_DIR_MODE),
                (OUTPUT_DIR, OUTPUT_DIR_MODE),
                (PRIVATE_DIR, PRIVATE_DIR_MODE),
            ):
                opened.append(_make_directory(name, mode, dir_fd=dir_fd))
        except OSError:
            for fd in opened:
                os.close(fd)
            shutil.rmtree(str(job_id), dir_fd=jobs_fd, ignore_errors=True)
            raise SandboxUnavailable("SPOOL_UNAVAILABLE") from None
        finally:
            os.close(jobs_fd)
        dir_fd, in_fd, out_fd, private_fd = opened
        return Workspace(job_id, dir_fd, in_fd, out_fd, private_fd)

    def remove(self, workspace: Workspace) -> None:
        """Delete a workspace through the descriptors it holds, then its directory if its name still leads to
        it: a name the sandbox could have changed is never followed."""
        try:
            created = os.fstat(workspace.dir_fd)
            for entry in os.scandir(workspace.dir_fd):
                if entry.is_dir(follow_symlinks=False):
                    shutil.rmtree(entry.name, dir_fd=workspace.dir_fd, onexc=_log_cleanup_error)
                else:
                    os.unlink(entry.name, dir_fd=workspace.dir_fd)
        except OSError as exc:
            log.warning("spool_cleanup_incomplete", entry=str(workspace.job_id), error=type(exc).__name__)
            return
        finally:
            workspace.close()
        name = str(workspace.job_id)
        try:
            jobs_fd = os.open(self._jobs, _DIRECTORY_FLAGS)
        except OSError:
            return
        try:
            found = os.stat(name, dir_fd=jobs_fd, follow_symlinks=False)
            if (found.st_dev, found.st_ino) == (created.st_dev, created.st_ino):
                os.rmdir(name, dir_fd=jobs_fd)
            else:
                log.warning("spool_workspace_replaced", entry=name)
        except OSError as exc:
            log.warning("spool_cleanup_incomplete", entry=name, error=type(exc).__name__)
        finally:
            os.close(jobs_fd)

    def wipe_stale(self, *, older_than_s: float) -> int:
        """Delete this worker's job directories left behind by a crash (at start: all of them; one dispatcher
        per spool, docs/runbooks/MEDIA_OPERATIONS.md)."""
        removed = 0
        now = time.time()
        try:
            entries = list(os.scandir(self._jobs))
        except OSError:
            return 0
        for entry in entries:
            try:
                uuid.UUID(entry.name)
                info = entry.stat(follow_symlinks=False)
            except (ValueError, OSError):
                continue
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
                continue
            if now - info.st_mtime < older_than_s:
                continue
            shutil.rmtree(entry.path, onexc=_log_cleanup_error)  # never follows links (Python 3.13)
            removed += 1
        return removed

    # ------------------------------------------------------------------ running a job
    async def run(self, workspace: Workspace, envelope: JobEnvelope, *, wait_s: float) -> SandboxRun:
        """Hand the job to the sandbox and wait for its result; inputs must already be in ``in/``."""
        if envelope.job_id != workspace.job_id:
            raise ValueError("the envelope belongs to another workspace")
        try:
            self._write_job(workspace, envelope)
        except OSError:
            raise SandboxUnavailable("SPOOL_UNAVAILABLE") from None
        started = time.monotonic()
        while not _exists(CLAIM_FILE, workspace.dir_fd):
            if time.monotonic() - started > self._claim_timeout_s:
                raise SandboxUnavailable("SANDBOX_NOT_RUNNING")
            await asyncio.sleep(self._poll_s)
        deadline = time.monotonic() + min(wait_s, self._timeout_s)
        while not _exists(RESULT_FILE, workspace.dir_fd):
            if time.monotonic() > deadline:
                raise SandboxUnavailable("SANDBOX_TIMEOUT")
            await asyncio.sleep(self._poll_s)
        return await asyncio.to_thread(self._collect, workspace, envelope)

    @classmethod
    def _collect(cls, workspace: Workspace, envelope: JobEnvelope) -> SandboxRun:
        result = cls._read_result(workspace, envelope)
        return SandboxRun(result, cls._copy_outputs(workspace, result))

    @staticmethod
    def _write_job(workspace: Workspace, envelope: JobEnvelope) -> None:
        fd = os.open(_TEMPORARY_JOB_FILE, _CREATE_FLAGS, 0o600, dir_fd=workspace.dir_fd)
        try:
            os.fchmod(fd, FILE_MODE)
            os.write(fd, envelope.model_dump_json().encode())
        finally:
            os.close(fd)
        # Renamed into place last: the sandbox never sees a partial job file.
        os.rename(_TEMPORARY_JOB_FILE, JOB_FILE, src_dir_fd=workspace.dir_fd, dst_dir_fd=workspace.dir_fd)

    @staticmethod
    def _read_result(workspace: Workspace, envelope: JobEnvelope) -> JobResult:
        try:
            fd = os.open(RESULT_FILE, _READ_FLAGS, dir_fd=workspace.dir_fd)
        except OSError:
            raise SandboxResultInvalid("result.json cannot be opened as a regular file") from None
        try:
            data = _read_result_bytes(fd)
        finally:
            os.close(fd)
        try:
            result = JobResult.model_validate_json(data)
        except ValidationError:
            raise SandboxResultInvalid("result.json does not follow the protocol") from None
        if result.job_id != envelope.job_id:
            raise SandboxResultInvalid("result.json names another job")
        if result.code != "OK":
            if result.steps:
                raise SandboxResultInvalid("a job that did not run reports steps")
            return result
        if [step.op for step in result.steps] != [step.op for step in envelope.steps]:
            raise SandboxResultInvalid("the steps of result.json are not the steps of the job")
        if any(step.ok != (step.code == "OK") for step in result.steps):
            raise SandboxResultInvalid("a step of result.json contradicts its own code")
        for asked, step in zip(envelope.steps, result.steps, strict=True):
            names = [output.name for output in step.outputs]
            expected: frozenset[str] = frozenset()
            if isinstance(asked, DerivativesStep) and step.ok:
                expected = EXPECTED_OUTPUTS[asked.kind]
            elif isinstance(asked, RenderStep | SceneVideoStep | SoundtrackStep) and step.ok:
                expected = RENDER_OUTPUTS
            elif isinstance(asked, PreviewStep) and step.ok:
                expected = PREVIEW_OUTPUTS
            elif isinstance(asked, PhotoCopyStep) and step.ok:
                expected = PHOTO_OUTPUTS
            elif isinstance(asked, VideoCopyStep) and step.ok:
                expected = VIDEO_COPY_OUTPUTS
            elif isinstance(asked, SceneStillsStep) and step.ok:
                expected = STILLS_OUTPUTS
            if len(names) != len(set(names)) or set(names) != expected:
                raise SandboxResultInvalid(f"the {step.op} step reports unexpected outputs")
        return result

    @staticmethod
    def _copy_outputs(workspace: Workspace, result: JobResult) -> dict[str, SpoolFile]:
        outputs: dict[str, SpoolFile] = {}
        for step in result.steps:
            for output in step.outputs:
                try:
                    fd = os.open(output.name, _READ_FLAGS, dir_fd=workspace.out_fd)
                except OSError:
                    raise SandboxResultInvalid(f"{output.name} cannot be opened as a regular file") from None
                try:
                    info = os.fstat(fd)
                    if (
                        not stat.S_ISREG(info.st_mode)
                        or info.st_nlink != 1
                        or info.st_size != output.size
                        or not 0 < info.st_size <= MAX_OUTPUT_BYTES[output.name]
                    ):
                        raise SandboxResultInvalid(f"{output.name} is not the file the result declares")
                    copy_fd = os.open(output.name, _CREATE_FLAGS, 0o600, dir_fd=workspace.private_fd)
                    handle = workspace.keep(os.fdopen(copy_fd, "w+b"))
                    os.unlink(output.name, dir_fd=workspace.private_fd)  # the open copy needs no name
                    _copy_exactly(fd, handle, info.st_size)
                finally:
                    os.close(fd)
                outputs[output.name] = SpoolFile(output.name, info.st_size, handle)
        return outputs

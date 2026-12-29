"""Running one tool process under limits (docs/phase-2/DESIGN.md section 4, "Proses sandbox").

Every ffprobe/FFmpeg process gets: an argv list (no shell), an empty environment (the drawing program, which
is part of this package, gets the three variables of ``ProcessLimits.env``), no stdin, its own process group,
resource limits set in the child before exec (CPU time, address space, file size, processes, open files, no
core dumps) and a wall-clock timeout. Its stdout is capped (ffprobe JSON); only the tail of stderr is kept.
When the process ends, times out or overflows, the whole process group is killed.

The container adds its own limits (no network, read-only root, no capabilities, pids and memory limits); these
per-process limits still hold if the sandbox ever runs somewhere with weaker container settings.
"""

from __future__ import annotations

import contextlib
import functools
import os
import re
import resource
import selectors
import signal
import subprocess  # nosec B404  # argv lists of the pinned tools, never a shell
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB


@dataclass(frozen=True, slots=True)
class ProcessLimits:
    timeout_s: float
    cpu_seconds: int
    address_space_bytes: int = 4 * GIB
    file_size_bytes: int = 4 * GIB
    # RLIMIT_NPROC counts every thread of the sandbox's user, which is why the sandbox has a user of its own.
    max_processes: int = 64
    max_open_files: int = 256
    max_stdout_bytes: int = 1 * MIB
    max_stderr_bytes: int = 16 * KIB
    env: Mapping[str, str] = MappingProxyType({})  # all the process gets; nothing is inherited


# The container has two CPUs, so CPU time can grow at most twice as fast as wall time: the CPU limit is a
# backstop behind the timeout.
PROBE_LIMITS = ProcessLimits(timeout_s=60, cpu_seconds=150)
DERIVATIVE_LIMITS = ProcessLimits(timeout_s=600, cpu_seconds=1260)
VERSION_LIMITS = ProcessLimits(timeout_s=20, cpu_seconds=30, max_stdout_bytes=64 * KIB)


def decode_limits(timeout_s: int) -> ProcessLimits:
    return ProcessLimits(timeout_s=timeout_s, cpu_seconds=2 * timeout_s + 60)


@dataclass(frozen=True, slots=True)
class CompletedRun:
    returncode: int | None  # None when the process was killed for its timeout or its stdout limit
    stdout: bytes
    stderr: bytes  # the last ``max_stderr_bytes`` bytes
    timed_out: bool = False
    stdout_overflow: bool = False

    @property
    def succeeded(self) -> bool:
        return self.returncode == 0


Execute = Callable[[Sequence[str], ProcessLimits], CompletedRun]

_ADDRESS = re.compile(r" @ 0x[0-9a-f]+")
_UNPRINTABLE = re.compile(r"[^\x20-\x7e]")


def failure_code(run: CompletedRun, prefix: str) -> str | None:
    """Why a run failed (``<prefix>_TIMEOUT``, ``_OUTPUT_TOO_LARGE`` or ``_FAILED``); ``None``: it did not."""
    if run.timed_out:
        return f"{prefix}_TIMEOUT"
    if run.stdout_overflow:
        return f"{prefix}_OUTPUT_TOO_LARGE"
    if not run.succeeded:
        return f"{prefix}_FAILED"
    return None


def stderr_excerpt(stderr: bytes) -> str:
    """The first error line, printable ASCII only and short: it ends up in logs and reports."""
    for line in stderr.decode("ascii", errors="replace").splitlines():
        cleaned = _UNPRINTABLE.sub("?", _ADDRESS.sub("", line)).strip()
        if cleaned:
            return cleaned[:200]
    return ""


def _lower(limit: int, value: int, hard_value: int | None = None) -> None:
    _, hard = resource.getrlimit(limit)
    ceiling = hard if hard != resource.RLIM_INFINITY else None
    soft = value if ceiling is None else min(value, ceiling)
    new_hard = hard_value if hard_value is not None else value
    if ceiling is not None:
        new_hard = min(new_hard, ceiling)
    resource.setrlimit(limit, (soft, max(soft, new_hard)))


def apply_rlimits(limits: ProcessLimits) -> None:
    """Runs in the child between fork and exec: only lowers limits, so it needs no privilege."""
    _lower(resource.RLIMIT_CORE, 0)
    # The soft CPU limit sends SIGXCPU; the hard one, a few seconds later, SIGKILL.
    _lower(resource.RLIMIT_CPU, limits.cpu_seconds, limits.cpu_seconds + 5)
    _lower(resource.RLIMIT_AS, limits.address_space_bytes)
    _lower(resource.RLIMIT_FSIZE, limits.file_size_bytes)
    _lower(resource.RLIMIT_NPROC, limits.max_processes)
    _lower(resource.RLIMIT_NOFILE, limits.max_open_files)


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


def run_process(
    argv: Sequence[str],
    limits: ProcessLimits,
    *,
    on_tick: Callable[[], None] | None = None,
    cwd: str = "/",
) -> CompletedRun:
    """Run ``argv`` (absolute executable, no shell) under ``limits`` and return what it produced.

    The sandbox runner is single-threaded, which is what makes ``preexec_fn`` safe here. ``on_tick`` is called
    about once a second while the process runs (the runner's heartbeat).
    """
    command = list(argv)
    if not command or not os.path.isabs(command[0]):
        raise ValueError("the executable must be an absolute path")
    deadline = time.monotonic() + limits.timeout_s
    # argv is built from validated values only, and there is no shell.
    process = subprocess.Popen(  # noqa: S603  # nosec B603
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=dict(limits.env),
        cwd=cwd,
        close_fds=True,
        start_new_session=True,
        preexec_fn=functools.partial(apply_rlimits, limits),  # the runner has no threads (see docstring)
    )
    if process.stdout is None or process.stderr is None:  # pragma: no cover - PIPE always provides both
        raise RuntimeError("the process pipes are missing")
    stdout = bytearray()
    stderr = bytearray()
    timed_out = overflow = False
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ, "stdout")
            selector.register(process.stderr, selectors.EVENT_READ, "stderr")
            while selector.get_map() and not overflow:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                for key, _ in selector.select(timeout=min(remaining, 1.0)):
                    chunk = os.read(key.fd, 64 * KIB)
                    if not chunk:
                        selector.unregister(key.fileobj)
                    elif key.data == "stdout":
                        if len(stdout) + len(chunk) > limits.max_stdout_bytes:
                            overflow = True
                            break
                        stdout += chunk
                    else:
                        stderr += chunk
                        if len(stderr) > 2 * limits.max_stderr_bytes:
                            del stderr[: -limits.max_stderr_bytes]
                if on_tick is not None:
                    on_tick()
        returncode: int | None = None
        if not (timed_out or overflow):
            try:
                returncode = process.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                timed_out = True
    finally:
        # The tool and anything it started (its process group) never outlive this call.
        _kill_group(process.pid)
        process.wait()
        process.stdout.close()
        process.stderr.close()
    return CompletedRun(
        returncode=None if (timed_out or overflow) else returncode,
        stdout=bytes(stdout),
        stderr=bytes(stderr[-limits.max_stderr_bytes :]),
        timed_out=timed_out,
        stdout_overflow=overflow,
    )

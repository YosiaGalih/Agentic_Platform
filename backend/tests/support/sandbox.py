"""The media sandbox of the backend tests (``scripts/test-media-services.sh``): a spool directory on this host
and the container that watches it. Jobs are laid out as the media worker lays them out (``SpoolClient``):
inputs and ``out/`` first, ``job.json`` last and renamed into place; the job directory and ``out/`` are
group-writable and sticky, ``in/`` is read-only for the sandbox."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from app.media_sandbox.protocol import JobLayout, JobResult

SPOOL_DIR = Path(
    os.environ.get("TEST_MEDIA_SPOOL_DIR")
    or os.path.join(os.environ.get("TMPDIR") or "/tmp", "kbt-test-spool")  # noqa: S108 - the script's default
)
CONTAINER = os.environ.get("TEST_SANDBOX_CONTAINER", "kbt-test-sandbox")
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "media"


def submit(
    inputs: dict[str, bytes | Path],
    steps: list[dict[str, Any]],
    *,
    limits: dict[str, int] | None = None,
    envelope: dict[str, Any] | None = None,
) -> JobLayout:
    """Write a job into the spool and return its layout; ``envelope`` replaces the generated job file."""
    job_id = uuid.uuid4()
    layout = JobLayout.of(SPOOL_DIR, job_id)
    modes = ((layout.directory, 0o3770), (layout.input_dir, 0o2750), (layout.output_dir, 0o3770))
    for directory, mode in modes:
        directory.mkdir()
        directory.chmod(mode)
    for name, content in inputs.items():
        target = layout.input(name)
        if isinstance(content, Path):
            shutil.copyfile(content, target)
        else:
            target.write_bytes(content)
        target.chmod(0o640)
    document = envelope or {"version": 1, "job_id": str(job_id), "steps": steps, "limits": limits or {}}
    temporary = layout.directory / ".job.json.tmp"
    temporary.write_text(json.dumps(document))
    temporary.chmod(0o640)
    os.replace(temporary, layout.job_file)
    return layout


def wait_for_result(layout: JobLayout, timeout_s: float = 90.0) -> JobResult:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if layout.result_file.exists():
            return JobResult.model_validate_json(layout.result_file.read_bytes())
        time.sleep(0.1)
    raise AssertionError(
        f"the sandbox gave no result for {layout.directory.name} within {timeout_s:.0f}s: is {CONTAINER} "
        "running (make test-services)?"
    )


def remove(layout: JobLayout) -> None:
    shutil.rmtree(layout.directory, ignore_errors=True)


def docker_exec(*command: str, timeout_s: float = 60.0) -> subprocess.CompletedProcess[str]:
    docker = shutil.which("docker")
    if docker is None:
        raise AssertionError("the sandbox tests need the docker CLI")
    return subprocess.run(  # noqa: S603 - fixed commands against the test container
        [docker, "exec", CONTAINER, *command], capture_output=True, text=True, timeout=timeout_s, check=False
    )

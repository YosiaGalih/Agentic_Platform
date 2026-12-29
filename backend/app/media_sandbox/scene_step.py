"""Drawing a scene document (docs/phase-7/DESIGN.md section 5): the steps ``scene_stills`` and
``scene_video``.

The drawing library is native code that works on numbers and paths a model wrote, so it never runs in the
sandbox runner: ``app.media_sandbox.scene.program`` runs as a process of its own, under the limits every tool
gets, and the runner reads one JSON object from it. That object is checked like everything else that enters
the runner."""

from __future__ import annotations

import json
import signal
import sys
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, Final

from pydantic import Field, StringConstraints, ValidationError

from app.media_sandbox.files import OutputInvalid, fresh_output, written_output
from app.media_sandbox.limits import CompletedRun, Execute, ProcessLimits, stderr_excerpt
from app.media_sandbox.probe import Report
from app.media_sandbox.protocol import (
    MAX_SCENE_FINDINGS,
    MAX_STILLS_BYTES,
    RENDER_OUTPUT,
    STILLS_OUTPUT,
    Code,
    JobLayout,
    SceneStillsStep,
    SceneVideoStep,
    StepResult,
)
from app.media_sandbox.render import OUTPUT_LIMIT_BYTES
from app.media_sandbox.scene.model import MAX_SCENES

PROGRAM: Final = "app.media_sandbox.scene.program"
FAILURES: Final = frozenset({"SCENE_DATA_INVALID", "SCENE_TOO_COMPLEX", "SCENE_FAILED"})
# Nothing of the runner's own environment. The program finds this package, and never a module that happens to
# lie in the folder it runs in; the processes it starts inherit the same three variables.
ENVIRONMENT: Final = MappingProxyType(
    {
        "PYTHONPATH": str(Path(__file__).parents[2]),
        "PYTHONSAFEPATH": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
)
# The processor time or the memory ran out: another drawing of the same data would end the same way.
_OUT_OF_RESOURCES = (-signal.SIGKILL, -signal.SIGXCPU)

Milliseconds = Annotated[int, Field(ge=0, le=3_600_000)]


class SceneFinding(Report):
    code: Code
    where: Annotated[str, StringConstraints(max_length=200)]
    detail: Annotated[str, StringConstraints(max_length=300)]


class DrawnScene(Report):
    index: Annotated[int, Field(ge=0, lt=MAX_SCENES)]
    frame_ms: Milliseconds
    findings: Annotated[tuple[SceneFinding, ...], Field(max_length=MAX_SCENE_FINDINGS)]


class SceneVideoReport(Report):
    renderer: Annotated[str, StringConstraints(pattern=r"^[a-z0-9.-]{1,32}$")]
    frames: Annotated[int, Field(ge=1, le=10_000)]
    seconds: Annotated[float, Field(gt=0, le=600)]


class SceneStillsReport(SceneVideoReport):
    scenes: Annotated[tuple[DrawnScene, ...], Field(min_length=1, max_length=MAX_SCENES)]


def _result(op: str, code: str, report: dict[str, Any] | None = None, **extra: Any) -> StepResult:
    return StepResult.model_validate(
        {"op": op, "ok": code == "OK", "code": code, "report": report or {}, **extra}
    )


def _answer(run: CompletedRun) -> object:
    try:
        return json.loads(run.stdout)
    except ValueError:
        return None


def _failure(run: CompletedRun) -> str | None:
    if run.timed_out:
        return "SCENE_TIMEOUT"
    if run.succeeded:
        return None
    if run.returncode in _OUT_OF_RESOURCES:
        return "SCENE_TOO_COMPLEX"
    answer = _answer(run)
    error = answer.get("error") if isinstance(answer, dict) else None
    return error if isinstance(error, str) and error in FAILURES else "SCENE_FAILED"


def _limits(timeout_s: int, file_size: int) -> ProcessLimits:
    return ProcessLimits(
        timeout_s=timeout_s, cpu_seconds=2 * timeout_s + 60, file_size_bytes=file_size, env=ENVIRONMENT
    )


def run_scene_step(
    step: SceneStillsStep | SceneVideoStep, source: Path, layout: JobLayout, execute: Execute
) -> StepResult:
    """Draw the scene document ``source`` into ``out/``."""
    model: type[SceneVideoReport] = SceneVideoReport
    name, largest, command = RENDER_OUTPUT, OUTPUT_LIMIT_BYTES, ["video"]
    if isinstance(step, SceneStillsStep):
        model, name, largest, command = SceneStillsReport, STILLS_OUTPUT, MAX_STILLS_BYTES, ["stills"]
    else:
        command += ["--profile", step.profile]
    try:
        target = fresh_output(layout, name)
        argv = [sys.executable, "-m", PROGRAM, *command, "--scene", str(source), "--out", str(target)]
        run = execute(argv, _limits(step.timeout_s, largest))
        failure = _failure(run)
        if failure is not None:
            return _result(step.op, failure, {"error": stderr_excerpt(run.stderr)})
        report = model.model_validate(_answer(run))
        output = written_output(target)
    except ValidationError:
        return _result(step.op, "SCENE_FAILED", {"error": "the drawing program gave no report"})
    except (OutputInvalid, FileNotFoundError) as exc:
        return _result(step.op, "OUTPUT_INVALID", {"error": str(exc)[:200]})
    if output.size > largest:
        return _result(step.op, "SCENE_FAILED", {"error": f"{name} is too large"})
    return _result(step.op, "OK", report.model_dump(mode="json"), outputs=(output.model_dump(),))

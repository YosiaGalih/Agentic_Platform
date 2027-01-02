"""Videos on their way through the media worker in tests: scenes that are quick to draw, the state each job
starts from, what is read afterwards, and stand-ins for one part of the worker at a time."""

from __future__ import annotations

import dataclasses
import json
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import asyncpg
from app.domains.media.scanner import ScanVerdict
from app.domains.media.spool import SandboxRun, SpoolClient, SpoolFile, Workspace
from app.domains.video.director.base import Call
from app.media_sandbox.protocol import JobEnvelope

from tests.support.video_desk import VideoDesk, for_scene

PALETTE = {"ink": "#20150F", "cream": "#FFF3E0", "leaf": "#2E7D4F", "sun": "#FFB300"}
SECRET = "Resep rahasia Pak Broto."

type Hook = Callable[[Workspace, JobEnvelope], Awaitable[SandboxRun | None]]
type Forge = Callable[[SandboxRun, JobEnvelope], SandboxRun]


@dataclasses.dataclass
class SpoolStandIn:
    """The worker's spool with one thing changed: everything else goes to the real one."""

    real: SpoolClient
    refuses: Exception | None = None
    before: Hook | None = None  # looks at a job, and may answer it itself
    forge: Forge | None = None  # what a compromised sandbox would answer

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)

    def ensure_space(self, bytes_needed: int) -> None:
        if self.refuses is not None:
            raise self.refuses
        self.real.ensure_space(bytes_needed)

    async def run(self, workspace: Workspace, envelope: JobEnvelope, *, wait_s: float) -> SandboxRun:
        answer = None if self.before is None else await self.before(workspace, envelope)
        run = answer or await self.real.run(workspace, envelope, wait_s=wait_s)
        return run if self.forge is None else self.forge(run, envelope)


@dataclasses.dataclass
class ScannerStandIn:
    real: Any
    verdict: ScanVerdict

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)

    async def scan(self, source: Any, *, max_bytes: int) -> ScanVerdict:
        return self.verdict


@dataclasses.dataclass
class StorageStandIn:
    """Storage where something happens right after a file is stored."""

    real: Any
    stored: Callable[[], Awaitable[None]]

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)

    async def upload_from(self, bucket: str, key: str, handle: Any, *, content_type: str) -> None:
        await self.real.upload_from(bucket, key, handle, content_type=content_type)
        await self.stored()


# ---------------------------------------------------------------- scenes and states
def circle(colour: str) -> dict[str, Any]:
    return {
        "background": "cream",
        "transition": {"kind": "cut"},
        "layers": [
            {
                "anim": {"x": [[0, 200], [2.5, 800, "linear"]]},
                "shapes": [{"type": "ellipse", "y": 540, "rx": 120, "ry": 120, "fill": colour}],
            }
        ],
    }


async def written(
    desk: VideoDesk, *scenes: Mapping[str, Any], palette: Mapping[str, str] = PALETTE
) -> tuple[uuid.UUID, uuid.UUID]:
    """A square video of five seconds that waits for its stills: ``(project, version)``."""
    shown = scenes or (circle("leaf"), circle("sun"))
    plan = {
        "title": "Kopi pagi",
        "palette": [{"name": name, "color": color} for name, color in palette.items()],
        "symbols": [],
        "scenes": [
            {"description": f"Bagian {number}", "seconds": 5 / len(shown), "uses": []}
            for number in range(1, len(shown) + 1)
        ],
        "omitted": None,
    }
    desk.director.will(Call.PLAN, json.dumps(plan))

    async def answer(request: Any) -> Any:
        return await for_scene(request.task["scene"], json.dumps(shown[request.task["scene"] - 1]))(request)

    desk.director.will(Call.SCENE, *[answer] * len(shown))
    started = await desk.create(f"{SECRET} Kopi diseduh pagi ini.", format="square", seconds=5)
    await desk.work()
    assert (await desk.version(started.version_id))["status"] == "STILLS"
    return started.project_id, started.version_id


async def reviewed(
    desk: VideoDesk, *scenes: Mapping[str, Any], palette: Mapping[str, str] = PALETTE
) -> tuple[uuid.UUID, uuid.UUID]:
    """A video that waits to be drawn: ``(project, version)``."""
    project, version = await written(desk, *scenes, palette=palette)
    await desk.draw_stills(version)
    await desk.work()
    assert await desk.media_jobs(version) == ["DRAW_VIDEO"]
    return project, version


async def jobs_of(desk: VideoDesk, version: uuid.UUID) -> list[tuple[str, str, str | None]]:
    rows = await desk.admin.fetch(
        "SELECT kind, status, last_error_code FROM app.media_jobs WHERE target_id = $1 ORDER BY created_at",
        version,
    )
    return [(row["kind"], row["status"], row["last_error_code"]) for row in rows]


async def events_of(desk: VideoDesk, project: uuid.UUID, action: str) -> list[asyncpg.Record]:
    return list(
        await desk.admin.fetch(
            "SELECT * FROM app.audit_logs WHERE resource_id = $1 AND action = $2 ORDER BY seq",
            str(project),
            action,
        )
    )


async def notices(desk: VideoDesk) -> list[tuple[str, str]]:
    rows = await desk.admin.fetch(
        "SELECT kind, link_path FROM app.notifications WHERE recipient_user_id = $1 ORDER BY created_at",
        desk.person.user_id,
    )
    return [(row["kind"], row["link_path"]) for row in rows]


def prefix_of(desk: VideoDesk, project: uuid.UUID, version: uuid.UUID) -> str:
    return f"videos/{desk.unit}/{project}/{version}/"


def answered(op: str, **values: Any) -> Forge:
    """The step ``op`` says something else than it did."""

    def forge(run: SandboxRun, envelope: JobEnvelope) -> SandboxRun:
        steps = tuple(step.model_copy(update=values) if step.op == op else step for step in run.result.steps)
        return dataclasses.replace(run, result=run.result.model_copy(update={"steps": steps}))

    return forge


def handed_over(name: str, data: bytes) -> Forge:
    """Another file than the one that was drawn."""

    def forge(run: SandboxRun, envelope: JobEnvelope) -> SandboxRun:
        if name not in run.outputs:
            return run
        handle = run.outputs[name].handle
        handle.seek(0)
        handle.truncate()
        handle.write(data)
        handle.seek(0)
        return dataclasses.replace(run, outputs={**run.outputs, name: SpoolFile(name, len(data), handle)})

    return forge

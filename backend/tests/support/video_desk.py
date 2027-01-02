"""A desk at which a test creates videos through the service, lets the agent worker do their AI steps, and
plays the media worker that draws."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
from app.domains.agents.pricing import TokenUsage
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.principal import Principal
from app.domains.identity.sessions import SESSION_COOKIE
from app.domains.video.director.base import Call, DirectorReply, DirectorRequest
from app.domains.video.director.scripted import ScriptedDirector
from app.domains.video.finals import NewFinal
from app.domains.video.projects import NewRevision, NewVideo, VideoService, VideoStarted
from app.domains.video.steps import VideoSteps
from app.domains.video.views import VideoDetail
from app.worker import Worker

from tests.conftest import Harness, SeedUser
from tests.support.agents import make_worker, signed_in
from tests.support.video import insert_generated_file, insert_row, version_state

MODEL = "claude-opus-5-5"
SCRIPT = "Matahari terbit di kebun. Biji kopi jatuh ke cangkir! Es kopi siap diminum."
CALL_COST = Decimal("0.05")  # of USAGE at the price of MODEL
USAGE = TokenUsage(input_tokens=2_500, output_tokens=2_000)

type Answer = str | Exception | DirectorReply | Callable[[DirectorRequest], Awaitable[DirectorReply]]


class FakeDirector:
    """Stands in for Claude and is priced like it. Answers what a test prepared for a call, in order, and like
    the simulator afterwards."""

    name = "anthropic"

    def __init__(self) -> None:
        self.requests: list[DirectorRequest] = []
        self.prepared: defaultdict[Call, list[Answer]] = defaultdict(list)

    def will(self, call: Call, *answers: Answer) -> None:
        self.prepared[call] += answers

    def asked(self, call: Call) -> list[DirectorRequest]:
        return [request for request in self.requests if request.call is call]

    async def ask(self, request: DirectorRequest) -> DirectorReply:
        self.requests.append(request)
        queue = self.prepared[request.call]
        answer = queue.pop(0) if queue else simulated
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, str):
            return reply(answer)
        return answer if isinstance(answer, DirectorReply) else await answer(request)

    async def aclose(self) -> None:
        return None


def reply(text: str, *, stop_reason: str = "end_turn") -> DirectorReply:
    return DirectorReply(text, USAGE, stop_reason, MODEL, "req_video")


async def simulated(request: DirectorRequest) -> DirectorReply:
    return reply((await ScriptedDirector().ask(request)).text)


def for_scene(number: int, answer: Answer) -> Callable[[DirectorRequest], Awaitable[DirectorReply]]:
    """``answer`` when this scene is asked for, the simulator's otherwise."""

    async def respond(request: DirectorRequest) -> DirectorReply:
        if request.task["scene"] != number:
            return await simulated(request)
        if isinstance(answer, BaseException):
            raise answer
        return reply(answer) if isinstance(answer, str) else await answer(request)  # type: ignore[operator]

    return respond


async def principal_of(harness: Harness, client: httpx.AsyncClient) -> Principal:
    """Whoever is signed in at ``client``, as a route would know them."""
    token = next(cookie.value for cookie in client.cookies.jar if cookie.name == SESSION_COOKIE)
    async with harness.services.database.session() as session:
        principal = await harness.services.sessions.resolve(session, token or "")
        await session.commit()
        return principal


@dataclass
class VideoDesk:
    """The video service as a person uses it, and the agent worker that does the work."""

    harness: Harness
    admin: asyncpg.Connection
    unit: uuid.UUID
    person: Principal
    director: FakeDirector
    worker: Worker
    steps: VideoSteps

    async def as_person[T](
        self,
        act: Callable[[VideoService, UnitOfWork, Principal], Awaitable[T]],
        person: Principal | None = None,
    ) -> T:
        who = person or self.person
        services = self.harness.services
        async with services.database.session(who.rls_context()) as session:
            uow = UnitOfWork(session, services.audit)
            result = await act(services.videos, uow, who)
            await uow.commit()
            return result

    async def create(
        self,
        script: str = SCRIPT,
        *,
        key: str | None = None,
        person: Principal | None = None,
        limit: Decimal | None = None,
        **fields: Any,
    ) -> VideoStarted:
        values = {"business_unit_id": self.unit, "purpose": "SOCIAL", "format": "vertical", "seconds": None}
        new = NewVideo(script=script, **(values | fields))
        name = key or f"video-{uuid.uuid4()}"
        return await self.as_person(
            lambda service, uow, who: service.create(uow, who, new, name, limit=limit), person
        )

    async def revise(
        self,
        project: uuid.UUID,
        base: uuid.UUID,
        text: str,
        *,
        scene: int | None = None,
        key: str | None = None,
        person: Principal | None = None,
        limit: Decimal | None = None,
    ) -> VideoStarted:
        new = NewRevision(base_version_id=base, text=text, scene=scene)
        name = key or f"video-{uuid.uuid4()}"
        return await self.as_person(
            lambda service, uow, who: service.revise(uow, who, project, new, name, limit=limit), person
        )

    async def cancel(self, version: uuid.UUID, person: Principal | None = None) -> None:
        await self.as_person(lambda service, uow, who: service.cancel(uow, who, version), person)

    async def retry(
        self, version: uuid.UUID, person: Principal | None = None, *, limit: Decimal | None = None
    ) -> None:
        await self.as_person(lambda service, uow, who: service.retry(uow, who, version, limit=limit), person)

    async def spend(self, version: uuid.UUID, amount: str) -> None:
        """Calls of this version that were paid already."""
        await self.admin.execute(
            "INSERT INTO app.model_usage_ledger (id, business_unit_id, video_version_id, agent_key, "
            "requested_by, model_alias, model_id, status, reserved_usd, cost_usd, created_at, settled_at) "
            "VALUES ($1, $2, $3, 'video.plan', $4, 'video', $5, 'SETTLED', $6, $6, $7, $7)",
            uuid.uuid4(),
            self.unit,
            version,
            self.person.user_id,
            MODEL,
            Decimal(amount),
            self.harness.clock.now(),
        )

    async def finalize(
        self,
        version: uuid.UUID,
        *,
        watched: bool = True,
        nobody_elses: bool = True,
        knows_ai: bool = True,
        no_writing: bool = False,
        music_asset_id: uuid.UUID | None = None,
        person: Principal | None = None,
    ) -> None:
        new = NewFinal(
            watched=watched,
            nobody_elses=nobody_elses,
            knows_ai=knows_ai,
            no_writing=no_writing,
            music_asset_id=music_asset_id,
        )
        finals = self.harness.services.video_finals
        await self.as_person(lambda _, uow, who: finals.finalize(uow, who, version, new), person)

    async def file_final(self, project: uuid.UUID) -> uuid.UUID:
        """What the media worker does with FINALIZE_VIDEO. Returns the version of the asset it made."""
        final = await self.admin.fetchrow(
            "SELECT id, requested_by FROM app.video_finals WHERE project_id = $1 AND status = 'WORKING'",
            project,
        )
        assert final is not None
        await self._drawn(final["id"])
        file = await insert_generated_file(self.admin, self.unit, final["requested_by"], final["id"])
        await self.admin.execute(
            "UPDATE app.assets SET current_version_id = $1 WHERE id = "
            "(SELECT asset_id FROM app.asset_versions WHERE id = $1)",
            file,
        )
        await self.admin.execute(
            "UPDATE app.video_finals SET status = 'DONE', finished_at = now() WHERE id = $1", final["id"]
        )
        await self.admin.execute("UPDATE app.video_projects SET status = 'FINAL' WHERE id = $1", project)
        return file

    async def reopen(self, project: uuid.UUID, person: Principal | None = None) -> None:
        finals = self.harness.services.video_finals
        await self.as_person(lambda _, uow, who: finals.reopen(uow, who, project), person)

    async def redraw(self, version: uuid.UUID, person: Principal | None = None) -> None:
        await self.as_person(lambda service, uow, who: service.redraw(uow, who, version), person)

    async def watch(self, version: uuid.UUID, person: Principal | None = None) -> None:
        await self.as_person(lambda service, uow, who: service.watch_url(uow, who, version), person)

    async def pause(self) -> None:
        """An Owner switches all AI work off."""
        await self.admin.execute("UPDATE app.agent_controls SET all_runs_paused = true")

    async def show(self, project: uuid.UUID, person: Principal | None = None) -> VideoDetail:
        return await self.as_person(lambda service, uow, who: service.get(uow, who, project), person)

    async def work(self, *, limit: int = 60) -> int:
        """Every step that is ready, one after the other. Returns how many turns that took."""
        turns = 0
        while await self.steps.run_once():
            turns += 1
            assert turns <= limit, "the steps did not settle"
        return turns

    async def version(self, version: uuid.UUID) -> asyncpg.Record:
        row = await self.admin.fetchrow("SELECT * FROM app.video_versions WHERE id = $1", version)
        assert row is not None
        return row

    async def scenes(self, version: uuid.UUID) -> list[asyncpg.Record]:
        return list(
            await self.admin.fetch(
                "SELECT * FROM app.video_scenes WHERE version_id = $1 ORDER BY position", version
            )
        )

    async def step_rows(self, version: uuid.UUID, kind: Call | None = None) -> list[asyncpg.Record]:
        return list(
            await self.admin.fetch(
                "SELECT * FROM app.video_steps WHERE version_id = $1 AND ($2::text IS NULL OR kind = $2) "
                "ORDER BY round, created_at, position",
                version,
                kind and kind.value,
            )
        )

    async def ledger(self, version: uuid.UUID) -> list[asyncpg.Record]:
        return list(
            await self.admin.fetch(
                "SELECT * FROM app.model_usage_ledger WHERE video_version_id = $1 ORDER BY created_at, id",
                version,
            )
        )

    async def media_jobs(self, version: uuid.UUID) -> list[str]:
        """The drawings waiting for the media worker."""
        rows = await self.admin.fetch(
            "SELECT kind FROM app.media_jobs WHERE target_id = $1 AND status = 'QUEUED' ORDER BY created_at",
            version,
        )
        return [row["kind"] for row in rows]

    async def _drawn(self, version: uuid.UUID) -> None:
        await self.admin.execute("UPDATE app.media_jobs SET status = 'DONE' WHERE target_id = $1", version)

    async def draw_stills(self, version: uuid.UUID, *findings: Mapping[str, Any]) -> None:
        """What the media worker does with DRAW_STILLS: the sheet, its findings and the next state."""
        await self._drawn(version)
        row = await self.version(version)
        assert row["status"] == "STILLS"
        now = self.harness.clock.now()
        await self.admin.execute(
            "INSERT INTO app.video_stills (version_id, business_unit_id, round, image, findings, created_at) "
            "VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (version_id) DO UPDATE SET round = EXCLUDED.round, "
            "image = EXCLUDED.image, findings = EXCLUDED.findings",
            version,
            self.unit,
            row["round"],
            b"\xff\xd8 sheet",
            [dict(finding) for finding in findings],
            now,
        )
        if row["round"] == 1 and row["review_positions"]:
            await self._move(version, "REVIEWING")
            await insert_row(
                self.admin,
                "video_steps",
                {
                    "id": uuid.uuid4(),
                    "business_unit_id": self.unit,
                    "version_id": version,
                    "kind": "REVIEW",
                    "status": "PENDING",
                    "run_after": now,
                    "created_at": now,
                    "updated_at": now,
                },
            )
        else:
            await self._move(version, "DRAWING")

    async def draw_video(self, version: uuid.UUID) -> None:
        """What the media worker does with DRAW_VIDEO."""
        await self._drawn(version)
        ready = version_state("READY", self.person.user_id)
        await self.admin.execute(
            "UPDATE app.video_versions SET status = 'READY', storage_key = $2, sha256 = $3, size_bytes = $4, "
            "duration_seconds = $5, finished_at = $6, files_removed_at = NULL WHERE id = $1",
            version,
            f"videos/{self.unit}/{version}/video.mp4",
            ready["sha256"],
            ready["size_bytes"],
            ready["duration_seconds"],
            self.harness.clock.now(),
        )
        await self.admin.execute(
            "UPDATE app.video_projects SET status = 'REVIEW' WHERE id = "
            "(SELECT project_id FROM app.video_versions WHERE id = $1)",
            version,
        )

    async def _move(self, version: uuid.UUID, status: str) -> None:
        await self.admin.execute("UPDATE app.video_versions SET status = $2 WHERE id = $1", version, status)

    async def finished(self, script: str = SCRIPT, **fields: Any) -> VideoStarted:
        """A new video that is ready to be watched."""
        started = await self.create(script, **fields)
        await self.finish(started.version_id)
        return started

    async def finish(self, version: uuid.UUID) -> None:
        """Do everything that is left until the version is READY."""
        for _ in range(6):
            await self.work()
            waiting = await self.media_jobs(version)
            if waiting == ["DRAW_STILLS"]:
                await self.draw_stills(version)
            elif waiting == ["DRAW_VIDEO"] or (await self.version(version))["status"] == "DRAWING":
                await self.draw_video(version)
                return
        raise AssertionError(f"not finished: {dict(await self.version(version))}")


async def open_desk(
    harness: Harness, seed_user: SeedUser, admin: asyncpg.Connection, unit: uuid.UUID, **settings: Any
) -> VideoDesk:
    _, client = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    director = FakeDirector()
    worker = make_worker(harness, director=director, **settings)
    return VideoDesk(
        harness=harness,
        admin=admin,
        unit=unit,
        person=await principal_of(harness, client),
        director=director,
        worker=worker,
        steps=VideoSteps(worker.ctx),
    )

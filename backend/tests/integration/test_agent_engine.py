"""Which model answers right now (docs/phase-6/IMPLEMENTATION_PLAN.md, decision 3): read from the heartbeats
of the live agent workers, never from the API's own configuration, and unknown when that is not certain."""

from __future__ import annotations

from datetime import timedelta

import asyncpg
from app.domains.agents.engine import ENGINE_ALIVE_SECONDS, Engine, current_engine
from app.domains.agents.pricing import SCRIPTED_MODEL_ID

from tests.conftest import Harness
from tests.support.agents import make_worker


async def _engine(harness: Harness) -> Engine | None:
    async with harness.services.database.session() as session:
        return await current_engine(session, harness.clock.now())


async def test_no_worker_means_no_known_engine(harness: Harness) -> None:
    assert await _engine(harness) is None


async def test_the_engine_is_the_one_the_live_worker_reports(harness: Harness) -> None:
    await make_worker(harness, worker_id="worker-a").heartbeat()
    await make_worker(harness, worker_id="worker-b").heartbeat()
    assert await _engine(harness) == Engine(provider="scripted", model_id=SCRIPTED_MODEL_ID, effort="medium")


async def test_a_worker_silent_for_two_minutes_is_not_live(harness: Harness) -> None:
    await make_worker(harness).heartbeat()
    harness.clock.offset += timedelta(seconds=ENGINE_ALIVE_SECONDS - 1)
    assert await _engine(harness) is not None
    harness.clock.offset += timedelta(seconds=2)
    assert await _engine(harness) is None


async def test_live_workers_that_disagree_leave_the_engine_unknown(harness: Harness) -> None:
    await make_worker(harness, worker_id="worker-a").heartbeat()
    await make_worker(harness, worker_id="worker-b", agent_effort="high").heartbeat()
    assert await _engine(harness) is None


async def test_a_live_worker_that_reports_no_model_leaves_the_engine_unknown(
    harness: Harness, admin_db: asyncpg.Connection
) -> None:
    """A worker of the previous version, still running during an upgrade."""
    await make_worker(harness, worker_id="worker-new").heartbeat()
    await admin_db.execute(
        "INSERT INTO app.worker_heartbeats (worker_id, provider, version, started_at, last_seen_at) "
        "VALUES ('worker-old', 'scripted', '0.2.0', $1, $1)",
        harness.clock.now(),
    )
    assert await _engine(harness) is None

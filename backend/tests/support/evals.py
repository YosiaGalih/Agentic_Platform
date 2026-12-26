"""Helpers for evaluation tests: start one through the API, a real-model provider that answers well, and the
stored rows."""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from typing import Any

import asyncpg
import httpx
from app.domains.agents.pricing import TokenUsage
from app.domains.agents.providers.base import PlanRequest, PlanResponse
from app.domains.agents.providers.scripted import ScriptedProvider

from tests.conftest import Harness, SeededUser, SeedUser
from tests.support.agents import signed_in

SMALL_SUITE = "subtask"  # seven calls in one configuration
SMALL_SUITE_CALLS = 7
_keys = itertools.count(1)


def answering(
    *, input_tokens: int = 3000, output_tokens: int = 400
) -> Callable[..., Awaitable[PlanResponse]]:
    """The simulator's (correct) answers, billed as the real model: 0.02 USD each by default."""

    async def answer(request: PlanRequest) -> PlanResponse:
        response = await ScriptedProvider().plan(request)
        return replace(
            response,
            usage=TokenUsage(input_tokens=input_tokens, output_tokens=output_tokens),
            model_id="claude-opus-5-5",
        )

    return answer


async def owner_client(harness: Harness, seed_user: SeedUser) -> tuple[SeededUser, httpx.AsyncClient]:
    return await signed_in(harness, seed_user, "owner", ("owner", None))


async def start_eval(
    client: httpx.AsyncClient,
    suites: Sequence[str] = (SMALL_SUITE,),
    *,
    max_cost: str = "0",
    key: str | None = None,
) -> httpx.Response:
    return await client.post(
        "/api/v1/agent-evals",
        json={"suites": list(suites), "max_cost_usd": max_cost},
        headers={"Idempotency-Key": key or f"test-eval-{next(_keys):06d}-{uuid.uuid4().hex[:8]}"},
    )


async def started(client: httpx.AsyncClient, *args: Any, **kwargs: Any) -> str:
    response = await start_eval(client, *args, **kwargs)
    assert response.status_code == 202, response.text
    return str(response.json()["id"])


async def eval_detail(client: httpx.AsyncClient, eval_id: str) -> dict[str, Any]:
    response = await client.get(f"/api/v1/agent-evals/{eval_id}")
    assert response.status_code == 200, response.text
    return dict(response.json())


async def results(admin_db: asyncpg.Connection, eval_id: str) -> list[asyncpg.Record]:
    return list(
        await admin_db.fetch(
            "SELECT * FROM app.agent_eval_results WHERE eval_run_id = $1 ORDER BY position",
            uuid.UUID(eval_id),
        )
    )


async def ledger(admin_db: asyncpg.Connection, eval_id: str) -> list[asyncpg.Record]:
    return list(
        await admin_db.fetch(
            "SELECT * FROM app.model_usage_ledger WHERE eval_run_id = $1 ORDER BY created_at",
            uuid.UUID(eval_id),
        )
    )

"""Helpers for agent tests: a worker bound to a test harness, a programmable model provider and API
shortcuts. The worker runs in-process against the real test database (RLS, grants, audit chain)."""

from __future__ import annotations

import inspect
import itertools
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from decimal import Decimal
from typing import Annotated, Any

import asyncpg
import httpx
import pytest
from app.core.config import WorkerSettings
from app.domains.agents import registry, tools
from app.domains.agents.pricing import TokenUsage
from app.domains.agents.providers.base import PlanRequest, PlanResponse, ToolProposal
from app.domains.agents.providers.scripted import ScriptedProvider
from app.domains.agents.registry import ORCHESTRATOR
from app.domains.agents.runtime import WorkerContext
from app.domains.agents.tools import RiskLevel, ToolArgs, ToolContext, ToolDefinition
from app.domains.audit.service import AuditWriter
from app.domains.identity.policy import Permission
from app.domains.video.director.base import Director
from app.domains.video.director.scripted import ScriptedDirector
from app.infrastructure.db import Database
from app.worker import Worker
from pydantic import Field

from tests.conftest import Harness, SeededUser, SeedUser, login

_keys = itertools.count(1)
Outcome = PlanResponse | Exception | Callable[[PlanRequest], PlanResponse | Awaitable[PlanResponse]]


class FakeProvider:
    """Stands in for Claude (priced like it): returns the given outcomes in order, the last one repeats."""

    name = "anthropic"

    def __init__(self, *outcomes: Outcome) -> None:
        assert outcomes
        self.outcomes = list(outcomes)
        self.requests: list[PlanRequest] = []

    async def plan(self, request: PlanRequest) -> PlanResponse:
        self.requests.append(request)
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        if callable(outcome):
            result = outcome(request)
            return await result if inspect.isawaitable(result) else result
        return outcome

    async def aclose(self) -> None:
        return None


def plan(
    *proposals: tuple[str, Any],
    stop_reason: str = "tool_use",
    text: str = "Rencana uji.",
    usage: TokenUsage | None = None,
    model: str = "claude-opus-5-5",
) -> PlanResponse:
    return PlanResponse(
        stop_reason=stop_reason,
        text=text,
        proposals=tuple(ToolProposal(name, args) for name, args in proposals),
        usage=usage or TokenUsage(input_tokens=3000, output_tokens=400),
        model_id=model,
        request_id="req_test",
    )


SUBTASK = ("create_subtask_draft", {"title": "Riset referensi", "description": None, "priority": 2})
MESSAGE = (
    "send_client_message",
    {"recipient_name": "Pak Budi", "channel": "EMAIL", "subject": "Update proyek", "body": "Draft siap."},
)
# No tool of the application is HIGH risk since ``publish_social_post`` went (docs/phase-8/BUILD_RULINGS.md);
# the way such a step is approved stays, and ``high_risk_tool`` keeps it tested.
HIGH_RISK = "tes_risiko_tinggi"
RISKY = (HIGH_RISK, {"what": "Umumkan peluncuran"})


class HighRiskArgs(ToolArgs):
    what: Annotated[str, Field(max_length=200)]


async def _pretend(ctx: ToolContext, args: HighRiskArgs) -> dict[str, Any]:
    return {"simulated": True, "external_reference": f"SIM-TEST-{ctx.step_id}"}


def high_risk_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    """Gives the orchestrator a HIGH risk tool for one test, in memory only."""
    tool = ToolDefinition(
        name=HIGH_RISK,
        version=1,
        description="Pretends to do something that cannot be undone.",
        risk=RiskLevel.HIGH,
        permission=Permission.TASKS_CREATE,
        args_model=HighRiskArgs,
        input_schema={
            "type": "object",
            "properties": {"what": {"type": "string"}},
            "required": ["what"],
            "additionalProperties": False,
        },
        handler=_pretend,
        summarize=lambda args: args.what,
    )
    monkeypatch.setitem(tools._BY_NAME, HIGH_RISK, tool)
    spec = replace(ORCHESTRATOR, allowed_tools=(*ORCHESTRATOR.allowed_tools, HIGH_RISK))
    monkeypatch.setitem(registry._SPECS, ORCHESTRATOR.key, spec)


AGENT_SETTINGS = (
    "agent_model_planner",
    "agent_effort",
    "agent_max_output_tokens",
    "agent_request_timeout_seconds",
    "agent_refusal_fallback",
    "agent_daily_budget_usd",
    "agent_run_budget_usd",
    "agent_eval_daily_budget_usd",
    "agent_budget_utc_offset_minutes",
    "agent_approval_ttl_seconds",
    "agent_job_max_attempts",
    "video_version_budget_usd",
    "video_daily_budget_usd",
    "video_model",
    "video_effort",
    "video_request_timeout_seconds",
)


def make_worker(
    harness: Harness,
    provider: Any | None = None,
    *,
    worker_id: str = "test-worker-1",
    director: Director | None = None,
    **overrides: Any,
) -> Worker:
    """A worker connected as the agent worker's own database role (its grants are tested by every agent
    test), sharing the harness clock and audit keys."""
    api = harness.settings
    values: dict[str, Any] = {
        "app_env": "test",
        "database_url": harness.database.agent_worker_url,
        "audit_hmac_keys": api.audit_hmac_keys.get_secret_value(),
        "log_json": True,
        "worker_id": worker_id,
    }
    values.update({name: getattr(api, name) for name in AGENT_SETTINGS})
    values.update(overrides)
    settings = WorkerSettings(**values)
    database = Database(
        settings.async_database_url, pool_size=2, max_overflow=2, application_name="kbt-worker-test"
    )
    harness.on_close(database.dispose)
    ctx = WorkerContext(
        database=database,
        audit=AuditWriter(database, settings.audit_keyring, harness.clock),
        clock=harness.clock,
        settings=settings,
        provider=provider or ScriptedProvider(),
        director=director or ScriptedDirector(),
        worker_id=worker_id,
    )
    return Worker(ctx)


async def drain(worker: Worker, *, limit: int = 20) -> int:
    """Process jobs until none is ready. Returns the number of jobs processed."""
    processed = 0
    while await worker.run_once():
        processed += 1
        assert processed <= limit, "the worker did not settle"
    return processed


# ---------------------------------------------------------------------- API shortcuts
async def signed_in(
    harness: Harness, seed_user: SeedUser, name: str, *roles: tuple[str, str | None]
) -> tuple[SeededUser, httpx.AsyncClient]:
    """A new user with the given roles and a browser client signed in with MFA."""
    user = await seed_user(name, *roles)
    client = harness.client()
    await login(harness, client, user, mfa=True)
    return user, client


async def create_task(
    client: httpx.AsyncClient, unit: uuid.UUID, title: str = "Rapikan arsip", description: str | None = None
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/tasks",
        json={"business_unit_id": str(unit), "title": title, "description": description},
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


async def start_run(
    client: httpx.AsyncClient, task_id: str, *, mode: str = "PLAN_AND_EXECUTE", key: str | None = None
) -> httpx.Response:
    return await client.post(
        "/api/v1/agent-runs",
        json={"task_id": task_id, "mode": mode},
        headers={"Idempotency-Key": key or f"test-run-{next(_keys):06d}-{uuid.uuid4().hex[:8]}"},
    )


async def run_detail(client: httpx.AsyncClient, run_id: str) -> dict[str, Any]:
    response = await client.get(f"/api/v1/agent-runs/{run_id}")
    assert response.status_code == 200, response.text
    return dict(response.json())


async def record_spend(
    admin_db: asyncpg.Connection,
    *,
    run_id: str,
    business_unit_id: uuid.UUID,
    user_id: uuid.UUID,
    amount: Decimal,
) -> None:
    """A settled model call of ``amount`` USD today, booked against an existing run (test setup only)."""
    await admin_db.execute(
        "INSERT INTO app.model_usage_ledger (id, business_unit_id, run_id, agent_key, requested_by, "
        "model_alias, model_id, status, reserved_usd, cost_usd, created_at, settled_at) VALUES "
        "($1, $2, $3, 'orchestrator', $4, 'planner', 'claude-opus-5-5', 'SETTLED', $5, $5, now(), now())",
        uuid.uuid4(),
        business_unit_id,
        uuid.UUID(run_id),
        user_id,
        amount,
    )

"""The honest page of outside services: what answers for real, what is simulated, and what people do by
hand."""

import json
import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
from app.domains.agents.pricing import SCRIPTED_MODEL_ID
from app.domains.integrations.registry import IntegrationKey, State
from app.domains.publishing.platforms import SocialPlatform
from app.domains.stock.rules.base import PlatformKey

from tests.conftest import Harness, SeedUser
from tests.support.agents import make_worker, signed_in
from tests.support.marketing import insert_run

PATH = "/api/v1/integrations"
BY_HAND = [
    "FACEBOOK",
    "INSTAGRAM",
    "TIKTOK",
    "ADOBE_STOCK",
    "SHUTTERSTOCK",
    "SALES_CHANNELS",
    "PAYMENTS",
    "MESSAGES",
]


async def _states(http: Any) -> dict[str, dict[str, Any]]:
    response = await http.get(PATH)
    assert response.status_code == 200, response.text
    return {item["key"]: item for item in response.json()["items"]}


async def test_says_what_runs_and_what_people_do_by_hand(harness: Harness, seed_user: SeedUser) -> None:
    _, owner = await signed_in(harness, seed_user, "owner", ("owner", None))
    found = await _states(owner)
    assert list(found) == [key.value for key in IntegrationKey]
    assert {key for key, item in found.items() if item["state"] == "MANUAL"} == set(BY_HAND)
    # No worker reports: nobody knows, and it is said that way.
    assert found["CLAUDE"] == {"key": "CLAUDE", "state": "UNKNOWN", "model_id": None, "last_answer_at": None}
    assert found["LOGIN"]["state"] == "SIMULATED"  # the tests sign in through the local provider


def test_every_platform_of_the_code_is_on_the_page() -> None:
    keys = {key.value for key in IntegrationKey}
    assert {platform.value.upper() for platform in (*SocialPlatform, *PlatformKey)} <= keys
    states = {"CONNECTED", "UNPROVEN", "SIMULATED", "MANUAL", "UNKNOWN"}
    assert {state.value for state in State} == states


async def test_the_ai_is_connected_only_while_the_newest_call_was_answered(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    person, owner = await signed_in(harness, seed_user, "owner", ("owner", None))
    await make_worker(harness).heartbeat()
    claude = (await _states(owner))["CLAUDE"]
    assert claude["state"] == "SIMULATED"
    assert claude["model_id"] is None

    await admin_db.execute(
        "UPDATE app.worker_heartbeats SET provider = 'anthropic', model_id = 'claude-example-1'"
    )
    unit = await admin_db.fetchval("SELECT id FROM app.business_units WHERE code = 'KOPI_RETAIL'")
    answered = (harness.clock.now() - timedelta(minutes=5)).replace(microsecond=0)
    run = await insert_run(admin_db, unit, person.id)

    async def call(model: str, stop_reason: str | None, minutes: int, status: str = "SETTLED") -> None:
        await admin_db.execute(
            "INSERT INTO app.model_usage_ledger (id, business_unit_id, run_id, agent_key, requested_by, "
            "model_alias, model_id, status, reserved_usd, cost_usd, stop_reason, created_at, settled_at) "
            "VALUES ($1, $2, $3, 'orchestrator', $4, 'planner', $5, $8, 0.1, 0.1, $6, $7, $7)",
            uuid.uuid4(),
            unit,
            run,
            person.id,
            model,
            stop_reason,
            answered + timedelta(minutes=minutes),
            status,
        )

    await call(SCRIPTED_MODEL_ID, "end_turn", 4)  # the simulator answers, not Claude
    await call("claude-example-1", None, -1)  # nothing came back: paid for, not answered
    claude = (await _states(owner))["CLAUDE"]
    assert claude == {
        "key": "CLAUDE",
        "state": "UNPROVEN",
        "model_id": "claude-example-1",
        "last_answer_at": None,
    }
    await call("claude-example-1", "end_turn", 0)
    claude = (await _states(owner))["CLAUDE"]
    last = answered.isoformat().replace("+00:00", "Z")
    assert (claude["state"], claude["last_answer_at"]) == ("CONNECTED", last)
    # The key was taken back since: the call was refused and cost nothing.
    await call("claude-example-1", None, 2, "RELEASED")
    claude = (await _states(owner))["CLAUDE"]
    assert (claude["state"], claude["last_answer_at"]) == ("UNPROVEN", last)


async def test_shows_no_address_and_no_secret(harness: Harness, seed_user: SeedUser) -> None:
    _, owner = await signed_in(harness, seed_user, "owner", ("owner", None))
    body = json.dumps((await owner.get(PATH)).json())
    settings = harness.settings
    assert settings.oidc_issuer not in body
    assert "http" not in body
    assert all(
        set(item) == {"key", "state", "model_id", "last_answer_at"} for item in json.loads(body)["items"]
    )


@pytest.mark.parametrize(
    ("role", "status"),
    [("administrator", 200), ("finance", 200), ("viewer_auditor", 200), ("stock_operator", 403)],
)
async def test_is_for_those_who_look_after_the_office(
    harness: Harness, seed_user: SeedUser, role: str, status: int
) -> None:
    _, http = await signed_in(harness, seed_user, "orang", (role, None if status == 200 else "STOCK_VIDEO"))
    assert (await http.get(PATH)).status_code == status

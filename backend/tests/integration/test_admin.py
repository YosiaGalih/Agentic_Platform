"""User and role administration: permissions, step-up, anti-escalation and last-Owner protection."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from app.core.errors import Conflict
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.principal import Principal
from app.domains.identity.sessions import SESSION_COOKIE

from tests.conftest import Harness, SeededUser, SeedUser, login


async def _logged_in(harness: Harness, user: SeededUser, **kwargs: Any) -> httpx.AsyncClient:
    client = harness.client()
    await login(harness, client, user, **kwargs)
    return client


async def _audit(admin_db: asyncpg.Connection, action: str, resource_id: object) -> list[asyncpg.Record]:
    return await admin_db.fetch(
        "SELECT outcome, reason_code, actor_user_id, business_unit_id, safe_metadata FROM app.audit_logs "
        "WHERE action = $1 AND resource_id = $2 ORDER BY seq",
        action,
        str(resource_id),
    )


async def _grants(admin_db: asyncpg.Connection, user_id: uuid.UUID) -> list[str]:
    rows = await admin_db.fetch(
        "SELECT role_code FROM app.user_roles WHERE user_id = $1 ORDER BY role_code", user_id
    )
    return [row["role_code"] for row in rows]


async def _status(admin_db: asyncpg.Connection, user_id: uuid.UUID) -> str:
    return str(await admin_db.fetchval("SELECT status FROM app.users WHERE id = $1", user_id))


async def _principal(harness: Harness, client: httpx.AsyncClient) -> Principal:
    token = client.cookies.get(SESSION_COOKIE)
    assert token
    async with harness.services.database.session() as db:
        principal = await harness.services.sessions.resolve(db, token)
        await db.commit()
    return principal


# ---------------------------------------------------------------------- reading
async def test_user_directory_requires_users_read(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    stock = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    auditor = await seed_user("auditor", ("viewer_auditor", None))
    admin = await seed_user("admin", ("administrator", None))
    for user in (stock, auditor):
        client = await _logged_in(harness, user)
        for path in ("/api/v1/users", "/api/v1/roles"):
            response = await client.get(path)
            assert response.status_code == 403, path
            assert response.json()["code"] == "PERMISSION_DENIED"
    denials = await admin_db.fetch(
        "SELECT safe_metadata FROM app.audit_logs WHERE action = 'authz.denied' AND actor_user_id = $1",
        stock.id,
    )
    assert {d["safe_metadata"]["attempted_action"] for d in denials} == {
        "GET /api/v1/users",
        "GET /api/v1/roles",
    }
    assert {d["safe_metadata"]["permission"] for d in denials} == {"users.read"}

    client = await _logged_in(harness, admin)
    users = (await client.get("/api/v1/users")).json()["items"]
    assert sorted(u["email"] for u in users) == ["admin@kbt.test", "auditor@kbt.test", "stock@kbt.test"]
    stock_out = next(u for u in users if u["email"] == "stock@kbt.test")
    assert [(g["role"], g["scope_type"]) for g in stock_out["roles"]] == [("stock_operator", "BUSINESS_UNIT")]
    roles = {r["code"]: r for r in (await client.get("/api/v1/roles")).json()["items"]}
    assert roles["owner"]["privileged"]
    assert roles["owner"]["global_only"]
    assert "roles.assign_privileged" not in roles["administrator"]["permissions"]


# ---------------------------------------------------------------------- step-up
async def test_changes_require_permission_before_step_up(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    stock = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    other = await seed_user("kopi", ("marketing_operator", "KOPI_RETAIL"))
    client = await _logged_in(harness, stock)
    response = await client.post("/api/v1/users", json={"email": "new@kbt.test", "display_name": "New"})
    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_DENIED"
    assert (await client.post(f"/api/v1/users/{other.id}/suspend")).status_code == 403
    denials = await admin_db.fetch(
        "SELECT safe_metadata FROM app.audit_logs WHERE action = 'authz.denied' AND actor_user_id = $1 "
        "ORDER BY seq",
        stock.id,
    )
    assert [d["safe_metadata"]["attempted_action"] for d in denials] == [
        "POST /api/v1/users",
        "POST /api/v1/users/{user_id}/suspend",
    ]
    assert await _status(admin_db, other.id) == "ACTIVE"


async def test_changes_require_recent_mfa(harness: Harness, seed_user: SeedUser) -> None:
    admin = await seed_user("admin", ("administrator", None))
    target = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = await _logged_in(harness, admin)
    harness.clock.advance(timedelta(minutes=16))
    response = await client.post(f"/api/v1/users/{target.id}/suspend")
    assert response.status_code == 401
    assert response.json()["code"] == "STEP_UP_REQUIRED"
    assert (await client.get("/api/v1/users")).status_code == 200  # reading needs no step-up

    stale = await _logged_in(harness, admin, auth_age_seconds=20 * 60)
    assert (await stale.post(f"/api/v1/users/{target.id}/suspend")).json()["code"] == "STEP_UP_REQUIRED"

    await login(harness, client, admin, step_up=True)
    assert (await client.post(f"/api/v1/users/{target.id}/suspend")).status_code == 200


# ---------------------------------------------------------------------- invitations
async def test_invite_user(harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection) -> None:
    admin = await seed_user("admin", ("administrator", None))
    client = await _logged_in(harness, admin)
    response = await client.post(
        "/api/v1/users", json={"email": " New.Person@KBT.test ", "display_name": "  New Person "}
    )
    assert response.status_code == 201, response.text
    invited = response.json()
    assert invited["email"] == "New.Person@kbt.test"
    assert invited["display_name"] == "New Person"
    assert invited["status"] == "INVITED"
    assert invited["roles"] == []
    [event] = await _audit(admin_db, "user.invite", invited["id"])
    assert event["outcome"] == "SUCCESS"
    assert event["actor_user_id"] == admin.id

    duplicate = await client.post("/api/v1/users", json={"email": "new.person@kbt.test", "display_name": "X"})
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "CONFLICT"


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"email": "not-an-email", "display_name": "X"}, "email"),
        ({"email": "a@b.test\r\nBcc: x@y.test", "display_name": "X"}, "email"),
        ({"email": "a@kbt.test", "display_name": "bad\x00name"}, "display_name"),
        ({"email": "a@kbt.test", "display_name": "X", "status": "ACTIVE"}, "status"),
        ({"email": "a@kbt.test", "display_name": "X", "roles": ["owner"]}, "roles"),
        ({"email": "a@kbt.test", "display_name": "X", "identity_subject": "attacker"}, "identity_subject"),
    ],
)
async def test_invite_input_is_validated(
    harness: Harness, seed_user: SeedUser, body: dict[str, Any], field: str
) -> None:
    admin = await seed_user("admin", ("administrator", None))
    client = await _logged_in(harness, admin)
    response = await client.post("/api/v1/users", json=body)
    assert response.status_code == 400, response.text
    assert field in [e["field"] for e in response.json()["field_errors"]]


# ---------------------------------------------------------------------- escalation guards
async def test_administrator_cannot_escalate(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    admin = await seed_user("admin", ("administrator", None))
    other_admin = await seed_user("admin2", ("administrator", None))
    owner = await seed_user("owner", ("owner", None))
    stock = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = await _logged_in(harness, admin)

    attempts = [
        (
            "privileged_role",
            await client.post(
                f"/api/v1/users/{stock.id}/roles", json={"role": "owner", "scope_type": "GLOBAL"}
            ),
        ),
        (
            "privileged_role",
            await client.post(
                f"/api/v1/users/{stock.id}/roles", json={"role": "administrator", "scope_type": "GLOBAL"}
            ),
        ),
        ("privileged_target", await client.post(f"/api/v1/users/{owner.id}/suspend")),
        ("privileged_target", await client.post(f"/api/v1/users/{other_admin.id}/suspend")),
        ("privileged_target", await client.post(f"/api/v1/users/{owner.id}/sessions/revoke")),
        (
            "privileged_target",
            await client.post(
                f"/api/v1/users/{other_admin.id}/roles", json={"role": "finance", "scope_type": "GLOBAL"}
            ),
        ),
        (
            "self_modification",
            await client.post(
                f"/api/v1/users/{admin.id}/roles", json={"role": "finance", "scope_type": "GLOBAL"}
            ),
        ),
        ("self_modification", await client.post(f"/api/v1/users/{admin.id}/suspend")),
    ]
    for reason, response in attempts:
        assert response.status_code == 403, (reason, response.text)
        assert response.json()["code"] == "PERMISSION_DENIED"
    reasons = await admin_db.fetch(
        "SELECT reason_code FROM app.audit_logs "
        "WHERE action = 'authz.denied' AND actor_user_id = $1 ORDER BY seq",
        admin.id,
    )
    assert [r["reason_code"] for r in reasons] == [reason for reason, _ in attempts]
    owner_grant = await admin_db.fetchval("SELECT id FROM app.user_roles WHERE user_id = $1", owner.id)
    response = await client.delete(f"/api/v1/users/{owner.id}/roles/{owner_grant}")
    assert response.status_code == 403
    assert await _grants(admin_db, owner.id) == ["owner"]
    assert await _grants(admin_db, stock.id) == ["stock_operator"]
    assert await _status(admin_db, owner.id) == "ACTIVE"


async def test_owner_grants_privileged_roles_and_target_sessions_are_revoked(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    owner = await seed_user("owner", ("owner", None))
    stock = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    stock_client = await _logged_in(harness, stock)
    client = await _logged_in(harness, owner)
    response = await client.post(
        f"/api/v1/users/{stock.id}/roles", json={"role": "administrator", "scope_type": "GLOBAL"}
    )
    assert response.status_code == 201, response.text
    grant = response.json()
    assert grant["role"] == "administrator"
    assert grant["business_unit_id"] is None
    assert (await stock_client.get("/api/v1/me")).json()["code"] == "SESSION_EXPIRED"
    [event] = await _audit(admin_db, "rbac.role.grant", stock.id)
    assert event["safe_metadata"]["revoked_sessions"] == 1
    assert event["safe_metadata"]["role"] == "administrator"


async def test_unit_grant_takes_effect_after_new_login(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    admin = await seed_user("admin", ("administrator", None))
    stock = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = await _logged_in(harness, admin)
    client_services = business_units["CLIENT_SERVICES"]
    response = await client.post(
        f"/api/v1/users/{stock.id}/roles",
        json={
            "role": "creative_operator",
            "scope_type": "BUSINESS_UNIT",
            "business_unit_id": str(client_services),
        },
    )
    assert response.status_code == 201, response.text
    stock_client = await _logged_in(harness, stock)
    listing = await stock_client.get("/api/v1/tasks", params={"business_unit_id": str(client_services)})
    assert listing.status_code == 200


@pytest.mark.parametrize(
    ("body", "status", "field", "code"),
    [
        (
            {"role": "finance", "scope_type": "GLOBAL", "business_unit_id": "UNIT"},
            400,
            "business_unit_id",
            "must_be_null_for_global",
        ),
        (
            {"role": "owner", "scope_type": "BUSINESS_UNIT", "business_unit_id": "UNIT"},
            400,
            "scope_type",
            "role_requires_global_scope",
        ),
        (
            {"role": "finance", "scope_type": "BUSINESS_UNIT"},
            400,
            "business_unit_id",
            "unknown_business_unit",
        ),
        (
            {"role": "finance", "scope_type": "BUSINESS_UNIT", "business_unit_id": "RANDOM"},
            400,
            "business_unit_id",
            "unknown_business_unit",
        ),
        ({"role": "superuser", "scope_type": "GLOBAL"}, 400, "role", None),
        ({"role": "finance", "scope_type": "PLANET"}, 400, "scope_type", None),
        ({"role": "finance", "scope_type": "GLOBAL", "granted_by": "UNIT"}, 400, "granted_by", None),
    ],
)
async def test_role_grant_validation(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    body: dict[str, Any],
    status: int,
    field: str,
    code: str | None,
) -> None:
    owner = await seed_user("owner", ("owner", None))
    stock = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = await _logged_in(harness, owner)
    replacements = {"UNIT": str(business_units["STOCK_VIDEO"]), "RANDOM": str(uuid.uuid4())}
    payload = {k: replacements.get(v, v) if isinstance(v, str) else v for k, v in body.items()}
    response = await client.post(f"/api/v1/users/{stock.id}/roles", json=payload)
    assert response.status_code == status, response.text
    errors = {e["field"]: e["code"] for e in response.json()["field_errors"]}
    assert field in errors
    if code:
        assert errors[field] == code


async def test_duplicate_grant_conflicts(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    admin = await seed_user("admin", ("administrator", None))
    stock = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = await _logged_in(harness, admin)
    body = {
        "role": "stock_operator",
        "scope_type": "BUSINESS_UNIT",
        "business_unit_id": str(business_units["STOCK_VIDEO"]),
    }
    response = await client.post(f"/api/v1/users/{stock.id}/roles", json=body)
    assert response.status_code == 409
    assert response.json()["code"] == "CONFLICT"
    body = {"role": "finance", "scope_type": "GLOBAL"}
    assert (await client.post(f"/api/v1/users/{stock.id}/roles", json=body)).status_code == 201
    assert (await client.post(f"/api/v1/users/{stock.id}/roles", json=body)).status_code == 409


async def test_revoke_role(harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection) -> None:
    admin = await seed_user("admin", ("administrator", None))
    stock = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    kopi = await seed_user("kopi", ("marketing_operator", "KOPI_RETAIL"))
    stock_client = await _logged_in(harness, stock)
    client = await _logged_in(harness, admin)
    stock_grant = await admin_db.fetchval("SELECT id FROM app.user_roles WHERE user_id = $1", stock.id)

    # A grant addressed through another user's path, or one that does not exist, is not found.
    assert (await client.delete(f"/api/v1/users/{kopi.id}/roles/{stock_grant}")).status_code == 404
    assert (await client.delete(f"/api/v1/users/{stock.id}/roles/{uuid.uuid4()}")).status_code == 404
    assert await _grants(admin_db, stock.id) == ["stock_operator"]

    assert (await client.delete(f"/api/v1/users/{stock.id}/roles/{stock_grant}")).status_code == 204
    assert await _grants(admin_db, stock.id) == []
    assert (await stock_client.get("/api/v1/me")).json()["code"] == "SESSION_EXPIRED"
    [event] = await _audit(admin_db, "rbac.role.revoke", stock.id)
    assert event["safe_metadata"]["role"] == "stock_operator"


# ---------------------------------------------------------------------- suspension
async def test_suspend_and_reactivate(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    admin = await seed_user("admin", ("administrator", None))
    stock = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    stock_client = await _logged_in(harness, stock)
    client = await _logged_in(harness, admin)

    response = await client.post(f"/api/v1/users/{stock.id}/suspend")
    assert response.status_code == 200
    assert response.json()["status"] == "SUSPENDED"
    assert (await stock_client.get("/api/v1/me")).json()["code"] == "SESSION_EXPIRED"
    assert (await client.post(f"/api/v1/users/{stock.id}/suspend")).status_code == 409
    [event] = await _audit(admin_db, "user.suspend", stock.id)
    assert event["safe_metadata"] == {"revoked_sessions": 1}

    retry = harness.client()
    location = (await retry.get("/api/v1/auth/login")).headers["location"]
    callback = await retry.get(harness.idp.authorize(location, stock.sub))
    assert callback.headers["location"].endswith("/login?error=access_denied")

    response = await client.post(f"/api/v1/users/{stock.id}/reactivate")
    assert response.status_code == 200
    assert response.json()["status"] == "ACTIVE"
    assert (await client.post(f"/api/v1/users/{stock.id}/reactivate")).status_code == 409
    await _logged_in(harness, stock)


async def test_admin_revokes_all_sessions_of_a_user(harness: Harness, seed_user: SeedUser) -> None:
    admin = await seed_user("admin", ("administrator", None))
    stock = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    laptop = await _logged_in(harness, stock)
    phone = await _logged_in(harness, stock)
    client = await _logged_in(harness, admin)
    response = await client.post(f"/api/v1/users/{stock.id}/sessions/revoke")
    assert response.json() == {"revoked": 2}
    for device in (laptop, phone):
        assert (await device.get("/api/v1/me")).status_code == 401


async def test_unknown_users_are_not_found(harness: Harness, seed_user: SeedUser) -> None:
    owner = await seed_user("owner", ("owner", None))
    client = await _logged_in(harness, owner)
    missing = uuid.uuid4()
    for path in (
        f"/api/v1/users/{missing}/suspend",
        f"/api/v1/users/{missing}/reactivate",
        f"/api/v1/users/{missing}/sessions/revoke",
    ):
        assert (await client.post(path)).status_code == 404, path
    response = await client.post(
        f"/api/v1/users/{missing}/roles", json={"role": "finance", "scope_type": "GLOBAL"}
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------- last owner
async def test_last_active_owner_is_protected_against_stale_principals(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    """A request authenticated just before its actor lost Owner status must not remove the last Owner."""
    acting = await seed_user("owner", ("owner", None))
    last = await seed_user("last", ("owner", None))
    principal = await _principal(harness, await _logged_in(harness, acting))
    await admin_db.execute("UPDATE app.users SET status = 'SUSPENDED' WHERE id = $1", acting.id)
    last_grant = await admin_db.fetchval("SELECT id FROM app.user_roles WHERE user_id = $1", last.id)

    async with harness.services.database.session(principal.rls_context()) as session:
        uow = UnitOfWork(session, harness.services.audit)
        with pytest.raises(Conflict):
            await harness.services.users.suspend(uow, principal, last.id)
    async with harness.services.database.session(principal.rls_context()) as session:
        uow = UnitOfWork(session, harness.services.audit)
        with pytest.raises(Conflict):
            await harness.services.users.revoke_role(uow, principal, last.id, last_grant)
    assert await _status(admin_db, last.id) == "ACTIVE"
    assert await _grants(admin_db, last.id) == ["owner"]


async def test_owners_suspending_each_other_concurrently_leave_one_owner(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = await seed_user("alice", ("owner", None))
    bob = await seed_user("bob", ("owner", None))
    alice_client = await _logged_in(harness, alice)
    bob_client = await _logged_in(harness, bob)

    # Rendezvous after each request has locked its target row: without serialisation both would
    # then wait for each other's row (a deadlock PostgreSQL resolves by aborting one of them).
    users = harness.services.users
    original = users._holds_privileged_role
    arrivals: list[uuid.UUID] = []
    both_arrived = asyncio.Event()

    async def rendezvous(uow: UnitOfWork, user_id: uuid.UUID) -> bool:
        arrivals.append(user_id)
        if len(arrivals) >= 2:
            both_arrived.set()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(both_arrived.wait(), timeout=0.5)
        return await original(uow, user_id)

    monkeypatch.setattr(users, "_holds_privileged_role", rendezvous)
    responses = await asyncio.gather(
        alice_client.post(f"/api/v1/users/{bob.id}/suspend"),
        bob_client.post(f"/api/v1/users/{alice.id}/suspend"),
    )
    winner, loser = sorted(responses, key=lambda r: r.status_code)
    assert winner.status_code == 200, winner.text
    if loser.status_code == 409:
        # Rejected by the last-Owner rule, not aborted by a deadlock (generic conflict message).
        assert loser.json()["message"] == "The last active Owner cannot be suspended.", loser.text
    else:
        assert loser.json()["code"] == "SESSION_EXPIRED", loser.text
    statuses = sorted([await _status(admin_db, alice.id), await _status(admin_db, bob.id)])
    assert statuses == ["ACTIVE", "SUSPENDED"]

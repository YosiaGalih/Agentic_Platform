"""The browser login flow end to end (real database, real Redis, fake IdP)."""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import asyncpg
import httpx
import pytest
from app.core.logging import configure_logging
from app.domains.identity.sessions import hash_session_token
from redis.asyncio import Redis

from tests.conftest import ISSUER, Harness, HarnessFactory, SeedUser, finish_login, login, start_login


def _error_of(response: httpx.Response) -> str | None:
    assert response.status_code == 303, response.text
    location = urlsplit(response.headers["location"])
    if location.path != "/login":
        return None
    return parse_qs(location.query).get("error", [None])[0]


async def _last_login_audit(admin_db: asyncpg.Connection) -> asyncpg.Record:
    return await admin_db.fetchrow(
        "SELECT outcome, reason_code, actor_user_id, safe_metadata FROM app.audit_logs "
        "WHERE action = 'auth.login' ORDER BY seq DESC LIMIT 1"
    )


async def test_successful_login_sets_a_hardened_session_cookie(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    location = await start_login(client, return_to="/tasks?status=DRAFT")
    assert location.startswith(f"{ISSUER}/authorize?")
    query = parse_qs(urlsplit(location).query)
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["https://office.kbt.test/api/v1/auth/callback"]
    assert "prompt" not in query

    response = await finish_login(client, harness.idp.authorize(location, user.sub, mfa=False))
    assert response.status_code == 303
    assert response.headers["location"] == "https://office.kbt.test/tasks?status=DRAFT"
    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith("__Host-session="))
    attributes = {part.strip().lower() for part in session_cookie.split(";")[1:]}
    assert {"secure", "httponly", "path=/", "samesite=lax"} <= attributes
    assert not any(a.startswith("domain") for a in attributes)
    assert any(c.startswith("__Host-oidc_tx=") and "max-age=0" in c.lower() for c in cookies)

    token = client.cookies["__Host-session"]
    stored = await admin_db.fetchrow("SELECT token_hash, mfa_authenticated FROM app.user_sessions")
    assert bytes(stored["token_hash"]) == hash_session_token(token)
    assert stored["mfa_authenticated"] is False
    assert token.encode() not in bytes(stored["token_hash"])

    audit = await _last_login_audit(admin_db)
    assert (audit["outcome"], audit["actor_user_id"]) == ("SUCCESS", user.id)


async def test_me_reports_scoped_permissions(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, object]
) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    me = await login(harness, harness.client(), user, mfa=False)
    assert me["global_permissions"] == []
    assert [u["code"] for u in me["business_units"]] == ["STOCK_VIDEO"]
    assert me["business_units"][0]["permissions"] == [
        "agent_runs.create",
        "agent_runs.read",
        "agents.read",
        "approvals.decide",
        "approvals.read",
        "assets.archive",
        "assets.download_original",
        "assets.read",
        "assets.upload",
        "creative.edit",
        "creative.read",
        "knowledge.edit",
        "knowledge.read",
        "office.overview.read",
        "stock.edit",
        "stock.read",
        "stock.royalties.import",
        "stock.royalties.read",
        "stock.videos.generate",
        "tasks.create",
        "tasks.read",
        "tasks.update",
    ]
    assert me["session"]["mfa_authenticated"] is False
    assert me["session"]["step_up_valid_until"] is None
    assert len(me["csrf_token"]) == 43


async def test_state_is_single_use_and_bound_to_the_browser(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    browser = harness.client()
    location = await start_login(browser)
    callback = harness.idp.authorize(location, user.sub)

    # A different browser (no __Host-oidc_tx cookie) cannot complete someone else's login (login CSRF).
    attacker = harness.client()
    assert _error_of(await finish_login(attacker, callback)) == "invalid_state"
    # The attempt consumed the state: even the legitimate browser cannot reuse it now.
    assert _error_of(await finish_login(browser, callback)) == "invalid_state"


async def test_replayed_callback_is_rejected(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    location = await start_login(client)
    callback = harness.idp.authorize(location, user.sub)
    assert _error_of(await finish_login(client, callback)) is None
    assert _error_of(await finish_login(client, callback)) == "invalid_state"


@pytest.mark.parametrize(
    "query",
    ["", "?code=abc", "?state=unknown&code=abc", "?state=" + "x" * 300 + "&code=abc"],
)
async def test_callback_without_valid_state(harness: Harness, query: str) -> None:
    assert _error_of(await harness.client().get(f"/api/v1/auth/callback{query}")) == "invalid_state"


async def test_tampered_browser_binding_cookie(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    location = await start_login(client)
    client.cookies.set("__Host-oidc_tx", "tampered-value")
    assert _error_of(await finish_login(client, harness.idp.authorize(location, user.sub))) == "invalid_state"


@pytest.mark.parametrize(
    ("error", "expected"),
    [("access_denied", "access_denied"), ("server_error", "idp_error"), ("<script>", "idp_error")],
)
async def test_identity_provider_errors(harness: Harness, error: str, expected: str) -> None:
    client = harness.client()
    location = await start_login(client)
    state = parse_qs(urlsplit(location).query)["state"][0]
    response = await client.get("/api/v1/auth/callback", params={"state": state, "error": error})
    assert _error_of(response) == expected


async def test_issuer_mix_up_is_rejected(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    location = await start_login(client)
    callback = harness.idp.authorize(location, user.sub).replace(
        "iss=https%3A%2F%2Fidp.kbt.test", "iss=https%3A%2F%2Fevil"
    )
    assert _error_of(await finish_login(client, callback)) == "login_failed"


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        ({"signing": "attacker"}, "id_token_invalid"),
        ({"signing": "none"}, "id_token_alg_not_allowed"),
        ({"signing": "hs256-secret"}, "id_token_alg_not_allowed"),
        ({"claim_overrides": {"aud": "other-client"}}, "id_token_audience_invalid"),
        ({"claim_overrides": {"nonce": "other"}}, "id_token_nonce_mismatch"),
        ({"claim_overrides": {"iss": "https://evil.example.com"}}, "id_token_issuer_invalid"),
        ({"claim_overrides": {"exp": 1}}, "id_token_expired"),
        ({"token_status": 500}, "token_exchange_rejected"),
        ({"omit_id_token": True}, "id_token_missing"),
    ],
)
async def test_hostile_token_responses_fail_the_login(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, setup: dict[str, object], reason: str
) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    for key, value in setup.items():
        setattr(harness.idp.behaviour, key, value)
    client = harness.client()
    location = await start_login(client)
    assert _error_of(await finish_login(client, harness.idp.authorize(location, user.sub))) == "login_failed"
    assert "__Host-session" not in client.cookies
    audit = await _last_login_audit(admin_db)
    assert (audit["outcome"], audit["reason_code"]) == ("FAILED", reason)


async def test_pkce_verifier_must_match(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    location = await start_login(client)
    callback = harness.idp.authorize(location, user.sub)
    code = parse_qs(urlsplit(callback).query)["code"][0]
    harness.idp.codes[code].code_challenge = "challenge-of-another-verifier"
    assert _error_of(await finish_login(client, callback)) == "login_failed"


async def test_unknown_identity_is_denied(harness: Harness, admin_db: asyncpg.Connection) -> None:
    harness.idp.add_user("sub-stranger", "stranger@kbt.test")
    client = harness.client()
    location = await start_login(client)
    response = await finish_login(client, harness.idp.authorize(location, "sub-stranger"))
    assert _error_of(response) == "access_denied"
    audit = await _last_login_audit(admin_db)
    assert (audit["outcome"], audit["reason_code"]) == ("DENIED", "unknown_identity")
    assert "stranger@kbt.test" not in str(audit["safe_metadata"])


async def test_invitation_is_bound_on_first_login(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    invited = await seed_user(
        "newbie", ("finance", None), status="INVITED", bound=False, email="NewBie@KBT.test"
    )
    harness.idp.users[invited.sub].email = "newbie@kbt.test"  # IdP reports a differently cased address
    me = await login(harness, harness.client(), invited, mfa=False)
    assert me["user"]["id"] == str(invited.id)
    row = await admin_db.fetchrow("SELECT status, identity_subject FROM app.users WHERE id = $1", invited.id)
    assert (row["status"], row["identity_subject"]) == ("ACTIVE", invited.sub)


async def test_invitation_requires_a_verified_email(harness: Harness, seed_user: SeedUser) -> None:
    invited = await seed_user(
        "newbie", ("finance", None), status="INVITED", bound=False, idp_email_verified=False
    )
    client = harness.client()
    location = await start_login(client)
    assert (
        _error_of(await finish_login(client, harness.idp.authorize(location, invited.sub))) == "access_denied"
    )


async def test_invitation_for_another_issuer_is_not_claimable(harness: Harness, seed_user: SeedUser) -> None:
    invited = await seed_user(
        "newbie", ("finance", None), status="INVITED", bound=False, issuer="https://other-idp.example.com"
    )
    client = harness.client()
    location = await start_login(client)
    assert (
        _error_of(await finish_login(client, harness.idp.authorize(location, invited.sub))) == "access_denied"
    )


async def test_identity_bound_to_one_user_cannot_claim_another_invitation(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    existing = await seed_user("alice", ("finance", None))
    await seed_user("victim", ("owner", None), status="INVITED", bound=False, email="victim@kbt.test")
    harness.idp.users[existing.sub].email = "victim@kbt.test"  # alice changes her IdP e-mail to the victim's
    me = await login(harness, harness.client(), existing, mfa=True)
    assert me["user"]["id"] == str(existing.id)  # still alice; the owner invitation stays unclaimed
    status = await admin_db.fetchval("SELECT status FROM app.users WHERE email = 'victim@kbt.test'")
    assert status == "INVITED"


async def test_suspended_user_cannot_log_in(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("gone", ("finance", None), status="SUSPENDED")
    client = harness.client()
    location = await start_login(client)
    assert _error_of(await finish_login(client, harness.idp.authorize(location, user.sub))) == "access_denied"


async def test_mfa_is_mandatory_for_privileged_roles(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    owner = await seed_user("owner", ("owner", None))
    client = harness.client()
    location = await start_login(client)
    response = await finish_login(client, harness.idp.authorize(location, owner.sub, mfa=False))
    assert _error_of(response) == "mfa_required"
    audit = await _last_login_audit(admin_db)
    assert (audit["outcome"], audit["reason_code"], audit["actor_user_id"]) == (
        "DENIED",
        "mfa_required",
        owner.id,
    )


async def test_trusting_the_idp_mfa_policy_is_explicit(
    make_harness: HarnessFactory, seed_user: SeedUser
) -> None:
    harness = await make_harness(oidc_trust_idp_mfa_policy=True)
    owner = await seed_user("owner", ("owner", None))
    me = await login(harness, harness.client(), owner, mfa=False)
    assert me["session"]["mfa_authenticated"] is True


async def test_step_up_forces_reauthentication(harness: Harness, seed_user: SeedUser) -> None:
    owner = await seed_user("owner", ("owner", None))
    client = harness.client()
    await login(harness, client, owner)
    location = await start_login(client, step_up=True)
    query = parse_qs(urlsplit(location).query)
    assert query["prompt"] == ["login"]
    assert query["max_age"] == ["0"]
    # An IdP that silently reuses an old authentication is refused.
    stale = harness.idp.authorize(location, owner.sub, auth_age_seconds=3600)
    assert _error_of(await finish_login(client, stale)) == "login_failed"
    # Step-up without MFA is refused even for non-privileged users.
    location = await start_login(client, step_up=True)
    assert _error_of(await finish_login(client, harness.idp.authorize(location, owner.sub, mfa=False))) == (
        "mfa_required"
    )


async def test_login_rotates_the_previous_session(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    await login(harness, client, user, mfa=False)
    first = client.cookies["__Host-session"]
    await login(harness, client, user, mfa=False)
    assert client.cookies["__Host-session"] != first
    rows = await admin_db.fetch("SELECT revoke_reason FROM app.user_sessions ORDER BY created_at")
    assert [r["revoke_reason"] for r in rows] == ["SESSION_ROTATED", None]
    stale = harness.client()
    stale.cookies.set("__Host-session", first)
    assert (await stale.get("/api/v1/me")).status_code == 401


@pytest.mark.parametrize(
    "return_to", ["https://evil.example.com", "//evil.example.com", "/\\evil.example.com"]
)
async def test_open_redirects_are_neutralised(harness: Harness, seed_user: SeedUser, return_to: str) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    location = await start_login(client, return_to=return_to)
    response = await finish_login(client, harness.idp.authorize(location, user.sub))
    assert response.headers["location"] == "https://office.kbt.test/"


async def test_identity_provider_outage_reports_unavailable(harness: Harness) -> None:
    harness.idp.fail_network = True
    response = await harness.client().get("/api/v1/auth/login")
    assert _error_of(response) == "unavailable"


async def test_login_fails_closed_without_redis(make_harness: HarnessFactory) -> None:
    harness = await make_harness(redis_url="redis://127.0.0.1:1/0")
    response = await harness.client().get("/api/v1/auth/login")
    assert _error_of(response) == "unavailable"


async def test_transaction_state_expires(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    location = await start_login(client)
    callback = harness.idp.authorize(location, user.sub)
    redis = Redis.from_url(harness.settings.redis_url.get_secret_value())
    try:
        keys = [k async for k in redis.scan_iter("oidc:tx:*")]
        assert len(keys) == 1
        ttl = await redis.ttl(keys[0])
        assert 0 < ttl <= harness.settings.oidc_transaction_ttl_seconds
        await redis.delete(keys[0])  # what expiry does
    finally:
        await redis.aclose()
    assert _error_of(await finish_login(client, callback)) == "invalid_state"


async def test_idp_tokens_are_not_logged(
    harness: Harness, seed_user: SeedUser, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("INFO", json=True)  # bind the handler to the captured stdout
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    harness.idp.behaviour.claim_overrides = {"exp": 1}  # force a failure path that logs
    location = await start_login(client)
    callback = harness.idp.authorize(location, user.sub)
    code = parse_qs(urlsplit(callback).query)["code"][0]
    await finish_login(client, callback)
    harness.idp.reset_behaviour()
    await login(harness, client, user)
    output = capsys.readouterr()
    logs = output.out + output.err
    assert '"login_failed"' in logs  # the logs were really captured
    assert '"http_request"' in logs
    assert code not in logs
    assert client.cookies["__Host-session"] not in logs
    assert "eyJ" not in logs


async def test_session_absolute_lifetime_matches_cookie(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    me = await login(harness, client, user)
    assert me["session"]["expires_at"] > me["session"]["idle_expires_at"]
    harness.clock.advance(timedelta(seconds=harness.settings.session_absolute_timeout_seconds + 1))
    assert (await client.get("/api/v1/me")).status_code == 401

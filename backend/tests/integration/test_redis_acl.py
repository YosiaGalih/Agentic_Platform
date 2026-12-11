"""The Redis ACL of the local stack (infra/redis/start.sh) allows exactly what the API uses.

The ``kbt_api`` rule is read from ``infra/redis/start.sh`` (its single source of truth) and applied
to a throw-away ACL user on the test Redis; the real login flow, rate limiter and readiness probe
then run through that user. A Redis command the API starts using without an ACL update fails here
instead of in a deployment. (The first end-to-end run found exactly that: redis-py's ``incr()``
sends INCRBY, so the per-IP limiter failed open and the login limiter failed closed.)
"""

from __future__ import annotations

import re
import secrets
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import pytest
from redis.asyncio import Redis
from redis.exceptions import NoPermissionError

from tests.conftest import BACKEND_DIR, REDIS_URL, HarnessFactory, SeedUser, login

START_SCRIPT = BACKEND_DIR.parent / "infra" / "redis" / "start.sh"
_RULE = re.compile(r"^user kbt_api on #\$\{password_sha256\} (?P<rules>.+)$", re.MULTILINE)
_KEY_PREFIXES = ("oidc:tx:", "rl:")


def deployed_acl_rules() -> list[str]:
    match = _RULE.search(START_SCRIPT.read_text(encoding="utf-8"))
    assert match is not None, "the kbt_api rule (hashed password) was not found in infra/redis/start.sh"
    return match.group("rules").split()


@pytest.fixture
async def acl_redis_url() -> AsyncIterator[str]:
    """A Redis URL for a temporary user with the deployed kbt_api rule, on database 0 like the stack."""
    parts = urlsplit(REDIS_URL)
    admin = Redis.from_url(f"redis://{parts.netloc}/0")
    user, password = f"kbt_acl_{secrets.token_hex(4)}", secrets.token_urlsafe(24)
    await admin.execute_command("ACL", "SETUSER", user, "reset", "on", f">{password}", *deployed_acl_rules())
    try:
        yield f"redis://{user}:{password}@{parts.hostname}:{parts.port}/0"
    finally:
        await admin.execute_command("ACL", "DELUSER", user)
        for prefix in _KEY_PREFIXES:
            async for key in admin.scan_iter(match=f"{prefix}*"):
                await admin.delete(key)
        await admin.aclose()


def test_the_rule_restricts_keys_and_commands() -> None:
    rules = deployed_acl_rules()
    assert rules[:1] == ["resetkeys"]
    assert "-@all" in rules
    assert {rule for rule in rules if rule.startswith("~")} == {f"~{prefix}*" for prefix in _KEY_PREFIXES}
    assert not any(rule.startswith((">", "nopass", "allkeys", "allcommands", "+@")) for rule in rules)


async def test_login_rate_limits_and_readiness_work_under_the_acl(
    make_harness: HarnessFactory, seed_user: SeedUser, acl_redis_url: str
) -> None:
    harness = await make_harness(redis_url=acl_redis_url)
    owner = await seed_user("owner", ("owner", None))
    client = harness.client()

    # Login: login/callback rate limits (fail closed), OIDC transaction SET NX EX + GETDEL.
    me = await login(harness, client, owner)
    assert me["user"]["email"] == owner.email

    # The per-IP limiter fails OPEN on Redis errors, so check it directly as well.
    decision = await harness.services.limiter.hit("acl-probe", "203.0.113.7", limit=5, window_seconds=60)
    assert (decision.allowed, decision.count) == (True, 1)

    assert (await client.get("/readyz")).status_code == 200  # PING


@pytest.mark.parametrize(
    "command",
    [
        ("FLUSHALL",),
        ("FLUSHDB",),
        ("KEYS", "*"),
        ("SCAN", "0"),
        ("CONFIG", "GET", "*"),
        ("ACL", "LIST"),
        ("CLIENT", "LIST"),
        ("EVAL", "return 1", "0"),
        ("SELECT", "1"),
        ("GET", "rl:anything"),
        ("SET", "session:other", "1"),
        ("DEL", "oidc:tx:anything"),
    ],
)
async def test_the_acl_refuses_what_the_api_never_does(acl_redis_url: str, command: tuple[str, ...]) -> None:
    redis = Redis.from_url(acl_redis_url)
    try:
        with pytest.raises(NoPermissionError):
            await redis.execute_command(*command)
    finally:
        await redis.aclose()

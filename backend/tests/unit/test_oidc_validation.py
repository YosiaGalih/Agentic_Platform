"""ID token validation rejects every forged, replayed or misdirected token (no network, fake IdP)."""

from __future__ import annotations

import base64
from datetime import timedelta
from typing import Any

import httpx
import pytest
from app.core.clock import OffsetClock
from app.core.config import Settings
from app.domains.identity.oidc import OidcClient, OidcError

from tests.support.fake_oidc import FakeIdentityProvider, IssuedCode

ISSUER = "https://idp.kbt.test"
CLIENT_ID = "kbt-office-test"
NONCE = "expected-nonce"


@pytest.fixture
def clock() -> OffsetClock:
    return OffsetClock()


@pytest.fixture
def idp(clock: OffsetClock) -> FakeIdentityProvider:
    provider = FakeIdentityProvider(
        issuer=ISSUER,
        client_id=CLIENT_ID,
        client_secret="test-client-secret-0123456789",
        redirect_uri="https://office.kbt.test/api/v1/auth/callback",
        clock=clock,
    )
    provider.add_user("sub-1", "owner@kbt.test")
    return provider


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_env": "test",
        "app_base_url": "https://office.kbt.test",
        "database_url": "postgresql://u:p@127.0.0.1:1/db",
        "redis_url": "redis://127.0.0.1:1/0",
        "oidc_issuer": ISSUER,
        "oidc_client_id": CLIENT_ID,
        "oidc_client_secret": "test-client-secret-0123456789",
        "audit_hmac_keys": "k:" + base64.b64encode(b"k" * 32).decode(),
    }
    return Settings(**(values | overrides))


@pytest.fixture
def client(idp: FakeIdentityProvider, clock: OffsetClock) -> OidcClient:
    return OidcClient(_settings(), httpx.AsyncClient(transport=httpx.MockTransport(idp.handler)), clock)


def _issued(
    idp: FakeIdentityProvider, clock: OffsetClock, *, mfa: bool = True, auth_age: int = 0
) -> IssuedCode:
    return IssuedCode(
        user=idp.users["sub-1"],
        client_id=CLIENT_ID,
        redirect_uri=idp.redirect_uri,
        nonce=NONCE,
        code_challenge="",
        mfa=mfa,
        auth_time=int(clock.now().timestamp()) - auth_age,
    )


async def _validate(client: OidcClient, token: str, clock: OffsetClock, *, max_age: int = 3600) -> Any:
    return await client.validate_id_token(
        token, expected_nonce=NONCE, require_auth_after=clock.now() - timedelta(seconds=max_age)
    )


async def test_valid_token_is_accepted(
    client: OidcClient, idp: FakeIdentityProvider, clock: OffsetClock
) -> None:
    claims = await _validate(client, idp.make_id_token(_issued(idp, clock)), clock)
    assert claims.subject == "sub-1"
    assert claims.email == "owner@kbt.test"
    assert claims.email_verified is True
    assert client.is_mfa(claims)


async def test_password_only_login_is_not_mfa(
    client: OidcClient, idp: FakeIdentityProvider, clock: OffsetClock
) -> None:
    claims = await _validate(client, idp.make_id_token(_issued(idp, clock, mfa=False)), clock)
    assert not client.is_mfa(claims)


@pytest.mark.parametrize(
    ("behaviour", "claims", "reason"),
    [
        ({"signing": "none"}, {}, "id_token_alg_not_allowed"),
        ({"signing": "hs256-secret"}, {}, "id_token_alg_not_allowed"),
        ({"signing": "hs256-public"}, {}, "id_token_alg_not_allowed"),
        ({"signing": "attacker"}, {}, "id_token_invalid"),
        ({"header_overrides": {"kid": "unknown-kid"}}, {}, "id_token_kid_unknown"),
        ({"header_overrides": {"kid": None}}, {}, "id_token_kid_missing"),
        ({}, {"aud": "another-client"}, "id_token_audience_invalid"),
        ({}, {"iss": "https://evil.example.com"}, "id_token_issuer_invalid"),
        ({}, {"nonce": "replayed-nonce"}, "id_token_nonce_mismatch"),
        ({}, {"aud": [CLIENT_ID, "other"]}, "id_token_azp_invalid"),
        ({}, {"azp": "other"}, "id_token_azp_invalid"),
        ({}, {"sub": ""}, "id_token_subject_invalid"),
    ],
)
async def test_hostile_tokens_are_rejected(
    client: OidcClient,
    idp: FakeIdentityProvider,
    clock: OffsetClock,
    behaviour: dict[str, Any],
    claims: dict[str, Any],
    reason: str,
) -> None:
    for key, value in behaviour.items():
        setattr(idp.behaviour, key, value)
    token = idp.make_id_token(_issued(idp, clock), **claims)
    with pytest.raises(OidcError) as excinfo:
        await _validate(client, token, clock)
    assert excinfo.value.reason == reason


@pytest.mark.parametrize("claim", ["exp", "iat", "nonce", "sub", "aud", "iss"])
async def test_required_claims(
    client: OidcClient, idp: FakeIdentityProvider, clock: OffsetClock, claim: str
) -> None:
    idp.behaviour.drop_claims = {claim}
    with pytest.raises(OidcError):
        await _validate(client, idp.make_id_token(_issued(idp, clock)), clock)


async def test_expired_and_future_tokens(
    client: OidcClient, idp: FakeIdentityProvider, clock: OffsetClock
) -> None:
    token = idp.make_id_token(_issued(idp, clock))
    clock.advance(timedelta(minutes=10))
    with pytest.raises(OidcError, match="id_token_expired"):
        await _validate(client, token, clock)
    clock.reset()
    future = idp.make_id_token(_issued(idp, clock), iat=int(clock.now().timestamp()) + 3600)
    with pytest.raises(OidcError, match="id_token_iat_invalid"):
        await _validate(client, future, clock)


async def test_auth_time_is_mandatory_and_must_be_fresh_enough(
    client: OidcClient, idp: FakeIdentityProvider, clock: OffsetClock
) -> None:
    idp.behaviour.drop_claims = {"auth_time"}
    with pytest.raises(OidcError, match="auth_time_missing"):
        await _validate(client, idp.make_id_token(_issued(idp, clock)), clock)
    idp.reset_behaviour()
    stale = idp.make_id_token(_issued(idp, clock, auth_age=3600))
    with pytest.raises(OidcError, match="auth_time_stale"):
        await _validate(client, stale, clock, max_age=0)


async def test_discovery_rejects_issuer_mix_up(idp: FakeIdentityProvider, clock: OffsetClock) -> None:
    idp.discovery_overrides = {"issuer": "https://evil.example.com"}
    client = OidcClient(_settings(), httpx.AsyncClient(transport=httpx.MockTransport(idp.handler)), clock)
    with pytest.raises(OidcError, match="issuer_mismatch"):
        await client.metadata()


async def test_discovery_requires_pkce_s256(idp: FakeIdentityProvider, clock: OffsetClock) -> None:
    idp.discovery_overrides = {"code_challenge_methods_supported": ["plain"]}
    client = OidcClient(_settings(), httpx.AsyncClient(transport=httpx.MockTransport(idp.handler)), clock)
    with pytest.raises(OidcError, match="pkce_s256_unsupported"):
        await client.metadata()


async def test_provider_outage_is_reported(idp: FakeIdentityProvider, clock: OffsetClock) -> None:
    idp.fail_network = True
    client = OidcClient(_settings(), httpx.AsyncClient(transport=httpx.MockTransport(idp.handler)), clock)
    with pytest.raises(OidcError, match="discovery_failed"):
        await client.metadata()


def test_authorization_url_carries_pkce_nonce_and_max_age(client: OidcClient) -> None:
    from app.domains.identity.oidc import ProviderMetadata

    metadata = ProviderMetadata(ISSUER, f"{ISSUER}/authorize", f"{ISSUER}/token", f"{ISSUER}/jwks")
    normal = client.authorization_url(
        metadata, state="s", nonce="n", code_challenge="c", max_age=600, force_login=False
    )
    step_up = client.authorization_url(
        metadata, state="s", nonce="n", code_challenge="c", max_age=0, force_login=True
    )
    assert "code_challenge_method=S256" in normal
    assert "max_age=600" in normal
    assert "prompt=" not in normal
    assert "prompt=login" in step_up
    assert "max_age=0" in step_up

"""The dev IdP must behave like a strict provider, and must refuse to run outside local/test."""

from __future__ import annotations

import base64
import hashlib
import secrets
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import httpx
import jwt
import pytest

from dev_idp import Config, Provider, StartupRefused, create_app

ISSUER = "http://localhost:9000"
INTERNAL = "http://dev-idp:9000"
CLIENT_ID = "kbt-office-local"
CLIENT_SECRET = "s3cret:with%special+chars"
REDIRECT = "http://localhost:3000/api/v1/auth/callback"


class Clock:
    def __init__(self) -> None:
        self.value = 1_800_000_000.0

    def __call__(self) -> float:
        return self.value


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def config() -> Config:
    return Config(
        issuer=ISSUER,
        internal_url=INTERNAL,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uris=frozenset({REDIRECT}),
    )


@pytest.fixture
async def client(config: Config, clock: Clock) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(config, provider=Provider(config, now=clock))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ISSUER) as c:
        yield c


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _params(challenge: str, **overrides: str) -> dict[str, str]:
    params = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT,
        "scope": "openid email profile",
        "state": "state-123",
        "nonce": "nonce-456",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    params.update(overrides)
    return {k: v for k, v in params.items() if v != "<drop>"}


def _basic(client_id: str = CLIENT_ID, secret: str = CLIENT_SECRET) -> dict[str, str]:
    raw = f"{quote(client_id, safe='')}:{quote(secret, safe='')}".encode()
    return {"Authorization": "Basic " + base64.b64encode(raw).decode()}


async def _sign_in(
    client: httpx.AsyncClient, challenge: str, *, user: str = "dev-owner", mfa: bool = True, **extra: str
) -> dict[str, list[str]]:
    form = {**_params(challenge, **extra), "user": user, "action": "login"}
    if mfa:
        form["mfa"] = "on"
    response = await client.post("/authorize", data=form)
    assert response.status_code == 303, response.text
    location = response.headers["location"]
    assert location.startswith(REDIRECT + "?")
    return parse_qs(urlsplit(location).query)


async def _token(client: httpx.AsyncClient, code: str, verifier: str, **overrides: Any) -> httpx.Response:
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT, "code_verifier": verifier}
    form.update(overrides)
    headers = overrides.pop("headers", None) or _basic()
    form.pop("headers", None)
    return await client.post("/token", data=form, headers=headers)


# ---------------------------------------------------------------------- start-up guard
@pytest.mark.parametrize(
    "env",
    [
        {},
        {"DEV_IDP_ENABLED": "true"},
        {"DEV_IDP_ENABLED": "true", "APP_ENV": "production"},
        {"DEV_IDP_ENABLED": "true", "APP_ENV": "staging"},
        {"DEV_IDP_ENABLED": "1", "APP_ENV": "local"},
        {"DEV_IDP_ENABLED": "true", "APP_ENV": "local", "DEV_IDP_CLIENT_SECRET": "short"},
        {"DEV_IDP_ENABLED": "true", "APP_ENV": "local", "DEV_IDP_CLIENT_SECRET": "x" * 32},  # no redirect URIs
    ],
)
def test_refuses_to_start_outside_local_and_test(env: dict[str, str]) -> None:
    with pytest.raises(StartupRefused):
        Config.from_env(env)


def test_reads_the_client_secret_from_a_file(tmp_path: Any) -> None:
    secret_file = tmp_path / "secret"
    secret_file.write_text("file-secret-0123456789\n")
    config = Config.from_env(
        {
            "DEV_IDP_ENABLED": "true",
            "APP_ENV": "local",
            "DEV_IDP_CLIENT_SECRET_FILE": str(secret_file),
            "DEV_IDP_REDIRECT_URIS": REDIRECT,
        }
    )
    assert config.client_secret == "file-secret-0123456789"
    assert "file-secret" not in repr(config)


# ---------------------------------------------------------------------- discovery & keys
async def test_discovery_and_jwks(client: httpx.AsyncClient) -> None:
    document = (await client.get("/.well-known/openid-configuration")).json()
    assert document["issuer"] == ISSUER
    assert document["authorization_endpoint"] == f"{ISSUER}/authorize"
    assert document["token_endpoint"] == f"{INTERNAL}/token"
    assert document["jwks_uri"] == f"{INTERNAL}/jwks"
    assert document["code_challenge_methods_supported"] == ["S256"]
    [key] = (await client.get("/jwks")).json()["keys"]
    assert key["kty"] == "RSA"
    assert key["alg"] == "RS256"
    assert "d" not in key  # public part only


# ---------------------------------------------------------------------- the happy path
async def test_full_authorization_code_flow(client: httpx.AsyncClient, clock: Clock) -> None:
    verifier, challenge = _pkce()
    form = await client.get("/authorize", params=_params(challenge))
    assert form.status_code == 200
    assert 'id="login-button"' in form.text
    assert "frame-ancestors 'none'" in form.headers["content-security-policy"]

    query = await _sign_in(client, challenge)
    assert query["state"] == ["state-123"]
    assert query["iss"] == [ISSUER]
    response = await _token(client, query["code"][0], verifier)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    tokens = response.json()

    [key] = (await client.get("/jwks")).json()["keys"]
    claims = jwt.decode(
        tokens["id_token"],
        jwt.PyJWK(key).key,
        algorithms=["RS256"],
        audience=CLIENT_ID,
        issuer=ISSUER,
        options={"verify_exp": False, "verify_iat": False},
    )
    assert claims["sub"] == "dev-owner"
    assert claims["email"] == "owner@kbt.test"
    assert claims["email_verified"] is True
    assert claims["nonce"] == "nonce-456"
    assert claims["auth_time"] == int(clock.value)
    assert claims["amr"] == ["pwd", "mfa"]


async def test_mfa_can_be_left_out(client: httpx.AsyncClient) -> None:
    verifier, challenge = _pkce()
    query = await _sign_in(client, challenge, user="dev-stock", mfa=False)
    tokens = (await _token(client, query["code"][0], verifier)).json()
    assert jwt.decode(tokens["id_token"], options={"verify_signature": False})["amr"] == ["pwd"]


async def test_step_up_prompt_is_shown(client: httpx.AsyncClient) -> None:
    _, challenge = _pkce()
    form = await client.get("/authorize", params=_params(challenge, prompt="login", max_age="0"))
    assert form.status_code == 200
    assert "step-up" in form.text


# ---------------------------------------------------------------------- refusals
@pytest.mark.parametrize(
    "override",
    [
        {"client_id": "someone-else"},
        {"redirect_uri": "https://evil.example/callback"},
        {"redirect_uri": REDIRECT + "/extra"},
        {"redirect_uri": "<drop>"},
    ],
)
async def test_bad_client_or_redirect_is_shown_not_redirected(
    client: httpx.AsyncClient, override: dict[str, str]
) -> None:
    _, challenge = _pkce()
    response = await client.get("/authorize", params=_params(challenge, **override))
    assert response.status_code == 400
    assert "location" not in response.headers


@pytest.mark.parametrize(
    ("override", "error"),
    [
        ({"response_type": "token"}, "unsupported_response_type"),
        ({"scope": "email"}, "invalid_scope"),
        ({"state": "<drop>"}, "invalid_request"),
        ({"nonce": "<drop>"}, "invalid_request"),
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"code_challenge": "too-short"}, "invalid_request"),
        ({"max_age": "-1"}, "invalid_request"),
        ({"prompt": "none"}, "login_required"),
    ],
)
async def test_invalid_requests_are_redirected_with_an_error(
    client: httpx.AsyncClient, override: dict[str, str], error: str
) -> None:
    _, challenge = _pkce()
    response = await client.get("/authorize", params=_params(challenge, **override))
    assert response.status_code == 303
    query = parse_qs(urlsplit(response.headers["location"]).query)
    assert query["error"] == [error]
    assert query["iss"] == [ISSUER]


async def test_repeated_parameters_are_rejected(client: httpx.AsyncClient) -> None:
    _, challenge = _pkce()
    query = urlencode(_params(challenge)) + "&redirect_uri=" + quote("https://evil.example/cb")
    assert (await client.get("/authorize?" + query)).status_code == 400


async def test_reflected_values_are_escaped(client: httpx.AsyncClient) -> None:
    _, challenge = _pkce()
    payload = '"><script>alert(1)</script>'
    form = await client.get("/authorize", params=_params(challenge, state=payload.replace(" ", "")))
    assert "<script>alert(1)</script>" not in form.text
    assert "&lt;script&gt;" in form.text


async def test_cancel_returns_access_denied(client: httpx.AsyncClient) -> None:
    _, challenge = _pkce()
    response = await client.post("/authorize", data={**_params(challenge), "action": "cancel"})
    assert response.status_code == 303
    assert parse_qs(urlsplit(response.headers["location"]).query)["error"] == ["access_denied"]


async def test_hidden_fields_are_validated_again(client: httpx.AsyncClient) -> None:
    _, challenge = _pkce()
    form = {**_params(challenge, redirect_uri="https://evil.example/cb"), "user": "dev-owner"}
    response = await client.post("/authorize", data=form)
    assert response.status_code == 400
    assert "location" not in response.headers
    unknown_user = {**_params(challenge), "user": "dev-root", "action": "login"}
    assert (await client.post("/authorize", data=unknown_user)).status_code == 400


async def test_codes_are_single_use(client: httpx.AsyncClient) -> None:
    verifier, challenge = _pkce()
    code = (await _sign_in(client, challenge))["code"][0]
    assert (await _token(client, code, verifier)).status_code == 200
    replay = await _token(client, code, verifier)
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"


async def test_codes_expire(client: httpx.AsyncClient, clock: Clock) -> None:
    verifier, challenge = _pkce()
    code = (await _sign_in(client, challenge))["code"][0]
    clock.value += 61
    assert (await _token(client, code, verifier)).json()["error"] == "invalid_grant"


async def test_pkce_and_redirect_uri_are_checked(client: httpx.AsyncClient) -> None:
    verifier, challenge = _pkce()
    code = (await _sign_in(client, challenge))["code"][0]
    other_verifier, _ = _pkce()
    assert (await _token(client, code, other_verifier)).json()["error"] == "invalid_grant"
    # A failed attempt burns the code (an attacker cannot retry verifiers).
    assert (await _token(client, code, verifier)).json()["error"] == "invalid_grant"

    code = (await _sign_in(client, challenge))["code"][0]
    response = await _token(client, code, verifier, redirect_uri="http://localhost:3000/other")
    assert response.json()["error"] == "invalid_grant"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        _basic(secret="wrong-secret"),
        _basic(client_id="other-client"),
        {"Authorization": "Basic !!!not-base64"},
        {"Authorization": "Bearer abc"},
    ],
)
async def test_client_authentication_is_required(client: httpx.AsyncClient, headers: dict[str, str]) -> None:
    verifier, challenge = _pkce()
    code = (await _sign_in(client, challenge))["code"][0]
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT, "code_verifier": verifier}
    response = await client.post("/token", data=form, headers=headers)
    assert response.status_code == 401
    assert response.json() == {"error": "invalid_client"}

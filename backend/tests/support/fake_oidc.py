"""In-process OpenID Provider for tests (served through ``httpx.MockTransport``).

It implements the parts of the protocol the API relies on - discovery, JWKS, authorization codes
bound to PKCE challenges, client authentication and signed ID tokens - and exposes knobs to
produce every malformed or hostile response the relying party must reject.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

import httpx
import jwt
from app.core.clock import Clock
from cryptography.hazmat.primitives.asymmetric import rsa

GOOD_KID = "fake-idp-key-1"


def _rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@dataclass
class IdpUser:
    sub: str
    email: str | None
    email_verified: bool = True
    name: str | None = None


@dataclass
class IssuedCode:
    user: IdpUser
    client_id: str
    redirect_uri: str
    nonce: str
    code_challenge: str
    mfa: bool
    auth_time: int
    used: bool = False


@dataclass
class TokenBehaviour:
    """Per-test overrides for the next ID tokens (all default to a well-formed token)."""

    claim_overrides: dict[str, Any] = field(default_factory=dict)
    drop_claims: set[str] = field(default_factory=set)
    header_overrides: dict[str, Any] = field(default_factory=dict)
    signing: str = "good"  # good | attacker | none | hs256-secret | hs256-public
    token_status: int = 200
    omit_id_token: bool = False


class FakeIdentityProvider:
    def __init__(
        self,
        *,
        issuer: str,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        clock: Clock,
        users: dict[str, IdpUser] | None = None,
    ) -> None:
        self.issuer = issuer
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.clock = clock
        self.key = _rsa_key()
        self.attacker_key = _rsa_key()
        self.users: dict[str, IdpUser] = users if users is not None else {}
        self.codes: dict[str, IssuedCode] = {}
        self.behaviour = TokenBehaviour()
        self.discovery_status = 200
        self.fail_network = False
        self.token_requests = 0
        self.discovery_overrides: dict[str, Any] = {}

    # ------------------------------------------------------------------ setup
    def add_user(
        self, sub: str, email: str | None, *, email_verified: bool = True, name: str | None = None
    ) -> IdpUser:
        user = IdpUser(sub=sub, email=email, email_verified=email_verified, name=name)
        self.users[sub] = user
        return user

    def reset_behaviour(self) -> None:
        self.behaviour = TokenBehaviour()

    def jwk(self) -> dict[str, Any]:
        public = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        return {**public, "kid": GOOD_KID, "use": "sig", "alg": "RS256"}

    # ------------------------------------------------------------------ browser step
    def authorize(
        self, authorization_url: str, sub: str, *, mfa: bool = True, auth_age_seconds: int = 0
    ) -> str:
        """Simulate the user authenticating at the IdP; returns the callback URL (path + query)."""
        query = {k: v[0] for k, v in parse_qs(urlsplit(authorization_url).query).items()}
        assert query["response_type"] == "code"
        assert query["client_id"] == self.client_id
        assert query["code_challenge_method"] == "S256"
        assert "max_age" in query
        redirect_uri = query["redirect_uri"]
        code = secrets.token_urlsafe(24)
        self.codes[code] = IssuedCode(
            user=self.users[sub],
            client_id=query["client_id"],
            redirect_uri=redirect_uri,
            nonce=query["nonce"],
            code_challenge=query["code_challenge"],
            mfa=mfa,
            auth_time=int(self.clock.now().timestamp()) - auth_age_seconds,
        )
        callback = urlsplit(redirect_uri)
        params = urlencode({"code": code, "state": query["state"], "iss": self.issuer})
        return f"{callback.path}?{params}"

    # ------------------------------------------------------------------ tokens
    def make_id_token(self, issued: IssuedCode | None = None, **claims: Any) -> str:
        now = int(self.clock.now().timestamp())
        payload: dict[str, Any] = {
            "iss": self.issuer,
            "aud": self.client_id,
            "iat": now,
            "exp": now + 300,
        }
        if issued is not None:
            payload |= {
                "sub": issued.user.sub,
                "nonce": issued.nonce,
                "auth_time": issued.auth_time,
                "amr": ["pwd", "mfa"] if issued.mfa else ["pwd"],
            }
            if issued.user.email is not None:
                payload["email"] = issued.user.email
                payload["email_verified"] = issued.user.email_verified
            if issued.user.name:
                payload["name"] = issued.user.name
        payload |= claims
        behaviour = self.behaviour
        payload |= behaviour.claim_overrides
        for name in behaviour.drop_claims:
            payload.pop(name, None)
        headers = {k: v for k, v in ({"kid": GOOD_KID} | behaviour.header_overrides).items() if v is not None}
        if behaviour.signing == "good":
            return jwt.encode(payload, self.key, algorithm="RS256", headers=headers)
        if behaviour.signing == "attacker":
            return jwt.encode(payload, self.attacker_key, algorithm="RS256", headers=headers)
        if behaviour.signing == "none":
            return _unsigned_token(payload, headers)
        if behaviour.signing == "hs256-secret":
            return _hs256(payload, headers, self.client_secret.encode())
        if behaviour.signing == "hs256-public":
            public_pem = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()).encode()
            return _hs256(payload, headers, public_pem)
        raise ValueError(behaviour.signing)

    # ------------------------------------------------------------------ HTTP
    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.fail_network:
            raise httpx.ConnectError("fake IdP unreachable", request=request)
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return self._discovery()
        if path == "/jwks":
            return httpx.Response(200, json={"keys": [self.jwk()]})
        if path == "/token" and request.method == "POST":
            return self._token(request)
        return httpx.Response(404, json={"error": "not_found"})

    def _discovery(self) -> httpx.Response:
        if self.discovery_status != 200:
            return httpx.Response(self.discovery_status, text="unavailable")
        document = {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "jwks_uri": f"{self.issuer}/jwks",
            "response_types_supported": ["code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic"],
        } | self.discovery_overrides
        return httpx.Response(200, json=document)

    def _token(self, request: httpx.Request) -> httpx.Response:
        self.token_requests += 1
        if self.behaviour.token_status != 200:
            return httpx.Response(self.behaviour.token_status, json={"error": "server_error"})
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Basic "):
            return httpx.Response(401, json={"error": "invalid_client"})
        client_id, _, secret = base64.b64decode(auth[6:]).decode().partition(":")
        if unquote(client_id) != self.client_id or unquote(secret) != self.client_secret:
            return httpx.Response(401, json={"error": "invalid_client"})
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        issued = self.codes.get(form.get("code", ""))
        if form.get("grant_type") != "authorization_code" or issued is None or issued.used:
            return httpx.Response(400, json={"error": "invalid_grant"})
        issued.used = True  # single use, even when the rest of the request is wrong
        if form.get("redirect_uri") != issued.redirect_uri or issued.redirect_uri != self.redirect_uri:
            return httpx.Response(400, json={"error": "invalid_grant"})
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        if challenge != issued.code_challenge:
            return httpx.Response(400, json={"error": "invalid_grant"})
        body: dict[str, Any] = {
            "access_token": "fake-access-token",
            "token_type": "Bearer",
            "expires_in": 300,
        }
        if not self.behaviour.omit_id_token:
            body["id_token"] = self.make_id_token(issued)
        return httpx.Response(200, json=body)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unsigned_token(payload: dict[str, Any], headers: dict[str, Any]) -> str:
    header = {"alg": "none", "typ": "JWT"} | {k: v for k, v in headers.items() if k != "alg"}
    return f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(payload).encode())}."


def _hs256(payload: dict[str, Any], headers: dict[str, Any], key: bytes) -> str:
    import hmac

    header = {"alg": "HS256", "typ": "JWT"} | {k: v for k, v in headers.items() if k != "alg"}
    signing_input = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(payload).encode())}"
    signature = hmac.new(key, signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_b64(signature)}"

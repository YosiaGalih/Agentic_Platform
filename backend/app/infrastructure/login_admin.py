"""Set up the login server of the server package (docs/phase-10/DESIGN.md section 7, ADR-034) and the
accounts on it.

``python -m app.cli login-init`` runs this at every start of the package, in the only process that holds
the login server's administration secret. It is idempotent: what ``_settings`` and ``_client`` below say
is put back each time, and the accounts stay. Everyone signs in with a password and a code from their
telephone, each time: the login server remembers nobody, because the till is a shared computer. The
application trusts only what the token says was shown (``amr``).

The administration interface is reached over the package's own network; the front of the server never forwards
it. Accounts are made by whoever runs the server, with a temporary password that is shown once: there is no
e-mail, and the application itself cannot make or open an account.
"""

from __future__ import annotations

import secrets
from typing import Any, Final, Literal
from urllib.parse import quote

import httpx

FLOW: Final = "kbt-password-and-code"
# How long a login may take. What was shown before that no longer counts.
LOGIN_SECONDS: Final = 1800
_TIMEOUT: Final = 30.0
# Without the characters that look or sound alike on paper.
_LETTERS: Final = "abcdefghjkmnpqrstuvwxyzACDEFGHJKLMNPQRTUVWXY2346789"
_STEPS_LEFT: Final = frozenset({"CONFIGURE_TOTP", "UPDATE_PASSWORD"})
# The login server's own pages for people and administrators. Nobody uses them here.
_UNUSED_CLIENTS: Final = ("account", "account-console", "admin-cli", "security-admin-console")


class LoginAdminError(RuntimeError):
    """Names the step and the answer's status, never a secret or a password."""


def generate_password() -> str:
    """Four groups of four, about 90 bits: to be read from a screen once and replaced at the first login."""
    return "-".join("".join(secrets.choice(_LETTERS) for _ in range(4)) for _ in range(4))


class LoginAdmin:
    def __init__(self, http: httpx.Client, *, url: str, client_id: str, secret: str, realm: str) -> None:
        self._http = http
        self._url = url.rstrip("/")
        self._client_id = client_id
        self._secret = secret
        self._realm = realm
        self._token: str | None = None

    # --------------------------------------------------------------------------------------- set up
    def provision(
        self, *, client_id: str, client_secret: str, redirect_uri: str, app_url: str
    ) -> Literal["created", "updated"]:
        settings = _settings(self._realm)
        client = _client(client_id, client_secret, redirect_uri, app_url)
        exists = self.request("GET", "", missing=True).status_code == 200
        if exists:
            self.request("PUT", "", json=settings)
            self.request("PUT", f"/clients/{self._client(client_id)['id']}", json=client)
        else:
            # In one request, so a realm is never there without its way in.
            self._send("POST", "/admin/realms", json=settings | _WAY_IN | {"clients": [client | _PROOF]})
            self._token = None  # the token names the realms that were there when it was given
        self.request("PUT", "/users/profile", json=_PROFILE)
        for step in self.request("GET", "/authentication/required-actions").json():
            wanted = step["alias"] in _STEPS_LEFT
            self.request(
                "PUT",
                f"/authentication/required-actions/{quote(step['alias'])}",
                json=step | {"enabled": wanted, "defaultAction": False},
            )
        for name in _UNUSED_CLIENTS:
            found = self._client(name)
            self.request("PUT", f"/clients/{found['id']}", json=found | {"enabled": False})
        return "updated" if exists else "created"

    def _client(self, client_id: str) -> dict[str, Any]:
        found = self.request("GET", f"/clients?clientId={quote(client_id)}").json()
        if not found:
            raise LoginAdminError(f"the login server has no client {client_id}")
        return dict(found[0])

    # --------------------------------------------------------------------------------------- people
    def add_person(self, *, email: str, name: str) -> str:
        """The temporary password. The first login replaces it and sets up the code."""
        password = generate_password()
        answer = self.request(
            "POST",
            "/users",
            exists=True,
            json={
                "username": email,
                "email": email,
                "emailVerified": True,  # whoever runs the server vouches for it
                "firstName": name,
                "enabled": True,
                "credentials": [_temporary(password)],
                "requiredActions": sorted(_STEPS_LEFT),
            },
        )
        if answer.status_code == 409:
            raise LoginAdminError("this e-mail address already has an account")
        return password

    def reset_person(self, email: str) -> str:
        """A new temporary password, and the code is set up again: a forgotten password, or a lost phone."""
        found = self.request("GET", f"/users?exact=true&email={quote(email)}").json()
        if len(found) != 1:
            raise LoginAdminError("no account has this e-mail address")
        user, password = found[0], generate_password()
        at = f"/users/{user['id']}"
        self.request("PUT", f"{at}/reset-password", json=_temporary(password))
        for credential in self.request("GET", f"{at}/credentials").json():
            if credential["type"] != "password":
                self.request("DELETE", f"{at}/credentials/{credential['id']}")
        self.request("PUT", at, json=user | {"enabled": True, "requiredActions": sorted(_STEPS_LEFT)})
        self.request("DELETE", f"/attack-detection/brute-force/users/{user['id']}")
        self.request("POST", f"{at}/logout")
        return password

    # ------------------------------------------------------------------------------------- requests
    def request(
        self, method: str, path: str, *, json: Any = None, missing: bool = False, exists: bool = False
    ) -> httpx.Response:
        """``path`` is below the realm. ``missing`` and ``exists``: 404 or 409 is an answer, not an error."""
        allowed = {404} if missing else {409} if exists else set()
        return self._send(method, f"/admin/realms/{self._realm}{path}", json=json, allowed=allowed)

    def _send(
        self, method: str, path: str, *, json: Any = None, allowed: set[int] | None = None
    ) -> httpx.Response:
        step = f"{method} {path.split('?')[0]}"
        if self._token is None:
            self._token = self._sign_in()
        answer = self._ask(step, method, path, json=json, headers={"Authorization": f"Bearer {self._token}"})
        if answer.is_success or answer.status_code in (allowed or set()):
            return answer
        raise LoginAdminError(f"{step} was answered with {answer.status_code}")

    def _sign_in(self) -> str:
        answer = self._ask(
            "signing in as the administrator",
            "POST",
            "/realms/master/protocol/openid-connect/token",
            data={"grant_type": "client_credentials"},
            auth=(self._client_id, self._secret),
        )
        if not answer.is_success:
            raise LoginAdminError(f"signing in as the administrator was answered with {answer.status_code}")
        return str(answer.json()["access_token"])

    def _ask(self, step: str, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return self._http.request(method, f"{self._url}{path}", timeout=_TIMEOUT, **kwargs)
        except httpx.HTTPError as exc:
            raise LoginAdminError(f"{step} failed: {type(exc).__name__}") from exc


def _temporary(password: str) -> dict[str, Any]:
    return {"type": "password", "value": password, "temporary": True}


def _settings(realm: str) -> dict[str, Any]:
    return {
        "realm": realm,
        "enabled": True,
        "displayName": "KOPI BUKA TUTUP",
        "sslRequired": "external",
        "internationalizationEnabled": True,
        "supportedLocales": ["id"],
        "defaultLocale": "id",
        # Accounts are made by whoever runs the server.
        "registrationAllowed": False,
        "resetPasswordAllowed": False,
        "editUsernameAllowed": False,
        "rememberMe": False,
        "verifyEmail": False,
        "loginWithEmailAllowed": True,
        "duplicateEmailsAllowed": False,
        "browserFlow": FLOW,
        "passwordPolicy": " and ".join(
            ("length(12)", "notUsername(undefined)", "notEmail(undefined)", "passwordHistory(3)")
        ),
        # What Google Authenticator and its like can show. A code works once.
        "otpPolicyType": "totp",
        "otpPolicyAlgorithm": "HmacSHA1",
        "otpPolicyDigits": 6,
        "otpPolicyPeriod": 30,
        "otpPolicyLookAheadWindow": 1,
        "otpPolicyCodeReusable": False,
        # After five wrong guesses an account waits a minute, then longer. Never for good: that would let
        # anybody who knows an address lock its owner out.
        "bruteForceProtected": True,
        "permanentLockout": False,
        "failureFactor": 5,
        "waitIncrementSeconds": 60,
        "maxFailureWaitSeconds": 900,
        "maxDeltaTimeSeconds": 43_200,
        "quickLoginCheckMilliSeconds": 500,
        "minimumQuickLoginWaitSeconds": 60,
        # The application keeps its own session and asks for nothing here after the login.
        "accessCodeLifespan": 60,
        "accessCodeLifespanLogin": LOGIN_SECONDS,
        "accessCodeLifespanUserAction": 600,
        "accessTokenLifespan": 60,
        "ssoSessionIdleTimeout": 300,
        "ssoSessionMaxLifespan": 600,
        "browserSecurityHeaders": {
            "contentSecurityPolicy": "frame-src 'self'; frame-ancestors 'none'; object-src 'none';",
            "xFrameOptions": "DENY",
            "xContentTypeOptions": "nosniff",
            "referrerPolicy": "no-referrer",
            "xRobotsTag": "none",
            "strictTransportSecurity": "max-age=31536000",
        },
    }


def _shown(name: str, authenticator: str, priority: int) -> dict[str, Any]:
    return {
        "authenticator": authenticator,
        "authenticatorConfig": name,
        "requirement": "REQUIRED",
        "priority": priority,
        "authenticatorFlow": False,
    }


def _reference(name: str, value: str) -> dict[str, Any]:
    """What the token says was shown (RFC 8176)."""
    return {
        "alias": name,
        "config": {"default.reference.value": value, "default.reference.maxAge": str(LOGIN_SECONDS)},
    }


# Nothing in this flow remembers a browser: no cookie, no other identity provider.
_WAY_IN: Final[dict[str, Any]] = {
    "authenticationFlows": [
        {
            "alias": FLOW,
            "description": "A password and a code, every time",
            "providerId": "basic-flow",
            "topLevel": True,
            "builtIn": False,
            "authenticationExecutions": [
                _shown("kbt-password", "auth-username-password-form", 10),
                _shown("kbt-code", "auth-otp-form", 20),
            ],
        }
    ],
    "authenticatorConfig": [_reference("kbt-password", "pwd"), _reference("kbt-code", "otp")],
}


def _client(client_id: str, client_secret: str, redirect_uri: str, app_url: str) -> dict[str, Any]:
    return {
        "clientId": client_id,
        "name": "AI Creative Office",
        "enabled": True,
        "protocol": "openid-connect",
        "secret": client_secret,
        "baseUrl": app_url,
        "redirectUris": [redirect_uri],
        "webOrigins": [],
        "publicClient": False,
        "bearerOnly": False,
        "standardFlowEnabled": True,
        "implicitFlowEnabled": False,
        "directAccessGrantsEnabled": False,
        "serviceAccountsEnabled": False,
        "consentRequired": False,
        "frontchannelLogout": False,
        "fullScopeAllowed": False,
        "defaultClientScopes": ["basic", "acr", "email", "profile"],
        "optionalClientScopes": [],
        "attributes": {"pkce.code.challenge.method": "S256", "use.refresh.tokens": "false"},
    }


_PROOF: Final[dict[str, Any]] = {
    "protocolMappers": [
        {
            "name": "amr",
            "protocol": "openid-connect",
            "protocolMapper": "oidc-amr-mapper",
            "config": {"id.token.claim": "true", "access.token.claim": "false"},
        }
    ]
}


def _attribute(name: str, title: str, validations: dict[str, Any]) -> dict[str, Any]:
    """Only the administrator changes it: the application takes the address of a first login as proven."""
    return {
        "name": name,
        "displayName": title,
        "validations": validations,
        "permissions": {"view": ["admin", "user"], "edit": ["admin"]},
        "multivalued": False,
    }


_PROFILE: Final[dict[str, Any]] = {
    "attributes": [
        _attribute("username", "${username}", {"length": {"min": 3, "max": 254}}),
        _attribute("email", "${email}", {"email": {}, "length": {"max": 254}}),
        _attribute("firstName", "Nama", {"length": {"max": 255}}),
    ],
    "groups": [],
}

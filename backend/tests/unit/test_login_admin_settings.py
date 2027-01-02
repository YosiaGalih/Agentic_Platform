"""login-init, login-add and login-reset without a login server: what they refuse to start with, and that no
message holds a secret."""

from __future__ import annotations

from typing import Any

import pytest
from app.core.config import ConfigurationError, LoginAdminSettings

CLIENT = "client-7f3c9a1e55b2d4"
ADMIN = "admin-4b7d9e2f1a9c6e"


def _settings(**overrides: Any) -> LoginAdminSettings:
    values: dict[str, Any] = {
        "app_env": "production",
        "app_base_url": "https://kantor.kopibukatutup.id",
        "oidc_issuer": "https://masuk.kopibukatutup.id/realms/kbt",
        "oidc_client_id": "kbt-office",
        "oidc_client_secret": CLIENT,
        "login_admin_url": "https://keycloak:8443",
        "login_admin_secret": ADMIN,
    }
    return LoginAdminSettings(**(values | overrides))


def test_the_realm_and_the_way_back_come_from_the_settings_of_the_application() -> None:
    settings = _settings().ensure_valid()
    assert settings.realm == "kbt"
    assert settings.oidc_redirect_uri == "https://kantor.kopibukatutup.id/api/v1/auth/callback"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"oidc_issuer": "https://masuk.kopibukatutup.id"}, "OIDC_ISSUER must end with /realms/<name>"),
        ({"oidc_issuer": "https://masuk.kopibukatutup.id/realms/kbt/"}, "OIDC_ISSUER must end with"),
        ({"oidc_issuer": "https://masuk.kopibukatutup.id/realms/a/b"}, "OIDC_ISSUER must end with"),
        ({"oidc_issuer": "https://masuk.kopibukatutup.id/realms/master"}, "must not be master"),
        ({"login_admin_url": "http://keycloak:8080"}, "LOGIN_ADMIN_URL must use https"),
        ({"login_admin_url": "keycloak:8443"}, "LOGIN_ADMIN_URL must be an http(s) origin"),
        ({"login_admin_secret": "pendek"}, "LOGIN_ADMIN_SECRET must be at least 16"),
        ({"login_admin_secret": "changeme-0123456789"}, "LOGIN_ADMIN_SECRET looks like a placeholder"),
        ({"oidc_client_secret": "pendek"}, "OIDC_CLIENT_SECRET must be at least 16"),
        ({"app_base_url": "http://kantor.kopibukatutup.id"}, "APP_BASE_URL must use https"),
        (
            {"app_base_url": "https://kantor.kopibukatutup.id/office"},
            "APP_BASE_URL must be an http(s) origin",
        ),
    ],
)
def test_unsafe_settings_fail_closed(overrides: dict[str, Any], expected: str) -> None:
    with pytest.raises(ConfigurationError) as refused:
        _settings(**overrides).ensure_valid()
    assert any(expected in problem for problem in refused.value.problems), refused.value.problems


def test_problems_never_contain_a_secret() -> None:
    settings = _settings(login_admin_url="http://keycloak:8080")
    said = repr(settings) + repr(settings.problems())
    assert CLIENT not in said
    assert ADMIN not in said

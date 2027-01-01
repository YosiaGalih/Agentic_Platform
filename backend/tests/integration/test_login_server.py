"""The login of the server package against the real login server (docs/phase-10/DESIGN.md section 7): who gets
in, with what proof, and what the server is set up to refuse. Needs ``make test-services``."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from app.infrastructure.login_admin import LoginAdmin, LoginAdminError, generate_password

from tests.conftest import (
    APP_ORIGIN,
    CLIENT_ID,
    CLIENT_SECRET,
    Harness,
    HarnessFactory,
    SeedUser,
    start_login,
)
from tests.support.cli import run_cli
from tests.support.login_server import ADMIN_CLIENT, ADMIN_SECRET, LOGIN_URL, Page, Person, code_for

CALLBACK = f"{APP_ORIGIN}/api/v1/auth/callback"
PASSWORD = "kopi-susu-gula-aren"


@dataclass(frozen=True)
class LoginServer:
    admin: LoginAdmin
    issuer: str

    def set_up(self) -> str:
        return self.admin.provision(
            client_id=CLIENT_ID, client_secret=CLIENT_SECRET, redirect_uri=CALLBACK, app_url=APP_ORIGIN
        )

    def asks(self, path: str = "") -> Any:
        """What the administration interface says of the realm."""
        return self.admin.request("GET", path).json()

    def authorize_url(self, **changes: str) -> str:
        asked = {
            "client_id": CLIENT_ID,
            "response_type": "code",
            "scope": "openid email profile",
            "redirect_uri": CALLBACK,
            "state": "s",
            "nonce": "n",
            "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
            "code_challenge_method": "S256",
        } | changes
        query = urlencode({name: value for name, value in asked.items() if value})
        return f"{self.issuer}/protocol/openid-connect/auth?{query}"


@pytest.fixture
def server() -> Iterator[LoginServer]:
    realm = f"kbt-{secrets.token_hex(4)}"
    with httpx.Client(trust_env=False, timeout=30) as http:
        admin = LoginAdmin(http, url=LOGIN_URL, client_id=ADMIN_CLIENT, secret=ADMIN_SECRET, realm=realm)
        made = LoginServer(admin, f"{LOGIN_URL}/realms/{realm}")
        assert made.set_up() == "created"
        yield made
        admin.request("DELETE", "")


@pytest.fixture
async def office(make_harness: HarnessFactory, server: LoginServer) -> AsyncIterator[Harness]:
    async with httpx.AsyncClient(trust_env=False, timeout=10) as http:
        yield await make_harness(http=http, oidc_issuer=server.issuer)


Arrive = Callable[[str], Awaitable[Person]]


@pytest.fixture
def arrive(server: LoginServer) -> Arrive:
    """Somebody whose account is made, who has chosen a password and set up the code on their telephone. That
    takes the code before the present one: each code works once."""

    async def first_time(email: str) -> Person:
        person = Person()
        temporary = server.admin.add_person(email=email, name="Rina")
        page = await person.sends(
            await person.opens(server.authorize_url()), username=email, password=temporary
        )
        page = await person.sets_up_the_code(page, step=-1)
        back = await person.sends(page, **{"password-new": PASSWORD, "password-confirm": PASSWORD})
        assert isinstance(back, str)
        return person

    return first_time


async def open_office(client: httpx.AsyncClient, back: Page | str) -> str:
    """The browser returns from the login server; where the application sends it."""
    assert isinstance(back, str), back.says
    answer = await client.get(back.removeprefix(APP_ORIGIN))
    assert answer.status_code == 303, answer.text
    return str(answer.headers["location"]).removeprefix(APP_ORIGIN)


# ------------------------------------------------------------------------------------------- getting in
async def test_an_invited_owner_gets_in_with_a_password_and_a_code(
    office: Harness, server: LoginServer, seed_user: SeedUser
) -> None:
    owner = await seed_user("rina", ("owner", None), status="INVITED", bound=False, issuer=server.issuer)
    temporary = server.admin.add_person(email=owner.email, name="Rina")
    client, rina = office.client(), Person()

    page = await rina.opens(await start_login(client))
    assert isinstance(page, Page)
    assert page.heading == "Masuk ke akun Anda"
    page = await rina.sends(page, username=owner.email, password=temporary)
    page = await rina.sets_up_the_code(page, step=-1)
    back = await rina.sends(page, **{"password-new": PASSWORD, "password-confirm": PASSWORD})
    # The code was only just set up, so this login has not shown it yet.
    assert await open_office(client, back) == "/login?error=mfa_required"
    assert (await client.get("/api/v1/me")).status_code == 401

    back = await rina.signs_in(await start_login(client), owner.email, PASSWORD, step=0)
    assert await open_office(client, back) == "/"
    me = (await client.get("/api/v1/me")).json()
    assert me["user"]["email"] == owner.email
    assert me["session"]["mfa_authenticated"] is True
    assert me["session"]["step_up_valid_until"] is not None


async def test_a_step_up_asks_for_the_password_and_a_new_code(
    office: Harness, server: LoginServer, seed_user: SeedUser, arrive: Arrive
) -> None:
    owner = await seed_user("rina", ("owner", None), status="INVITED", bound=False, issuer=server.issuer)
    rina, client = await arrive(owner.email), office.client()
    back = await rina.signs_in(await start_login(client), owner.email, PASSWORD, step=0)
    await open_office(client, back)
    before = (await client.get("/api/v1/me")).json()["session"]

    page = await rina.opens(await start_login(client, step_up=True))
    assert isinstance(page, Page)
    assert {"username", "password"} <= set(page.fields)
    page = await rina.sends(page, username=owner.email, password=PASSWORD)
    assert isinstance(page, Page)
    assert "otp" in page.fields
    again = await rina.sends(page, otp=code_for(rina.key, 0))
    assert isinstance(again, Page), "a code works once"
    back = await rina.sends(again, otp=code_for(rina.key, 1))
    await open_office(client, back)

    after = (await client.get("/api/v1/me")).json()["session"]
    assert after["mfa_authenticated"] is True
    assert after["step_up_valid_until"] >= before["step_up_valid_until"]


async def test_the_next_person_at_the_same_computer_is_asked_who_they_are(
    office: Harness, server: LoginServer, seed_user: SeedUser, arrive: Arrive
) -> None:
    """The till is shared: signing out of the application must be enough."""
    owner = await seed_user("rina", ("owner", None), status="INVITED", bound=False, issuer=server.issuer)
    browser, client = await arrive(owner.email), office.client()
    await open_office(
        client, await browser.signs_in(await start_login(client), owner.email, PASSWORD, step=0)
    )
    page = await browser.opens(await start_login(client))
    assert isinstance(page, Page)
    assert {"username", "password"} <= set(page.fields)
    assert owner.email not in page.text


async def test_an_account_without_an_invitation_opens_nothing(
    office: Harness, server: LoginServer, arrive: Arrive
) -> None:
    stranger, client = await arrive("orang-luar@kbt.test"), office.client()
    back = await stranger.signs_in(await start_login(client), "orang-luar@kbt.test", PASSWORD, step=0)
    assert await open_office(client, back) == "/login?error=access_denied"


# ---------------------------------------------------------------------------------------- staying out
async def test_a_wrong_password_and_an_unknown_person_look_the_same(
    server: LoginServer, arrive: Arrive
) -> None:
    await arrive("rina@kbt.test")
    answers = []
    for email in ("rina@kbt.test", "siapa@kbt.test"):
        thief = Person()
        page = await thief.sends(
            await thief.opens(server.authorize_url()), username=email, password="tebakan-saja-dulu"
        )
        assert isinstance(page, Page)
        assert "otp" not in page.fields
        answers.append(page.says.replace(email, ""))
    assert answers[0] == answers[1]


async def test_guessing_the_password_locks_the_account_for_a_while(
    server: LoginServer, arrive: Arrive
) -> None:
    await arrive("rina@kbt.test")
    thief = Person()
    page = await thief.opens(server.authorize_url())
    for number in range(6):
        page = await thief.sends(page, username="rina@kbt.test", password=f"tebakan-nomor-{number}")
    page = await thief.sends(page, username="rina@kbt.test", password=PASSWORD)
    assert isinstance(page, Page)
    assert "otp" not in page.fields


async def test_guessing_the_code_locks_the_account_for_a_while(server: LoginServer, arrive: Arrive) -> None:
    rina = await arrive("rina@kbt.test")
    thief = Person(key=rina.key)
    page = await thief.sends(
        await thief.opens(server.authorize_url()), username="rina@kbt.test", password=PASSWORD
    )
    right = code_for(rina.key, 0)
    for number in range(6):
        page = await thief.sends(page, otp=f"{(int(right) + number + 1) % 10**6:06d}")
    assert isinstance(page, Page), "a wrong code let somebody in"
    page = await thief.opens(server.authorize_url())
    page = await thief.sends(page, username="rina@kbt.test", password=PASSWORD)
    assert isinstance(page, Page)
    assert "otp" not in page.fields


@pytest.mark.parametrize(
    "changes",
    [
        {"redirect_uri": "https://penyerang.example/callback"},
        {"redirect_uri": f"{CALLBACK}/lain"},
        {"redirect_uri": f"{CALLBACK}?lain=1"},
        {"client_id": "account-console"},
        {"client_id": "admin-cli"},
        {"client_id": "security-admin-console"},
    ],
    ids=lambda changes: next(iter(changes.values())),
)
async def test_only_the_application_may_ask_for_a_login(server: LoginServer, changes: dict[str, str]) -> None:
    page = await Person().opens(server.authorize_url(**changes))
    assert isinstance(page, Page)
    assert page.status == 400
    assert "password" not in page.fields


@pytest.mark.parametrize(
    "changes",
    [
        {"response_type": "token"},
        {"response_type": "id_token"},
        {"code_challenge": "", "code_challenge_method": ""},
        {"code_challenge_method": "plain"},
    ],
    ids=["token", "id_token", "no-pkce", "plain-pkce"],
)
async def test_only_a_code_bound_to_the_browser_is_given(
    server: LoginServer, changes: dict[str, str]
) -> None:
    back = await Person().opens(server.authorize_url(**changes))
    assert isinstance(back, str)
    parts = urlsplit(back)
    assert "error" in parse_qs(parts.query) | parse_qs(parts.fragment)


async def test_a_password_alone_is_no_login_for_a_program_either(server: LoginServer, arrive: Arrive) -> None:
    await arrive("rina@kbt.test")
    async with httpx.AsyncClient(trust_env=False) as http:
        answer = await http.post(
            f"{server.issuer}/protocol/openid-connect/token",
            auth=(CLIENT_ID, CLIENT_SECRET),
            data={"grant_type": "password", "username": "rina@kbt.test", "password": PASSWORD},
        )
        registration = await http.post(
            f"{server.issuer}/clients-registrations/openid-connect",
            json={"redirect_uris": ["https://x.example"]},
        )
    assert (answer.status_code, answer.json()["error"]) == (400, "unauthorized_client")
    assert registration.status_code in (401, 403)


async def test_nobody_registers_or_resets_a_password_alone(server: LoginServer) -> None:
    page = await Person().opens(server.authorize_url())
    assert isinstance(page, Page)
    assert "registration" not in page.text
    assert "reset-credentials" not in page.text


async def test_a_short_password_is_refused(server: LoginServer) -> None:
    person = Person()
    temporary = server.admin.add_person(email="rina@kbt.test", name="Rina")
    page = await person.sends(
        await person.opens(server.authorize_url()), username="rina@kbt.test", password=temporary
    )
    page = await person.sets_up_the_code(page, step=-1)
    for refused in ("sebelas-hrf", "rina@kbt.test", temporary):
        page = await person.sends(page, **{"password-new": refused, "password-confirm": refused})
        assert isinstance(page, Page), refused


# ------------------------------------------------------------------------------------------- accounts
async def test_a_lost_telephone_is_replaced_by_the_owner_of_the_server(
    server: LoginServer, arrive: Arrive
) -> None:
    rina = await arrive("rina@kbt.test")
    temporary = server.admin.reset_person("RINA@kbt.test")

    page = await rina.sends(
        await rina.opens(server.authorize_url()), username="rina@kbt.test", password=PASSWORD
    )
    assert isinstance(page, Page)
    assert "password" in page.fields, "the old password is over"
    page = await rina.sends(page, username="rina@kbt.test", password=temporary)
    old = rina.key
    page = await rina.sets_up_the_code(page, step=-1)
    assert rina.key != old
    new = "es-kopi-tanpa-gula"
    assert isinstance(await rina.sends(page, **{"password-new": new, "password-confirm": new}), str)
    assert isinstance(await rina.signs_in(server.authorize_url(), "rina@kbt.test", new, step=0), str)


async def test_a_reset_ends_the_lock_after_too_many_guesses(server: LoginServer, arrive: Arrive) -> None:
    rina = await arrive("rina@kbt.test")
    page = await rina.opens(server.authorize_url())
    for number in range(6):
        page = await rina.sends(page, username="rina@kbt.test", password=f"tebakan-nomor-{number}")
    temporary = server.admin.reset_person("rina@kbt.test")
    page = await rina.sends(
        await rina.opens(server.authorize_url()), username="rina@kbt.test", password=temporary
    )
    assert isinstance(page, Page)
    assert "totp" in page.fields


def test_an_account_is_made_once_and_only_an_existing_one_is_reset(server: LoginServer) -> None:
    server.admin.add_person(email="rina@kbt.test", name="Rina")
    with pytest.raises(LoginAdminError, match="already has an account"):
        server.admin.add_person(email="Rina@kbt.test", name="Rina")
    with pytest.raises(LoginAdminError, match="no account"):
        server.admin.reset_person("siapa@kbt.test")
    with pytest.raises(LoginAdminError, match="no account"):
        server.admin.reset_person("rina@")  # part of an address is nobody


def test_a_temporary_password_can_be_read_aloud() -> None:
    made = {generate_password() for _ in range(50)}
    assert len(made) == 50
    for password in made:
        assert len(password) == 19
        assert not set(password) & set("0O1lIo")


# ------------------------------------------------------------------------------------------- settings
def test_setting_up_again_puts_back_what_was_loosened(server: LoginServer) -> None:
    server.admin.request(
        "PUT",
        "",
        json={"registrationAllowed": True, "bruteForceProtected": False, "browserFlow": "browser"}
        | {"resetPasswordAllowed": True, "passwordPolicy": "length(4)"},
    )
    (client,) = server.asks(f"/clients?clientId={CLIENT_ID}")
    server.admin.request(
        "PUT",
        f"/clients/{client['id']}",
        json=client | {"redirectUris": ["*"], "directAccessGrantsEnabled": True, "attributes": {}},
    )
    assert server.set_up() == "updated"

    realm = server.asks()
    assert realm["registrationAllowed"] is False
    assert realm["resetPasswordAllowed"] is False
    assert realm["bruteForceProtected"] is True
    assert realm["browserFlow"] == "kbt-password-and-code"
    assert "length(12)" in realm["passwordPolicy"]
    (client,) = server.asks(f"/clients?clientId={CLIENT_ID}")
    assert client["redirectUris"] == [CALLBACK]
    assert client["directAccessGrantsEnabled"] is False
    assert client["attributes"]["pkce.code.challenge.method"] == "S256"


def test_setting_up_again_keeps_the_accounts(server: LoginServer) -> None:
    server.admin.add_person(email="rina@kbt.test", name="Rina")
    server.set_up()
    assert [person["email"] for person in server.asks("/users")] == ["rina@kbt.test"]


def test_a_wrong_administration_secret_is_said_without_showing_it() -> None:
    with httpx.Client(trust_env=False, timeout=30) as http:
        admin = LoginAdmin(
            http, url=LOGIN_URL, client_id=ADMIN_CLIENT, secret="salah-sekali-rahasia", realm="kbt"
        )
        with pytest.raises(LoginAdminError) as refused:
            admin.add_person(email="rina@kbt.test", name="Rina")
    assert "salah-sekali" not in str(refused.value)
    assert "401" in str(refused.value)


# ------------------------------------------------------------------------------------------- commands
@pytest.fixture
def environment(server: LoginServer, tmp_path: Path) -> dict[str, str]:
    (tmp_path / "oidc_client_secret").write_text(CLIENT_SECRET)
    (tmp_path / "login_admin_secret").write_text(ADMIN_SECRET)
    return {
        "APP_ENV": "test",
        "KBT_SECRETS_DIR": str(tmp_path),
        "APP_BASE_URL": APP_ORIGIN,
        "OIDC_ISSUER": server.issuer,
        "OIDC_CLIENT_ID": CLIENT_ID,
        "LOGIN_ADMIN_URL": LOGIN_URL,
    }


async def test_the_commands_set_up_and_make_an_account(
    server: LoginServer, environment: dict[str, str]
) -> None:
    done = await run_cli("login-init", env=environment)
    assert (done.code, done.report) == (0, {"command": "login-init", "ok": True, "realm": "updated"})
    assert ADMIN_SECRET not in done.output
    assert CLIENT_SECRET not in done.output

    made = await run_cli(
        "login-add", "--email", "Rina@kbt.test", "--display-name", "Rina Ayu", env=environment
    )
    assert made.code == 0, made.output
    assert made.report["email"] == "rina@kbt.test"
    (person,) = server.asks("/users")
    assert (person["email"], person["firstName"]) == ("rina@kbt.test", "Rina Ayu")
    page = await Person().sends(
        await Person().opens(server.authorize_url()),
        username="rina@kbt.test",
        password=made.report["temporary_password"],
    )
    assert isinstance(page, Page)

    again = await run_cli("login-reset", "--email", "rina@kbt.test", env=environment)
    assert again.code == 0, again.output
    assert again.report["temporary_password"] != made.report["temporary_password"]


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        (("login-reset", "--email", "siapa@kbt.test"), "no account has this e-mail address"),
        (("login-add", "--email", "bukan-alamat", "--display-name", "X"), "invalid input"),
        (("login-add", "--email", "rina@kbt.test", "--display-name", " "), "invalid input"),
    ],
)
async def test_a_command_that_cannot_be_done_says_why(
    environment: dict[str, str], command: tuple[str, ...], reason: str
) -> None:
    refused = await run_cli(*command, env=environment)
    assert refused.code == 1
    assert refused.report["reason"] == reason


async def test_a_login_server_that_is_not_there_is_said(environment: dict[str, str]) -> None:
    refused = await run_cli("login-init", env=environment | {"LOGIN_ADMIN_URL": "http://127.0.0.1:9"})
    assert refused.code == 1
    assert refused.report["reason"] == "signing in as the administrator failed: ConnectError"

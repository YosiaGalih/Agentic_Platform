"""The server package (docker-compose.production.yml, scripts/server.sh) without starting it.

What a running package does is proven by ``scripts/rehearse-server.sh``; this keeps the files together: every
process gets settings that it accepts in production, nothing of the laptop slips in, and the addresses that
are trusted are the ones that are given."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from app.core import config

from tests.support.server import LOGIN, MAIL, OFFICE, ROOT, Server, new_server


def _compose(name: str) -> dict[str, Any]:
    found: dict[str, Any] = yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))
    return found


SERVER = _compose("docker-compose.production.yml")
LOCAL = _compose("docker-compose.yml")
SERVICES: dict[str, Any] = SERVER["services"]


def _targets(service: dict[str, Any]) -> dict[str, str]:
    """Name inside the container -> name of the secret."""
    found = {}
    for one in service.get("secrets", []):
        pair = (one, one) if isinstance(one, str) else (one["target"], one["source"])
        found[pair[0]] = pair[1]
    return found


# ---------------------------------------------------------------- the file
def test_nothing_of_the_laptop_is_in_the_package() -> None:
    assert set(LOCAL["services"]) - set(SERVICES) == {"dev-idp"}
    assert set(SERVICES) - set(LOCAL["services"]) == {"front", "login", "login-init", "virus-list"}
    text = (ROOT / "docker-compose.production.yml").read_text(encoding="utf-8")
    running = "\n".join(line.split("#")[0] for line in text.splitlines())
    for word in ("seed-dev", "dev-idp", ":dev", "APP_ENV: local", "scripted", "localhost:"):
        assert word not in running.replace("Host: localhost", ""), word


@pytest.mark.parametrize("name", SERVICES)
def test_every_part_is_locked_down(name: str) -> None:
    service = SERVICES[name]
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert "cap_add" not in service
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert "privileged" not in service
    assert "env_file" not in service
    ours = re.fullmatch(r"kbt-[a-z-]+:server", service["image"])
    if ours:
        assert service["pull_policy"] == "never"
    else:
        assert re.search(r":[\d.]+[a-z0-9.-]*@sha256:[0-9a-f]{64}$", service["image"]), service["image"]
    for volume in service.get("volumes", []):
        assert "docker.sock" not in volume
        if volume.startswith("./"):
            assert volume.endswith(":ro"), volume


def test_only_the_front_door_is_open_and_few_reach_the_internet() -> None:
    assert {name for name, one in SERVICES.items() if "ports" in one} == {"front"}
    assert SERVICES["front"]["ports"] == ["80:80", "443:443"]
    outward = {name for name, one in SERVER["networks"].items() if not (one or {}).get("internal")}
    assert outward == {"public", "virus_list_egress", "worker_egress"}
    who = {name for name, one in SERVICES.items() if outward & set(one.get("networks", []))}
    assert who == {"front", "virus-list", "worker"}
    assert SERVICES["worker"]["profiles"] == ["ai"]
    assert SERVICES["media-sandbox"]["network_mode"] == "none"
    # The login server does not meet the office's processes, nor they its administration.
    assert set(SERVICES["login"]["networks"]) == {"front_login", "login_data"}
    assert {n for n, one in SERVICES.items() if "front_login" in one.get("networks", [])} == {
        "front",
        "login",
        "login-init",
    }


def test_each_process_holds_the_secrets_it_needs_and_no_other() -> None:
    extra = {
        "api": set(),
        "worker": {"anthropic_api_key"},
        "scheduler": set(),
        "media-worker": set(),
        "migrate": set(),
        "storage-init": set(),
        "storage": {"storage_tls_cert", "storage_tls_key"},
        "redis": {"redis_tls_cert", "redis_tls_key"},
        "postgres": {"postgres_tls_cert", "postgres_tls_key"},
        "db-roles": {"db_login_password"},
    }
    for name, more in extra.items():
        local = set(_targets(LOCAL["services"][name]).values())
        here = set(_targets(SERVICES[name]).values()) - {"internal_ca"}
        assert here - local == more, name
        assert not local - here, name
    assert "internal_ca" not in _targets(SERVICES["postgres"])
    holders = {
        secret: {name for name, one in SERVICES.items() if secret in _targets(one).values()}
        for secret in SERVER["secrets"]
    }
    assert holders["anthropic_api_key"] == {"worker"}
    assert holders["login_admin_secret"] == {"login", "login-init"}
    assert all(holders.values()), [secret for secret, who in holders.items() if not who]


def test_shared_limits_are_the_same_in_every_process_and_in_both_stacks() -> None:
    for name in ("api", "worker", "scheduler", "media-worker"):
        local = LOCAL["services"][name]["environment"]
        here = SERVICES[name]["environment"]
        budgets = {key for key in local if "BUDGET" in key or key.startswith("VIDEO_")}
        assert {key: here.get(key) for key in budgets} == {key: local[key] for key in budgets}, name
    assert "RATE_LIMIT_API_PER_MINUTE_PER_IP" not in SERVICES["api"]["environment"]


def test_who_asks_is_believed_from_the_neighbour_in_front_only() -> None:
    front, edge = SERVICES["front"]["networks"], SERVICES["edge"]["networks"]
    nginx = (ROOT / "infra/edge/nginx.server.conf").read_text(encoding="utf-8")
    trusted = re.findall(r"set_real_ip_from (\S+);", nginx)
    assert trusted == [front["front_edge"]["ipv4_address"]]
    api = SERVICES["api"]["environment"]
    assert api["FORWARDED_ALLOW_IPS"] == edge["edge_api"]["ipv4_address"]
    login = SERVICES["login"]["environment"]
    assert login["KC_PROXY_TRUSTED_ADDRESSES"] == front["front_login"]["ipv4_address"]
    assert front["api_login"]["aliases"] == ["${KBT_LOGIN_DOMAIN}"]


# ---------------------------------------------------------------- what siapkan makes
@pytest.fixture(scope="module")
def empty(tmp_path_factory: pytest.TempPathFactory) -> Server:
    """An empty server, so that nothing of this checkout is touched and this machine's Docker is not asked."""
    return new_server(tmp_path_factory.mktemp("server"))


@pytest.fixture(scope="module")
def checkout(empty: Server) -> Path:
    return empty.home


def _run(home: Path, *args: str, path: str | None = None, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own script, in a directory of this test
        [str(home / "scripts/server.sh"), *args],
        env={"PATH": path or os.environ["PATH"], "HOME": str(home), **env},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


@pytest.fixture(scope="module")
def prepared(empty: Server) -> Path:
    done = empty.run("siapkan", OFFICE, LOGIN, MAIL)
    assert done.returncode == 0, done.stderr
    return empty.secrets


LOADERS: dict[str, tuple[Callable[..., Any], tuple[str, ...]]] = {
    "api": (config.load_settings, ()),
    "migrate": (config.load_settings, ()),
    "worker": (config.load_worker_settings, ("anthropic_api_key",)),
    "scheduler": (config.load_scheduler_settings, ()),
    "media-worker": (config.load_media_worker_settings, ()),
    "storage-init": (config.load_storage_init_settings, ()),
    "login-init": (config.load_login_admin_settings, ()),
}


def _environment(service: str, settings: dict[str, str]) -> dict[str, str]:
    """The environment compose would give the container: ${NAME}, ${NAME:-default} and ${NAME:?message}."""

    def fill(match: re.Match[str]) -> str:
        return settings.get(match[1], match[3] or "")

    return {
        name: re.sub(r"\$\{(\w+)(?::([-?])([^}]*))?\}", fill, str(value))
        for name, value in SERVICES[service]["environment"].items()
    }


def _settings_file(prepared: Path) -> dict[str, str]:
    lines = (prepared / "settings.env").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if not line.startswith("#"))


@pytest.mark.parametrize("service", LOADERS)
def test_every_process_accepts_what_siapkan_made(
    service: str, prepared: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    load, later = LOADERS[service]
    for target, source in _targets(SERVICES[service]).items():
        made = "x" * 40 if source in later else (prepared / source).read_text(encoding="utf-8")
        (tmp_path / target).write_text(made, encoding="utf-8")
    for name in list(os.environ):
        if not name.startswith(("PATH", "HOME", "PYTEST")):
            monkeypatch.delenv(name)
    for name, value in _environment(service, _settings_file(prepared)).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("KBT_SECRETS_DIR", str(tmp_path))
    settings = load()
    assert settings.app_env is config.AppEnv.PRODUCTION
    assert settings.problems() == []
    if service == "api":
        assert settings.app_base_url == f"https://{OFFICE}"
        assert not settings.uses_dev_login
        assert settings.cookie_secure


def test_the_directory_is_private_and_a_second_run_keeps_everything(empty: Server, prepared: Path) -> None:
    assert prepared.stat().st_mode & 0o777 == 0o700
    before = {one.name: one.read_bytes() for one in prepared.iterdir()}
    assert not [name for name in before if "ca.key" in name or name.startswith(".tls")]
    with (prepared / "settings.env").open("a", encoding="utf-8") as file:
        file.write("VIDEO_DAILY_BUDGET_USD=12\n")
    done = empty.run("siapkan", OFFICE, LOGIN, MAIL)
    assert done.returncode == 0, done.stderr
    after = {one.name: one.read_bytes() for one in prepared.iterdir()}
    assert after.pop("settings.env").decode().endswith("VIDEO_DAILY_BUDGET_USD=12\n")
    before.pop("settings.env")
    assert after == before


def test_certificates_are_for_one_name_each_and_signed_by_this_server(prepared: Path) -> None:
    def verifies(service: str, name: str) -> bool:
        done = subprocess.run(  # noqa: S603 - openssl on files of this test
            [
                *("openssl", "verify", "-CAfile", prepared / "internal_ca", "-purpose", "sslserver"),
                *("-verify_hostname", name, prepared / f"{service}_tls_cert"),
            ],
            capture_output=True,
            check=False,
        )
        return done.returncode == 0

    for service in ("postgres", "redis", "storage", "login"):
        assert verifies(service, service)
        assert not verifies(service, "masuk.kopibukatutup.com")


# ---------------------------------------------------------------- what the operator is told
@pytest.mark.parametrize(
    ("args", "said"),
    [
        (("https://kantor.kopi.com", LOGIN, MAIL), "bukan nama domain"),
        (("Kantor.Kopi.com", LOGIN, MAIL), "huruf kecil"),
        (("10.0.0.1", LOGIN, MAIL), "bukan nama domain"),
        (("localhost", LOGIN, MAIL), "bukan nama domain"),
        (("kantor.test", LOGIN, MAIL), "hanya nama percobaan"),
        ((OFFICE, "masuk.local", MAIL), "Alamat masuk"),
        (("kantor.domainanda.com", LOGIN, MAIL), "masih contoh"),
        ((OFFICE, OFFICE, MAIL), "dua nama yang berbeda"),
        ((OFFICE, LOGIN, "bukan-email"), "bukan alamat email"),
        ((OFFICE, LOGIN, "a@b.com }"), "bukan alamat email"),
        ((OFFICE, LOGIN), "pakai:"),
        ((OFFICE, LOGIN, "internal"), "bukan alamat email"),
    ],
)
def test_a_wrong_answer_is_refused_in_words_that_help(
    args: tuple[str, ...], said: str, tmp_path: Path
) -> None:
    server = new_server(tmp_path)
    done = server.run("siapkan", *args)
    assert done.returncode == 1
    assert "BERHENTI" in done.stderr
    assert said in done.stderr
    assert not (server.home / ".secrets").exists()


def test_the_address_of_signing_in_cannot_change_by_accident(tmp_path: Path) -> None:
    """Every account is bound to it (issuer and subject): nobody could sign in any more. Before the office was
    started for the first time there is no account, and a slip of the pen is put right."""
    server = new_server(tmp_path)
    slip, right = "masuk.kopibukatutp.com", LOGIN
    first = server.run("siapkan", OFFICE, slip, MAIL)
    assert f"masuk   {slip}" in first.stdout
    assert server.run("siapkan", OFFICE, right, MAIL, DOCKER_INFO="1").returncode == 1  # nobody knows
    assert f"KBT_LOGIN_DOMAIN={slip}" in (server.secrets / "settings.env").read_text(encoding="utf-8")
    again = server.run("siapkan", OFFICE, right, MAIL)
    assert again.returncode == 0, again.stderr
    before = (server.secrets / "settings.env").read_bytes()
    assert f"KBT_LOGIN_DOMAIN={right}".encode() in before

    (server.state / "volumes/kbt-server_pgdata").touch()
    late = server.run("siapkan", OFFICE, slip, MAIL)
    assert late.returncode == 1
    assert "alamat masuk lain" in late.stderr
    assert (server.secrets / "settings.env").read_bytes() == before


def test_new_secrets_are_not_made_for_old_data(tmp_path: Path) -> None:
    server = new_server(tmp_path)
    (server.state / "volumes/kbt-server_pgdata").touch()
    done = server.run("siapkan", OFFICE, LOGIN, MAIL)
    assert done.returncode == 1
    assert "rahasianya" in done.stderr
    assert not server.secrets.exists()


def test_a_new_ai_key_is_the_one_that_is_used(tmp_path: Path) -> None:
    """The worker reads it when it starts, so one that still runs would go on with the old one."""
    server = new_server(tmp_path)
    assert server.run("siapkan", OFFICE, LOGIN, MAIL).returncode == 0
    for args in ((), ("--hapus",)):
        server.forget()
        done = server.run("kunci-ai", *args, given="sk-ant-api03-" + "x" * 40)
        assert done.returncode == 0, done.stderr
        assert server.asked("--profile ai rm --stop --force worker")


@pytest.fixture
def without_docker(tmp_path: Path) -> str:
    """A PATH with a docker that does not answer."""
    docker = tmp_path / "docker"
    docker.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    docker.chmod(0o755)
    return f"{tmp_path}:{os.environ['PATH']}"


def test_starting_without_docker_or_settings_says_what_to_do(checkout: Path, without_docker: str) -> None:
    done = _run(checkout, "jalankan", path=without_docker)
    assert done.returncode == 1
    assert "systemctl start docker" in done.stderr


def test_an_unknown_word_shows_the_commands(checkout: Path) -> None:
    done = _run(checkout, "nyalakan")
    assert done.returncode == 1
    assert "scripts/server.sh jalankan" in done.stderr
    helped = _run(checkout)
    assert helped.returncode == 0
    for word in ("siapkan", "owner", "reset-akun", "pulihkan", "jadwal", "perbarui", "mundur"):
        assert f"scripts/server.sh {word}" in helped.stdout


# ---------------------------------------------------------------- accounts and the schedule
DOCKER = """#!/bin/sh
case "$*" in
  info) exit 0 ;;
  *bootstrap-owner*) [ -z "$OWNER_EXISTS" ] || { echo "$OWNER_EXISTS"; exit 1; }; echo '{"ok": true}' ;;
  *login-add*|*login-reset*) echo "$LOGIN_SAYS"; exit "${LOGIN_EXIT:-0}" ;;
esac
"""


@pytest.fixture
def with_docker(tmp_path: Path) -> str:
    docker = tmp_path / "docker"
    docker.write_text(DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    return f"{tmp_path}:{os.environ['PATH']}"


def _report(**more: Any) -> str:
    return json.dumps({"command": "login-add", "ok": "reason" not in more} | more)


def test_an_account_shows_its_temporary_password_once(
    checkout: Path, prepared: Path, with_docker: str
) -> None:
    says = _report(email="sari@kopi.com", temporary_password="Abc-123-xyz")
    for args in (
        ("owner", "sari@kopi.com", "Sari"),
        ("akun", "sari@kopi.com", "Sari"),
        ("reset-akun", "s@k.com"),
    ):
        done = _run(checkout, *args, path=with_docker, LOGIN_SAYS=says)
        assert done.returncode == 0, done.stderr
        assert "\n    Abc-123-xyz\n" in done.stdout
        assert "Akun masuk untuk sari@kopi.com siap" in done.stdout


def test_why_an_account_was_not_made_is_said(checkout: Path, prepared: Path, with_docker: str) -> None:
    done = _run(
        checkout,
        "akun",
        "x@y.com",
        "X",
        path=with_docker,
        LOGIN_EXIT="1",
        LOGIN_SAYS=_report(reason="exists"),
    )
    assert done.returncode == 1
    assert "akun tidak dibuat: exists" in done.stderr
    silent = _run(checkout, "akun", "x@y.com", "X", path=with_docker, LOGIN_EXIT="1", LOGIN_SAYS="")
    assert "layanan login tidak menjawab" in silent.stderr
    second = _run(
        checkout,
        "owner",
        "x@y.com",
        "X",
        path=with_docker,
        OWNER_EXISTS='{"reason": "an owner already exists"}',
    )
    assert second.returncode == 1
    assert "sudah ada Owner" in second.stderr


def test_the_nightly_backup_is_scheduled_once_and_other_lines_stay(
    checkout: Path, prepared: Path, with_docker: str, tmp_path: Path
) -> None:
    table = tmp_path / "table"
    table.write_text("5 4 * * * other\n", encoding="utf-8")
    cron = tmp_path / "crontab"
    cron.write_text(f'#!/bin/sh\n[ "$1" = -l ] && exec cat {table}\nexec cat >{table}\n', encoding="utf-8")
    cron.chmod(0o755)
    for _ in range(2):
        done = _run(checkout, "jadwal", path=with_docker, TZ="UTC")
        assert done.returncode == 0, done.stderr
        assert "pukul 09.17 WIB" in done.stdout
        assert "timedatectl set-timezone Asia/Jakarta" in done.stderr
    lines = table.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "5 4 * * * other"
    assert len(lines) == 2
    assert lines[1].startswith(f"17 2 * * * cd '{checkout}' && scripts/server.sh cadangkan >>")
    assert lines[1].endswith("# kbt-server")
    at_home = _run(checkout, "jadwal", path=with_docker, TZ="Asia/Jakarta")
    assert "pukul 02.17 WIB" in at_home.stdout
    assert at_home.stderr == ""

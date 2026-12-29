"""The sandbox isolation self-check (ADR-013): each check on its own, with the facts it reads injected,
and the command on a host that is not isolated (it must fail there). The container integration test runs it
where it must pass."""

from __future__ import annotations

import errno
import json
import os
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.media_sandbox import selfcheck

from tests.unit.scene.conftest import SKIA_FOLDER

ISOLATED_STATUS = """Name:\tpython
Uid:\t10100\t10100\t10100\t10100
Gid:\t10100\t10100\t10100\t10100
CapInh:\t0000000000000000
CapPrm:\t0000000000000000
CapEff:\t0000000000000000
CapBnd:\t0000000000000000
CapAmb:\t0000000000000000
NoNewPrivs:\t1
"""


def test_only_the_loopback_interface(tmp_path: Path) -> None:
    (tmp_path / "lo").mkdir()
    assert selfcheck.only_loopback(tmp_path) is True
    (tmp_path / "eth0").mkdir()
    assert selfcheck.only_loopback(tmp_path) is False
    assert selfcheck.only_loopback(tmp_path / "missing") is False  # cannot tell: fail closed


class _Open:
    def __enter__(self) -> _Open:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


@pytest.mark.parametrize(
    ("outcomes", "blocked"),
    [
        ((OSError(errno.ENETUNREACH, "unreachable"), OSError(errno.EHOSTUNREACH, "unreachable")), True),
        ((OSError(errno.EADDRNOTAVAIL, "no address"), OSError(errno.ENETUNREACH, "unreachable")), True),
        ((TimeoutError(),), False),  # packets left and were dropped somewhere: there is a network
        ((ConnectionRefusedError(errno.ECONNREFUSED, "refused"),), False),
        ((OSError(errno.ENETUNREACH, "unreachable"), TimeoutError()), False),
        ((None,), False),
    ],
)
def test_outbound_is_blocked_only_when_there_is_no_route(
    monkeypatch: pytest.MonkeyPatch, outcomes: tuple[BaseException | None, ...], blocked: bool
) -> None:
    remaining = list(outcomes)

    def create_connection(address: tuple[str, int], timeout: float) -> _Open:
        assert address[0] in ("192.0.2.1", "203.0.113.1")  # documentation addresses only
        outcome = remaining.pop(0)
        if outcome is not None:
            raise outcome
        return _Open()

    monkeypatch.setattr(selfcheck, "socket", SimpleNamespace(create_connection=create_connection))
    assert selfcheck.outbound_blocked(timeout=0.1) is blocked


@pytest.mark.parametrize(
    ("environ", "clean"),
    [
        (
            {"PATH": "/opt/venv/bin", "MEDIA_SPOOL_DIR": "/spool", "PYTHON_SHA256": "ab", "GPG_KEY": "7169"},
            True,
        ),
        ({"ANTHROPIC_API_KEY": "x"}, False),
        ({"DATABASE_URL": "postgresql://"}, False),
        ({"db_password": "x"}, False),
        ({"KBT_SESSION_SECRET": "x"}, False),
        ({"GITHUB_TOKEN": "x"}, False),
        ({"AWS_CREDENTIALS_FILE": "x"}, False),
    ],
)
def test_no_secret_in_the_environment(tmp_path: Path, environ: dict[str, str], clean: bool) -> None:
    assert selfcheck.no_secrets(environ, tmp_path / "secrets") is clean


def test_no_secret_files(tmp_path: Path) -> None:
    (tmp_path / "secrets").mkdir()
    assert selfcheck.no_secrets({}, tmp_path / "secrets") is False


def test_read_only_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert selfcheck.read_only_root(str(tmp_path)) is False
    monkeypatch.setattr(selfcheck.os, "statvfs", lambda path: SimpleNamespace(f_flag=os.ST_RDONLY))
    assert selfcheck.read_only_root("/") is True


@pytest.mark.parametrize(
    ("status", "uid", "euid", "expected"),
    [
        (ISOLATED_STATUS, 10100, 10100, True),
        (ISOLATED_STATUS, 0, 10100, False),
        (ISOLATED_STATUS, 10100, 0, False),
        (
            ISOLATED_STATUS.replace("CapEff:\t0000000000000000", "CapEff:\t00000000a80425fb"),
            10100,
            10100,
            False,
        ),
        (
            ISOLATED_STATUS.replace("CapPrm:\t0000000000000000", "CapPrm:\t0000000000000400"),
            10100,
            10100,
            False,
        ),
        (
            ISOLATED_STATUS.replace("CapAmb:\t0000000000000000\n", ""),
            10100,
            10100,
            False,
        ),  # unknown: fail closed
        (ISOLATED_STATUS.replace("NoNewPrivs:\t1", "NoNewPrivs:\t0"), 10100, 10100, False),
        (ISOLATED_STATUS.replace("NoNewPrivs:\t1\n", ""), 10100, 10100, False),
    ],
)
def test_unprivileged(status: str, uid: int, euid: int, expected: bool) -> None:
    assert selfcheck.unprivileged(status, uid, euid) is expected


def test_run_checks_reports_every_check(tmp_path: Path) -> None:
    checks = selfcheck.run_checks(
        environ={"PATH": "/usr/bin"},
        status_text=ISOLATED_STATUS,
        uid=10100,
        euid=10100,
        network=lambda: True,
        interfaces=lambda: True,
        root_read_only=lambda: True,
        secrets_dir=tmp_path / "secrets",
        drawing=lambda: True,
    )
    assert checks == dict.fromkeys(
        ("only_loopback", "outbound_blocked", "no_secrets", "read_only_root", "unprivileged", "drawing"), True
    )


def test_the_drawing_library_has_to_load_and_draw(monkeypatch: pytest.MonkeyPatch) -> None:
    assert SKIA_FOLDER.is_dir()  # the library as the image has it
    assert selfcheck.draws() is True

    def not_there(name: str) -> object:
        raise ImportError("libGL.so.1: cannot open shared object file")

    monkeypatch.setattr(selfcheck, "importlib", SimpleNamespace(import_module=not_there))
    assert selfcheck.draws() is False


def test_the_command_passes_only_when_every_check_passes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checks = {"only_loopback": True, "outbound_blocked": True, "unprivileged": True}
    monkeypatch.setattr(selfcheck, "run_checks", lambda **facts: dict(checks))
    assert selfcheck.main() == 0
    assert json.loads(capsys.readouterr().out) == {"passed": True, "checks": checks}
    checks["unprivileged"] = False
    assert selfcheck.main() == 1
    assert json.loads(capsys.readouterr().out)["passed"] is False


def test_the_command_fails_on_a_host_that_is_not_isolated(capsys: pytest.CaptureFixture[str]) -> None:
    # The test host has a network, a writable root or privileges (usually all three): never a pass.
    assert selfcheck.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report["passed"] is False
    assert set(report["checks"]) == {
        "only_loopback",
        "outbound_blocked",
        "no_secrets",
        "read_only_root",
        "unprivileged",
        "drawing",
    }
    assert not all(report["checks"].values())


def test_the_probe_addresses_are_documentation_addresses() -> None:
    for host, _ in selfcheck._PROBE_ADDRESSES:
        packed = socket.inet_aton(host)
        assert packed[:3] in (bytes([192, 0, 2]), bytes([203, 0, 113]))  # TEST-NET-1 and TEST-NET-3

"""Whom the connections inside the server package trust, over a real TLS connection (ADR-034)."""

from __future__ import annotations

import http.server
import shutil
import ssl
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from app.infrastructure import storage_admin
from app.infrastructure.storage_admin import StorageProvisionError
from app.infrastructure.tls import trust
from pydantic import SecretStr


class _Healthy(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()

    def do_PATCH(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(418)  # reached, which is what the test asks
        self.end_headers()

    def log_message(self, *args: object) -> None: ...


@pytest.fixture(scope="module")
def authority(tmp_path_factory: pytest.TempPathFactory) -> Path:
    home = tmp_path_factory.mktemp("tls")
    subprocess.run(  # noqa: S603
        [
            *(shutil.which("openssl") or "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes"),
            *("-days", "2", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"),
            *("-keyout", str(home / "key"), "-out", str(home / "ca")),
        ],
        check=True,
        capture_output=True,
    )
    return home


@pytest.fixture(scope="module")
def address(authority: Path) -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Healthy)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(authority / "ca", authority / "key")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"https://localhost:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_a_named_authority_is_trusted_and_an_unknown_one_is_not(authority: Path, address: str) -> None:
    with httpx.Client(verify=trust(str(authority / "ca")), trust_env=False) as http:
        assert http.get(address).status_code == 200
    with (
        httpx.Client(verify=trust(None), trust_env=False) as http,
        pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"),
    ):
        http.get(address)


def _provision(address: str, ca_file: str | None) -> None:
    root, api, media = (
        storage_admin.StorageAccount.parse(SecretStr(f"kbt-{name}:{name * 10}"), name=name)
        for name in ("root", "api", "media")
    )
    storage_admin.provision(
        endpoint_url=address,
        admin_url=address,
        region="us-east-1",
        root=root,
        api=api,
        media=media,
        wait_seconds=0.5,
        ca_file=ca_file,
    )


def test_the_storage_setup_trusts_the_authority_it_is_given(authority: Path, address: str) -> None:
    with pytest.raises(StorageProvisionError, match="HTTP 418"):
        _provision(address, str(authority / "ca"))
    with pytest.raises(StorageProvisionError, match="did not become healthy"):
        _provision(address, None)

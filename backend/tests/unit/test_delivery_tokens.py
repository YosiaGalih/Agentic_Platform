"""Delivery link secrets and download records (docs/phase-2/DESIGN.md sections 5.4 and 9)."""

from __future__ import annotations

import base64
import hashlib
import re
from ipaddress import IPv4Network, IPv6Network

import pytest
from app.domains.delivery import tokens
from app.domains.delivery.tokens import new_secret, secret_hash, secret_matches, truncate_ip


def test_a_secret_is_256_random_bits_in_url_safe_base64() -> None:
    secrets = {new_secret() for _ in range(200)}
    assert len(secrets) == 200
    for secret in secrets:
        assert len(secret) == 43
        assert re.fullmatch(r"[A-Za-z0-9_-]{43}", secret)
        assert len(base64.urlsafe_b64decode(secret + "=")) == 32


def test_only_a_sha256_of_the_secret_is_kept() -> None:
    secret = new_secret()
    stored = secret_hash(secret)
    assert len(stored) == 32
    assert stored == hashlib.sha256(secret.encode()).digest()
    assert secret_hash(new_secret()) != stored


def test_a_secret_is_compared_in_constant_time(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[bytes, bytes]] = []

    def compare(a: bytes, b: bytes) -> bool:
        calls.append((a, b))
        return a == b

    monkeypatch.setattr(tokens.hmac, "compare_digest", compare)
    secret = new_secret()
    stored = secret_hash(secret)
    assert secret_matches(secret, stored)
    assert not secret_matches(new_secret(), stored)
    assert not secret_matches("", stored)
    assert len(calls) == 3
    assert all(expected == stored for _, expected in calls)


@pytest.mark.parametrize(
    ("ip", "network"),
    [
        ("203.0.113.77", IPv4Network("203.0.113.0/24")),
        ("10.0.0.1", IPv4Network("10.0.0.0/24")),
        ("2001:db8:1234:5678::1", IPv6Network("2001:db8:1234::/48")),
        ("::ffff:198.51.100.9", IPv4Network("198.51.100.0/24")),  # an IPv4 client seen over IPv6
        ("fe80::1%eth0", IPv6Network("fe80::/48")),
    ],
)
def test_a_download_keeps_only_the_clients_network(ip: str, network: IPv4Network | IPv6Network) -> None:
    assert truncate_ip(ip) == network


@pytest.mark.parametrize("ip", [None, "", "unknown", "testclient", "300.1.1.1", "203.0.113.0/24"])
def test_an_unreadable_client_address_is_not_kept(ip: str | None) -> None:
    assert truncate_ip(ip) is None

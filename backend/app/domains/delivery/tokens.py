"""Delivery link secrets and what a download record keeps of the client (docs/phase-2/DESIGN.md sections 5.4
and 9).

* A link's secret is 256 random bits, written as 43 characters of URL-safe base64. It travels in the URL's
  fragment, so browsers never send it in a request line, and only its SHA-256 is stored.
* A presented secret is compared with the stored hash in constant time.
* A download record keeps the client's network, never its address: a /24 for IPv4 and a /48 for IPv6 (an
  IPv4 client seen over IPv6 counts as IPv4).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import secrets
from ipaddress import IPv4Network, IPv6Network

SECRET_BYTES = 32
_IPV4_PREFIX = 24
_IPV6_PREFIX = 48


def new_secret() -> str:
    """A new link secret: 32 random bytes as unpadded URL-safe base64 (43 characters)."""
    return base64.urlsafe_b64encode(secrets.token_bytes(SECRET_BYTES)).rstrip(b"=").decode("ascii")


def secret_hash(secret: str) -> bytes:
    """What is stored of a secret: its SHA-256 (32 bytes)."""
    return hashlib.sha256(secret.encode("utf-8")).digest()


def secret_matches(secret: str, stored: bytes) -> bool:
    """Whether ``secret`` is the one whose hash is ``stored``. The comparison takes the same time either
    way."""
    return hmac.compare_digest(secret_hash(secret), stored)


def truncate_ip(ip: str | None) -> IPv4Network | IPv6Network | None:
    """The client's network (/24 IPv4, /48 IPv6), or None when the address cannot be read."""
    if not ip:
        return None
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if isinstance(address, ipaddress.IPv4Address):
        host_bits = 32 - _IPV4_PREFIX
        return IPv4Network((int(address) >> host_bits << host_bits, _IPV4_PREFIX))
    host_bits = 128 - _IPV6_PREFIX
    # From the address's number, so that a zone (``fe80::1%eth0``) is left out.
    return IPv6Network((int(address) >> host_bits << host_bits, _IPV6_PREFIX))


__all__ = ["SECRET_BYTES", "new_secret", "secret_hash", "secret_matches", "truncate_ip"]

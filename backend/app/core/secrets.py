"""Secret handling helpers.

Secrets reach the process through a secret store (Docker/Kubernetes secret files in
``KBT_SECRETS_DIR`` or environment variables injected by a secret manager). This module only
parses and validates them; it never logs or returns secret values in error messages.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

# Values that indicate a template/placeholder was deployed instead of a real secret.
PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "changeme",
    "change-me",
    "change_me",
    "placeholder",
    "managed-secret-reference",
    "replace-me",
    "replace_me",
    "insecure",
    "dummy",
    "not-a-secret",
    "canary",
)

_KID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
MIN_HMAC_KEY_BYTES = 32


class SecretFormatError(ValueError):
    """Raised when a secret cannot be parsed. The message never contains the secret value."""


def looks_like_placeholder(value: str) -> bool:
    lowered = value.strip().lower()
    return any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def dsn_password(dsn: str) -> str | None:
    """Return the password component of a URL-style DSN (``scheme://user:password@host/...``)."""
    try:
        return urlsplit(dsn).password
    except ValueError:
        return None


@dataclass(frozen=True)
class Keyring:
    """A set of symmetric keys addressed by key id. The first key is the active one.

    Format: ``kid1:<base64 key>,kid2:<base64 key>``. Rotation = prepend a new key and keep the
    old ones for verification of existing data.
    """

    active_kid: str
    keys: Mapping[str, bytes] = field(repr=False)

    @property
    def active_key(self) -> bytes:
        return self.keys[self.active_kid]

    def key_for(self, kid: str) -> bytes | None:
        return self.keys.get(kid)

    @classmethod
    def parse(cls, raw: str, *, min_key_bytes: int = MIN_HMAC_KEY_BYTES) -> Keyring:
        entries = [part.strip() for part in raw.split(",") if part.strip()]
        if not entries:
            raise SecretFormatError("keyring is empty")
        keys: dict[str, bytes] = {}
        order: list[str] = []
        for index, entry in enumerate(entries):
            kid, sep, encoded = entry.partition(":")
            if not sep or not _KID_RE.fullmatch(kid):
                raise SecretFormatError(f"keyring entry #{index + 1} has an invalid key id")
            if kid in keys:
                raise SecretFormatError(f"keyring key id {kid!r} is duplicated")
            try:
                material = base64.b64decode(_pad_b64(encoded), altchars=b"-_", validate=True)
            except (binascii.Error, ValueError) as exc:
                raise SecretFormatError(f"keyring key {kid!r} is not valid base64") from exc
            if len(material) < min_key_bytes:
                raise SecretFormatError(f"keyring key {kid!r} must be at least {min_key_bytes} bytes")
            keys[kid] = material
            order.append(kid)
        return cls(active_kid=order[0], keys=keys)


def _pad_b64(value: str) -> bytes:
    cleaned = value.strip().replace("+", "-").replace("/", "_")
    return (cleaned + "=" * (-len(cleaned) % 4)).encode("ascii")

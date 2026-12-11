from __future__ import annotations

import base64

import pytest
from app.core.secrets import Keyring, SecretFormatError, dsn_password, looks_like_placeholder

KEY_A = base64.b64encode(b"a" * 32).decode()
KEY_B = base64.urlsafe_b64encode(b"b" * 48).decode()


def test_keyring_first_key_is_active_and_old_keys_remain_for_verification() -> None:
    ring = Keyring.parse(f"k2:{KEY_B}, k1:{KEY_A}")
    assert ring.active_kid == "k2"
    assert ring.active_key == b"b" * 48
    assert ring.key_for("k1") == b"a" * 32
    assert ring.key_for("unknown") is None


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "no-separator",
        f"bad kid!:{KEY_A}",
        "k1:" + base64.b64encode(b"short").decode(),
        "k1:not base64 at all!!",
        f"k1:{KEY_A},k1:{KEY_A}",
    ],
)
def test_keyring_rejects_malformed_input_without_echoing_it(raw: str) -> None:
    with pytest.raises(SecretFormatError) as excinfo:
        Keyring.parse(raw)
    assert KEY_A not in str(excinfo.value)


def test_keyring_repr_hides_key_material() -> None:
    assert KEY_A not in repr(Keyring.parse(f"k1:{KEY_A}"))
    assert "aaaa" not in repr(Keyring.parse(f"k1:{KEY_A}"))


@pytest.mark.parametrize(
    "value", ["changeme", "CHANGE_ME_123", "managed-secret-reference", "my-canary-value"]
)
def test_placeholder_detection(value: str) -> None:
    assert looks_like_placeholder(value)


def test_dsn_password_extraction() -> None:
    assert dsn_password("postgresql://user:p%40ss@host/db") == "p%40ss"
    assert dsn_password("redis://host:6379/0") is None

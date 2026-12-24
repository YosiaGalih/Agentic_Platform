"""Isolation self-check: ``python -m app.media_sandbox.selfcheck`` in the sandbox (CI runs it in the stack).

Exit status 0 only when every property ADR-013 requires holds where the check runs:

- no network: no interface but loopback, and an outbound TCP connection fails;
- no secrets: ``/run/secrets`` does not exist and no environment variable looks like a credential;
- the root file system is read-only;
- not root, no effective, permitted or ambient capability, ``no_new_privs`` set.

The checks test properties, not Docker settings, so the same command proves the isolation on another platform.
It prints one JSON object with the result of each check (names and booleans only).
"""

from __future__ import annotations

import errno
import json
import os
import re
import socket
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

_CREDENTIAL_NAME = re.compile(r"KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|_URL$", re.IGNORECASE)
# Set by the official Python image: the fingerprint of the public key that signs Python releases.
_PUBLIC_NAMES = frozenset({"GPG_KEY"})
# Documentation addresses (TEST-NET-1/-3): never a real host, but routable if a network exists.
_PROBE_ADDRESSES = (("192.0.2.1", 443), ("203.0.113.1", 80))
_NO_ROUTE = frozenset({errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EADDRNOTAVAIL})


def _status_fields(text: str) -> dict[str, str]:
    fields = {}
    for line in text.splitlines():
        name, _, value = line.partition(":")
        fields[name.strip()] = value.strip()
    return fields


def only_loopback(net_dir: Path = Path("/sys/class/net")) -> bool:
    try:
        interfaces = {entry.name for entry in net_dir.iterdir()}
    except OSError:
        return False
    return interfaces <= {"lo"}


def outbound_blocked(timeout: float = 2.0) -> bool:
    """True only if the kernel has no route out: a connection fails at once with "unreachable". A timeout or a
    refusal means packets could leave, so it does not count as blocked."""
    for address in _PROBE_ADDRESSES:
        try:
            with socket.create_connection(address, timeout=timeout):
                return False
        except TimeoutError:
            return False
        except OSError as exc:
            if exc.errno not in _NO_ROUTE:
                return False
    return True


def no_secrets(environ: Mapping[str, str], secrets_dir: Path = Path("/run/secrets")) -> bool:
    suspicious = [name for name in environ if name not in _PUBLIC_NAMES and _CREDENTIAL_NAME.search(name)]
    return not secrets_dir.exists() and not suspicious


def read_only_root(root: str = "/") -> bool:
    return bool(os.statvfs(root).f_flag & os.ST_RDONLY)


def unprivileged(status_text: str, uid: int, euid: int) -> bool:
    fields = _status_fields(status_text)
    capabilities = [fields.get(name, "") for name in ("CapEff", "CapPrm", "CapAmb")]
    return (
        uid != 0
        and euid != 0
        and all(re.fullmatch(r"0+", value) for value in capabilities)
        and fields.get("NoNewPrivs") == "1"
    )


def run_checks(
    *,
    environ: Mapping[str, str],
    status_text: str,
    uid: int,
    euid: int,
    network: Callable[[], bool] = outbound_blocked,
    interfaces: Callable[[], bool] = only_loopback,
    root_read_only: Callable[[], bool] = read_only_root,
    secrets_dir: Path = Path("/run/secrets"),
) -> dict[str, bool]:
    return {
        "only_loopback": interfaces(),
        "outbound_blocked": network(),
        "no_secrets": no_secrets(environ, secrets_dir),
        "read_only_root": root_read_only(),
        "unprivileged": unprivileged(status_text, uid, euid),
    }


def main() -> int:
    checks = run_checks(
        environ=os.environ,
        status_text=Path("/proc/self/status").read_text(),
        uid=os.getuid(),
        euid=os.geteuid(),
    )
    passed = all(checks.values())
    print(json.dumps({"passed": passed, "checks": checks}, sort_keys=True))
    return 0 if passed else 1


if __name__ == "__main__":  # pragma: no cover - command entry point
    sys.exit(main())

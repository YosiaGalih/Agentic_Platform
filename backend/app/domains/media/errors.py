"""Errors of the media pipeline (docs/phase-2/DESIGN.md section 19, decision 8).

A transient error (storage, clamd or the sandbox unreachable, the spool full) is retried with backoff, at most
``jobs.MAX_ATTEMPTS`` claims; while it lasts the version stays ``SCANNING`` and is never treated as clean. A
rejection is final: the version is ``REJECTED`` with the rejection's code, and nothing is retried.
"""

from __future__ import annotations

import re

_CODE = re.compile(r"\A[A-Z][A-Z0-9_]{0,59}\Z")


def _checked(code: str) -> str:
    if not _CODE.match(code):
        raise ValueError("a media error code is upper case, digits and underscores (at most 60)")
    return code


class TransientMediaError(Exception):
    """Worth retrying: the job is requeued with backoff; when its attempts run out, the upload is rejected
    (INGEST_UNAVAILABLE) or the render fails (RENDER_UNAVAILABLE)."""

    def __init__(self, code: str) -> None:
        self.code = _checked(code)
        super().__init__(code)


class StorageUnreachable(TransientMediaError):
    """Object storage refused or failed a request (never read as "the object is missing")."""


class ScannerUnavailable(TransientMediaError):
    """clamd is unreachable, failed, or its signatures are too old where that fails closed."""


class SandboxUnavailable(TransientMediaError):
    """The sandbox did not claim or finish a job in time, or reported an internal error."""


class SpoolFull(TransientMediaError):
    """Not enough free space in the spool for the input and the outputs: nothing was copied."""


class MediaRejected(Exception):
    """The file fails validation; ``code`` is stored on the version as its reason."""

    def __init__(self, code: str) -> None:
        self.code = _checked(code)
        super().__init__(code)


class SandboxResultInvalid(MediaRejected):
    """``result.json`` or an output of the sandbox broke the protocol: nothing it produced is used."""

    def __init__(self, detail: str) -> None:
        super().__init__("SANDBOX_RESULT_INVALID")
        self.detail = detail[:200]


class LeaseLost(Exception):
    """Another worker owns the job now (the lease expired and was reclaimed): stop without writing."""

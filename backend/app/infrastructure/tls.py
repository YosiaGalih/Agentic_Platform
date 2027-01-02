"""Whom a connection inside the server package trusts (ADR-034)."""

from __future__ import annotations

import ssl


def trust(ca_file: str | None) -> ssl.SSLContext | bool:
    """Only the server's own authority when its file is named; otherwise the usual ones of the web."""
    return ssl.create_default_context(cafile=ca_file) if ca_file else True

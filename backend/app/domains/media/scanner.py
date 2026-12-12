"""clamd over TCP (``INSTREAM``) for the media worker (docs/phase-2/DESIGN.md sections 6.4 and 6.5).

The file is streamed from an open handle in chunks; clamd answers ``stream: OK``, ``stream: <name> FOUND``
or an error. Anything over clamd's limits (``Heuristics.Limits.Exceeded.*`` with ``AlertExceedsMax``, or the
``INSTREAM size limit exceeded`` error) is a ``LIMIT_EXCEEDED`` verdict, which the worker quarantines: a file
is never clean unless clamd scanned all of it and said so. Every other failure (refused, reset, timed out,
an error or an answer this client does not know) is ``ScannerUnavailable``: the job is retried.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import BinaryIO

from app.domains.media.errors import ScannerUnavailable

CHUNK_BYTES = 1024 * 1024
_MAX_REPLY_BYTES = 4096
_CONNECT_TIMEOUT_SECONDS = 5.0
_PING_TIMEOUT_SECONDS = 3.0
_FOUND = re.compile(r"\Astream: (?P<name>.{1,200}) FOUND\Z")
_VERSION = re.compile(
    r"\AClamAV (?P<engine>[0-9][0-9A-Za-z.+_-]{0,30})(?:/(?P<sigs>[0-9]{1,12})/(?P<date>.{10,40}))?\Z"
)
_SIGNATURE_UNSAFE = re.compile(r"[^A-Za-z0-9._:/+-]")
_LIMIT_PREFIX = "Heuristics.Limits.Exceeded"


class ScanKind(StrEnum):
    CLEAN = "CLEAN"
    INFECTED = "INFECTED"
    LIMIT_EXCEEDED = "LIMIT_EXCEEDED"


@dataclass(frozen=True, slots=True)
class ScanVerdict:
    kind: ScanKind
    signature: str | None = None  # clamd's detection name, reduced to [A-Za-z0-9._:/+-]


@dataclass(frozen=True, slots=True)
class ClamdVersion:
    engine: str  # e.g. "1.5.5"
    signatures: str | None  # version of the signature database (e.g. "28196")
    signature_date: datetime | None  # when the signature database was built (UTC)

    def signature_age_days(self, now: datetime) -> float | None:
        if self.signature_date is None:
            return None
        return (now - self.signature_date).total_seconds() / 86_400


def clean_signature(name: str) -> str:
    return _SIGNATURE_UNSAFE.sub("_", name)[:120] or "UNKNOWN"


def parse_reply(reply: str) -> ScanVerdict:
    """Interpret an INSTREAM reply; anything but a verdict raises ScannerUnavailable."""
    if reply == "stream: OK":
        return ScanVerdict(ScanKind.CLEAN)
    found = _FOUND.match(reply)
    if found is not None:
        name = found["name"]
        kind = ScanKind.LIMIT_EXCEEDED if name.startswith(_LIMIT_PREFIX) else ScanKind.INFECTED
        return ScanVerdict(kind, clean_signature(name))
    if "size limit exceeded" in reply.lower():
        return ScanVerdict(ScanKind.LIMIT_EXCEEDED, "INSTREAM_SIZE_LIMIT_EXCEEDED")
    if reply.endswith("ERROR"):
        raise ScannerUnavailable("CLAMD_ERROR")
    raise ScannerUnavailable("CLAMD_PROTOCOL")


def parse_version(reply: str) -> ClamdVersion:
    match = _VERSION.match(reply)
    if match is None:
        raise ScannerUnavailable("CLAMD_PROTOCOL")
    signature_date = None
    if match["date"]:
        try:
            # C asctime() format, in the container's time zone (UTC): "Sun Nov 29 06:25:42 2026".
            signature_date = datetime.strptime(match["date"], "%a %b %d %H:%M:%S %Y").replace(tzinfo=UTC)
        except ValueError:
            signature_date = None
    return ClamdVersion(engine=match["engine"], signatures=match["sigs"], signature_date=signature_date)


class ClamdClient:
    def __init__(self, host: str, port: int, *, timeout: float, chunk_bytes: int = CHUNK_BYTES) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._chunk_bytes = chunk_bytes

    async def _connect(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        try:
            return await asyncio.wait_for(
                asyncio.open_connection(self._host, self._port), timeout=_CONNECT_TIMEOUT_SECONDS
            )
        except (OSError, TimeoutError):
            raise ScannerUnavailable("CLAMD_UNAVAILABLE") from None

    @staticmethod
    async def _reply(reader: asyncio.StreamReader) -> str:
        data = await reader.read(_MAX_REPLY_BYTES)
        if not data:
            raise ScannerUnavailable("CLAMD_UNAVAILABLE")  # closed without an answer
        while not data.endswith(b"\0") and len(data) < _MAX_REPLY_BYTES:
            more = await reader.read(_MAX_REPLY_BYTES - len(data))
            if not more:
                break
            data += more
        if not data.endswith(b"\0"):
            raise ScannerUnavailable("CLAMD_PROTOCOL")
        return data[:-1].decode("utf-8", errors="replace").strip()

    @staticmethod
    async def _close(writer: asyncio.StreamWriter) -> None:
        writer.close()
        with contextlib.suppress(OSError, TimeoutError):
            await asyncio.wait_for(writer.wait_closed(), timeout=1.0)

    async def _command(self, command: bytes, *, seconds: float) -> str:
        reader, writer = await self._connect()
        try:
            async with asyncio.timeout(seconds):
                writer.write(b"z" + command + b"\0")
                await writer.drain()
                return await self._reply(reader)
        except (OSError, TimeoutError, asyncio.IncompleteReadError):
            raise ScannerUnavailable("CLAMD_UNAVAILABLE") from None
        finally:
            await self._close(writer)

    async def ping(self) -> bool:
        try:
            return await self._command(b"PING", seconds=_PING_TIMEOUT_SECONDS) == "PONG"
        except ScannerUnavailable:
            return False

    async def version(self) -> ClamdVersion:
        return parse_version(await self._command(b"VERSION", seconds=_PING_TIMEOUT_SECONDS * 2))

    async def scan(self, source: BinaryIO, *, max_bytes: int) -> ScanVerdict:
        """Scan all of ``source`` from its start; more than ``max_bytes`` is LIMIT_EXCEEDED."""
        reader, writer = await self._connect()
        try:
            async with asyncio.timeout(self._timeout):
                return await self._stream(source, max_bytes, reader, writer)
        except TimeoutError:
            raise ScannerUnavailable("CLAMD_TIMEOUT") from None
        except (OSError, asyncio.IncompleteReadError):
            raise ScannerUnavailable("CLAMD_UNAVAILABLE") from None
        finally:
            await self._close(writer)

    async def _stream(
        self, source: BinaryIO, max_bytes: int, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> ScanVerdict:
        await asyncio.to_thread(source.seek, 0)
        sent = 0
        writer.write(b"zINSTREAM\0")
        try:
            while True:
                chunk = await asyncio.to_thread(source.read, self._chunk_bytes)
                if not chunk:
                    break
                sent += len(chunk)
                if sent > max_bytes:
                    return ScanVerdict(ScanKind.LIMIT_EXCEEDED, "LARGER_THAN_DECLARED")
                writer.write(len(chunk).to_bytes(4, "big") + chunk)
                await writer.drain()
            writer.write(b"\0\0\0\0")
            await writer.drain()
        except (ConnectionResetError, BrokenPipeError):
            # clamd stops reading and closes when the stream passes StreamMaxLength; its reply says so.
            return parse_reply(await self._reply(reader))
        return parse_reply(await self._reply(reader))

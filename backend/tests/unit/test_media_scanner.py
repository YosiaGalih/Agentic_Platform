"""The clamd client (``app.domains.media.scanner``) against a fake clamd that speaks the same protocol.

``tests/integration/test_ingest.py`` scans with the real clamd of ``make test-services``."""

from __future__ import annotations

import asyncio
import io
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

import pytest
from app.domains.media.errors import ScannerUnavailable
from app.domains.media.scanner import (
    ClamdClient,
    ScanKind,
    clean_signature,
    parse_reply,
    parse_version,
)

Answer = Callable[[bytes, bytes], bytes | None]  # (command, streamed bytes) -> raw reply, None: hang up


@dataclass
class FakeClamd:
    """Reads one command per connection; INSTREAM chunks are collected until the zero-length terminator."""

    answer: Answer
    commands: list[bytes] = field(default_factory=list)
    streams: list[bytes] = field(default_factory=list)
    chunk_sizes: list[int] = field(default_factory=list)
    terminated: list[bool] = field(default_factory=list)
    stall: bool = False

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            command = await reader.readuntil(b"\0")
            self.commands.append(command)
            streamed = b""
            if command == b"zINSTREAM\0":
                finished = False
                while True:
                    try:
                        size = int.from_bytes(await reader.readexactly(4), "big")
                    except asyncio.IncompleteReadError:
                        break
                    if size == 0:
                        finished = True
                        break
                    self.chunk_sizes.append(size)
                    streamed += await reader.readexactly(size)
                self.terminated.append(finished)
                self.streams.append(streamed)
            if self.stall:
                await reader.read()  # say nothing until the client gives up and hangs up
            reply = self.answer(command, streamed)
            if reply is not None:
                writer.write(reply)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()


class Serve(Protocol):
    async def __call__(
        self, fake: FakeClamd, *, limit_s: float = 5.0, chunk_bytes: int = 7
    ) -> ClamdClient: ...


@pytest.fixture
async def serve() -> AsyncIterator[Serve]:
    servers: list[asyncio.Server] = []

    async def start(fake: FakeClamd, *, limit_s: float = 5.0, chunk_bytes: int = 7) -> ClamdClient:
        server = await asyncio.start_server(fake.handle, "127.0.0.1", 0)
        servers.append(server)
        port = server.sockets[0].getsockname()[1]
        return ClamdClient("127.0.0.1", port, timeout=limit_s, chunk_bytes=chunk_bytes)

    yield start
    for server in servers:
        server.close()
        await server.wait_closed()


def replying(text: bytes) -> Answer:
    return lambda command, streamed: text


async def test_ping_answers_pong(serve: Serve) -> None:
    fake = FakeClamd(replying(b"PONG\0"))
    client = await serve(fake)
    assert await client.ping() is True
    assert fake.commands == [b"zPING\0"]


@pytest.mark.parametrize("reply", [b"PANG\0", b"PONG", b"", None])
async def test_ping_is_false_for_anything_but_pong(serve: Serve, reply: bytes | None) -> None:
    client = await serve(FakeClamd(lambda command, streamed: reply))
    assert await client.ping() is False


async def test_ping_is_false_when_nothing_listens() -> None:
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    assert await ClamdClient("127.0.0.1", port, timeout=1.0).ping() is False


async def test_version_reports_the_engine_and_the_signature_database(serve: Serve) -> None:
    client = await serve(FakeClamd(replying(b"ClamAV 1.5.5/28196/Sun Nov 29 06:25:42 2026\0")))
    version = await client.version()
    assert (version.engine, version.signatures) == ("1.5.5", "28196")
    assert version.signature_date == datetime(2026, 11, 29, 6, 25, 42, tzinfo=UTC)
    age = version.signature_age_days(datetime(2026, 12, 12, 6, 25, 42, tzinfo=UTC))
    assert age == pytest.approx(13.0)


def test_a_version_without_a_signature_database_has_no_age() -> None:
    version = parse_version("ClamAV 1.5.5")
    assert (version.engine, version.signatures, version.signature_date) == ("1.5.5", None, None)
    assert version.signature_age_days(datetime(2026, 12, 12, tzinfo=UTC)) is None


def test_an_unreadable_signature_date_is_unknown() -> None:
    version = parse_version("ClamAV 1.5.5/28196/sometime last week")
    assert (version.signatures, version.signature_date) == ("28196", None)


@pytest.mark.parametrize("reply", ["UNKNOWN COMMAND", "ClamAV", "ClamAV one/two/three", "clamav 1.5.5", ""])
def test_a_version_reply_that_is_not_one_is_a_protocol_error(reply: str) -> None:
    with pytest.raises(ScannerUnavailable) as raised:
        parse_version(reply)
    assert raised.value.code == "CLAMD_PROTOCOL"


async def test_a_clean_file_is_streamed_whole_in_chunks(serve: Serve) -> None:
    fake = FakeClamd(replying(b"stream: OK\0"))
    client = await serve(fake)
    content = bytes(range(256)) * 3
    source = io.BytesIO(content)
    source.seek(100)  # the scan starts from the beginning whatever the position
    verdict = await client.scan(source, max_bytes=len(content))
    assert (verdict.kind, verdict.signature) == (ScanKind.CLEAN, None)
    assert fake.commands == [b"zINSTREAM\0"]
    assert fake.streams == [content]
    assert fake.terminated == [True]
    assert max(fake.chunk_sizes) == 7


async def test_an_empty_file_sends_only_the_terminator(serve: Serve) -> None:
    fake = FakeClamd(replying(b"stream: OK\0"))
    client = await serve(fake)
    assert (await client.scan(io.BytesIO(b""), max_bytes=0)).kind is ScanKind.CLEAN
    assert (fake.streams, fake.terminated) == ([b""], [True])


async def test_a_detection_is_infected_with_its_signature(serve: Serve) -> None:
    client = await serve(FakeClamd(replying(b"stream: Eicar-Test-Signature FOUND\0")))
    verdict = await client.scan(io.BytesIO(b"x" * 50), max_bytes=50)
    assert (verdict.kind, verdict.signature) == (ScanKind.INFECTED, "Eicar-Test-Signature")


async def test_a_file_larger_than_declared_is_not_scanned_to_the_end(serve: Serve) -> None:
    fake = FakeClamd(replying(b"stream: OK\0"))
    client = await serve(fake)
    verdict = await client.scan(io.BytesIO(b"x" * 50), max_bytes=20)
    assert (verdict.kind, verdict.signature) == (ScanKind.LIMIT_EXCEEDED, "LARGER_THAN_DECLARED")
    await asyncio.sleep(0.05)
    assert fake.terminated == [False]  # never "the whole file": clamd's OK would not cover it


@pytest.mark.parametrize(
    ("reply", "kind", "signature"),
    [
        ("stream: OK", ScanKind.CLEAN, None),
        ("stream: Win.Test.EICAR_HDB-1 FOUND", ScanKind.INFECTED, "Win.Test.EICAR_HDB-1"),
        (
            "stream: Heuristics.Limits.Exceeded.MaxFileSize FOUND",
            ScanKind.LIMIT_EXCEEDED,
            "Heuristics.Limits.Exceeded.MaxFileSize",
        ),
        ("INSTREAM size limit exceeded. ERROR", ScanKind.LIMIT_EXCEEDED, "INSTREAM_SIZE_LIMIT_EXCEEDED"),
    ],
)
def test_verdicts(reply: str, kind: ScanKind, signature: str | None) -> None:
    verdict = parse_reply(reply)
    assert (verdict.kind, verdict.signature) == (kind, signature)


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        ("Can't allocate memory ERROR", "CLAMD_ERROR"),
        ("stream: lstat() failed: No such file or directory. ERROR", "CLAMD_ERROR"),
        ("stream: OK and more", "CLAMD_PROTOCOL"),
        ("PONG", "CLAMD_PROTOCOL"),
        ("", "CLAMD_PROTOCOL"),
        ("stream:  FOUND", "CLAMD_PROTOCOL"),
    ],
)
def test_anything_but_a_verdict_is_retried_never_clean(reply: str, code: str) -> None:
    with pytest.raises(ScannerUnavailable) as raised:
        parse_reply(reply)
    assert raised.value.code == code


def test_detection_names_are_reduced_to_safe_characters() -> None:
    hostile = "Evil<script>alert(1)</script>" + chr(0x1B) + "[31m" + chr(0x202E) + "x" * 300
    cleaned = clean_signature(hostile)
    assert len(cleaned) == 120
    assert set(cleaned) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._:/+-")
    assert cleaned.startswith("Evil_script_alert_1__/script_")
    assert clean_signature("") == "UNKNOWN"


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (replying(b"stream: OK"), "CLAMD_PROTOCOL"),  # no terminating NUL before the connection closed
        (lambda command, streamed: None, "CLAMD_UNAVAILABLE"),  # closed without a word
        (replying(b"stream: everything is fine\0"), "CLAMD_PROTOCOL"),
        (replying(b"x" * 5000 + b"\0"), "CLAMD_PROTOCOL"),  # longer than any reply
    ],
)
async def test_a_broken_reply_makes_the_scan_unavailable(serve: Serve, answer: Answer, code: str) -> None:
    client = await serve(FakeClamd(answer))
    with pytest.raises(ScannerUnavailable) as raised:
        await client.scan(io.BytesIO(b"x" * 10), max_bytes=10)
    assert raised.value.code == code


async def test_a_clamd_that_never_answers_times_out(serve: Serve) -> None:
    client = await serve(FakeClamd(replying(b"stream: OK\0"), stall=True), limit_s=0.5)
    with pytest.raises(ScannerUnavailable) as raised:
        await client.scan(io.BytesIO(b"x" * 10), max_bytes=10)
    assert raised.value.code == "CLAMD_TIMEOUT"


async def test_no_clamd_at_all_is_unavailable() -> None:
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    client = ClamdClient("127.0.0.1", port, timeout=1.0)
    for call in (client.scan(io.BytesIO(b"x"), max_bytes=1), client.version()):
        with pytest.raises(ScannerUnavailable) as raised:
            await call
        assert raised.value.code == "CLAMD_UNAVAILABLE"

"""Redaction is mandatory for every log record (structlog and stdlib)."""

from __future__ import annotations

import json
import logging
from urllib.parse import parse_qs, urlsplit

import pytest
from app.core.logging import REDACTED, configure_logging, get_logger, redact, redact_text
from app.infrastructure.storage import s3_client

JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXZhbHVl"
ANTHROPIC_KEY = "sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"


@pytest.mark.parametrize(
    "text",
    [
        f"token={JWT}",
        f"Authorization: Bearer {ANTHROPIC_KEY}",
        f"calling model with {ANTHROPIC_KEY}",
        "postgresql://kbt_app:SuperSecretPassword1@db:5432/kbt",
        "ghp_0123456789abcdefghijABCDEFGHIJ012345",
        "AKIAABCDEFGHIJKLMNOP",
    ],
)
def test_token_like_values_are_redacted(text: str) -> None:
    redacted = redact_text(text)
    for secret in (JWT, ANTHROPIC_KEY, "SuperSecretPassword1", "ghp_0123456789", "AKIAABCDEFGHIJKLMNOP"):
        assert secret not in redacted


@pytest.mark.parametrize(
    ("text", "secret", "kept"),
    [
        ("host=db port=5432 user=kbt_app password=Hunter2xyz dbname=kbt", "Hunter2xyz", "dbname=kbt"),
        ("GET /cb?code=abc&access_token=Opaque123&state=s", "Opaque123", "state=s"),
        ('{"client_secret": "Sup3rS3cret"}', "Sup3rS3cret", "client_secret"),
        ("api_key: k-0123456789, retrying", "k-0123456789", "retrying"),
        ("PWD=letmein;Server=x", "letmein", "Server=x"),
    ],
)
def test_sensitive_key_value_pairs_in_text_are_redacted(text: str, secret: str, kept: str) -> None:
    redacted = redact_text(text)
    assert secret not in redacted
    assert REDACTED in redacted
    assert kept in redacted


def test_ordinary_words_are_kept() -> None:
    text = "reason=id_token_missing tokens_used=12 password_policy updated"
    assert redact_text(text) == text


def test_sensitive_keys_are_redacted_recursively() -> None:
    value = {
        "user": "owner@kbt.test",
        "headers": {"Authorization": "x", "Cookie": "__Host-session=abc", "accept": "json"},
        "items": [{"client_secret": "s"}, {"password": "p"}, {"code_verifier": "v"}],
    }
    result = redact(value)
    assert result["user"] == "owner@kbt.test"
    assert result["headers"]["Authorization"] == REDACTED
    assert result["headers"]["Cookie"] == REDACTED
    assert result["headers"]["accept"] == "json"
    assert [item[next(iter(item))] for item in result["items"]] == [REDACTED] * 3


def test_rendered_logs_contain_no_secrets(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    get_logger("test").info("oidc_debug", id_token=JWT, note=f"key {ANTHROPIC_KEY}", api_key="raw")
    logging.getLogger("uvicorn.error").warning("stdlib message with Bearer %s", ANTHROPIC_KEY)
    try:
        raise RuntimeError(f"failure while using {ANTHROPIC_KEY}")
    except RuntimeError:
        get_logger("test").exception("boom")
    output = capsys.readouterr()
    rendered = output.out + output.err
    assert JWT not in rendered
    assert ANTHROPIC_KEY not in rendered
    assert '"raw"' not in rendered
    lines = [json.loads(line) for line in rendered.splitlines() if line.startswith("{")]
    assert {line["event"] for line in lines} >= {"oidc_debug", "boom"}


def test_records_seen_by_other_handlers_are_already_redacted(caplog: pytest.LogCaptureFixture) -> None:
    configure_logging("INFO", json=True)  # replaces root handlers: re-attach pytest's capture handler
    logging.getLogger().addHandler(caplog.handler)
    with caplog.at_level(logging.INFO):
        get_logger("test").info("handoff", id_token=JWT, note=f"key {ANTHROPIC_KEY}")
    raw = " ".join(str(record.msg) for record in caplog.records)
    assert "handoff" in raw
    assert JWT not in raw
    assert ANTHROPIC_KEY not in raw


def test_client_libraries_stay_quiet_at_debug(capsys: pytest.CaptureFixture[str]) -> None:
    """botocore logs the signature of every request it signs at DEBUG, presigned URLs included; a DEBUG
    deployment must not write storage signatures (5-minute credentials) into its logs."""
    configure_logging("DEBUG", json=True)
    get_logger("test").debug("debug_is_on")
    client = s3_client(
        "http://localhost:3000",
        access_key="logging-test-access",
        secret="logging-test-secret",
        region="us-east-1",
    )
    url = client.generate_presigned_url(
        "get_object", Params={"Bucket": "kbt-media", "Key": "unit/asset/original.mp4"}, ExpiresIn=300
    )
    signature = parse_qs(urlsplit(url).query)["X-Amz-Signature"][0]
    output = capsys.readouterr()
    rendered = output.out + output.err
    assert "debug_is_on" in rendered  # the application's own DEBUG lines still come through
    assert signature not in rendered
    for name in ("boto3", "botocore", "s3transfer", "urllib3", "httpx", "httpcore", "anthropic"):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING, name

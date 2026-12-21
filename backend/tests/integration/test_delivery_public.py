"""Redeeming a delivery link (docs/phase-2/DESIGN.md section 5.4; docs/phase-2/IMPLEMENTATION_PLAN.md
Task 15): the public route the page ``/d/<id>`` calls, with the secret from the link's fragment in the body.
The link, the version the project has approved and the rights of every input are checked again at that
moment; each redeem takes one download and returns a 5-minute signed URL that saves the file. Every refusal is
the same 404. Refusals of an existing link are audited with their reason; one that names no link is only
logged, so anonymous parties cannot flood the audit chain. Limits per address and per link fail closed without
Redis, and ten wrong secrets lock a link for good."""

from __future__ import annotations

import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote, urlsplit

import asyncpg
import httpx
import pytest
from app.core.errors import DeliveryUnavailable
from app.core.logging import configure_logging
from app.infrastructure.storage import content_disposition

from tests.conftest import APP_ORIGIN, Harness, HarnessFactory, SeedUser, TestDatabase
from tests.support.assets import all_audit_text, error_of, field_errors, signed_query
from tests.support.creative import PROJECTS, Member, member, released_together
from tests.support.delivery import (
    approve,
    approved_project,
    deliveries,
    link_events,
    link_row,
    new_link,
    redeem,
    redeem_path,
    render_version,
)
from tests.support.media import Factory

REDEEMED = "delivery.link.redeemed"
DENIED = "delivery.link.redeem_denied"
LOCKED = "delivery.link.locked"
FILENAME = "Video profil kedai v1.mp4"  # tests.support.creative.create_project's title, version 1


# These tests run in KOPI_RETAIL, a unit without client projects: since Phase 4 a studio project of the
# Client Services unit delivers only through a paid client video (tests/integration/test_client_gates.py).
@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "KOPI_RETAIL")


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


def _unavailable(response: httpx.Response) -> None:
    """The one answer to every refused redeem: it does not say whether the link exists, or why."""
    assert response.status_code == 404, response.text
    body = response.json()
    assert set(body) == {"code", "message", "request_id"}
    assert (body["code"], body["message"]) == (DeliveryUnavailable.code, DeliveryUnavailable.message)


def _wrong(secret: str) -> str:
    return secret[:-1] + ("B" if secret[-1] == "A" else "A")


async def _denials(admin_db: asyncpg.Connection, link_id: uuid.UUID | str) -> list[str | None]:
    """The reasons of the link's refused redeems, oldest first."""
    return [event[4] for event in await link_events(admin_db, link_id, DENIED)]


async def _downloads(admin_db: asyncpg.Connection) -> list[tuple[uuid.UUID, str | None]]:
    rows = await admin_db.fetch(
        "SELECT link_id, client_network::text AS network FROM app.delivery_downloads ORDER BY downloaded_at"
    )
    return [(row["link_id"], row["network"]) for row in rows]


# ---------------------------------------------------------------------- a redeem
async def test_a_redeem_hands_out_the_approved_version_as_a_download(
    harness: Harness,
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO", json=True)
    project, _, version, _ = await approved_project(make_context, creative, owner, admin_db)
    link, secret = await new_link(owner.client, project["id"], max_downloads=2)
    client = harness.client(client_ip="203.0.113.77")  # anyone holding the link: no session

    response = await redeem(client, link["id"], secret)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"url", "filename", "expires_at", "expires_in_seconds"}
    assert (body["filename"], body["expires_in_seconds"]) == (FILENAME, 300)
    remaining = datetime.fromisoformat(body["expires_at"]) - datetime.now(UTC)
    assert timedelta(minutes=4) < remaining <= timedelta(minutes=5)
    stored = await admin_db.fetchval("SELECT storage_key FROM app.asset_versions WHERE id = $1", version)
    parts = urlsplit(body["url"])
    assert f"{parts.scheme}://{parts.netloc}" == APP_ORIGIN
    assert unquote(parts.path).endswith(f"/{stored}")
    query = signed_query(body["url"])
    assert query["X-Amz-Expires"] == "300"
    assert query["response-content-type"] == "video/mp4"
    assert query["response-content-disposition"] == content_disposition("attachment", FILENAME)
    # One download taken and recorded with the client's network only (/24).
    row = await link_row(admin_db, link["id"])
    assert (row["download_count"], row["failed_attempts"], row["version"]) == (1, 0, 2)
    assert row["last_redeemed_at"] is not None
    assert await _downloads(admin_db) == [(uuid.UUID(link["id"]), "203.0.113.0/24")]
    assert await link_events(admin_db, link["id"], REDEEMED) == [
        (
            REDEEMED,
            "SUCCESS",
            "ANONYMOUS",
            None,
            None,
            {
                "project_id": project["id"],
                "version_id": str(version),
                "download_count": 1,
                "max_downloads": 2,
            },
        )
    ]
    # Neither the secret nor the signed URL is written anywhere.
    audit = await all_audit_text(admin_db)
    logs = capsys.readouterr()
    for written in (audit, logs.out + logs.err):
        assert secret not in written
        assert query["X-Amz-Signature"] not in written

    # The last download, from an IPv6 address (/48 kept); then the link is used up.
    again = await redeem(harness.client(client_ip="2001:db8:1234:5678::1"), link["id"], secret)
    assert again.status_code == 200, again.text
    assert [network for _, network in await _downloads(admin_db)] == ["203.0.113.0/24", "2001:db8:1234::/48"]
    _unavailable(await redeem(client, link["id"], secret))
    assert (await link_row(admin_db, link["id"]))["download_count"] == 2
    assert await _denials(admin_db, link["id"]) == ["used_up"]


async def _expire(admin_db: asyncpg.Connection, link_id: str) -> None:
    await admin_db.execute(
        "UPDATE app.delivery_links SET created_at = now() - interval '3 days', "
        "expires_at = now() - interval '1 second' WHERE id = $1",
        uuid.UUID(link_id),
    )


@pytest.mark.parametrize(
    "cause",
    [
        "wrong_secret",
        "expired",
        "used_up",
        "revoked",
        "locked",
        "rights_not_confirmed",
        "not_ready",
    ],
)
async def test_every_refusal_is_the_same_answer(
    harness: Harness,
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    cause: str,
) -> None:
    project, _, version, clip = await approved_project(make_context, creative, owner, admin_db)
    link, secret = await new_link(owner.client, project["id"])
    link_id: str = link["id"]
    if cause == "wrong_secret":
        secret = _wrong(secret)
    elif cause == "expired":
        await _expire(admin_db, link_id)
    elif cause == "used_up":
        await admin_db.execute(
            "UPDATE app.delivery_links SET download_count = max_downloads WHERE id = $1", uuid.UUID(link_id)
        )
    elif cause == "revoked":
        assert (await owner.client.delete(f"{deliveries(project['id'])}/{link_id}")).status_code == 200
    elif cause == "locked":
        await admin_db.execute(
            "UPDATE app.delivery_links SET failed_attempts = 10, locked_at = now() WHERE id = $1",
            uuid.UUID(link_id),
        )
    elif cause == "rights_not_confirmed":  # revoked after the link was made
        revoked = await owner.client.post(
            f"/api/v1/assets/{clip.id}/rights",
            json={"decision": "REVOKE", "note": "Lisensi klien berakhir", "expected_version": 1},
        )
        assert revoked.status_code == 200, revoked.text
    elif cause == "not_ready":  # the delivered file was held back after the link was made
        await admin_db.execute(
            "UPDATE app.asset_versions SET scan_status = 'QUARANTINED', reason_code = 'TEST_HOLD' "
            "WHERE id = $1",
            version,
        )
    before = await link_row(admin_db, link["id"])

    _unavailable(await redeem(harness.client(client_ip="198.51.100.9"), link_id, secret))

    assert await _denials(admin_db, link_id) == [cause]
    denial = (await link_events(admin_db, link_id, DENIED))[0]
    assert denial[1:4] == ("DENIED", "ANONYMOUS", None)
    unit = await admin_db.fetchval(
        "SELECT business_unit_id FROM app.audit_logs WHERE action = $1 AND resource_id = $2", DENIED, link_id
    )
    assert unit == creative.unit
    after = await link_row(admin_db, link["id"])
    expected_failures = before["failed_attempts"] + (1 if cause == "wrong_secret" else 0)
    assert (after["download_count"], after["failed_attempts"]) == (
        before["download_count"],
        expected_failures,
    )
    assert await _downloads(admin_db) == []
    assert await link_events(admin_db, link["id"], REDEEMED) == []


async def test_a_redeem_naming_no_link_is_refused_and_only_logged(
    harness: Harness, admin_db: asyncpg.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    """Anonymous noise that names no link is only logged, like a forged login callback
    (docs/phase-0/DESIGN.md section 8): an audit entry each would let anyone flood the audit chain, whose
    writes are serialized. The answer is the same 404 as every other refusal."""
    configure_logging("INFO", json=True)
    link_id = uuid.uuid4()

    _unavailable(await redeem(harness.client(client_ip="198.51.100.9"), link_id, secrets.token_urlsafe(32)))

    assert (
        await admin_db.fetchval("SELECT count(*) FROM app.audit_logs WHERE resource_id = $1", str(link_id))
        == 0
    )
    captured = capsys.readouterr()
    logged = [
        json.loads(line)
        for line in (captured.out + captured.err).splitlines()
        if line.startswith("{") and "delivery_redeem_refused" in line
    ]
    assert [(entry["reason"], entry["link_id"]) for entry in logged] == [("unknown_link", str(link_id))]


async def test_a_link_delivers_the_approved_version_until_another_is_approved(
    harness: Harness, creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, storyboard, _, _ = await approved_project(make_context, creative, owner, admin_db)
    link, secret = await new_link(owner.client, project["id"])
    client = harness.client(client_ip="198.51.100.7")
    reopened = await owner.client.post(
        f"{PROJECTS}/{project['id']}/reopen", json={"reason": "Klien minta revisi"}
    )
    assert reopened.status_code == 200, reopened.text

    # Reopened, the project still names the version it approved, and its links still deliver it.
    assert (await redeem(client, link["id"], secret)).status_code == 200
    second = await render_version(make_context, creative, project["id"], storyboard["id"])
    await approve(owner, project["id"], second)
    _unavailable(await redeem(client, link["id"], secret))  # the approval revoked it (SUPERSEDED)
    # A link to another version than the approved one is refused even if it was left unrevoked.
    await admin_db.execute(
        "UPDATE app.delivery_links SET revoked_at = NULL, revoked_by = NULL, revoke_reason = NULL "
        "WHERE id = $1",
        uuid.UUID(link["id"]),
    )
    _unavailable(await redeem(client, link["id"], secret))

    assert await _denials(admin_db, link["id"]) == ["revoked", "superseded"]
    assert (await link_row(admin_db, link["id"]))["download_count"] == 1


async def test_ten_wrong_secrets_lock_a_link_for_good(
    harness: Harness, creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    link, secret = await new_link(owner.client, project["id"])
    client = harness.client(client_ip="198.51.100.20")

    for attempt in range(1, 10):
        _unavailable(await redeem(client, link["id"], _wrong(secret)))
        row = await link_row(admin_db, link["id"])
        assert (row["failed_attempts"], row["locked_at"]) == (attempt, None)
    _unavailable(await redeem(client, link["id"], _wrong(secret)))

    row = await link_row(admin_db, link["id"])
    assert row["failed_attempts"] == 10
    assert row["locked_at"] is not None
    assert await link_events(admin_db, link["id"], LOCKED) == [
        (LOCKED, "SUCCESS", "ANONYMOUS", None, None, {"project_id": project["id"], "failed_attempts": 10})
    ]
    # The right secret no longer opens it, and further attempts change nothing.
    _unavailable(await redeem(client, link["id"], secret))
    _unavailable(await redeem(client, link["id"], _wrong(secret)))
    assert (await link_row(admin_db, link["id"]))["failed_attempts"] == 10
    assert await _denials(admin_db, link["id"]) == ["wrong_secret"] * 10 + ["locked"] * 2
    listed = (await owner.client.get(deliveries(project["id"]))).json()["items"]
    assert [item["state"] for item in listed] == ["LOCKED"]


async def test_the_last_download_is_handed_out_once(
    harness: Harness,
    test_database: TestDatabase,
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    link, secret = await new_link(owner.client, project["id"], max_downloads=1)

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT 1 FROM app.delivery_links WHERE id = $1 FOR UPDATE",
        [uuid.UUID(link["id"])],
        [
            redeem(harness.client(client_ip="198.51.100.70"), link["id"], secret),
            redeem(harness.client(client_ip="198.51.100.71"), link["id"], secret),
        ],
    )

    assert sorted(response.status_code for response in responses) == [200, 404]
    assert (await link_row(admin_db, link["id"]))["download_count"] == 1
    assert len(await _downloads(admin_db)) == 1
    assert await _denials(admin_db, link["id"]) == ["used_up"]


@pytest.mark.parametrize("approval_first", [False, True])
async def test_an_approval_and_a_redeem_at_once_settle_in_either_order(
    harness: Harness,
    test_database: TestDatabase,
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    approval_first: bool,
) -> None:
    """Approving a newer version revokes the links to the older one while a client redeems one of them. The
    approval locks the project and then the links; a redeem locks only its link and reads the project, so
    neither waits for the other in a cycle. Whichever reaches the link first decides: the redeem hands out
    the older file and the approval then revokes the link, or the approval revokes it and the redeem is
    refused. Never a deadlock, never a download after the revocation."""
    project, storyboard, _, _ = await approved_project(make_context, creative, owner, admin_db)
    link, secret = await new_link(owner.client, project["id"])
    reopened = await owner.client.post(
        f"{PROJECTS}/{project['id']}/reopen", json={"reason": "Klien minta revisi"}
    )
    assert reopened.status_code == 200, reopened.text
    second = await render_version(make_context, creative, project["id"], storyboard["id"])
    approval = owner.client.post(
        f"{PROJECTS}/{project['id']}/versions/{second}/decisions", json={"decision": "APPROVE"}
    )
    redeeming = redeem(harness.client(client_ip="198.51.100.72"), link["id"], secret)

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT 1 FROM app.delivery_links WHERE id = $1 FOR UPDATE",
        [uuid.UUID(link["id"])],
        [approval, redeeming] if approval_first else [redeeming, approval],
    )

    approved, redeemed = responses if approval_first else responses[::-1]
    assert approved.status_code == 201, approved.text
    assert approved.json()["superseded_links"] == 1
    row = await link_row(admin_db, link["id"])
    assert row["revoke_reason"] == "SUPERSEDED"
    if approval_first:
        _unavailable(redeemed)
        assert row["download_count"] == 0
        assert await _downloads(admin_db) == []
        assert await _denials(admin_db, link["id"]) == ["revoked"]
    else:
        assert redeemed.status_code == 200, redeemed.text
        assert row["download_count"] == 1
        assert len(await _downloads(admin_db)) == 1
        assert await _denials(admin_db, link["id"]) == []


# ---------------------------------------------------------------------- limits
async def test_each_address_has_a_redeem_limit(
    harness: Harness,
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    """30 redeems per address and 10 minutes (the default), whichever links they name."""
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    link, secret = await new_link(owner.client, project["id"])
    client = harness.client(client_ip="198.51.100.40")
    _unavailable(await redeem(client, link["id"], _wrong(secret)))
    for _ in range(29):
        _unavailable(await redeem(client, uuid.uuid4(), secret))

    refused = await redeem(client, link["id"], secret)  # the 31st

    assert error_of(refused) == (429, "RATE_LIMITED")
    assert 0 < int(refused.headers["Retry-After"]) <= 601
    assert (await link_row(admin_db, link["id"]))["download_count"] == 0
    assert await _denials(admin_db, link["id"]) == ["wrong_secret"]  # a limited request is not a denial
    assert (await redeem(harness.client(client_ip="198.51.100.41"), link["id"], secret)).status_code == 200


async def test_each_link_has_a_redeem_limit_whatever_the_address(
    make_harness: HarnessFactory,
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    link, secret = await new_link(owner.client, project["id"])
    other, other_secret = await new_link(owner.client, project["id"])
    strict = await make_harness(delivery_redeem_rate_limit_per_link=2)
    for host in (50, 51):
        _unavailable(await redeem(strict.client(client_ip=f"198.51.100.{host}"), link["id"], _wrong(secret)))

    refused = await redeem(strict.client(client_ip="198.51.100.52"), link["id"], secret)

    assert error_of(refused) == (429, "RATE_LIMITED")
    assert (await link_row(admin_db, link["id"]))["download_count"] == 0
    assert (
        await redeem(strict.client(client_ip="198.51.100.52"), other["id"], other_secret)
    ).status_code == 200


async def test_redeem_fails_closed_without_the_rate_limiter(
    make_harness: HarnessFactory,
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    link, secret = await new_link(owner.client, project["id"])
    broken = await make_harness(redis_url="redis://127.0.0.1:1/0")

    response = await redeem(broken.client(client_ip="198.51.100.30"), link["id"], secret)

    assert error_of(response) == (503, "SERVICE_UNAVAILABLE")
    row = await link_row(admin_db, link["id"])
    assert (row["download_count"], row["failed_attempts"]) == (0, 0)
    assert await link_events(admin_db, link["id"], REDEEMED, DENIED) == []


# ---------------------------------------------------------------------- the request itself
@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": None},  # no Origin or Referer at all
    ],
)
async def test_redeem_is_same_origin_only(
    harness: Harness,
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    headers: dict[str, str | None],
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    link, secret = await new_link(owner.client, project["id"])
    client = harness.client(client_ip="198.51.100.80")
    for name, value in headers.items():
        if value is None:
            client.headers.pop(name)
        else:
            client.headers[name] = value

    assert error_of(await redeem(client, link["id"], secret)) == (403, "CSRF_FAILED")
    assert (await link_row(admin_db, link["id"]))["download_count"] == 0
    assert await link_events(admin_db, link["id"], REDEEMED, DENIED) == []


async def test_a_signed_in_browser_needs_its_csrf_token(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    """A session cookie sent along makes the request a signed-in one, which needs the CSRF token: the public
    page sends no credentials."""
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    link, secret = await new_link(owner.client, project["id"])
    token = owner.client.headers.pop("X-CSRF-Token")
    try:
        assert error_of(await redeem(owner.client, link["id"], secret)) == (403, "CSRF_FAILED")
    finally:
        owner.client.headers["X-CSRF-Token"] = token
    assert (await link_row(admin_db, link["id"]))["download_count"] == 0


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({}, [("secret", "missing")]),
        ({"secret": ""}, [("secret", "string_too_short")]),
        ({"secret": "x" * 129}, [("secret", "string_too_long")]),
        ({"secret": 123}, [("secret", "string_type")]),
        ({"secret": "abc", "link_id": "x"}, [("link_id", "extra_forbidden")]),
    ],
)
async def test_a_malformed_redeem_is_refused_alike_for_every_link(
    harness: Harness, body: dict[str, Any], expected: list[tuple[str, str]]
) -> None:
    response = await harness.client(client_ip="198.51.100.90").post(redeem_path(uuid.uuid4()), json=body)
    assert field_errors(response) == expected


async def test_a_link_id_that_is_not_a_uuid_is_refused(harness: Harness) -> None:
    response = await harness.client(client_ip="198.51.100.91").post(
        "/api/v1/deliveries/not-a-link/redeem", json={"secret": "abc"}
    )
    assert field_errors(response) == [("link_id", "uuid_parsing")]

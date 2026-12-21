"""Helpers for the Client Video Services tests (docs/phase-4/DESIGN.md)."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import httpx

from tests.conftest import Harness, login
from tests.support.creative import Member

CLIENTS = "/api/v1/clients"
RATE_CARDS = "/api/v1/client-rate-cards"
PROFILES = "/api/v1/client-document-profiles"


def client_body(unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "business_unit_id": str(unit),
        "display_name": "PT Kopi Nusantara",
        "contact_name": "Rina",
        "phone": "+62 812-3456-7890",
        "email": "rina@kopinusantara.test",
        "billing_address": "Jl. Melati 1\nBandung",
        "npwp": "01.234.567.8-901.000",
        "note": "Suka warna hangat.",
    }
    body.update(overrides)
    return body


async def create_client(http: httpx.AsyncClient, unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    response = await http.post(CLIENTS, json=client_body(unit, **overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


def package_item(code: str = "VIDEO_30S", **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "kind": "PACKAGE",
        "name": "Video promosi 30 detik",
        "description": "Satu video 16:9, musik berlisensi.",
        "unit_price": "1500000",
        "unit": "PER_PACKAGE",
        "base_duration_s": 30,
        "revision_allowance": 2,
    }
    item.update(overrides)
    return item


def addon_item(code: str = "EXTRA_REVISION", **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "kind": "ADDON",
        "name": "Revisi tambahan",
        "unit_price": "250000",
        "unit": "PER_REVISION",
    }
    item.update(overrides)
    return item


def rate_card_body(unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "business_unit_id": str(unit),
        "items": [
            package_item(),
            addon_item(),
            addon_item("FORMAT_9X16", name="Versi format 9:16", unit="PER_ITEM", creates_video=True),
        ],
    }
    body.update(overrides)
    return body


def card_content(**overrides: Any) -> dict[str, Any]:
    """A rate card's content without its unit: the body of a draft's replacement."""
    body = rate_card_body(uuid.uuid4(), **overrides)
    del body["business_unit_id"]
    return body


async def create_rate_card(http: httpx.AsyncClient, unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    response = await http.post(RATE_CARDS, json=rate_card_body(unit, **overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


def profile_body(unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "business_unit_id": str(unit),
        "business_name": "KOPI BUKA TUTUP Creative",
        "address": "Jl. Braga 10\nBandung 40111",
        "phone": "022-1234567",
        "email": "halo@kbt.test",
        "npwp": "012345678901000",
        "bank_name": "Bank Contoh",
        "bank_account_number": "1234567890",
        "bank_account_holder": "KOPI BUKA TUTUP",
    }
    body.update(overrides)
    return body


async def create_profile(http: httpx.AsyncClient, unit: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    response = await http.post(PROFILES, json=profile_body(unit, **overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


async def stale(harness: Harness, who: Member) -> httpx.AsyncClient:
    """``who`` signed in with MFA 20 minutes ago: past the 15-minute step-up window."""
    http = harness.client()
    await login(harness, http, who.user, auth_age_seconds=20 * 60)
    return http


async def client_events(
    admin_db: asyncpg.Connection, resource_type: str, resource_id: uuid.UUID | str, *actions: str
) -> list[Any]:
    """A client record's audit events with the given actions, oldest first: (action, actor, metadata)."""
    rows = await admin_db.fetch(
        "SELECT action, actor_user_id, safe_metadata FROM app.audit_logs WHERE resource_type = $1 "
        "AND resource_id = $2 AND action = ANY($3::text[]) ORDER BY seq",
        resource_type,
        str(resource_id),
        list(actions),
    )
    return [(row["action"], row["actor_user_id"], row["safe_metadata"]) for row in rows]


async def audit_text(admin_db: asyncpg.Connection) -> str:
    """Every audit row's metadata and reason, as one string: what a reader of the audit log can see."""
    rows = await admin_db.fetch("SELECT action, reason_code, safe_metadata::text AS meta FROM app.audit_logs")
    return "\n".join(f"{row['action']} {row['reason_code']} {row['meta']}" for row in rows)


# ---------------------------------------------------------------------- quotes (Task 5)
QUOTES = "/api/v1/client-quotes"


async def activate_setting(http: httpx.AsyncClient, path: str, record: dict[str, Any]) -> dict[str, Any]:
    response = await http.post(
        f"{path}/{record['id']}/activate", json={"expected_version": record["version"]}
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


async def ready_unit(owner: Member, *, profile: bool = True, **card: Any) -> dict[str, Any]:
    """The Owner publishes and activates a rate card (and a document profile): what quoting needs."""
    rate_card = await activate_setting(
        owner.client, RATE_CARDS, await create_rate_card(owner.client, owner.unit, **card)
    )
    if profile:
        await activate_setting(owner.client, PROFILES, await create_profile(owner.client, owner.unit))
    return rate_card


def quote_content(**overrides: Any) -> dict[str, Any]:
    """Two 30-second videos and one 9:16 version: 3,250,000 before a 10 % discount."""
    body: dict[str, Any] = {
        "title": "Video promosi kedai",
        "scope": "Dua video 16:9 dan satu versi 9:16.",
        "exclusions": "Sewa lokasi.",
        "client_note": "Terima kasih.",
        "discount_percent": 10,
        "delivery_due": "2099-01-31",
        "lines": [
            {"item_code": "VIDEO_30S", "quantity": 2},
            {"item_code": "FORMAT_9X16", "quantity": 1},
        ],
    }
    body.update(overrides)
    return body


async def create_quote(
    http: httpx.AsyncClient,
    *,
    client_id: str | None = None,
    project_id: str | None = None,
    key: str | None = None,
    **content: Any,
) -> dict[str, Any]:
    response = await post_quote(http, client_id=client_id, project_id=project_id, key=key, **content)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def post_quote(
    http: httpx.AsyncClient,
    *,
    client_id: str | None = None,
    project_id: str | None = None,
    key: str | None = None,
    **content: Any,
) -> httpx.Response:
    body: dict[str, Any] = {
        "kind": "BASE" if project_id is None else "ADDITIONAL",
        **quote_content(**content),
    }
    if client_id is not None:
        body["client_id"] = client_id
    if project_id is not None:
        body["client_project_id"] = project_id
    return await http.post(QUOTES, json=body, headers={"Idempotency-Key": key or f"quote-{uuid.uuid4()}"})


async def quote_action(
    http: httpx.AsyncClient, quote: dict[str, Any], action: str, **body: Any
) -> httpx.Response:
    headers = {}
    if action == "accept":
        headers["Idempotency-Key"] = body.pop("key", None) or f"accept-{uuid.uuid4()}"
    return await http.post(f"{QUOTES}/{quote['id']}/{action}", json=body, headers=headers)


async def submit_quote(http: httpx.AsyncClient, quote: dict[str, Any]) -> dict[str, Any]:
    response = await quote_action(http, quote, "submit", expected_version=quote["version"])
    assert response.status_code == 200, response.text
    return dict(response.json())


async def approve_quote(http: httpx.AsyncClient, quote: dict[str, Any]) -> dict[str, Any]:
    response = await quote_action(
        http, quote, "approve", payload_hash=quote["current_version"]["payload_hash"]
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


async def send_quote(http: httpx.AsyncClient, quote: dict[str, Any]) -> dict[str, Any]:
    response = await quote_action(
        http, quote, "mark-sent", expected_version=quote["version"], channel="WHATSAPP"
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def acceptance(quote: dict[str, Any], on: str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "version_no": quote["current_version"]["version_no"],
        "accepted_on": on,
        "channel": "WHATSAPP",
        "note": "Disetujui lewat WhatsApp.",
    }
    body.update(overrides)
    return body

"""The gates between client money and studio work (docs/phase-4/DESIGN.md sections 5.5, 5.6, 5.9 and 5.10;
IMPLEMENTATION_PLAN.md Task 8): production waits for the down payment, client revision rounds are counted
against each video's allowance, and the final file (delivery links and full-resolution downloads) waits for
every invoice to be paid. The Owner grants one-time overrides with a step-up."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import (
    CLIENT_PROJECTS,
    accepted_additional,
    accepted_project,
    client_events,
    create_client,
    quote_amounts,
    ready_unit,
    seed_invoice,
    seed_payment,
    stale,
    video_ids,
)
from tests.support.creative import PROJECTS, Member, create_project, finalize, insert_asset, member
from tests.support.delivery import approved_project, create_link, new_link, redeem
from tests.support.media import Factory


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")


@pytest.fixture
async def sales(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "sales", "sales_cs", "CLIENT_SERVICES")


@pytest.fixture
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "CLIENT_SERVICES")


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES")


@pytest.fixture
async def admin(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "admin", "administrator", "CLIENT_SERVICES")


@pytest.fixture
async def retail_creative(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> Member:
    return await member(
        harness, seed_user, business_units, "kreatif-kopi", "creative_operator", "KOPI_RETAIL"
    )


@pytest.fixture
async def client(owner: Member, sales: Member) -> dict[str, Any]:
    await ready_unit(owner)
    return await create_client(sales.client, sales.unit)


# ---------------------------------------------------------------------- helpers
def video_path(project: dict[str, Any], video_id: uuid.UUID) -> str:
    return f"{CLIENT_PROJECTS}/{project['id']}/videos/{video_id}"


async def start_production(who: Member, project: dict[str, Any], video_id: uuid.UUID) -> httpx.Response:
    return await who.client.post(f"{video_path(project, video_id)}/studio-project")


async def link_existing(
    who: Member, project: dict[str, Any], video_id: uuid.UUID, studio_id: str | uuid.UUID
) -> httpx.Response:
    return await who.client.post(
        f"{video_path(project, video_id)}/link-studio-project", json={"creative_project_id": str(studio_id)}
    )


async def grant(
    who: Member | httpx.AsyncClient,
    project: dict[str, Any],
    video_id: uuid.UUID,
    kind: str,
    *,
    key: str | None = None,
    reason: str = "Klien lama, pembayaran menyusul",
) -> httpx.Response:
    http = who.client if isinstance(who, Member) else who
    return await http.post(
        f"{CLIENT_PROJECTS}/{project['id']}/overrides",
        json={"kind": kind, "video_id": str(video_id), "reason": reason},
        headers={"Idempotency-Key": key or f"override-{uuid.uuid4()}"},
    )


async def pay(
    admin_db: asyncpg.Connection, quote: dict[str, Any], finance: Member, sales: Member, *kinds: str
) -> dict[str, uuid.UUID]:
    """Issue and pay the quote's invoices of ``kinds`` (DP, FINAL): {kind: payment id}."""
    amounts = await quote_amounts(admin_db, quote["id"])
    payments = {}
    for kind in kinds:
        amount = amounts["dp" if kind == "DP" else "final"]
        invoice = await seed_invoice(
            admin_db, quote["id"], kind=kind, amount=amount, issued_by=finance.user.id
        )
        payments[kind] = await seed_payment(
            admin_db, invoice, cash=amount, recorded_by=sales.user.id, verified_by=finance.user.id
        )
    return payments


async def studio_of(admin_db: asyncpg.Connection, video_id: uuid.UUID) -> uuid.UUID | None:
    value = await admin_db.fetchval(
        "SELECT creative_project_id FROM app.client_project_videos WHERE id = $1", video_id
    )
    return value if isinstance(value, uuid.UUID) else None


async def to_review(admin_db: asyncpg.Connection, owner: Member, studio_id: uuid.UUID) -> uuid.UUID:
    """A new latest version of the studio project's output, waiting for a review decision."""
    stored = await insert_asset(admin_db, owner.unit, owner.user.id)
    await admin_db.execute(
        "UPDATE app.creative_projects SET output_asset_id = $2, status = 'REVIEW' WHERE id = $1",
        studio_id,
        stored.id,
    )
    return stored.version_id


async def request_changes(
    owner: Member, studio_id: uuid.UUID, version_id: uuid.UUID, **fields: Any
) -> httpx.Response:
    return await owner.client.post(
        f"{PROJECTS}/{studio_id}/versions/{version_id}/decisions",
        json={"decision": "REQUEST_CHANGES", **fields},
    )


async def gate_denials(admin_db: asyncpg.Connection, who: Member) -> list[tuple[Any, ...]]:
    """The user's refused gates, oldest first: (code, gate, purpose, resource type, resource id, video id).
    They are written in their own transaction: the refused request rolls back (DESIGN section 13)."""
    rows = await admin_db.fetch(
        "SELECT reason_code, resource_type, resource_id, safe_metadata FROM app.audit_logs "
        "WHERE action = 'client.gate.denied' AND outcome = 'DENIED' AND actor_user_id = $1 ORDER BY seq",
        who.user.id,
    )
    return [
        (
            row["reason_code"],
            row["safe_metadata"]["gate"],
            row["safe_metadata"]["purpose"],
            row["resource_type"],
            row["resource_id"],
            row["safe_metadata"]["video_id"],
        )
        for row in rows
    ]


async def usage(who: Member, project: dict[str, Any], video_id: uuid.UUID) -> dict[str, int]:
    detail = (await who.client.get(f"{CLIENT_PROJECTS}/{project['id']}")).json()
    return next(dict(video["revisions"]) for video in detail["videos"] if video["id"] == str(video_id))


async def round_labels(admin_db: asyncpg.Connection, studio_id: uuid.UUID) -> list[Any]:
    rows = await admin_db.fetch(
        "SELECT client_requested FROM app.review_decisions WHERE project_id = $1 ORDER BY created_at",
        studio_id,
    )
    return [row["client_requested"] for row in rows]


async def linked_and_reviewing(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> tuple[dict[str, Any], dict[str, Any], uuid.UUID, uuid.UUID]:
    """A client project whose DP is paid and whose first video is in production: (quote, project, video,
    studio project)."""
    quote, project = await accepted_project(harness, sales, owner, client)
    await pay(admin_db, quote, finance, sales, "DP")
    video = (await video_ids(admin_db, project["id"]))[0]
    assert (await start_production(creative, project, video)).status_code == 201
    studio = await studio_of(admin_db, video)
    assert studio is not None
    return quote, project, video, studio


# ---------------------------------------------------------------------- production gate
async def test_production_waits_for_the_verified_down_payment(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    video = (await video_ids(admin_db, project["id"]))[0]
    assert error_of(await start_production(creative, project, video)) == (409, "DP_NOT_PAID")
    assert await gate_denials(admin_db, creative) == [
        ("DP_NOT_PAID", "PRODUCTION", None, "client_project", project["id"], str(video))
    ]

    denied = await start_production(sales, project, video)  # Sales/CS hold no creative.edit
    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, sales.user.id) == (
        "permission_denied",
        "client.video.start_production",
        "creative.edit",
    )

    await pay(admin_db, quote, finance, sales, "DP")
    started = await start_production(creative, project, video)
    assert started.status_code == 201, started.text
    linked = next(item for item in started.json()["videos"] if item["id"] == str(video))
    assert (linked["stage"], linked["studio_project"]["status"]) == ("PRODUKSI", "DRAFT")
    studio = await admin_db.fetchrow(
        "SELECT p.title, p.business_unit_id, b.status AS brief_status FROM app.creative_projects p "
        "JOIN app.creative_briefs b ON b.project_id = p.id WHERE p.id = $1",
        uuid.UUID(linked["studio_project"]["id"]),
    )
    assert studio is not None
    assert (studio["title"], studio["business_unit_id"], studio["brief_status"]) == (
        linked["title"],
        creative.unit,
        "DRAFT",
    )
    assert error_of(await start_production(creative, project, video)) == (409, "ALREADY_LINKED")
    events = await client_events(admin_db, "client_project", project["id"], "client.video.studio_linked")
    assert [(event[0], event[2]["video_id"], event[2]["created"]) for event in events] == [
        ("client.video.studio_linked", str(video), True)
    ]


async def test_no_down_payment_lets_production_start(
    harness: Harness, sales: Member, owner: Member, creative: Member, client: dict[str, Any], admin_db: Any
) -> None:
    _, project = await accepted_project(harness, sales, owner, client, dp_percent=0)
    video = (await video_ids(admin_db, project["id"]))[0]
    assert (await start_production(creative, project, video)).status_code == 201


async def test_an_existing_studio_project_of_the_unit_is_linked_once(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    retail_creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    first, second, third = await video_ids(admin_db, project["id"])
    studio = await create_project(creative.client, creative.unit, "Sudah jalan")
    assert error_of(await link_existing(creative, project, first, studio["id"])) == (409, "DP_NOT_PAID")
    await pay(admin_db, quote, finance, sales, "DP")

    linked = await link_existing(creative, project, first, studio["id"])
    assert linked.status_code == 200, linked.text
    assert await studio_of(admin_db, first) == uuid.UUID(studio["id"])
    assert error_of(await link_existing(creative, project, second, studio["id"])) == (409, "ALREADY_LINKED")
    elsewhere = await create_project(retail_creative.client, retail_creative.unit, "Video kopi")
    assert error_of(await link_existing(creative, project, second, elsewhere["id"])) == (404, "NOT_FOUND")
    assert error_of(await link_existing(creative, project, third, uuid.uuid4())) == (404, "NOT_FOUND")


async def test_an_owner_override_starts_one_video_before_the_down_payment(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    first, second, _ = await video_ids(admin_db, project["id"])

    assert error_of(await grant(sales, project, first, "START_PRODUCTION_BEFORE_DP")) == (
        403,
        "PERMISSION_DENIED",
    )
    late = await grant(await stale(harness, owner), project, first, "START_PRODUCTION_BEFORE_DP")
    assert error_of(late) == (401, "STEP_UP_REQUIRED")
    refused = await grant(owner, project, first, "START_PRODUCTION_BEFORE_DP", reason="")
    assert field_errors(refused) == [("reason", "too_short")]

    granted = await grant(owner, project, first, "START_PRODUCTION_BEFORE_DP", key="override-dp-0001")
    assert granted.status_code == 201, granted.text
    again = await grant(owner, project, first, "START_PRODUCTION_BEFORE_DP", key="override-dp-0001")
    assert again.json()["id"] == granted.json()["id"]  # the same request replayed
    reused = await grant(owner, project, second, "START_PRODUCTION_BEFORE_DP", key="override-dp-0001")
    assert error_of(reused) == (409, "IDEMPOTENCY_KEY_REUSED")

    assert (await start_production(creative, project, first)).status_code == 201
    assert error_of(await start_production(creative, project, second)) == (409, "DP_NOT_PAID")
    listed = (await sales.client.get(f"{CLIENT_PROJECTS}/{project['id']}/overrides")).json()["items"]
    assert [(item["kind"], item["video_id"], item["consumed_at"] is not None) for item in listed] == [
        ("START_PRODUCTION_BEFORE_DP", str(first), True)
    ]
    events = await client_events(admin_db, "client_project", project["id"], "client.override.granted")
    assert [(event[0], event[2]["kind"]) for event in events] == [
        ("client.override.granted", "START_PRODUCTION_BEFORE_DP")
    ]
    assert "Klien lama" not in str(events)  # the reason stays in the override, not the audit chain


async def test_a_closed_project_starts_nothing(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project = await accepted_project(harness, sales, owner, client, dp_percent=0)
    video = (await video_ids(admin_db, project["id"]))[0]
    await admin_db.execute(
        "UPDATE app.client_projects SET lifecycle = 'CANCELLED', cancelled_by = $2, cancelled_at = now(), "
        "cancel_reason = 'Klien mundur', cancel_step_up_at = now() WHERE id = $1",
        uuid.UUID(project["id"]),
        owner.user.id,
    )
    assert error_of(await start_production(creative, project, video)) == (409, "PROJECT_NOT_OPEN")
    assert error_of(await grant(owner, project, video, "START_PRODUCTION_BEFORE_DP")) == (
        409,
        "PROJECT_NOT_OPEN",
    )


# ---------------------------------------------------------------------- revision gate
async def test_client_rounds_are_counted_against_the_allowance(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project, video, studio = await linked_and_reviewing(
        harness, sales, owner, finance, creative, client, admin_db
    )
    unlabelled = await request_changes(owner, studio, await to_review(admin_db, owner, studio))
    assert field_errors(unlabelled) == [("client_requested", "required")]

    for _ in range(2):
        version = await to_review(admin_db, owner, studio)
        assert (await request_changes(owner, studio, version, client_requested=True)).status_code == 201
    version = await to_review(admin_db, owner, studio)
    over = await request_changes(owner, studio, version, client_requested=True)
    assert error_of(over) == (409, "REVISION_ALLOWANCE_EXCEEDED")
    assert "2 of 2" in over.json()["message"]
    # The missing label is a validation error, not a refused gate: only the allowance refusal is audited.
    assert await gate_denials(admin_db, owner) == [
        ("REVISION_ALLOWANCE_EXCEEDED", "REVISION", None, "client_project", project["id"], str(video))
    ]
    internal = await request_changes(owner, studio, version, client_requested=False)
    assert internal.status_code == 201, internal.text
    assert await usage(sales, project, video) == {"allowance": 2, "used": 2, "internal": 1}

    await accepted_additional(
        harness,
        sales,
        owner,
        project,
        [{"item_code": "EXTRA_REVISION", "quantity": 1, "target_video_id": str(video)}],
    )
    version = await to_review(admin_db, owner, studio)
    assert (await request_changes(owner, studio, version, client_requested=True)).status_code == 201
    assert await usage(sales, project, video) == {"allowance": 3, "used": 3, "internal": 1}
    assert await round_labels(admin_db, studio) == [True, True, False, True]


async def test_an_owner_override_allows_one_round_beyond_the_allowance(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project, video, studio = await linked_and_reviewing(
        harness, sales, owner, finance, creative, client, admin_db
    )
    for _ in range(2):
        version = await to_review(admin_db, owner, studio)
        assert (await request_changes(owner, studio, version, client_requested=True)).status_code == 201
    assert (await grant(owner, project, video, "REVISION_BEYOND_ALLOWANCE")).status_code == 201
    version = await to_review(admin_db, owner, studio)
    assert (await request_changes(owner, studio, version, client_requested=True)).status_code == 201
    version = await to_review(admin_db, owner, studio)
    over = await request_changes(owner, studio, version, client_requested=True)
    assert error_of(over) == (409, "REVISION_ALLOWANCE_EXCEEDED")
    assert await usage(sales, project, video) == {"allowance": 2, "used": 3, "internal": 0}


async def test_reopening_a_linked_project_is_labelled_and_counted(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project, video, studio = await linked_and_reviewing(
        harness, sales, owner, finance, creative, client, admin_db
    )
    await finalize(admin_db, str(studio), await to_review(admin_db, owner, studio))
    path = f"{PROJECTS}/{studio}/reopen"
    unlabelled = await owner.client.post(path, json={"reason": "Klien minta ganti musik"})
    assert field_errors(unlabelled) == [("client_requested", "required")]
    reopened = await owner.client.post(
        path, json={"reason": "Klien minta ganti musik", "client_requested": True}
    )
    assert reopened.status_code == 200, reopened.text
    assert await usage(sales, project, video) == {"allowance": 2, "used": 1, "internal": 0}


async def test_an_unlinked_studio_project_needs_no_label(
    owner: Member, creative: Member, admin_db: asyncpg.Connection
) -> None:
    studio = uuid.UUID((await create_project(creative.client, creative.unit, "Video internal"))["id"])
    plain = await request_changes(owner, studio, await to_review(admin_db, owner, studio))
    assert plain.status_code == 201, plain.text
    labelled = await request_changes(
        owner, studio, await to_review(admin_db, owner, studio), client_requested=True
    )
    assert labelled.status_code == 201, labelled.text
    assert await round_labels(admin_db, studio) == [None, None]  # never counted if linked later


# ---------------------------------------------------------------------- final-file gate
async def linked_approved(
    make_context: Factory,
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> tuple[dict[str, Any], dict[str, Any], uuid.UUID, dict[str, Any], uuid.UUID]:
    """An approved studio project linked to the first video of a project whose DP is paid: (quote, client
    project, video, studio project, approved version)."""
    studio, _, version, _ = await approved_project(make_context, creative, owner, admin_db)
    quote, project = await accepted_project(harness, sales, owner, client)
    await pay(admin_db, quote, finance, sales, "DP")
    video = (await video_ids(admin_db, project["id"]))[0]
    assert (await link_existing(creative, project, video, studio["id"])).status_code == 200
    return quote, project, video, studio, version


async def download(who: Member, studio: dict[str, Any], version: uuid.UUID, purpose: str) -> httpx.Response:
    return await who.client.post(
        f"{PROJECTS}/{studio['id']}/versions/{version}/media-url", json={"purpose": purpose}
    )


async def test_a_delivery_link_waits_until_everything_is_paid(
    make_context: Factory,
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project, video, studio, _ = await linked_approved(
        make_context, harness, sales, owner, finance, creative, client, admin_db
    )
    assert error_of(await create_link(owner.client, studio["id"])) == (409, "PAYMENT_REQUIRED")
    assert await gate_denials(admin_db, owner) == [
        ("PAYMENT_REQUIRED", "FINAL_FILE", "LINK", "client_project", project["id"], str(video))
    ]
    payments = await pay(admin_db, quote, finance, sales, "FINAL")
    link, secret = await new_link(owner.client, studio["id"])
    assert (await redeem(harness.client(), link["id"], secret)).status_code == 200

    await admin_db.execute(
        "UPDATE app.client_payments SET status = 'REVERSED', reversed_by = $2, reversed_at = now(), "
        "reverse_reason = 'Dana ditarik bank', reverse_step_up_at = now() WHERE id = $1",
        payments["FINAL"],
        finance.user.id,
    )
    refused = await redeem(harness.client(), link["id"], secret)
    assert error_of(refused) == (404, "DELIVERY_UNAVAILABLE")
    assert (await owner.client.get(f"{CLIENT_PROJECTS}/{project['id']}")).json()["money"]["all_paid"] is False
    listed = (await owner.client.get(f"{PROJECTS}/{studio['id']}/deliveries")).json()["items"]
    assert [(item["id"], item["state"], item["blocked_reason"]) for item in listed] == [
        (link["id"], "ACTIVE", "PAYMENT_REQUIRED")  # staff see why the client's link no longer works
    ]


async def test_an_owner_override_delivers_one_link_before_payment(
    make_context: Factory,
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project, video, studio, _ = await linked_approved(
        make_context, harness, sales, owner, finance, creative, client, admin_db
    )
    override = (await grant(owner, project, video, "DELIVER_BEFORE_PAYMENT")).json()
    link, secret = await new_link(owner.client, studio["id"])
    assert await admin_db.fetchval(
        "SELECT client_override_id FROM app.delivery_links WHERE id = $1", uuid.UUID(link["id"])
    ) == uuid.UUID(override["id"])
    assert error_of(await create_link(owner.client, studio["id"])) == (409, "PAYMENT_REQUIRED")
    assert (await redeem(harness.client(), link["id"], secret)).status_code == 200


async def test_a_full_resolution_download_waits_for_payment_except_for_the_owner(
    make_context: Factory,
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    admin: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project, video, studio, version = await linked_approved(
        make_context, harness, sales, owner, finance, creative, client, admin_db
    )
    assert (await download(creative, studio, version, "PLAY")).status_code == 200
    assert error_of(await download(creative, studio, version, "DOWNLOAD")) == (409, "PAYMENT_REQUIRED")
    assert error_of(await download(admin, studio, version, "DOWNLOAD")) == (409, "PAYMENT_REQUIRED")
    assert await gate_denials(admin_db, admin) == [
        ("PAYMENT_REQUIRED", "FINAL_FILE", "DOWNLOAD", "client_project", project["id"], str(video))
    ]
    assert (await download(owner, studio, version, "DOWNLOAD")).status_code == 200
    events = await client_events(
        admin_db, "client_project", project["id"], "client.full_resolution.downloaded"
    )
    assert [(event[0], event[1], event[2]["video_id"]) for event in events] == [
        ("client.full_resolution.downloaded", owner.user.id, str(video))
    ]

    assert (await grant(owner, project, video, "DELIVER_BEFORE_PAYMENT")).status_code == 201
    for _ in range(2):  # a download does not use the override up; the link it is meant for does
        assert (await download(creative, studio, version, "DOWNLOAD")).status_code == 200
    output = await admin_db.fetchval(
        "SELECT output_asset_id FROM app.creative_projects WHERE id = $1", uuid.UUID(studio["id"])
    )
    original = await creative.client.post(
        f"/api/v1/assets/{output}/original-url", json={"purpose": "DOWNLOAD"}
    )
    assert error_of(original) == (409, "NOT_AN_UPLOAD")


async def test_studio_projects_outside_a_client_video(
    make_context: Factory,
    owner: Member,
    creative: Member,
    retail_creative: Member,
    admin_db: asyncpg.Connection,
) -> None:
    unlinked, _, unlinked_version, _ = await approved_project(make_context, creative, owner, admin_db)
    assert error_of(await create_link(owner.client, unlinked["id"])) == (409, "CLIENT_PROJECT_REQUIRED")
    # Its full-resolution file is final too (DESIGN section 18 #17-18): only the Owner downloads it, audited.
    assert (await download(creative, unlinked, unlinked_version, "PLAY")).status_code == 200
    refused = await download(creative, unlinked, unlinked_version, "DOWNLOAD")
    assert error_of(refused) == (409, "CLIENT_PROJECT_REQUIRED")
    assert await gate_denials(admin_db, creative) == [
        ("CLIENT_PROJECT_REQUIRED", "FINAL_FILE", "DOWNLOAD", "creative_project", unlinked["id"], None)
    ]
    assert await gate_denials(admin_db, owner) == [
        ("CLIENT_PROJECT_REQUIRED", "FINAL_FILE", "LINK", "creative_project", unlinked["id"], None)
    ]
    assert (await download(owner, unlinked, unlinked_version, "DOWNLOAD")).status_code == 200
    events = await client_events(
        admin_db, "creative_project", unlinked["id"], "client.full_resolution.downloaded"
    )
    assert [(event[0], event[1], event[2]["video_id"]) for event in events] == [
        ("client.full_resolution.downloaded", owner.user.id, None)
    ]
    retail, _, version, _ = await approved_project(make_context, retail_creative, owner, admin_db)
    assert (await create_link(owner.client, retail["id"])).status_code == 201
    assert (await download(retail_creative, retail, version, "DOWNLOAD")).status_code == 200


async def test_a_completed_project_still_delivers_and_a_cancelled_one_never(
    make_context: Factory,
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project, _, studio, version = await linked_approved(
        make_context, harness, sales, owner, finance, creative, client, admin_db
    )
    await pay(admin_db, quote, finance, sales, "FINAL")
    await admin_db.execute(
        "UPDATE app.client_projects SET lifecycle = 'COMPLETED', completed_by = $2, completed_at = now() "
        "WHERE id = $1",
        uuid.UUID(project["id"]),
        sales.user.id,
    )
    created = await create_link(owner.client, studio["id"])
    assert created.status_code == 201

    await admin_db.execute(
        "UPDATE app.client_projects SET lifecycle = 'CANCELLED', completed_by = NULL, completed_at = NULL, "
        "cancelled_by = $2, cancelled_at = now(), cancel_reason = 'Klien mundur', cancel_step_up_at = now() "
        "WHERE id = $1",
        uuid.UUID(project["id"]),
        owner.user.id,
    )
    assert error_of(await create_link(owner.client, studio["id"])) == (409, "PROJECT_NOT_OPEN")
    assert error_of(await download(owner, studio, version, "DOWNLOAD")) == (409, "PROJECT_NOT_OPEN")
    listed = (await owner.client.get(f"{PROJECTS}/{studio['id']}/deliveries")).json()["items"]
    assert [(item["id"], item["state"], item["blocked_reason"]) for item in listed] == [
        (
            created.json()["link"]["id"],
            "ACTIVE",
            "PROJECT_CANCELLED",
        )  # not "payment required": nothing is owed
    ]
    assert [denial[:3] for denial in await gate_denials(admin_db, owner)] == [
        ("PROJECT_NOT_OPEN", "FINAL_FILE", "LINK"),
        ("PROJECT_NOT_OPEN", "FINAL_FILE", "DOWNLOAD"),
    ]

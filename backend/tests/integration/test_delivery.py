"""Delivery links of a creative project through the API (docs/phase-2/DESIGN.md section 5.4;
docs/phase-2/IMPLEMENTATION_PLAN.md Task 15): made for the approved version by a holder of
``deliveries.manage`` with a fresh step-up once every input's rights are confirmed, at most 10 active at a
time, listed without their secrets, revoked at once. Redeeming them is ``test_delivery_public.py``."""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
from app.core.logging import configure_logging

from tests.conftest import Harness, SeedUser, TestDatabase
from tests.support.assets import all_audit_text, error_of, field_errors, last_denial
from tests.support.creative import Member, member, project_events, released_together
from tests.support.delivery import (
    approved_project,
    create_link,
    deliveries,
    link_events,
    link_row,
    new_link,
    secret_of,
    stale_client,
)
from tests.support.media import Factory

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)


# These tests run in KOPI_RETAIL, a unit without client projects: since Phase 4 a studio project of the
# Client Services unit delivers only through a paid client video (tests/integration/test_client_gates.py).
@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "KOPI_RETAIL")


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


@pytest.fixture
async def admin(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """Manages deliveries in its own unit only (deliveries.manage, unit scope)."""
    return await member(harness, seed_user, business_units, "admin", "administrator", "KOPI_RETAIL")


@pytest.fixture
async def viewer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pengamat", "viewer_auditor", "KOPI_RETAIL")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """An administrator of another unit: manages deliveries there, sees nothing here."""
    return await member(harness, seed_user, business_units, "admin-stok", "administrator", "STOCK_VIDEO")


async def _status(admin_db: asyncpg.Connection, project_id: str) -> str:
    return str(
        await admin_db.fetchval(
            "SELECT status FROM app.creative_projects WHERE id = $1", uuid.UUID(project_id)
        )
    )


async def _links(admin_db: asyncpg.Connection) -> int:
    return int(await admin_db.fetchval("SELECT count(*) FROM app.delivery_links"))


async def _list(client: Any, project_id: str, **params: Any) -> dict[str, Any]:
    response = await client.get(deliveries(project_id), params=params)
    assert response.status_code == 200, response.text
    return dict(response.json())


# ---------------------------------------------------------------------- making a link
async def test_a_link_is_made_for_the_approved_version_and_shown_once(
    harness: Harness,
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO", json=True)
    project, _, version, _ = await approved_project(make_context, creative, owner, admin_db)

    response = await create_link(owner.client, project["id"])

    assert response.status_code == 201, response.text
    created = response.json()
    link, url = created["link"], created["url"]
    secret = secret_of(url)
    assert url == f"{harness.settings.app_base_url}/d/{link['id']}#{secret}"
    assert len(secret) == 43
    assert created["project"]["status"] == "DELIVERED"
    assert (link["state"], link["version_id"], link["version_number"]) == ("ACTIVE", str(version), 1)
    assert (link["max_downloads"], link["download_count"], link["failed_attempts"], link["label"]) == (
        5,
        0,
        0,
        None,
    )
    assert link["created_by"] == {"id": str(owner.user.id), "display_name": owner.user.display_name}
    row = await link_row(admin_db, link["id"])
    assert row["expires_at"] - row["created_at"] == timedelta(hours=72)
    # Only the secret's hash is kept; the secret and the URL appear nowhere else.
    assert bytes(row["secret_hash"]) == hashlib.sha256(secret.encode()).digest()
    stored = await admin_db.fetchval("SELECT row_to_json(l)::text FROM app.delivery_links l")
    assert secret not in stored
    assert secret not in await all_audit_text(admin_db)
    logs = capsys.readouterr()
    assert secret not in logs.out + logs.err
    assert "secret" not in link
    assert "secret_hash" not in link
    # Audited with the link's terms and the project's move to DELIVERED.
    assert await link_events(admin_db, link["id"], "delivery.link.created") == [
        (
            "delivery.link.created",
            "SUCCESS",
            "USER",
            owner.user.id,
            None,
            {
                "project_id": project["id"],
                "version_id": str(version),
                "version_number": 1,
                "expires_at": row["expires_at"].isoformat(),
                "max_downloads": 5,
                "status_from": "APPROVED",
                "status_to": "DELIVERED",
                "client_override_id": None,  # Phase 4: an Owner override this link used up
            },
        )
    ]
    assert await _status(admin_db, project["id"]) == "DELIVERED"


async def test_a_delivered_project_takes_more_links(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    first, first_secret = await new_link(owner.client, project["id"])
    second, second_secret = await new_link(
        owner.client, project["id"], expires_in_hours=1, max_downloads=20, label="  Untuk klien A  "
    )

    assert first_secret != second_secret
    assert (second["max_downloads"], second["label"]) == (20, "Untuk klien A")
    row = await link_row(admin_db, second["id"])
    assert row["expires_at"] - row["created_at"] == timedelta(hours=1)
    metadata = (await link_events(admin_db, second["id"], "delivery.link.created"))[0][5]
    assert (metadata["status_from"], metadata["status_to"]) == ("DELIVERED", "DELIVERED")
    assert "Untuk klien A" not in await all_audit_text(admin_db)  # what people write stays out of audit
    assert await _status(admin_db, project["id"]) == "DELIVERED"
    assert first["id"] != second["id"]


@pytest.mark.parametrize(
    ("body", "field", "code"),
    [
        ({"expires_in_hours": 0}, "expires_in_hours", "greater_than_equal"),
        ({"expires_in_hours": 721}, "expires_in_hours", "less_than_equal"),
        ({"max_downloads": 0}, "max_downloads", "greater_than_equal"),
        ({"max_downloads": 21}, "max_downloads", "less_than_equal"),
        ({"label": "x" * 81}, "label", "too_long"),
        ({"label": f"Klien {BIDI}A"}, "label", "bidi_control_characters"),
        ({"expires_in_hours": "72"}, "expires_in_hours", "int_type"),
        ({"secret": "pilihan-sendiri"}, "secret", "extra_forbidden"),
    ],
)
async def test_link_terms_are_checked(
    creative: Member,
    owner: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    body: dict[str, Any],
    field: str,
    code: str,
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    assert field_errors(await create_link(owner.client, project["id"], **body)) == [(field, code)]
    assert await _links(admin_db) == 0


async def test_every_input_needs_confirmed_rights(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, _, clip = await approved_project(
        make_context, creative, owner, admin_db, rights="UNCONFIRMED"
    )

    refused = await create_link(owner.client, project["id"])
    assert error_of(refused) == (409, "RIGHTS_NOT_CONFIRMED")
    assert "0 of 1" in refused.json()["message"]
    assert await _links(admin_db) == 0
    assert await _status(admin_db, project["id"]) == "APPROVED"

    confirmed = await owner.client.post(
        f"/api/v1/assets/{clip.id}/rights",
        json={"decision": "CONFIRM", "note": "Lisensi dicek", "expected_version": 1},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert (await create_link(owner.client, project["id"])).status_code == 201


async def test_a_link_needs_a_fresh_step_up(
    harness: Harness, creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    stale = await stale_client(harness, owner.user)

    assert error_of(await create_link(stale, project["id"])) == (401, "STEP_UP_REQUIRED")
    assert await _links(admin_db) == 0
    assert await _status(admin_db, project["id"]) == "APPROVED"


async def test_only_deliveries_managers_make_links_in_their_unit(
    creative: Member,
    owner: Member,
    admin: Member,
    viewer: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)

    for denied in (creative, viewer):
        assert error_of(await create_link(denied.client, project["id"])) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, denied.user.id) == (
            "permission_denied",
            "delivery.link.create",
            "deliveries.manage",
        )
    assert error_of(await create_link(outsider.client, project["id"])) == (404, "NOT_FOUND")
    assert error_of(await create_link(owner.client, str(uuid.uuid4()))) == (404, "NOT_FOUND")
    assert await _links(admin_db) == 0

    assert (await create_link(admin.client, project["id"])).status_code == 201


async def test_only_an_approved_version_is_delivered(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    reopened = await owner.client.post(
        f"/api/v1/creative-projects/{project['id']}/reopen", json={"reason": "Klien minta revisi"}
    )
    assert reopened.status_code == 200, reopened.text

    # Reopened, the project still names its approved version, but no new link is made until it is approved.
    assert error_of(await create_link(owner.client, project["id"])) == (409, "PROJECT_NOT_APPROVED")
    assert await _links(admin_db) == 0


async def test_a_project_in_review_has_nothing_to_deliver(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    from tests.support.creative import insert_asset, planned_project
    from tests.support.delivery import render_version

    clip = await insert_asset(admin_db, creative.unit, creative.user.id, rights="CONFIRMED")
    project, storyboard = await planned_project(creative, owner, clip)
    assert error_of(await create_link(owner.client, project["id"])) == (409, "PROJECT_NOT_APPROVED")
    await render_version(make_context, creative, project["id"], storyboard["id"])
    assert error_of(await create_link(owner.client, project["id"])) == (409, "PROJECT_NOT_APPROVED")
    assert await _links(admin_db) == 0


async def test_a_project_has_at_most_ten_active_links(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    made = [(await new_link(owner.client, project["id"]))[0] for _ in range(10)]

    assert error_of(await create_link(owner.client, project["id"])) == (409, "DELIVERY_LINK_LIMIT")

    # Links that can no longer be redeemed do not count: revoked, used up, expired, locked.
    revoked = await owner.client.delete(f"{deliveries(project['id'])}/{made[0]['id']}")
    assert revoked.status_code == 200, revoked.text
    await admin_db.execute(
        "UPDATE app.delivery_links SET download_count = max_downloads WHERE id = $1", uuid.UUID(made[1]["id"])
    )
    await admin_db.execute(
        "UPDATE app.delivery_links SET created_at = now() - interval '3 days', "
        "expires_at = now() - interval '1 second' WHERE id = $1",
        uuid.UUID(made[2]["id"]),
    )
    await admin_db.execute(
        "UPDATE app.delivery_links SET locked_at = now(), failed_attempts = 10 WHERE id = $1",
        uuid.UUID(made[3]["id"]),
    )
    for _ in range(4):
        assert (await create_link(owner.client, project["id"])).status_code == 201
    assert error_of(await create_link(owner.client, project["id"])) == (409, "DELIVERY_LINK_LIMIT")
    assert await _links(admin_db) == 14


async def test_two_links_at_once_stay_within_the_limit(
    creative: Member,
    owner: Member,
    admin: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    test_database: TestDatabase,
) -> None:
    """The count of active links and the new link are one decision under the project's lock: two managers
    asking for the tenth link at the same moment get one link and one refusal, never eleven links."""
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    for _ in range(9):
        await new_link(owner.client, project["id"])

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        "SELECT 1 FROM app.creative_projects WHERE id = $1 FOR UPDATE",
        [uuid.UUID(project["id"])],
        [create_link(owner.client, project["id"]), create_link(admin.client, project["id"])],
    )

    assert sorted(response.status_code for response in responses) == [201, 409], [r.text for r in responses]
    assert [error_of(r) for r in responses if r.status_code == 409] == [(409, "DELIVERY_LINK_LIMIT")]
    assert await _links(admin_db) == 10


# ---------------------------------------------------------------------- listing
async def test_links_are_listed_without_their_secrets(
    creative: Member,
    owner: Member,
    viewer: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    path = deliveries(project["id"])
    made = [(await new_link(owner.client, project["id"], label=f"Klien {n}"))[0] for n in range(5)]
    await admin_db.execute(
        "UPDATE app.delivery_links SET download_count = max_downloads, last_redeemed_at = now() "
        "WHERE id = $1",
        uuid.UUID(made[1]["id"]),
    )
    await admin_db.execute(
        "UPDATE app.delivery_links SET created_at = now() - interval '3 days', "
        "expires_at = now() - interval '1 second' WHERE id = $1",
        uuid.UUID(made[2]["id"]),
    )
    await admin_db.execute(
        "UPDATE app.delivery_links SET locked_at = now(), failed_attempts = 10 WHERE id = $1",
        uuid.UUID(made[3]["id"]),
    )
    assert (await owner.client.delete(f"{path}/{made[4]['id']}")).status_code == 200

    listed = await _list(viewer.client, project["id"])  # creative.read is enough to see the links

    by_id = {item["id"]: item for item in listed["items"]}
    assert [by_id[link["id"]]["state"] for link in made] == [
        "ACTIVE",
        "USED_UP",
        "EXPIRED",
        "LOCKED",
        "REVOKED",
    ]
    assert by_id[made[4]["id"]]["revoke_reason"] == "MANUAL"
    assert by_id[made[4]["id"]]["revoked_by"] == {
        "id": str(owner.user.id),
        "display_name": owner.user.display_name,
    }
    assert by_id[made[1]["id"]]["last_redeemed_at"] is not None
    assert by_id[made[3]["id"]]["failed_attempts"] == 10
    assert {key for item in listed["items"] for key in item} & {"secret", "secret_hash", "url"} == set()
    assert listed["next_cursor"] is None
    # Newest first (the expired link was moved three days back), a page at a time.
    order = [item["id"] for item in listed["items"]]
    assert order == [made[n]["id"] for n in (4, 3, 1, 0, 2)]
    page = await _list(viewer.client, project["id"], limit=2)
    rest = await _list(viewer.client, project["id"], limit=3, cursor=page["next_cursor"])
    assert [item["id"] for item in page["items"] + rest["items"]] == order
    assert rest["next_cursor"] is None
    assert error_of(await outsider.client.get(path)) == (404, "NOT_FOUND")
    assert field_errors(await viewer.client.get(path, params={"cursor": "not-a-cursor"})) == [
        ("cursor", "invalid_cursor")
    ]


BLOCKS = {
    # What the redeem checks beyond the link itself, in its order (``redeem.py``): the list says which stops
    # an ACTIVE link, so staff do not hand out a link that every client would find unavailable.
    "VERSION_NOT_APPROVED": (
        "UPDATE app.creative_projects SET status = 'EDITING', approved_version_id = NULL WHERE id = $1",
        "project",
    ),
    "FILE_NOT_READY": (
        "UPDATE app.asset_versions SET scan_status = 'REJECTED', reason_code = 'SCAN_FAILED' WHERE id = $1",
        "version",
    ),
    "RIGHTS_NOT_CONFIRMED": ("UPDATE app.assets SET rights_status = 'REVOKED' WHERE id = $1", "clip"),
}


@pytest.mark.parametrize("reason", list(BLOCKS))
async def test_the_list_says_what_stops_an_active_link(
    creative: Member,
    owner: Member,
    viewer: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
    reason: str,
) -> None:
    project, _, version, clip = await approved_project(make_context, creative, owner, admin_db)
    active, _ = await new_link(owner.client, project["id"], label="Klien")
    revoked, _ = await new_link(owner.client, project["id"], label="Lama")
    assert (await owner.client.delete(f"{deliveries(project['id'])}/{revoked['id']}")).status_code == 200
    assert active["blocked_reason"] is None  # deliverable when it was made
    statement, target = BLOCKS[reason]
    await admin_db.execute(
        statement, {"project": uuid.UUID(project["id"]), "version": version, "clip": clip.id}[target]
    )

    listed = {item["id"]: item for item in (await _list(viewer.client, project["id"]))["items"]}

    assert (listed[active["id"]]["state"], listed[active["id"]]["blocked_reason"]) == ("ACTIVE", reason)
    # A link that is not active says why in its state alone.
    assert (listed[revoked["id"]]["state"], listed[revoked["id"]]["blocked_reason"]) == ("REVOKED", None)


async def test_the_first_block_the_redeem_meets_is_the_one_listed(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version, clip = await approved_project(make_context, creative, owner, admin_db)
    link, _ = await new_link(owner.client, project["id"])
    for statement, target in BLOCKS.values():
        await admin_db.execute(
            statement, {"project": uuid.UUID(project["id"]), "version": version, "clip": clip.id}[target]
        )

    (item,) = (await _list(owner.client, project["id"]))["items"]

    assert (item["id"], item["blocked_reason"]) == (link["id"], "VERSION_NOT_APPROVED")


# ---------------------------------------------------------------------- revoking
async def test_a_link_is_revoked_at_once_without_a_step_up(
    harness: Harness, creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, version, _ = await approved_project(make_context, creative, owner, admin_db)
    link, _ = await new_link(owner.client, project["id"])
    stale = await stale_client(harness, owner.user)  # revoking takes access away: no step-up

    response = await stale.delete(f"{deliveries(project['id'])}/{link['id']}")

    assert response.status_code == 200, response.text
    revoked = response.json()
    assert (revoked["state"], revoked["revoke_reason"]) == ("REVOKED", "MANUAL")
    assert revoked["revoked_by"] == {"id": str(owner.user.id), "display_name": owner.user.display_name}
    row = await link_row(admin_db, link["id"])
    assert (row["revoke_reason"], row["revoked_by"], row["version"]) == ("MANUAL", owner.user.id, 2)
    expected = [
        (
            "delivery.link.revoked",
            "SUCCESS",
            "USER",
            owner.user.id,
            None,
            {"reason": "MANUAL", "project_id": project["id"], "version_id": str(version)},
        )
    ]
    assert await link_events(admin_db, link["id"], "delivery.link.revoked") == expected
    # Revoking again changes nothing.
    again = await owner.client.delete(f"{deliveries(project['id'])}/{link['id']}")
    assert (again.status_code, again.json()["revoked_at"]) == (200, revoked["revoked_at"])
    assert await link_events(admin_db, link["id"], "delivery.link.revoked") == expected
    assert await _status(admin_db, project["id"]) == "DELIVERED"
    assert await project_events(admin_db, project["id"], "creative.project.reopened") == []


async def test_only_deliveries_managers_revoke_links_of_their_projects(
    creative: Member,
    owner: Member,
    viewer: Member,
    outsider: Member,
    admin_db: asyncpg.Connection,
    make_context: Factory,
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    other, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    link, _ = await new_link(owner.client, project["id"])
    path = f"{deliveries(project['id'])}/{link['id']}"

    for denied in (creative, viewer):
        assert error_of(await denied.client.delete(path)) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, denied.user.id) == (
            "permission_denied",
            "delivery.link.revoke",
            "deliveries.manage",
        )
    assert error_of(await outsider.client.delete(path)) == (404, "NOT_FOUND")
    # A link is revoked through its own project only.
    assert error_of(await owner.client.delete(f"{deliveries(other['id'])}/{link['id']}")) == (
        404,
        "NOT_FOUND",
    )
    assert error_of(await owner.client.delete(f"{deliveries(project['id'])}/{uuid.uuid4()}")) == (
        404,
        "NOT_FOUND",
    )
    assert (await link_row(admin_db, link["id"]))["revoked_at"] is None


async def test_delivery_changes_need_the_csrf_token(
    creative: Member, owner: Member, admin_db: asyncpg.Connection, make_context: Factory
) -> None:
    project, _, _, _ = await approved_project(make_context, creative, owner, admin_db)
    link, _ = await new_link(owner.client, project["id"])
    token = owner.client.headers.pop("X-CSRF-Token")
    try:
        assert error_of(await create_link(owner.client, project["id"])) == (403, "CSRF_FAILED")
        assert error_of(await owner.client.delete(f"{deliveries(project['id'])}/{link['id']}")) == (
            403,
            "CSRF_FAILED",
        )
    finally:
        owner.client.headers["X-CSRF-Token"] = token
    assert await _links(admin_db) == 1
    assert (await link_row(admin_db, link["id"]))["revoked_at"] is None

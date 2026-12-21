"""Client projects, their videos and derived stages (docs/phase-4/DESIGN.md sections 5.5, 5.6 and 5.9;
IMPLEMENTATION_PLAN.md Task 7): the money state and revision usage computed in SQL, the project board, video
titles, milestones, closing a project and task links."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.core.errors import NotFound
from app.domains.clients.money import MoneyState, money_state
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.videos import RevisionUsage, revision_usage

from tests.conftest import Harness, SeedUser
from tests.support.agents import create_task
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import (
    CLIENT_PROJECTS,
    accepted_additional,
    accepted_project,
    client_events,
    create_client,
    create_quote,
    quote_amounts,
    ready_unit,
    seed_invoice,
    seed_payment,
    unit_session,
    video_ids,
)
from tests.support.creative import Member, create_project, finalize, insert_asset, member

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)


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
async def auditor(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "auditor", "viewer_auditor", "CLIENT_SERVICES")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "sales_cs", "STOCK_VIDEO")


@pytest.fixture
async def client(owner: Member, sales: Member) -> dict[str, Any]:
    await ready_unit(owner)
    return await create_client(sales.client, sales.unit)


async def money_of(harness: Harness, who: Member, project: dict[str, Any]) -> MoneyState:
    async with unit_session(harness, who) as session:
        return await money_state(session, uuid.UUID(project["id"]))


async def usage_of(harness: Harness, who: Member, video_id: uuid.UUID) -> RevisionUsage:
    async with unit_session(harness, who) as session:
        return await revision_usage(session, video_id)


# ---------------------------------------------------------------------- money state
async def test_nothing_is_paid_before_the_first_invoice(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    assert await money_of(harness, owner, project) == MoneyState(
        dp_paid=False, all_paid=False, outstanding=Decimal("0")
    )


async def test_no_down_payment_means_the_dp_is_paid(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    _, project = await accepted_project(harness, sales, owner, client, dp_percent=0)
    state = await money_of(harness, owner, project)
    assert (state.dp_paid, state.all_paid) == (True, False)  # the FINAL invoice is not issued yet


async def test_only_verified_payments_pay_an_invoice(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    amounts = await quote_amounts(admin_db, quote["id"])
    dp = await seed_invoice(admin_db, quote["id"], kind="DP", amount=amounts["dp"], issued_by=finance.user.id)
    for status in ("PENDING_VERIFICATION", "REJECTED", "REVERSED"):
        await seed_payment(
            admin_db,
            dp,
            cash=amounts["dp"],
            status=status,
            recorded_by=sales.user.id,
            verified_by=finance.user.id,
        )
    assert await money_of(harness, owner, project) == MoneyState(
        dp_paid=False, all_paid=False, outstanding=amounts["dp"]
    )

    withheld = Decimal("10000.00")
    await seed_payment(
        admin_db,
        dp,
        cash=amounts["dp"] - withheld,
        withholding=withheld,  # PPh 23 the client kept counts toward the invoice
        recorded_by=sales.user.id,
        verified_by=finance.user.id,
    )
    state = await money_of(harness, owner, project)
    assert (state.dp_paid, state.all_paid, state.outstanding) == (True, False, Decimal("0"))


async def test_a_partly_paid_invoice_is_still_owed(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    amounts = await quote_amounts(admin_db, quote["id"])
    dp = await seed_invoice(admin_db, quote["id"], kind="DP", amount=amounts["dp"], issued_by=finance.user.id)
    await seed_payment(admin_db, dp, cash="500000", recorded_by=sales.user.id, verified_by=finance.user.id)
    state = await money_of(harness, owner, project)
    assert (state.dp_paid, state.outstanding) == (False, amounts["dp"] - Decimal("500000"))


async def test_everything_paid_opens_the_gate_and_a_void_invoice_is_ignored(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    amounts = await quote_amounts(admin_db, quote["id"])
    dp = await seed_invoice(admin_db, quote["id"], kind="DP", amount=amounts["dp"], issued_by=finance.user.id)
    await seed_payment(
        admin_db, dp, cash=amounts["dp"], recorded_by=sales.user.id, verified_by=finance.user.id
    )
    await seed_invoice(
        admin_db, quote["id"], kind="FINAL", amount=amounts["final"], issued_by=finance.user.id, state="VOID"
    )
    state = await money_of(harness, owner, project)
    assert (state.dp_paid, state.all_paid, state.outstanding) == (True, False, Decimal("0"))

    final = await seed_invoice(
        admin_db, quote["id"], kind="FINAL", amount=amounts["final"], issued_by=finance.user.id
    )
    assert (await money_of(harness, owner, project)).outstanding == amounts["final"]
    await seed_payment(
        admin_db, final, cash=amounts["final"], recorded_by=sales.user.id, verified_by=finance.user.id
    )
    assert await money_of(harness, owner, project) == MoneyState(
        dp_paid=True, all_paid=True, outstanding=Decimal("0")
    )


async def test_a_final_invoice_paid_without_the_dp_invoice_is_not_all_paid(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    amounts = await quote_amounts(admin_db, quote["id"])
    final = await seed_invoice(
        admin_db, quote["id"], kind="FINAL", amount=amounts["final"], issued_by=finance.user.id
    )
    await seed_payment(
        admin_db, final, cash=amounts["final"], recorded_by=sales.user.id, verified_by=finance.user.id
    )
    state = await money_of(harness, owner, project)
    assert (state.dp_paid, state.all_paid) == (False, False)


async def test_an_accepted_additional_quote_must_be_invoiced_and_paid(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client, dp_percent=100)
    amounts = await quote_amounts(admin_db, quote["id"])
    assert amounts["final"] == Decimal("0")  # no FINAL invoice needed
    dp = await seed_invoice(admin_db, quote["id"], kind="DP", amount=amounts["dp"], issued_by=finance.user.id)
    await seed_payment(
        admin_db, dp, cash=amounts["dp"], recorded_by=sales.user.id, verified_by=finance.user.id
    )
    assert (await money_of(harness, owner, project)).all_paid is True

    extra = await accepted_additional(
        harness, sales, owner, project, [{"item_code": "VIDEO_30S", "quantity": 1}]
    )
    assert (await money_of(harness, owner, project)).all_paid is False  # accepted, not invoiced

    extra_amount = (await quote_amounts(admin_db, extra["id"]))["total"]
    invoice = await seed_invoice(
        admin_db, extra["id"], kind="ADDITIONAL", amount=extra_amount, issued_by=finance.user.id
    )
    assert await money_of(harness, owner, project) == MoneyState(
        dp_paid=True, all_paid=False, outstanding=extra_amount
    )
    await seed_payment(
        admin_db, invoice, cash=extra_amount, recorded_by=sales.user.id, verified_by=finance.user.id
    )
    assert (await money_of(harness, owner, project)).all_paid is True


async def test_the_money_state_of_another_unit_is_not_read(
    harness: Harness,
    sales: Member,
    owner: Member,
    client: dict[str, Any],
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
) -> None:
    _, project = await accepted_project(harness, sales, owner, client, dp_percent=0)
    outsider = await member(harness, seed_user, business_units, "luar", "finance", "STOCK_VIDEO")
    with pytest.raises(NotFound):
        await money_of(harness, outsider, project)


# ---------------------------------------------------------------------- revision usage
async def link_studio_project(admin_db: asyncpg.Connection, owner: Member, video_id: uuid.UUID) -> uuid.UUID:
    """Stand in for Task 8's production gate: a studio project of the unit linked to the video."""
    studio = await create_project(owner.client, owner.unit, "Video klien")
    studio_id = uuid.UUID(studio["id"])
    await admin_db.execute(
        "UPDATE app.client_project_videos SET creative_project_id = $2, linked_by = $3, linked_at = now() "
        "WHERE id = $1",
        video_id,
        studio_id,
        owner.user.id,
    )
    return studio_id


async def seed_round(
    admin_db: asyncpg.Connection,
    owner: Member,
    studio_id: uuid.UUID,
    *,
    client_requested: bool | None,
    reopening: bool = False,
    decision: str = "REQUEST_CHANGES",
) -> None:
    """A review decision (or a reopening) of the studio project, as Phase 2 records it."""
    version = (await insert_asset(admin_db, owner.unit, owner.user.id)).version_id
    if reopening:
        await admin_db.execute(
            "INSERT INTO app.project_reopenings (id, business_unit_id, project_id, from_status, "
            "approved_version_id, revision_round, reason, reopened_by, created_at, client_requested) "
            "VALUES ($1, $2, $3, 'APPROVED', $4, 1, 'Klien minta ganti musik', $5, now(), $6)",
            uuid.uuid4(),
            owner.unit,
            studio_id,
            version,
            owner.user.id,
            client_requested,
        )
        return
    await admin_db.execute(
        "INSERT INTO app.review_decisions (id, business_unit_id, project_id, version_id, decision, reason, "
        "revision_round, decided_by, decision_mfa_at, created_at, client_requested) "
        "VALUES ($1, $2, $3, $4, $5, 'Perlu diubah', 0, $6, now(), now(), $7)",
        uuid.uuid4(),
        owner.unit,
        studio_id,
        version,
        decision,
        owner.user.id,
        client_requested,
    )


async def test_revision_usage_counts_client_rounds_against_the_allowance(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    first, second, *_ = await video_ids(admin_db, project["id"])
    assert await usage_of(harness, owner, first) == RevisionUsage(allowance=2, used=0, internal=0)

    studio = await link_studio_project(admin_db, owner, first)
    await seed_round(admin_db, owner, studio, client_requested=True)
    await seed_round(admin_db, owner, studio, client_requested=True, reopening=True)
    await seed_round(admin_db, owner, studio, client_requested=False)
    await seed_round(admin_db, owner, studio, client_requested=None)  # before the label existed: internal
    await seed_round(admin_db, owner, studio, client_requested=True, decision="APPROVE")  # not a round
    assert await usage_of(harness, owner, first) == RevisionUsage(allowance=2, used=2, internal=2)
    assert await usage_of(harness, owner, second) == RevisionUsage(allowance=2, used=0, internal=0)


async def test_an_accepted_additional_quote_adds_revisions_to_its_video_only(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    first, second, *_ = await video_ids(admin_db, project["id"])
    await accepted_additional(
        harness,
        sales,
        owner,
        project,
        [{"item_code": "EXTRA_REVISION", "quantity": 3, "target_video_id": str(first)}],
    )
    await create_quote(  # a draft is not accepted: it adds nothing
        sales.client,
        project_id=project["id"],
        lines=[{"item_code": "EXTRA_REVISION", "quantity": 4, "target_video_id": str(second)}],
    )

    assert (await usage_of(harness, owner, first)).allowance == 5
    assert (await usage_of(harness, owner, second)).allowance == 2


# ---------------------------------------------------------------------- the board and the project page
async def project_of(who: Member, project: dict[str, Any]) -> dict[str, Any]:
    response = await who.client.get(f"{CLIENT_PROJECTS}/{project['id']}")
    assert response.status_code == 200, response.text
    return dict(response.json())


async def studio_at(
    admin_db: asyncpg.Connection, owner: Member, video_id: uuid.UUID, status: str, *, redeemed: bool = False
) -> uuid.UUID:
    """A linked studio project moved to ``status`` (APPROVED with a version; a redeemed link if asked)."""
    studio = await link_studio_project(admin_db, owner, video_id)
    if status in ("APPROVED", "DELIVERED"):
        version = (await insert_asset(admin_db, owner.unit, owner.user.id)).version_id
        await finalize(admin_db, str(studio), version)
        await admin_db.execute("UPDATE app.creative_projects SET status = $2 WHERE id = $1", studio, status)
        if redeemed:
            await admin_db.execute(
                "INSERT INTO app.delivery_links (id, business_unit_id, project_id, version_id, secret_hash, "
                "expires_at, max_downloads, download_count, failed_attempts, created_by, created_at, "
                "last_redeemed_at) "
                "VALUES ($1, $2, $3, $4, $5, now() + interval '7 days', 3, 1, 0, $6, now(), now())",
                uuid.uuid4(),
                owner.unit,
                studio,
                version,
                uuid.uuid4().bytes * 2,
                owner.user.id,
            )
    else:
        await admin_db.execute("UPDATE app.creative_projects SET status = $2 WHERE id = $1", studio, status)
    return studio


async def test_the_board_shows_each_project_at_its_earliest_stage(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    waiting_quote, waiting = await accepted_project(harness, sales, owner, client)
    _, ready = await accepted_project(harness, sales, owner, client, dp_percent=0)
    first, second, third = await video_ids(admin_db, ready["id"])
    await studio_at(admin_db, owner, first, "REVIEW")
    await studio_at(admin_db, owner, second, "EDITING")
    amounts = await quote_amounts(admin_db, waiting_quote["id"])
    await seed_invoice(
        admin_db, waiting_quote["id"], kind="DP", amount=amounts["dp"], issued_by=finance.user.id
    )

    response = await sales.client.get(CLIENT_PROJECTS)
    assert response.status_code == 200, response.text
    cards = {card["id"]: card for card in response.json()["items"]}
    assert [card["id"] for card in response.json()["items"]] == [ready["id"], waiting["id"]]  # newest first
    assert {
        key: cards[waiting["id"]][key] for key in ("stage", "dp_paid", "video_stages", "outstanding")
    } == {
        "stage": "MENUNGGU_DP",
        "dp_paid": False,
        "video_stages": {"MENUNGGU_DP": 3},
        "outstanding": str(int(amounts["dp"])),
    }
    card = cards[ready["id"]]
    assert (card["stage"], card["video_stages"]) == (  # the third video is not linked yet
        "SIAP_PRODUKSI",
        {"PRODUKSI": 1, "REVIEW": 1, "SIAP_PRODUKSI": 1},
    )
    assert card["client"] == {"id": client["id"], "display_name": client["display_name"]}
    assert [video["stage"] for video in card["videos"]] == ["REVIEW", "PRODUKSI", "SIAP_PRODUKSI"]
    assert card["videos"][0]["revisions"] == {"allowance": 2, "used": 0, "internal": 0}

    detail = await project_of(sales, ready)
    assert detail["stage"] == "SIAP_PRODUKSI"
    assert [video["studio_project"] for video in detail["videos"]][2] is None
    assert detail["videos"][0]["studio_project"]["status"] == "REVIEW"
    assert detail["client"]["contact_name"] == "Rina"
    assert (
        detail["money"]["contract_total"]
        == detail["contract_total"]
        == str(int((await quote_amounts(admin_db, waiting_quote["id"]))["total"]))
    )
    assert third in {uuid.UUID(video["id"]) for video in detail["videos"]}

    open_only = await sales.client.get(CLIENT_PROJECTS, params={"lifecycle": "OPEN"})
    assert [item["id"] for item in open_only.json()["items"]] == [ready["id"], waiting["id"]]
    completed = await sales.client.get(CLIENT_PROJECTS, params={"lifecycle": "COMPLETED"})
    assert completed.json()["items"] == []
    by_client = await sales.client.get(CLIENT_PROJECTS, params={"client_id": str(uuid.uuid4())})
    assert by_client.json()["items"] == []


async def test_approved_videos_wait_for_payment_then_count_as_sent(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    amounts = await quote_amounts(admin_db, quote["id"])
    dp = await seed_invoice(admin_db, quote["id"], kind="DP", amount=amounts["dp"], issued_by=finance.user.id)
    await seed_payment(
        admin_db, dp, cash=amounts["dp"], recorded_by=sales.user.id, verified_by=finance.user.id
    )
    videos = await video_ids(admin_db, project["id"])
    for video in videos:
        await studio_at(admin_db, owner, video, "APPROVED", redeemed=video == videos[0])
    detail = await project_of(sales, project)
    assert detail["stage"] == "MENUNGGU_PELUNASAN"  # the final invoice is not issued yet
    assert [video["stage"] for video in detail["videos"]] == ["TERKIRIM", "DISETUJUI", "DISETUJUI"]

    final = await seed_invoice(
        admin_db, quote["id"], kind="FINAL", amount=amounts["final"], issued_by=finance.user.id
    )
    assert (await project_of(sales, project))["stage"] == "MENUNGGU_PELUNASAN"  # issued, not paid
    await seed_payment(
        admin_db, final, cash=amounts["final"], recorded_by=sales.user.id, verified_by=finance.user.id
    )
    assert (await project_of(sales, project))["stage"] == "SIAP_KIRIM"


async def test_a_creative_operator_sees_the_summary_without_money_or_contacts(
    harness: Harness, sales: Member, owner: Member, creative: Member, client: dict[str, Any]
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    card = (await creative.client.get(CLIENT_PROJECTS)).json()["items"][0]
    assert (card["outstanding"], card["client"]["display_name"]) == (None, client["display_name"])
    detail = await project_of(creative, project)
    assert detail["client"] == {
        "id": client["id"],
        "display_name": client["display_name"],
        "contact_name": None,
        "phone": None,
        "email": None,
    }
    assert (detail["contract_total"], detail["money"]["outstanding"], detail["money"]["contract_total"]) == (
        None,
        None,
        None,
    )
    assert detail["stage"] == "MENUNGGU_DP"
    assert len(detail["videos"]) == 3


async def test_an_auditor_reads_the_summary_and_another_unit_reads_nothing(
    harness: Harness,
    sales: Member,
    owner: Member,
    auditor: Member,
    outsider: Member,
    client: dict[str, Any],
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    detail = await project_of(auditor, project)
    assert (detail["client"]["phone"], detail["contract_total"]) == (None, None)

    assert error_of(await outsider.client.get(f"{CLIENT_PROJECTS}/{project['id']}")) == (404, "NOT_FOUND")
    assert (await outsider.client.get(CLIENT_PROJECTS)).json()["items"] == []
    missing = await sales.client.get(f"{CLIENT_PROJECTS}/{uuid.uuid4()}")
    assert error_of(missing) == (404, "NOT_FOUND")


# ---------------------------------------------------------------------- video titles
async def rename(who: Member, project: dict[str, Any], video: dict[str, Any], title: str) -> Any:
    return await who.client.patch(
        f"{CLIENT_PROJECTS}/{project['id']}/videos/{video['id']}",
        json={"title": title, "expected_version": video["version"]},
    )


async def test_sales_and_the_creative_operator_rename_a_video(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    auditor: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    video = (await project_of(sales, project))["videos"][0]

    renamed = await rename(sales, project, video, "  Teaser kedai  ")
    assert renamed.status_code == 200, renamed.text
    video = renamed.json()["videos"][0]
    assert (video["title"], video["version"]) == ("Teaser kedai", 2)
    stale = await sales.client.patch(
        f"{CLIENT_PROJECTS}/{project['id']}/videos/{video['id']}",
        json={"title": "Lama", "expected_version": 1},
    )
    assert error_of(stale) == (409, "VERSION_CONFLICT")

    by_creative = await rename(creative, project, video, "Teaser pagi")
    assert by_creative.status_code == 200, by_creative.text

    denied = await rename(auditor, project, by_creative.json()["videos"][0], "Coba")
    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, auditor.user.id) == (
        "permission_denied",
        "client.video.rename",
        "clients.edit",
    )
    video = by_creative.json()["videos"][0]
    for bad in ("", "x" * 121, f"Teaser{BIDI}"):
        assert error_of(await rename(sales, project, video, bad))[0] == 400
    assert field_errors(await rename(sales, project, video, "")) == [("title", "too_short")]


async def test_a_video_of_another_project_is_not_renamed_through_this_one(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    _, first = await accepted_project(harness, sales, owner, client)
    _, second = await accepted_project(harness, sales, owner, client)
    foreign = (await project_of(sales, second))["videos"][0]
    assert error_of(await rename(sales, first, foreign, "Salah")) == (404, "NOT_FOUND")


# ---------------------------------------------------------------------- milestones
async def test_sales_keeps_milestones_and_the_board_flags_late_ones(
    harness: Harness,
    sales: Member,
    owner: Member,
    auditor: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    path = f"{CLIENT_PROJECTS}/{project['id']}/milestones"
    yesterday = str(jakarta_today(harness.clock) - timedelta(days=1))

    added = await sales.client.post(path, json={"title": "Draft storyboard ke klien", "due_on": yesterday})
    assert added.status_code == 201, added.text
    milestone = added.json()["milestones"][0]
    assert {key: milestone[key] for key in ("title", "due_on", "done_at", "overdue", "version")} == {
        "title": "Draft storyboard ke klien",
        "due_on": yesterday,
        "done_at": None,
        "overdue": True,
        "version": 1,
    }
    card = (await sales.client.get(CLIENT_PROJECTS)).json()["items"][0]
    assert card["milestones_overdue"] == 1

    done = await sales.client.patch(f"{path}/{milestone['id']}", json={"done": True, "expected_version": 1})
    assert done.status_code == 200, done.text
    milestone = done.json()["milestones"][0]
    assert (milestone["overdue"], milestone["done_at"] is not None) == (False, True)
    assert error_of(
        await sales.client.patch(f"{path}/{milestone['id']}", json={"title": "Lagi", "expected_version": 1})
    ) == (409, "VERSION_CONFLICT")

    assert field_errors(await sales.client.post(path, json={"title": "x" * 121, "due_on": yesterday})) == [
        ("title", "too_long")
    ]
    denied = await auditor.client.post(path, json={"title": "Coba", "due_on": yesterday})
    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, auditor.user.id) == (
        "permission_denied",
        "client.milestone.add",
        "clients.edit",
    )
    events = await client_events(admin_db, "client_project", project["id"], "client.milestone.changed")
    assert [(event[0], event[2]["change"]) for event in events] == [
        ("client.milestone.changed", "ADDED"),
        ("client.milestone.changed", "UPDATED"),
    ]
    assert "Draft storyboard" not in str(events)  # titles stay out of the audit log


# ---------------------------------------------------------------------- closing a project
async def test_a_project_closes_only_when_every_video_is_approved_and_paid(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client, dp_percent=100)
    path = f"{CLIENT_PROJECTS}/{project['id']}/complete"
    assert error_of(await sales.client.post(path, json={"expected_version": 1})) == (
        409,
        "PROJECT_NOT_FINISHED",
    )
    for video in await video_ids(admin_db, project["id"]):
        await studio_at(admin_db, owner, video, "APPROVED")
    assert error_of(await sales.client.post(path, json={"expected_version": 1})) == (
        409,
        "PROJECT_NOT_FINISHED",
    )  # approved, not paid
    amounts = await quote_amounts(admin_db, quote["id"])
    dp = await seed_invoice(admin_db, quote["id"], kind="DP", amount=amounts["dp"], issued_by=finance.user.id)
    await seed_payment(
        admin_db, dp, cash=amounts["dp"], recorded_by=sales.user.id, verified_by=finance.user.id
    )

    closed = await sales.client.post(path, json={"expected_version": 1})
    assert closed.status_code == 200, closed.text
    body = closed.json()
    assert (body["lifecycle"], body["stage"], body["completed_by"]["id"]) == (
        "COMPLETED",
        "SELESAI",
        str(sales.user.id),
    )
    assert error_of(await sales.client.post(path, json={"expected_version": body["version"]})) == (
        409,
        "PROJECT_NOT_OPEN",
    )
    late = await sales.client.post(
        f"{CLIENT_PROJECTS}/{project['id']}/milestones", json={"title": "Telat", "due_on": "2099-01-01"}
    )
    assert error_of(late) == (409, "PROJECT_NOT_OPEN")
    events = await client_events(admin_db, "client_project", project["id"], "client.project.completed")
    assert [(event[0], event[1]) for event in events] == [("client.project.completed", sales.user.id)]


async def test_only_project_editors_close_a_project(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    denied = await creative.client.post(
        f"{CLIENT_PROJECTS}/{project['id']}/complete", json={"expected_version": 1}
    )
    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, creative.user.id) == (
        "permission_denied",
        "client.project.complete",
        "clients.edit",
    )


# ---------------------------------------------------------------------- task links
async def test_sales_links_a_task_of_the_unit_to_one_project(
    harness: Harness,
    sales: Member,
    owner: Member,
    auditor: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    _, other = await accepted_project(harness, sales, owner, client)
    task = await create_task(sales.client, sales.unit, "Siapkan brief klien")
    path = f"{CLIENT_PROJECTS}/{project['id']}/tasks/{task['id']}"

    linked = await sales.client.post(path)
    assert linked.status_code == 200, linked.text
    assert linked.json()["tasks"] == [
        {"id": task["id"], "title": "Siapkan brief klien", "status": task["status"]}
    ]
    assert (await sales.client.post(path)).status_code == 200  # the same link again changes nothing
    elsewhere = await sales.client.post(f"{CLIENT_PROJECTS}/{other['id']}/tasks/{task['id']}")
    assert error_of(elsewhere) == (409, "TASK_ALREADY_LINKED")

    foreign = await create_task(outsider.client, outsider.unit)
    assert error_of(await sales.client.post(f"{CLIENT_PROJECTS}/{project['id']}/tasks/{foreign['id']}")) == (
        404,
        "NOT_FOUND",
    )
    denied = await auditor.client.delete(path)
    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, auditor.user.id) == (
        "permission_denied",
        "client.task.unlink",
        "clients.edit",
    )

    unlinked = await sales.client.delete(path)
    assert unlinked.status_code == 200, unlinked.text
    assert unlinked.json()["tasks"] == []
    assert error_of(await sales.client.delete(path)) == (404, "NOT_FOUND")
    events = await client_events(
        admin_db, "client_project", project["id"], "client.task.linked", "client.task.unlinked"
    )
    assert [(event[0], event[2]["task_id"]) for event in events] == [
        ("client.task.linked", task["id"]),
        ("client.task.unlinked", task["id"]),
    ]


async def test_a_task_linked_to_the_client_only_moves_to_its_project(
    harness: Harness,
    sales: Member,
    owner: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    stranger = await create_client(sales.client, sales.unit, display_name="Klien lain")
    mine = await create_task(sales.client, sales.unit, "Tautan klien")
    theirs = await create_task(sales.client, sales.unit, "Tautan klien lain")
    for task, client_id in ((mine, client["id"]), (theirs, stranger["id"])):
        await admin_db.execute(
            "INSERT INTO app.client_task_links (task_id, business_unit_id, client_id, linked_by, linked_at) "
            "VALUES ($1, $2, $3, $4, now())",
            uuid.UUID(task["id"]),
            sales.unit,
            uuid.UUID(client_id),
            sales.user.id,
        )
    path = f"{CLIENT_PROJECTS}/{project['id']}/tasks"
    moved = await sales.client.post(f"{path}/{mine['id']}")
    assert moved.status_code == 200, moved.text
    assert [task["id"] for task in moved.json()["tasks"]] == [mine["id"]]
    assert await admin_db.fetchval(
        "SELECT client_project_id FROM app.client_task_links WHERE task_id = $1", uuid.UUID(mine["id"])
    ) == uuid.UUID(project["id"])
    assert error_of(await sales.client.post(f"{path}/{theirs['id']}")) == (409, "TASK_ALREADY_LINKED")


async def test_a_project_holds_at_most_fifty_milestones(
    harness: Harness,
    sales: Member,
    owner: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    for number in range(50):
        await admin_db.execute(
            "INSERT INTO app.client_project_milestones (id, business_unit_id, client_project_id, title, "
            "due_on, created_by, created_at, updated_at, version) "
            "VALUES ($1, $2, $3, $4, '2099-01-01', $5, now(), now(), 1)",
            uuid.uuid4(),
            sales.unit,
            uuid.UUID(project["id"]),
            f"Milestone {number}",
            sales.user.id,
        )
    refused = await sales.client.post(
        f"{CLIENT_PROJECTS}/{project['id']}/milestones", json={"title": "Satu lagi", "due_on": "2099-01-02"}
    )
    assert error_of(refused) == (409, "TOO_MANY_MILESTONES")


async def test_the_board_pages_newest_first(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    _, older = await accepted_project(harness, sales, owner, client)
    _, newer = await accepted_project(harness, sales, owner, client)
    first = (await sales.client.get(CLIENT_PROJECTS, params={"limit": 1})).json()
    assert [item["id"] for item in first["items"]] == [newer["id"]]
    second = (
        await sales.client.get(CLIENT_PROJECTS, params={"limit": 1, "cursor": first["next_cursor"]})
    ).json()
    assert ([item["id"] for item in second["items"]], second["next_cursor"]) == ([older["id"]], None)


async def test_a_closed_project_refuses_changes_but_lets_a_task_go(
    harness: Harness,
    sales: Member,
    owner: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    linked = await create_task(sales.client, sales.unit, "Sudah tertaut")
    other = await create_task(sales.client, sales.unit, "Belum tertaut")
    path = f"{CLIENT_PROJECTS}/{project['id']}"
    assert (await sales.client.post(f"{path}/tasks/{linked['id']}")).status_code == 200
    await admin_db.execute(
        "UPDATE app.client_projects SET lifecycle = 'COMPLETED', completed_by = $2, completed_at = now() "
        "WHERE id = $1",
        uuid.UUID(project["id"]),
        sales.user.id,
    )
    video = (await project_of(sales, project))["videos"][0]
    assert error_of(await rename(sales, project, video, "Baru")) == (409, "PROJECT_NOT_OPEN")
    assert error_of(await sales.client.post(f"{path}/tasks/{other['id']}")) == (409, "PROJECT_NOT_OPEN")
    released = await sales.client.delete(f"{path}/tasks/{linked['id']}")
    assert released.status_code == 200, released.text
    assert released.json()["tasks"] == []

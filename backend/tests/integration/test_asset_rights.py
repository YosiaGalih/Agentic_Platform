"""``POST /api/v1/assets/{id}/rights``: confirming or revoking the right to use an upload, for the license
note the approver has read (docs/phase-2/DESIGN.md sections 5.5 and 14). Deliveries check these decisions
(M3); here only the decisions, their audit, and what resets them."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeededUser, SeedUser
from tests.support.agents import signed_in
from tests.support.assets import (
    ASSETS,
    asset_events,
    error_of,
    field_errors,
    insert_render_output,
    last_denial,
)
from tests.support.media import MP4_HEAD, Upload, Uploader

NOTE = "Lisensi diperiksa:\nrekaman sendiri tim produksi."
DECISIONS = ("asset.rights_confirmed", "asset.rights_revoked", "asset.rights_reset")


async def _upload(uploader: Uploader, license_note: str | None = "Rekaman sendiri di kebun.") -> Upload:
    data = MP4_HEAD + uuid.uuid4().bytes
    return await uploader.upload(
        data, "kebun.mp4", "video/mp4", "VIDEO", title="Pagi di kebun", license_note=license_note
    )


async def _version(client: httpx.AsyncClient, asset_id: uuid.UUID) -> int:
    response = await client.get(f"{ASSETS}/{asset_id}")
    assert response.status_code == 200, response.text
    return int(response.json()["version"])


async def _decide(
    client: httpx.AsyncClient, asset_id: uuid.UUID, decision: str, version: int, note: Any = NOTE
) -> httpx.Response:
    return await client.post(
        f"{ASSETS}/{asset_id}/rights", json={"decision": decision, "note": note, "expected_version": version}
    )


async def _rights_row(admin_db: asyncpg.Connection, asset_id: uuid.UUID) -> tuple[Any, ...]:
    row = await admin_db.fetchrow(
        "SELECT rights_status, rights_decided_by, rights_decided_at IS NOT NULL, rights_note "
        "FROM app.assets WHERE id = $1",
        asset_id,
    )
    assert row is not None
    return tuple(row)


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser) -> tuple[SeededUser, httpx.AsyncClient]:
    return await signed_in(harness, seed_user, "owner", ("owner", None))


async def test_an_approver_confirms_the_rights_of_an_upload_once(
    uploader: Uploader, owner: tuple[SeededUser, httpx.AsyncClient], admin_db: asyncpg.Connection
) -> None:
    approver, client = owner
    upload = await _upload(uploader)
    version = await _version(client, upload.asset_id)

    response = await _decide(client, upload.asset_id, "CONFIRM", version)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["rights_status"], body["version"], body["rights_note"]) == ("CONFIRMED", version + 1, NOTE)
    assert body["rights_decided_by"] == {"id": str(approver.id), "display_name": approver.display_name}
    assert body["rights_decided_at"] is not None
    assert await _rights_row(admin_db, upload.asset_id) == ("CONFIRMED", approver.id, True, NOTE)
    assert await asset_events(admin_db, upload.asset_id, *DECISIONS) == [
        # The decision and where the file came from; never the note.
        (
            "asset.rights_confirmed",
            approver.id,
            {"previous_status": "UNCONFIRMED", "source": "OWN", "version": version + 1},
        )
    ]
    # The creator sees the decision too.
    seen = (await uploader.client.get(f"{ASSETS}/{upload.asset_id}")).json()
    assert (seen["rights_status"], seen["rights_decided_by"]["id"]) == ("CONFIRMED", str(approver.id))

    again = await _decide(client, upload.asset_id, "CONFIRM", version + 1, note="Dikonfirmasi ulang.")

    assert again.status_code == 200, again.text
    assert (again.json()["version"], again.json()["rights_note"]) == (version + 1, NOTE)  # nothing changed
    assert len(await asset_events(admin_db, upload.asset_id, *DECISIONS)) == 1


async def test_revoking_confirmed_rights_is_recorded(
    uploader: Uploader, owner: tuple[SeededUser, httpx.AsyncClient], admin_db: asyncpg.Connection
) -> None:
    approver, client = owner
    upload = await _upload(uploader)
    confirmed = (
        await _decide(client, upload.asset_id, "CONFIRM", await _version(client, upload.asset_id))
    ).json()

    revoked = await _decide(client, upload.asset_id, "REVOKE", confirmed["version"], note="Lisensi berakhir.")

    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["rights_status"] == "REVOKED"
    assert await _rights_row(admin_db, upload.asset_id) == ("REVOKED", approver.id, True, "Lisensi berakhir.")
    events = await asset_events(admin_db, upload.asset_id, *DECISIONS)
    assert [(action, metadata["previous_status"]) for action, _, metadata in events] == [
        ("asset.rights_confirmed", "UNCONFIRMED"),
        ("asset.rights_revoked", "CONFIRMED"),
    ]


async def test_a_creative_operator_cannot_decide_rights(
    uploader: Uploader, admin_db: asyncpg.Connection
) -> None:
    upload = await _upload(uploader)

    response = await _decide(uploader.client, upload.asset_id, "CONFIRM", 1)

    assert error_of(response) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, uploader.user_id) == (
        "permission_denied",
        "asset.rights.decide",
        "creative.approve",
    )
    assert await _rights_row(admin_db, upload.asset_id) == ("UNCONFIRMED", None, False, None)


@pytest.mark.parametrize("role", ["viewer_auditor", "marketing_operator"])
async def test_readers_cannot_decide_rights(
    uploader: Uploader, harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, role: str
) -> None:
    upload = await _upload(uploader)
    reader, client = await signed_in(harness, seed_user, "reader", (role, "CLIENT_SERVICES"))

    for decision in ("CONFIRM", "REVOKE"):
        response = await _decide(client, upload.asset_id, decision, 1)
        assert error_of(response) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, reader.id) == (
        "permission_denied",
        "asset.rights.decide",
        "creative.approve",
    )
    assert await _rights_row(admin_db, upload.asset_id) == ("UNCONFIRMED", None, False, None)
    assert await asset_events(admin_db, upload.asset_id, *DECISIONS) == []


async def test_a_unit_administrator_decides_only_in_their_unit(
    uploader: Uploader, harness: Harness, seed_user: SeedUser
) -> None:
    upload = await _upload(uploader)
    _, local = await signed_in(harness, seed_user, "admin-cs", ("administrator", "CLIENT_SERVICES"))
    _, elsewhere = await signed_in(harness, seed_user, "admin-stock", ("administrator", "STOCK_VIDEO"))

    assert error_of(await _decide(elsewhere, upload.asset_id, "CONFIRM", 1)) == (404, "NOT_FOUND")
    assert (await _decide(local, upload.asset_id, "CONFIRM", 1)).status_code == 200


async def test_changing_the_license_note_puts_decided_rights_back_to_unconfirmed(
    uploader: Uploader, owner: tuple[SeededUser, httpx.AsyncClient], admin_db: asyncpg.Connection
) -> None:
    _, client = owner
    upload = await _upload(uploader)
    confirmed = (
        await _decide(client, upload.asset_id, "CONFIRM", await _version(client, upload.asset_id))
    ).json()
    url = f"{ASSETS}/{upload.asset_id}"

    titled = await uploader.client.patch(
        url, json={"expected_version": confirmed["version"], "title": "Kebun"}
    )
    assert titled.json()["rights_status"] == "CONFIRMED"  # another field: the decision stands
    noted = await uploader.client.patch(
        url, json={"expected_version": titled.json()["version"], "license_note": "Musik dari pustaka X."}
    )

    assert noted.status_code == 200, noted.text
    body = noted.json()
    assert (body["rights_status"], body["rights_decided_by"], body["rights_note"]) == (
        "UNCONFIRMED",
        None,
        None,
    )
    assert await _rights_row(admin_db, upload.asset_id) == ("UNCONFIRMED", None, False, None)
    events = await asset_events(admin_db, upload.asset_id, *DECISIONS)
    assert events[-1] == (
        "asset.rights_reset",
        uploader.user_id,
        {"previous_status": "CONFIRMED", "version": body["version"]},
    )


async def test_a_revocation_stands_when_the_license_note_changes(
    uploader: Uploader, owner: tuple[SeededUser, httpx.AsyncClient], admin_db: asyncpg.Connection
) -> None:
    # Only a decider undoes a revocation: an edit of the note by the uploader does not.
    approver, client = owner
    upload = await _upload(uploader)
    confirmed = (
        await _decide(client, upload.asset_id, "CONFIRM", await _version(client, upload.asset_id))
    ).json()
    revoked = (
        await _decide(client, upload.asset_id, "REVOKE", confirmed["version"], note="Lisensi berakhir.")
    ).json()

    noted = await uploader.client.patch(
        f"{ASSETS}/{upload.asset_id}",
        json={"expected_version": revoked["version"], "license_note": "Lisensi diperpanjang."},
    )

    assert noted.status_code == 200, noted.text
    body = noted.json()
    assert (body["rights_status"], body["rights_note"], body["license_note"]) == (
        "REVOKED",
        "Lisensi berakhir.",
        "Lisensi diperpanjang.",
    )
    assert body["rights_decided_by"]["id"] == str(approver.id)
    assert await _rights_row(admin_db, upload.asset_id) == ("REVOKED", approver.id, True, "Lisensi berakhir.")
    events = await asset_events(admin_db, upload.asset_id, *DECISIONS)
    assert [action for action, _, _ in events] == ["asset.rights_confirmed", "asset.rights_revoked"]


async def test_a_decision_on_a_license_note_the_approver_has_not_seen_is_a_conflict(
    uploader: Uploader, owner: tuple[SeededUser, httpx.AsyncClient], admin_db: asyncpg.Connection
) -> None:
    _, client = owner
    upload = await _upload(uploader)
    read_by_approver = await _version(client, upload.asset_id)
    changed = await uploader.client.patch(
        f"{ASSETS}/{upload.asset_id}",
        json={"expected_version": read_by_approver, "license_note": "Sebagian klip dari stok berlisensi."},
    )
    assert changed.status_code == 200, changed.text

    stale = await _decide(client, upload.asset_id, "CONFIRM", read_by_approver)

    assert error_of(stale) == (409, "VERSION_CONFLICT")
    assert await _rights_row(admin_db, upload.asset_id) == ("UNCONFIRMED", None, False, None)
    assert await asset_events(admin_db, upload.asset_id, *DECISIONS) == []


@pytest.mark.parametrize(
    ("note", "errors"),
    [
        ("   ", [("note", "too_short")]),
        ("\n\n", [("note", "too_short")]),
        (None, [("note", "string_type")]),
        ("n" * 501, [("note", "too_long")]),
        ("Aman " + chr(0x202E) + "txt.exe", [("note", "bidi_control_characters")]),
    ],
)
async def test_a_decision_needs_a_note(
    uploader: Uploader,
    owner: tuple[SeededUser, httpx.AsyncClient],
    admin_db: asyncpg.Connection,
    note: Any,
    errors: list[tuple[str, str]],
) -> None:
    _, client = owner
    upload = await _upload(uploader)

    assert field_errors(await _decide(client, upload.asset_id, "CONFIRM", 1, note=note)) == errors
    assert await _rights_row(admin_db, upload.asset_id) == ("UNCONFIRMED", None, False, None)


async def test_render_outputs_have_no_rights_of_their_own(
    owner: tuple[SeededUser, httpx.AsyncClient],
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    _, client = owner
    render = await insert_render_output(admin_db, business_units["CLIENT_SERVICES"])

    response = await _decide(client, render, "CONFIRM", 1)

    assert error_of(response) == (409, "RIGHTS_NOT_APPLICABLE")
    assert (
        await admin_db.fetchval("SELECT rights_status FROM app.assets WHERE id = $1", render) == "UNCONFIRMED"
    )


async def test_an_archived_upload_can_still_be_revoked(
    uploader: Uploader, owner: tuple[SeededUser, httpx.AsyncClient]
) -> None:
    _, client = owner
    upload = await _upload(uploader)
    archived = await uploader.client.post(
        f"{ASSETS}/{upload.asset_id}/archive", json={"reason": "Tidak dipakai"}
    )

    revoked = await _decide(
        client, upload.asset_id, "REVOKE", archived.json()["version"], note="Lisensi dicabut."
    )

    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["rights_status"] == "REVOKED"

"""``/api/v1/assets``: the library list (scope, filters, search, cursor), metadata edits with optimistic
locking, and archiving (docs/phase-2/DESIGN.md sections 5.5, 10 and 14). Assets are uploaded through the real
API and stay PROCESSING here: nothing in this file needs the media worker."""

from __future__ import annotations

import base64
import json
import uuid
from datetime import datetime
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.agents import signed_in
from tests.support.assets import ASSETS, asset_events, error_of, field_errors, last_denial
from tests.support.media import MP4_HEAD, Upload, Uploader
from tests.support.sandbox import FIXTURES


async def _video(uploader: Uploader, title: str, **kwargs: Any) -> Upload:
    data = MP4_HEAD + title.encode() + uuid.uuid4().bytes
    return await uploader.upload(
        data, f"klip-{uuid.uuid4().hex[:8]}.mp4", "video/mp4", "VIDEO", title=title, **kwargs
    )


async def _get(client: httpx.AsyncClient, asset_id: uuid.UUID) -> dict[str, Any]:
    response = await client.get(f"{ASSETS}/{asset_id}")
    assert response.status_code == 200, response.text
    return dict(response.json())


async def _patch(
    client: httpx.AsyncClient, asset_id: uuid.UUID, version: int, **changes: Any
) -> httpx.Response:
    return await client.patch(f"{ASSETS}/{asset_id}", json={"expected_version": version, **changes})


async def _ids(client: httpx.AsyncClient, **params: Any) -> set[str]:
    response = await client.get(ASSETS, params=params)
    assert response.status_code == 200, response.text
    return {item["id"] for item in response.json()["items"]}


# ---------------------------------------------------------------------- list
async def test_the_library_lists_the_newest_changes_first_one_page_at_a_time(uploader: Uploader) -> None:
    first = await _video(uploader, "Pagi di kebun")
    second = await _video(uploader, "Sore di kedai")
    third = await _video(uploader, "Malam di gudang")
    current = await _get(uploader.client, first.asset_id)
    edited = await _patch(uploader.client, first.asset_id, current["version"], description="Diedit")
    assert edited.status_code == 200, edited.text  # the oldest upload is now the newest change

    page = (await uploader.client.get(ASSETS, params={"limit": 2})).json()
    rest = (await uploader.client.get(ASSETS, params={"limit": 2, "cursor": page["next_cursor"]})).json()

    assert [item["id"] for item in page["items"]] == [str(first.asset_id), str(third.asset_id)]
    assert [item["id"] for item in rest["items"]] == [str(second.asset_id)]
    assert page["next_cursor"]
    assert rest["next_cursor"] is None
    item = page["items"][0]
    assert (item["status"], item["thumbnail"], item["created_by"]["id"]) == (
        "PROCESSING",
        None,  # nothing is signed for a file the worker has not accepted
        str(uploader.user_id),
    )
    assert item["latest_version"]["scan_status"] == "SCANNING"


async def test_kind_status_and_text_filters(uploader: Uploader) -> None:
    sale = await _video(uploader, "Diskon 50% kopi")
    image = await uploader.upload(
        (FIXTURES / "photo.png").read_bytes(), "etalase.png", "image/png", "IMAGE", title="Etalase_baru"
    )
    brewing = await _video(uploader, "Seduh manual")
    current = await _get(uploader.client, brewing.asset_id)
    assert (
        await _patch(uploader.client, brewing.asset_id, current["version"], tags=["Arabika", "V60"])
    ).is_success
    everything = {str(sale.asset_id), str(image.asset_id), str(brewing.asset_id)}

    assert await _ids(uploader.client, kind="IMAGE") == {str(image.asset_id)}
    assert await _ids(uploader.client, status="PROCESSING") == everything
    assert await _ids(uploader.client, status="READY") == set()
    assert await _ids(uploader.client, q="DISKON") == {str(sale.asset_id)}  # case-insensitive
    assert await _ids(uploader.client, q="arab") == {str(brewing.asset_id)}  # tags are searched too
    assert await _ids(uploader.client, q="  ") == everything  # blank is no filter
    # % and _ are characters to find, not wildcards.
    assert await _ids(uploader.client, q="50%") == {str(sale.asset_id)}
    assert await _ids(uploader.client, q="5%k") == set()
    assert await _ids(uploader.client, q="e_b") == {str(image.asset_id)}
    assert await _ids(uploader.client, q="l_s") == set()


async def test_invalid_list_parameters_are_field_errors(uploader: Uploader) -> None:
    client = uploader.client

    assert field_errors(await client.get(ASSETS, params={"q": "kopi" + chr(0)})) == [
        ("q", "control_characters")
    ]
    assert field_errors(await client.get(ASSETS, params={"q": "k" * 101})) == [("q", "too_long")]
    assert field_errors(await client.get(ASSETS, params={"cursor": "bukan-kursor"})) == [
        ("cursor", "invalid_cursor")
    ]
    # Well-formed base64 JSON holding the wrong values: a 400 too, never a 500 (more in test_pagination.py).
    for tampered in (
        {"t": "2026-12-12T12:00:00+00:00", "i": 5},
        {"t": "0001-01-01T00:00:00+01:00", "i": str(uuid.uuid4())},
        ["2026-12-12T12:00:00+00:00", str(uuid.uuid4())],
    ):
        cursor = base64.urlsafe_b64encode(json.dumps(tampered).encode()).rstrip(b"=").decode()
        assert field_errors(await client.get(ASSETS, params={"cursor": cursor})) == [
            ("cursor", "invalid_cursor")
        ]
    assert field_errors(await client.get(ASSETS, params={"kind": "DOCUMENT"}))[0][0] == "kind"
    assert field_errors(await client.get(ASSETS, params={"limit": 101}))[0][0] == "limit"


async def test_other_units_assets_are_not_found_and_naming_their_unit_is_denied(
    uploader: Uploader,
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    upload = await _video(uploader, "Rapat klien")
    stranger, client = await signed_in(harness, seed_user, "stock", ("creative_operator", "STOCK_VIDEO"))
    asset = f"{ASSETS}/{upload.asset_id}"

    assert await _ids(client) == set()
    for response in (
        await client.get(asset),
        await client.patch(asset, json={"expected_version": 1, "title": "Diambil alih"}),
        await client.post(f"{asset}/archive", json={"reason": "Dibersihkan"}),
        await client.post(
            f"{asset}/rights", json={"decision": "CONFIRM", "note": "Aman", "expected_version": 1}
        ),
        await client.get(f"{asset}/preview-url"),
        await client.post(f"{asset}/original-url", json={"purpose": "DOWNLOAD"}),
    ):
        assert error_of(response) == (404, "NOT_FOUND")
    denied = await client.get(ASSETS, params={"business_unit_id": str(business_units["CLIENT_SERVICES"])})
    assert error_of(denied) == (403, "SCOPE_DENIED")
    assert await last_denial(admin_db, stranger.id) == ("scope_denied", "asset.list", "assets.read")
    row = await admin_db.fetchrow(
        "SELECT title, archived_at, rights_status, version FROM app.assets WHERE id = $1", upload.asset_id
    )
    assert tuple(row) == ("Rapat klien", None, "UNCONFIRMED", 1)


async def test_without_asset_read_anywhere_every_asset_route_is_denied_and_audited(
    uploader: Uploader, harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    # The answer does not depend on the asset (a made-up id gets the same), so it is no oracle; unlike a
    # 404, the attempt is on the audit trail.
    upload = await _video(uploader, "Rapat klien")
    sales, client = await signed_in(harness, seed_user, "sales", ("sales_cs", "CLIENT_SERVICES"))

    assert error_of(await client.get(ASSETS)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, sales.id) == ("permission_denied", "asset.list", "assets.read")
    routes: list[tuple[str, str, str, dict[str, Any] | None]] = [
        ("asset.get", "GET", "", None),
        ("asset.metadata.update", "PATCH", "", {"expected_version": 1, "title": "Diambil alih"}),
        ("asset.archive", "POST", "/archive", {"reason": "Dibersihkan"}),
        (
            "asset.rights.decide",
            "POST",
            "/rights",
            {"decision": "CONFIRM", "note": "Ok", "expected_version": 1},
        ),
        ("asset.preview_url.issue", "GET", "/preview-url", None),
        ("asset.media_url.issue", "POST", "/original-url", {"purpose": "DOWNLOAD"}),
    ]
    for asset_id in (upload.asset_id, uuid.uuid4()):
        for action, method, suffix, body in routes:
            response = await client.request(method, f"{ASSETS}/{asset_id}{suffix}", json=body)
            assert error_of(response) == (403, "PERMISSION_DENIED"), action
            assert await last_denial(admin_db, sales.id) == ("permission_denied", action, "assets.read")
    row = await admin_db.fetchrow(
        "SELECT title, archived_at, rights_status, version FROM app.assets WHERE id = $1", upload.asset_id
    )
    assert tuple(row) == ("Rapat klien", None, "UNCONFIRMED", 1)


# ---------------------------------------------------------------------- metadata
async def test_an_edit_changes_only_the_fields_sent_and_bumps_the_version(
    uploader: Uploader, admin_db: asyncpg.Connection
) -> None:
    upload = await _video(uploader, "Pagi di kebun", license_note="Rekaman sendiri.")
    before = await _get(uploader.client, upload.asset_id)

    response = await _patch(
        uploader.client,
        upload.asset_id,
        before["version"],
        title="  Pagi di kebun kopi  ",
        tags=["Kebun", "", "kebun", " Pagi "],
    )

    assert response.status_code == 200, response.text
    after = response.json()
    assert (after["title"], after["tags"]) == ("Pagi di kebun kopi", ["Kebun", "Pagi"])
    assert (after["description"], after["license_note"], after["source"]) == (None, "Rekaman sendiri.", "OWN")
    assert after["version"] == before["version"] + 1
    assert datetime.fromisoformat(after["updated_at"]) > datetime.fromisoformat(before["updated_at"])
    assert await asset_events(admin_db, upload.asset_id, "asset.metadata.updated") == [
        # Which fields changed, never their text.
        (
            "asset.metadata.updated",
            uploader.user_id,
            {"changed": ["tags", "title"], "version": after["version"]},
        )
    ]

    cleared = await _patch(
        uploader.client, upload.asset_id, after["version"], description=None, license_note=None
    )
    assert cleared.status_code == 200, cleared.text
    assert (cleared.json()["license_note"], cleared.json()["version"]) == (None, after["version"] + 1)

    same = await _patch(
        uploader.client, upload.asset_id, cleared.json()["version"], title="Pagi di kebun kopi"
    )
    assert same.json()["version"] == cleared.json()["version"]  # nothing changed: no new version, no event
    assert len(await asset_events(admin_db, upload.asset_id, "asset.metadata.updated")) == 2


async def test_an_edit_against_a_stale_version_is_a_conflict(
    uploader: Uploader, admin_db: asyncpg.Connection
) -> None:
    upload = await _video(uploader, "Pagi di kebun")
    loaded = await _get(uploader.client, upload.asset_id)
    assert (await _patch(uploader.client, upload.asset_id, loaded["version"], title="Versi rekan")).is_success

    stale = await _patch(uploader.client, upload.asset_id, loaded["version"], title="Versi saya")

    assert error_of(stale) == (409, "VERSION_CONFLICT")
    assert (
        await admin_db.fetchval("SELECT title FROM app.assets WHERE id = $1", upload.asset_id)
        == "Versi rekan"
    )


@pytest.mark.parametrize(
    ("changes", "errors"),
    [
        ({"title": None}, [("title", "null_not_allowed")]),
        ({"tags": None}, [("tags", "null_not_allowed")]),
        ({}, [("body", "no_changes")]),
        ({"title": "   "}, [("title", "too_short")]),
        ({"title": "k" * 201}, [("title", "too_long")]),
        ({"title": "Kopi " + chr(0x202E) + "4pm.exe"}, [("title", "bidi_control_characters")]),
        ({"description": "d" * 2001}, [("description", "too_long")]),
        ({"license_note": "l" * 1001}, [("license_note", "too_long")]),
        ({"tags": [f"tag{i}" for i in range(11)]}, [("tags", "too_many")]),
        ({"tags": ["baris\nbaru"]}, [("tags.0", "control_characters")]),
        ({"tags": ["Arabika", "t" * 41]}, [("tags.1", "too_long")]),
        ({"source": "LICENSED"}, [("source", "extra_forbidden")]),
        ({"rights_status": "CONFIRMED"}, [("rights_status", "extra_forbidden")]),
    ],
)
async def test_invalid_edits_change_nothing(
    uploader: Uploader, admin_db: asyncpg.Connection, changes: dict[str, Any], errors: list[tuple[str, str]]
) -> None:
    upload = await _video(uploader, "Pagi di kebun")

    response = await _patch(uploader.client, upload.asset_id, 1, **changes)

    assert field_errors(response) == errors
    row = await admin_db.fetchrow(
        "SELECT title, tags, source, version FROM app.assets WHERE id = $1", upload.asset_id
    )
    assert tuple(row) == ("Pagi di kebun", [], "OWN", 1)
    assert await asset_events(admin_db, upload.asset_id, "asset.metadata.updated") == []


async def test_who_uploads_describes_assets_and_archives_only_with_the_permission_for_it(
    uploader: Uploader, harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    upload = await _video(uploader, "Pagi di kebun")
    marketer, client = await signed_in(
        harness, seed_user, "pemasaran", ("marketing_operator", "CLIENT_SERVICES")
    )
    edit = await _patch(client, upload.asset_id, 1, title="Pagi di kebun teh")
    assert (edit.status_code, edit.json()["title"]) == (200, "Pagi di kebun teh")

    archive = await client.post(f"{ASSETS}/{upload.asset_id}/archive", json={"reason": "Dibersihkan"})
    assert error_of(archive) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, marketer.id) == (
        "permission_denied",
        "asset.archive",
        "assets.archive",
    )


async def test_readers_cannot_edit_or_archive_and_are_audited(
    uploader: Uploader, harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    upload = await _video(uploader, "Pagi di kebun")
    reader, client = await signed_in(harness, seed_user, "reader", ("viewer_auditor", "CLIENT_SERVICES"))
    assert (await _get(client, upload.asset_id))["title"] == "Pagi di kebun"  # reading is allowed

    edit = await _patch(client, upload.asset_id, 1, title="Diubah pembaca")
    assert error_of(edit) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, reader.id) == (
        "permission_denied",
        "asset.metadata.update",
        "assets.upload",
    )

    archive = await client.post(f"{ASSETS}/{upload.asset_id}/archive", json={"reason": "Dibersihkan"})
    assert error_of(archive) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, reader.id) == ("permission_denied", "asset.archive", "assets.archive")

    row = await admin_db.fetchrow(
        "SELECT title, archived_at, version FROM app.assets WHERE id = $1", upload.asset_id
    )
    assert tuple(row) == ("Pagi di kebun", None, 1)


# ---------------------------------------------------------------------- archive
async def test_archiving_hides_the_asset_from_the_library_once(
    uploader: Uploader, admin_db: asyncpg.Connection
) -> None:
    old = await _video(uploader, "Rekaman lama")
    kept = await _video(uploader, "Rekaman baru")
    url = f"{ASSETS}/{old.asset_id}/archive"

    first = await uploader.client.post(url, json={"reason": "Sudah tidak dipakai"})
    again = await uploader.client.post(url, json={"reason": "Alasan lain"})

    assert first.status_code == 200, first.text
    archived = first.json()
    assert archived["archived_at"] is not None
    assert archived["version"] == 2
    assert (again.json()["archived_at"], again.json()["version"]) == (archived["archived_at"], 2)
    assert await _ids(uploader.client) == {str(kept.asset_id)}
    assert await _ids(uploader.client, include_archived="true") == {str(kept.asset_id), str(old.asset_id)}
    row = await admin_db.fetchrow(
        "SELECT archived_by, archive_reason FROM app.assets WHERE id = $1", old.asset_id
    )
    assert tuple(row) == (uploader.user_id, "Sudah tidak dipakai")  # the first reason stays
    assert await asset_events(admin_db, old.asset_id, "asset.archived") == [
        ("asset.archived", uploader.user_id, {"status": "PROCESSING", "version": 2})  # no reason text
    ]
    # An archived asset is still readable and its metadata can still be corrected.
    assert (await _patch(uploader.client, old.asset_id, 2, title="Rekaman lama (arsip)")).status_code == 200


async def test_an_archive_needs_a_reason(uploader: Uploader) -> None:
    upload = await _video(uploader, "Pagi di kebun")
    url = f"{ASSETS}/{upload.asset_id}/archive"

    assert field_errors(await uploader.client.post(url, json={"reason": "  "})) == [("reason", "too_short")]
    assert field_errors(await uploader.client.post(url, json={})) == [("reason", "missing")]
    assert field_errors(await uploader.client.post(url, json={"reason": "r" * 301})) == [
        ("reason", "too_long")
    ]

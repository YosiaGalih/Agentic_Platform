"""Private object storage against the test VersityGW (docs/phase-2/DESIGN.md section 4).

Signed URLs, the per-service access matrix, anonymous access and the media worker's object I/O, through
the production adapter (``ObjectStorage``) and provisioning code (``storage_admin``).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from app.infrastructure.storage import (
    BUCKETS,
    ObjectHead,
    ObjectNotFound,
    ObjectStorage,
    ObjectTooLarge,
    StorageUnavailable,
    content_disposition,
)
from app.infrastructure.storage_admin import StorageAccount, bucket_policies
from botocore.exceptions import ClientError
from mypy_boto3_s3 import S3Client
from pydantic import SecretStr

from tests.support.cli import run_cli
from tests.support.storage import TestStorage, credentials_of

MIB = 1024 * 1024
DENIED = {"AccessDenied", "403"}


def _key() -> str:
    return f"test/{uuid.uuid4()}"


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    # Like a browser: no AWS SDK, no proxy from the environment.
    async with httpx.AsyncClient(trust_env=False, timeout=30.0) as client:
        yield client


@pytest.fixture
def api(test_storage: TestStorage) -> ObjectStorage:
    return test_storage.storage(test_storage.api)


@pytest.fixture
def media(test_storage: TestStorage) -> ObjectStorage:
    return test_storage.storage(test_storage.media)


# ---------------------------------------------------------------------- signed uploads
async def test_signed_put_stores_exactly_the_declared_upload(
    api: ObjectStorage, media: ObjectStorage, http: httpx.AsyncClient
) -> None:
    key = _key()
    url = api.presign_put(BUCKETS.incoming, key, size=5, content_type="video/mp4", expires_in=60)
    assert urlsplit(url).path == f"/kbt-incoming/{key}"

    response = await http.put(url, content=b"12345", headers={"Content-Type": "video/mp4"})

    assert response.status_code == 200
    assert await media.head(BUCKETS.incoming, key) == ObjectHead(size=5, content_type="video/mp4")


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        pytest.param(b"1234567890", "video/mp4", id="larger body"),
        pytest.param(b"1234", "video/mp4", id="smaller body"),
        pytest.param(b"12345", "text/html", id="other content type"),
    ],
)
async def test_signed_put_refuses_another_size_or_type(
    api: ObjectStorage, media: ObjectStorage, http: httpx.AsyncClient, body: bytes, content_type: str
) -> None:
    key = _key()
    url = api.presign_put(BUCKETS.incoming, key, size=5, content_type="video/mp4", expires_in=60)

    response = await http.put(url, content=body, headers={"Content-Type": content_type})

    assert response.status_code == 403
    assert await media.head(BUCKETS.incoming, key) is None


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda url, key: url.replace(key, _key()), id="other key"),
        pytest.param(lambda url, key: url.replace("/kbt-incoming/", "/kbt-media/"), id="other bucket"),
        pytest.param(
            lambda url, key: url.replace("X-Amz-Expires=60", "X-Amz-Expires=600"), id="longer expiry"
        ),
    ],
)
async def test_signed_put_refuses_a_changed_url(
    api: ObjectStorage, http: httpx.AsyncClient, change: Callable[[str, str], str]
) -> None:
    key = _key()
    url = api.presign_put(BUCKETS.incoming, key, size=5, content_type="video/mp4", expires_in=60)
    changed = change(url, key)
    assert changed != url

    response = await http.put(changed, content=b"12345", headers={"Content-Type": "video/mp4"})

    assert response.status_code == 403


async def test_signed_put_refuses_an_expired_url(api: ObjectStorage, http: httpx.AsyncClient) -> None:
    url = api.presign_put(BUCKETS.incoming, _key(), size=5, content_type="video/mp4", expires_in=1)
    await asyncio.sleep(2.2)

    response = await http.put(url, content=b"12345", headers={"Content-Type": "video/mp4"})

    assert response.status_code == 403


async def test_an_upload_that_starts_in_time_may_finish_after_the_url_expires(
    api: ObjectStorage, media: ObjectStorage, http: httpx.AsyncClient
) -> None:
    """Review Focus 3: a 2 GiB upload over a slow line outlives its 5-minute URL. Storage checks the
    signature when the request starts, so the upload still succeeds."""
    key = _key()
    size = 3 * MIB
    # The signing time is cut to whole seconds, so a URL lives up to a second less than asked: with one
    # second, a URL signed late in a second had expired before the request started. Five leave at least four.
    expires_in = 5
    url = api.presign_put(BUCKETS.incoming, key, size=size, content_type="video/mp4", expires_in=expires_in)
    headers = {"Content-Type": "video/mp4", "Content-Length": str(size)}

    async def slow_body() -> AsyncIterator[bytes]:
        yield b"a" * MIB
        await asyncio.sleep(expires_in + 0.5)  # the URL expires while the body is still being sent
        yield b"b" * (2 * MIB)

    response = await http.put(url, content=slow_body(), headers=headers)

    assert response.status_code == 200
    assert await media.head(BUCKETS.incoming, key) == ObjectHead(size=size, content_type="video/mp4")


async def test_acl_headers_cannot_make_an_upload_public(
    api: ObjectStorage, test_storage: TestStorage, http: httpx.AsyncClient
) -> None:
    key = _key()
    url = api.presign_put(BUCKETS.incoming, key, size=5, content_type="video/mp4", expires_in=60)

    await http.put(url, content=b"12345", headers={"Content-Type": "video/mp4", "x-amz-acl": "public-read"})

    anonymous = await http.get(f"{test_storage.endpoint_url}/{BUCKETS.incoming}/{key}")
    assert anonymous.status_code == 403


# ---------------------------------------------------------------------- signed downloads
async def test_signed_get_serves_the_signed_type_and_disposition(
    api: ObjectStorage, media: ObjectStorage, http: httpx.AsyncClient, tmp_path: Path
) -> None:
    """Whatever type an object was stored with, the browser gets the type and disposition the API
    signed; a hostile file name cannot add a header."""
    key = _key()
    source = tmp_path / "source"
    source.write_bytes(b"<script>alert(1)</script>")
    await media.upload(BUCKETS.media, key, source, content_type="text/html")
    filename = 'naïve "x";\r\nSet-Cookie: a.mp4'

    url = api.presign_get(
        BUCKETS.media,
        key,
        expires_in=60,
        content_type="video/mp4",
        disposition="attachment",
        filename=filename,
    )
    response = await http.get(url)

    assert response.status_code == 200
    assert response.content == source.read_bytes()
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["content-disposition"] == content_disposition("attachment", filename)
    assert "set-cookie" not in response.headers


async def test_signed_get_refuses_a_changed_or_expired_url(
    api: ObjectStorage, media: ObjectStorage, http: httpx.AsyncClient, tmp_path: Path
) -> None:
    key = _key()
    source = tmp_path / "source"
    source.write_bytes(b"frame")
    await media.upload(BUCKETS.media, key, source, content_type="video/mp4")

    def sign(expires_in: int) -> str:
        return api.presign_get(
            BUCKETS.media,
            key,
            expires_in=expires_in,
            content_type="video/mp4",
            disposition="inline",
            filename=None,
        )

    other_key = await http.get(sign(60).replace(key, _key()))
    other_type = await http.get(sign(60).replace("video%2Fmp4", "text%2Fhtml"))
    expiring = sign(1)
    await asyncio.sleep(2.2)
    expired = await http.get(expiring)

    assert [other_key.status_code, other_type.status_code, expired.status_code] == [403, 403, 403]


# ---------------------------------------------------------------------- the access matrix (section 4)
def _operation(client: S3Client, operation: str, bucket: str, key: str) -> Callable[[], Any]:
    return {
        "put": lambda: client.put_object(Bucket=bucket, Key=_key(), Body=b"x", ContentType="video/mp4"),
        "get": lambda: client.get_object(Bucket=bucket, Key=key)["Body"].read(),
        "head": lambda: client.head_object(Bucket=bucket, Key=key),
        "delete": lambda: client.delete_object(Bucket=bucket, Key=key),
        "list": lambda: client.list_objects_v2(Bucket=bucket),
        "get-policy": lambda: client.get_bucket_policy(Bucket=bucket),
        "put-policy": lambda: client.put_bucket_policy(
            Bucket=bucket,
            Policy=json.dumps(bucket_policies(api="kbt-test-api", media="kbt-test-api")[bucket]),
        ),
        "delete-policy": lambda: client.delete_bucket_policy(Bucket=bucket),
    }[operation]


ALLOWED = {
    # (account, bucket): operations; everything else is denied.
    ("api", BUCKETS.incoming): {"put"},
    ("api", BUCKETS.media): {"get", "head"},
    ("api", BUCKETS.quarantine): set(),
    ("media", BUCKETS.incoming): {"get", "head", "delete"},
    ("media", BUCKETS.media): {"put", "get", "head", "delete"},  # delete: leftovers of a rejected version
    ("media", BUCKETS.quarantine): {"put", "delete"},  # delete: the 30-day retention purge (section 15)
}
OPERATIONS = ("put", "get", "head", "delete", "list", "get-policy", "put-policy", "delete-policy")


@pytest.mark.parametrize(
    ("who", "bucket", "operation"),
    [(who, bucket, op) for (who, bucket) in ALLOWED for op in OPERATIONS],
)
def test_each_service_account_has_exactly_the_section_4_grants(
    test_storage: TestStorage, who: str, bucket: str, operation: str
) -> None:
    root = test_storage.s3(test_storage.root)
    key = _key()
    root.put_object(Bucket=bucket, Key=key, Body=b"seed", ContentType="video/mp4")
    client = test_storage.s3(test_storage.api if who == "api" else test_storage.media)
    action = _operation(client, operation, bucket, key)

    if operation in ALLOWED[(who, bucket)]:
        action()
    else:
        with pytest.raises(ClientError) as denied:
            action()
        assert denied.value.response["Error"]["Code"] in DENIED
        assert root.head_object(Bucket=bucket, Key=key)["ContentLength"] == 4  # nothing was changed
    assert root.get_bucket_policy(Bucket=bucket)["Policy"]  # the policy is still in place


@pytest.mark.parametrize("who", ["api", "media"])
def test_service_accounts_cannot_create_or_list_buckets(test_storage: TestStorage, who: str) -> None:
    client = test_storage.s3(test_storage.api if who == "api" else test_storage.media)
    with pytest.raises(ClientError) as created:
        client.create_bucket(Bucket=f"kbt-extra-{uuid.uuid4().hex[:12]}")
    assert created.value.response["Error"]["Code"] in DENIED
    assert client.list_buckets().get("Buckets", []) == []


async def test_anonymous_requests_are_refused(test_storage: TestStorage, http: httpx.AsyncClient) -> None:
    root = test_storage.s3(test_storage.root)
    base = test_storage.endpoint_url
    statuses = []
    for bucket in (BUCKETS.incoming, BUCKETS.media, BUCKETS.quarantine):
        key = _key()
        root.put_object(Bucket=bucket, Key=key, Body=b"seed", ContentType="video/mp4")
        statuses += [
            (await http.get(f"{base}/{bucket}/{key}")).status_code,
            (await http.head(f"{base}/{bucket}/{key}")).status_code,
            (await http.put(f"{base}/{bucket}/{_key()}", content=b"x")).status_code,
            (await http.delete(f"{base}/{bucket}/{key}")).status_code,
            (await http.get(f"{base}/{bucket}")).status_code,
        ]
    statuses.append((await http.get(f"{base}/")).status_code)
    assert set(statuses) == {403}


# ---------------------------------------------------------------------- media worker I/O
async def test_media_worker_object_round_trip(media: ObjectStorage, tmp_path: Path) -> None:
    key = _key()
    source = tmp_path / "source.mp4"
    source.write_bytes(b"v" * (MIB + 7))

    await media.upload(BUCKETS.media, key, source, content_type="video/mp4")
    assert await media.head(BUCKETS.media, key) == ObjectHead(size=MIB + 7, content_type="video/mp4")

    copy = tmp_path / "copy.mp4"
    assert await media.download(BUCKETS.media, key, copy, max_bytes=MIB + 7) == MIB + 7
    assert copy.read_bytes() == source.read_bytes()

    await media.delete(BUCKETS.incoming, _key())  # already gone counts as removed
    upload = _key()
    await media.upload(BUCKETS.quarantine, upload, source, content_type="video/mp4")  # write-only
    assert await media.head(BUCKETS.incoming, _key()) is None


async def test_download_refuses_oversized_objects_and_keeps_nothing(
    media: ObjectStorage, tmp_path: Path
) -> None:
    key = _key()
    source = tmp_path / "source"
    source.write_bytes(b"x" * 1000)
    await media.upload(BUCKETS.media, key, source, content_type="video/mp4")
    target = tmp_path / "target"

    with pytest.raises(ObjectTooLarge):
        await media.download(BUCKETS.media, key, target, max_bytes=999)

    assert not target.exists()


async def test_download_never_overwrites_and_reports_missing_objects(
    media: ObjectStorage, tmp_path: Path
) -> None:
    key = _key()
    source = tmp_path / "source"
    source.write_bytes(b"new")
    await media.upload(BUCKETS.media, key, source, content_type="video/mp4")
    existing = tmp_path / "existing"
    existing.write_bytes(b"keep me")

    with pytest.raises(FileExistsError):
        await media.download(BUCKETS.media, key, existing, max_bytes=MIB)
    with pytest.raises(ObjectNotFound):
        await media.download(BUCKETS.incoming, _key(), tmp_path / "missing", max_bytes=MIB)

    assert existing.read_bytes() == b"keep me"
    assert not (tmp_path / "missing").exists()


async def test_unreachable_storage_is_an_error_never_a_missing_object(
    test_storage: TestStorage, tmp_path: Path
) -> None:
    down = ObjectStorage(
        endpoint_url="http://127.0.0.1:9",
        public_base_url="http://127.0.0.1:9",
        credentials=credentials_of(test_storage.media),
        region="us-east-1",
    )
    with pytest.raises(StorageUnavailable):
        await down.head(BUCKETS.incoming, _key())
    with pytest.raises(StorageUnavailable):
        await down.download(BUCKETS.incoming, _key(), tmp_path / "x", max_bytes=MIB)
    with pytest.raises(StorageUnavailable):
        await down.delete(BUCKETS.incoming, _key())
    assert not (tmp_path / "x").exists()


async def test_a_wrong_secret_is_an_error_never_a_missing_object(
    test_storage: TestStorage, tmp_path: Path
) -> None:
    wrong = test_storage.storage(
        StorageAccount(test_storage.media.access_key, SecretStr("not-the-media-secret-0123456789"))
    )
    with pytest.raises(StorageUnavailable):
        await wrong.head(BUCKETS.incoming, _key())
    with pytest.raises(StorageUnavailable):
        await wrong.download(BUCKETS.incoming, _key(), tmp_path / "x", max_bytes=MIB)


# ---------------------------------------------------------------------- provisioning (storage-init)
def test_provisioning_is_idempotent_and_applies_a_rotated_secret(test_storage: TestStorage) -> None:
    again = test_storage.provision()
    assert again.accounts == {"api": "updated", "media": "updated"}
    assert set(again.buckets.values()) == {"exists"}

    rotated = StorageAccount(test_storage.api.access_key, SecretStr("kbt-test-api-rotated-0123456789"))
    try:
        test_storage.provision(api=rotated)
        test_storage.s3(rotated).put_object(Bucket=BUCKETS.incoming, Key=_key(), Body=b"x")
        with pytest.raises(ClientError) as old_secret:
            test_storage.s3(test_storage.api).put_object(Bucket=BUCKETS.incoming, Key=_key(), Body=b"x")
        assert old_secret.value.response["Error"]["Code"] == "SignatureDoesNotMatch"
    finally:
        test_storage.provision()
    test_storage.s3(test_storage.api).put_object(Bucket=BUCKETS.incoming, Key=_key(), Body=b"x")


def _write_secrets(directory: Path, **values: str) -> Path:
    directory.mkdir()
    for name, value in values.items():
        (directory / name).write_text(value)
    return directory


def _cli_env(test_storage: TestStorage, secrets_dir: Path) -> dict[str, str]:
    return {
        "APP_ENV": "test",
        "KBT_SECRETS_DIR": str(secrets_dir),
        "STORAGE_ENDPOINT_URL": test_storage.endpoint_url,
        "STORAGE_ADMIN_URL": test_storage.admin_url,
    }


async def test_storage_init_command_provisions_without_printing_secrets(
    test_storage: TestStorage, tmp_path: Path
) -> None:
    values = {
        "storage_root_credentials": credentials_of(test_storage.root).get_secret_value(),
        "storage_api_credentials": credentials_of(test_storage.api).get_secret_value(),
        "storage_media_credentials": credentials_of(test_storage.media).get_secret_value(),
    }
    secrets_dir = _write_secrets(tmp_path / "secrets", **values)

    result = await run_cli("storage-init", env=_cli_env(test_storage, secrets_dir))

    assert result.code == 0, result.output
    assert result.report == {
        "command": "storage-init",
        "ok": True,
        "accounts": {"api": "updated", "media": "updated"},
        "buckets": {"kbt-incoming": "exists", "kbt-media": "exists", "kbt-quarantine": "exists"},
        "policies": ["kbt-incoming", "kbt-media", "kbt-quarantine"],
    }
    for value in values.values():
        assert value.partition(":")[2] not in result.output


@pytest.mark.parametrize(
    ("root", "problem"),
    [
        pytest.param(
            "kbt-test-root:wrong-root-secret-0123456789", "create account: HTTP 403", id="wrong root key"
        ),
        pytest.param("kbt-test-root", "STORAGE_ROOT_CREDENTIALS must be", id="no secret"),
    ],
)
async def test_storage_init_command_fails_closed_without_printing_secrets(
    test_storage: TestStorage, tmp_path: Path, root: str, problem: str
) -> None:
    api = credentials_of(test_storage.api).get_secret_value()
    secrets_dir = _write_secrets(
        tmp_path / "secrets",
        storage_root_credentials=root,
        storage_api_credentials=api,
        storage_media_credentials=credentials_of(test_storage.media).get_secret_value(),
    )

    result = await run_cli("storage-init", env=_cli_env(test_storage, secrets_dir))

    assert result.code == 1
    assert result.report["ok"] is False
    assert any(problem in item for item in result.report["problems"]), result.report
    assert "wrong-root-secret" not in result.output
    assert api.partition(":")[2] not in result.output

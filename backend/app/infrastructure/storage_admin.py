"""Provision private object storage (docs/phase-2/DESIGN.md section 4): one account per service, three
private buckets and their bucket policies.

``python -m app.cli storage-init`` runs this once per ``make up`` in the storage-init one-shot, the only
process besides storage itself that holds the root key. It is idempotent: an existing account gets its
secret applied again (that is how a rotated secret takes effect), existing buckets are kept, and every
bucket policy is replaced, so ``bucket_policies`` below is the whole access matrix. Buckets ignore ACLs
(storage runs with ``--noacl``), so the policies are the only grants besides the root account.

Accounts are managed through VersityGW's admin API, served on a separate port that the edge never
forwards: ``PATCH /create-user`` and ``PATCH /update-user?access=<key>`` with an XML body, signed with
SigV4 by the root account.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote

import httpx
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import SecretStr

from app.core.config import storage_credentials_pair
from app.infrastructure.storage import BUCKETS, s3_client
from app.infrastructure.tls import trust

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

ACCESS_KEY = re.compile(r"^[A-Za-z0-9-]{3,64}$")
SECRET = re.compile(r"^[A-Za-z0-9+/=._-]{16,128}$")
_ERROR_CODE = re.compile(r"<Code>([A-Za-z0-9.]{1,64})</Code>")
_POLICY_VERSION = "2012-10-17"


class StorageProvisionError(RuntimeError):
    """Provisioning failed. Messages name the step and an error code, never a key or a secret."""


@dataclass(frozen=True, slots=True)
class StorageAccount:
    access_key: str
    secret: SecretStr = field(repr=False)

    @classmethod
    def parse(cls, value: SecretStr, *, name: str) -> StorageAccount:
        access_key, secret = storage_credentials_pair(value)
        if not ACCESS_KEY.fullmatch(access_key) or not SECRET.fullmatch(secret):
            raise StorageProvisionError(
                f"{name} must be '<access_key>:<secret>': an access key of 3-64 letters, digits or '-', "
                "and a secret of 16-128 letters, digits or + / = . _ -"
            )
        return cls(access_key=access_key, secret=SecretStr(secret))


@dataclass(frozen=True, slots=True)
class ProvisionReport:
    accounts: dict[str, Literal["created", "updated"]]
    buckets: dict[str, Literal["created", "exists"]]
    policies: tuple[str, ...]


def bucket_policies(*, api: str, media: str) -> dict[str, dict[str, Any]]:
    """The access matrix of DESIGN section 4, one policy per bucket. The API account only signs URLs:
    browsers PUT uploads into incoming and GET media through it, nothing else (no list, no delete, no
    read of unscanned files). The media worker reads and removes uploads, writes, reads and removes media
    (what an unrecorded attempt left for a version that was then rejected or quarantined), and can write
    into quarantine and remove from it (the 30-day retention of section 15), never read it back."""
    grants: Mapping[str, tuple[tuple[str, str, tuple[str, ...]], ...]] = {
        BUCKETS.incoming: (
            ("ApiSignsUploads", api, ("s3:PutObject",)),
            ("MediaWorkerIngests", media, ("s3:GetObject", "s3:DeleteObject")),
        ),
        BUCKETS.media: (
            ("ApiSignsDownloads", api, ("s3:GetObject",)),
            ("MediaWorkerStores", media, ("s3:GetObject", "s3:PutObject", "s3:DeleteObject")),
        ),
        BUCKETS.quarantine: (("MediaWorkerQuarantines", media, ("s3:PutObject", "s3:DeleteObject")),),
    }
    return {
        bucket: {
            "Version": _POLICY_VERSION,
            "Statement": [
                {
                    "Sid": sid,
                    "Effect": "Allow",
                    "Principal": {"AWS": [principal]},
                    "Action": list(actions),
                    "Resource": [f"arn:aws:s3:::{bucket}/*"],
                }
                for sid, principal, actions in statements
            ],
        }
        for bucket, statements in grants.items()
    }


def provision(
    *,
    endpoint_url: str,
    admin_url: str,
    region: str,
    root: StorageAccount,
    api: StorageAccount,
    media: StorageAccount,
    wait_seconds: float = 60.0,
    ca_file: str | None = None,
) -> ProvisionReport:
    keys = {root.access_key, api.access_key, media.access_key}
    if len(keys) != 3:
        raise StorageProvisionError("the root, api and media accounts must have different access keys")
    with httpx.Client(timeout=10.0, trust_env=False, follow_redirects=False, verify=trust(ca_file)) as http:
        _wait_until_healthy(http, endpoint_url, wait_seconds)
        admin = _AdminApi(http, admin_url, root, region)
        accounts = {"api": admin.upsert_account(api), "media": admin.upsert_account(media)}
    s3 = _client(endpoint_url, root, region)
    buckets = {
        bucket: _ensure_bucket(s3, bucket) for bucket in (BUCKETS.incoming, BUCKETS.media, BUCKETS.quarantine)
    }
    policies = bucket_policies(api=api.access_key, media=media.access_key)
    for bucket, policy in policies.items():
        try:
            s3.put_bucket_policy(Bucket=bucket, Policy=json.dumps(policy, separators=(",", ":")))
        except (ClientError, BotoCoreError) as error:
            raise StorageProvisionError(f"bucket policy {bucket}: {_code(error)}") from None
    return ProvisionReport(accounts=accounts, buckets=buckets, policies=tuple(policies))


class _AdminApi:
    def __init__(self, http: httpx.Client, base_url: str, root: StorageAccount, region: str) -> None:
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._credentials = Credentials(root.access_key, root.secret.get_secret_value())
        self._region = region

    def upsert_account(self, account: StorageAccount) -> Literal["created", "updated"]:
        secret = html.escape(account.secret.get_secret_value())
        status, code = self._patch(
            "/create-user",
            f"<Account><Access>{html.escape(account.access_key)}</Access><Secret>{secret}</Secret>"
            "<Role>user</Role><UserID>0</UserID><GroupID>0</GroupID><ProjectID>0</ProjectID>"
            "<SessionToken></SessionToken><IsSession>false</IsSession><Arn></Arn><RoleArn></RoleArn>"
            "</Account>",
        )
        if status in (200, 201):
            return "created"
        if status != 409 or code != "XAdminUserExists":
            raise StorageProvisionError(f"create account: HTTP {status} {code}")
        status, code = self._patch(
            "/update-user?access=" + quote(account.access_key, safe=""),
            f"<MutableProps><Secret>{secret}</Secret><Role>user</Role></MutableProps>",
        )
        if status != 200:
            raise StorageProvisionError(f"update account: HTTP {status} {code}")
        return "updated"

    def _patch(self, path: str, body: str) -> tuple[int, str]:
        data = body.encode("utf-8")
        url = self._base_url + path
        request = AWSRequest(
            method="PATCH",
            url=url,
            data=data,
            headers={"X-Amz-Content-Sha256": hashlib.sha256(data).hexdigest()},
        )
        SigV4Auth(self._credentials, "s3", self._region).add_auth(request)
        try:
            response = self._http.request("PATCH", url, content=data, headers=dict(request.headers.items()))
        except httpx.HTTPError as error:
            raise StorageProvisionError(f"admin API unreachable: {type(error).__name__}") from None
        match = _ERROR_CODE.search(response.text[:4096])
        return response.status_code, match.group(1) if match else ""


def _wait_until_healthy(http: httpx.Client, endpoint_url: str, wait_seconds: float) -> None:
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            if http.get(endpoint_url.rstrip("/") + "/health").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        if time.monotonic() >= deadline:
            raise StorageProvisionError("storage did not become healthy")
        time.sleep(1.0)


def _client(endpoint_url: str, account: StorageAccount, region: str) -> S3Client:
    return s3_client(
        endpoint_url, access_key=account.access_key, secret=account.secret.get_secret_value(), region=region
    )


def _ensure_bucket(s3: S3Client, bucket: str) -> Literal["created", "exists"]:
    try:
        s3.create_bucket(Bucket=bucket)
    except ClientError as error:
        if _code(error) in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
            return "exists"
        raise StorageProvisionError(f"create bucket {bucket}: {_code(error)}") from None
    except BotoCoreError as error:
        raise StorageProvisionError(f"create bucket {bucket}: {_code(error)}") from None
    return "created"


def _code(error: ClientError | BotoCoreError) -> str:
    if isinstance(error, ClientError):
        return str(error.response.get("Error", {}).get("Code", "unknown"))
    return type(error).__name__

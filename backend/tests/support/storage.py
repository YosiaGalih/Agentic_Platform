"""The disposable object storage of the test suite (``scripts/test-media-services.sh``).

The script starts VersityGW with a fixed root key; ``TestStorage.provision`` creates the api and media
accounts, the buckets and the bucket policies through the production code (``storage_admin``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.infrastructure.storage import ObjectStorage, s3_client
from app.infrastructure.storage_admin import ProvisionReport, StorageAccount, provision
from pydantic import SecretStr

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

S3_URL = os.environ.get("TEST_S3_URL", "http://127.0.0.1:57070")
S3_ADMIN_URL = os.environ.get("TEST_S3_ADMIN_URL", "http://127.0.0.1:57071")
CLAMD_ADDR = os.environ.get("TEST_CLAMD_ADDR", "127.0.0.1:53310")
REGION = "us-east-1"
# Keys of the disposable test container only (the script starts it with this root key).
ROOT_CREDENTIALS = os.environ.get("TEST_S3_ROOT_CREDENTIALS", "kbt-test-root:kbt-test-root-secret-0123456789")
API_CREDENTIALS = "kbt-test-api:kbt-test-api-secret-0123456789"
MEDIA_CREDENTIALS = "kbt-test-media:kbt-test-media-secret-0123456789"


def account(credentials: str, name: str) -> StorageAccount:
    return StorageAccount.parse(SecretStr(credentials), name=name)


def credentials_of(storage_account: StorageAccount) -> SecretStr:
    return SecretStr(f"{storage_account.access_key}:{storage_account.secret.get_secret_value()}")


@dataclass(frozen=True)
class TestStorage:
    __test__ = False  # a fixture value, not a test class

    endpoint_url: str
    admin_url: str
    root: StorageAccount
    api: StorageAccount
    media: StorageAccount

    @classmethod
    def default(cls) -> TestStorage:
        return cls(
            endpoint_url=S3_URL,
            admin_url=S3_ADMIN_URL,
            root=account(ROOT_CREDENTIALS, "root"),
            api=account(API_CREDENTIALS, "api"),
            media=account(MEDIA_CREDENTIALS, "media"),
        )

    def provision(
        self, *, api: StorageAccount | None = None, media: StorageAccount | None = None
    ) -> ProvisionReport:
        return provision(
            endpoint_url=self.endpoint_url,
            admin_url=self.admin_url,
            region=REGION,
            root=self.root,
            api=api or self.api,
            media=media or self.media,
            wait_seconds=10,
        )

    def storage(self, storage_account: StorageAccount) -> ObjectStorage:
        """The adapter as a service uses it; signed URLs point straight at the test storage."""
        return ObjectStorage(
            endpoint_url=self.endpoint_url,
            public_base_url=self.endpoint_url,
            credentials=credentials_of(storage_account),
            region=REGION,
        )

    def s3(self, storage_account: StorageAccount) -> S3Client:
        """A raw S3 client (permission checks beyond what the adapter exposes), without retries."""
        return s3_client(
            self.endpoint_url,
            access_key=storage_account.access_key,
            secret=storage_account.secret.get_secret_value(),
            region=REGION,
            attempts=1,
        )

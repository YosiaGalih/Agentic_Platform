"""storage-init without a storage server: settings fail closed, account format, the access matrix
(the same matrix runs against VersityGW in tests/integration/test_storage.py), and no secret in any
message."""

from __future__ import annotations

from typing import Any

import pytest
from app.core.config import ConfigurationError, StorageInitSettings
from app.infrastructure.storage_admin import (
    StorageAccount,
    StorageProvisionError,
    bucket_policies,
    provision,
)
from pydantic import SecretStr

ROOT = "kbt-root:Root-Secret-7f3c9a1e55b2"
API = "kbt-api:Api-Secret-4b7d9e2f1a9c"
MEDIA = "kbt-media:Media-Secret-8e2a6c4b0d1f"


def _init(**overrides: Any) -> StorageInitSettings:
    values: dict[str, Any] = {
        "app_env": "local",
        "storage_endpoint_url": "http://storage:7070",
        "storage_admin_url": "http://storage:7071",
        "storage_root_credentials": ROOT,
        "storage_api_credentials": API,
        "storage_media_credentials": MEDIA,
    }
    values.update(overrides)
    return StorageInitSettings(**values)


def test_local_storage_init_settings_are_valid() -> None:
    assert _init().ensure_valid().storage_region == "us-east-1"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"storage_root_credentials": "no-separator"}, "STORAGE_ROOT_CREDENTIALS"),
        ({"storage_api_credentials": ":no-access-key-1234567"}, "STORAGE_API_CREDENTIALS"),
        ({"storage_media_credentials": "kbt-media:"}, "STORAGE_MEDIA_CREDENTIALS"),
        ({"storage_admin_url": "storage:7071"}, "STORAGE_ADMIN_URL"),
        ({"storage_endpoint_url": "http://storage:7070/kbt-media"}, "STORAGE_ENDPOINT_URL"),
        ({"app_env": "production"}, "https"),
        (
            {
                "app_env": "production",
                "storage_endpoint_url": "https://storage.internal",
                "storage_admin_url": "https://storage.internal:7071",
                "storage_media_credentials": "kbt-media:short",
            },
            "STORAGE_MEDIA_CREDENTIALS secret must be at least 16",
        ),
    ],
)
def test_unsafe_storage_init_settings_fail_closed(overrides: dict[str, Any], expected: str) -> None:
    with pytest.raises(ConfigurationError) as excinfo:
        _init(**overrides).ensure_valid()
    assert any(expected in problem for problem in excinfo.value.problems), excinfo.value.problems


def test_storage_init_problems_never_contain_a_secret() -> None:
    settings = _init(app_env="production", storage_api_credentials="kbt-api:changeme-0123456789")
    rendered = repr(settings) + repr(settings.problems())
    for secret in ("Root-Secret-7f3c9a1e55b2", "changeme-0123456789", "Media-Secret-8e2a6c4b0d1f"):
        assert secret not in rendered


@pytest.mark.parametrize(
    "value",
    [
        "kbt api:Api-Secret-4b7d9e2f1a9c",
        "kbt-api:<Secret>&-4b7d9e2f1a9c",
        "kbt-api:short",
        "k:Api-Secret-4b7d9e2f",
    ],
)
def test_account_format_is_checked_without_echoing_the_secret(value: str) -> None:
    with pytest.raises(StorageProvisionError) as excinfo:
        StorageAccount.parse(SecretStr(value), name="api")
    assert value.partition(":")[2] not in str(excinfo.value)


def test_accounts_never_show_their_secret() -> None:
    account = StorageAccount.parse(SecretStr(API), name="api")
    assert account.access_key == "kbt-api"
    assert "Api-Secret" not in repr(account)


def test_provision_refuses_one_key_for_two_services_before_any_request() -> None:
    root = StorageAccount.parse(SecretStr(ROOT), name="root")
    api = StorageAccount.parse(SecretStr(API), name="api")
    with pytest.raises(StorageProvisionError, match="different access keys"):
        provision(
            endpoint_url="http://127.0.0.1:9",  # nothing listens: the check comes first
            admin_url="http://127.0.0.1:9",
            region="us-east-1",
            root=root,
            api=api,
            media=api,
        )


def test_bucket_policies_are_exactly_the_section_4_matrix() -> None:
    policies = bucket_policies(api="kbt-api", media="kbt-media")
    grants = {
        (bucket, statement["Principal"]["AWS"][0], action)
        for bucket, policy in policies.items()
        for statement in policy["Statement"]
        for action in statement["Action"]
    }
    assert grants == {
        ("kbt-incoming", "kbt-api", "s3:PutObject"),
        ("kbt-incoming", "kbt-media", "s3:GetObject"),
        ("kbt-incoming", "kbt-media", "s3:DeleteObject"),
        ("kbt-media", "kbt-api", "s3:GetObject"),
        ("kbt-media", "kbt-media", "s3:GetObject"),
        ("kbt-media", "kbt-media", "s3:PutObject"),
        (
            "kbt-media",
            "kbt-media",
            "s3:DeleteObject",
        ),  # what an unrecorded attempt left for a rejected version
        ("kbt-quarantine", "kbt-media", "s3:PutObject"),
        ("kbt-quarantine", "kbt-media", "s3:DeleteObject"),  # 30-day retention (section 15); never GetObject
    }
    for bucket, policy in policies.items():
        for statement in policy["Statement"]:
            assert statement["Effect"] == "Allow"
            assert statement["Resource"] == [f"arn:aws:s3:::{bucket}/*"]  # objects only, never the bucket

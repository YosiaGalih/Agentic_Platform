"""Fixtures of the media worker's integration tests (helpers in ``tests/support/media.py``)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from app.core.clock import OffsetClock
from app.domains.media.context import MediaContext
from app.media_worker import build_context

from tests.conftest import Harness, SeedUser, TestDatabase
from tests.support.agents import signed_in
from tests.support.media import Factory, Uploader, media_settings
from tests.support.storage import TestStorage


@pytest.fixture
async def make_context(test_database: TestDatabase, test_storage: TestStorage) -> AsyncIterator[Factory]:
    """A media worker's context on the test services; ``overrides`` change its settings."""
    created: list[MediaContext] = []

    def factory(**overrides: Any) -> MediaContext:
        ctx = build_context(media_settings(test_database, **overrides), clock=OffsetClock())
        created.append(ctx)
        return ctx

    yield factory
    for ctx in created:
        await ctx.database.dispose()


@pytest.fixture
async def uploader(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], test_storage: TestStorage
) -> Uploader:
    user, client = await signed_in(harness, seed_user, "creative", ("creative_operator", "CLIENT_SERVICES"))
    return Uploader(client, user.id, business_units["CLIENT_SERVICES"], test_storage)

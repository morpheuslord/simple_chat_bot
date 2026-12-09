"""Fixtures for the abuse package tests (real Redis, frozen clock)."""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio

sys.path.insert(0, str(Path(__file__).parent))
import w1_fakes

w1_fakes.install()

from scb_core.clock import FrozenClock  # noqa: E402
from scb_core.redis_store import RedisStore  # noqa: E402

TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:56379/5")


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock()


@pytest_asyncio.fixture(loop_scope="function")
async def redis_store() -> AsyncIterator[RedisStore]:
    store = RedisStore(TEST_REDIS_URL)
    await store.client.flushdb()
    yield store
    await store.client.flushdb()
    await store.client.aclose()

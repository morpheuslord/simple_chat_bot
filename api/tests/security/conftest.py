"""Fixtures for the gateway security tests (real Redis, frozen clock)."""

from __future__ import annotations

import importlib.util
import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio

_FAKES = Path(__file__).parents[3] / "core" / "tests" / "abuse" / "w1_fakes.py"
_spec = importlib.util.spec_from_file_location("w1_fakes", _FAKES)
assert _spec and _spec.loader
if "w1_fakes" not in sys.modules:
    sys.modules["w1_fakes"] = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(sys.modules["w1_fakes"])
sys.modules["w1_fakes"].install()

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

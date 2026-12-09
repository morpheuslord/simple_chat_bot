"""Shared pytest fixtures for every Python package in the repo.

Loaded from the root conftest.py. Point the fixtures at your own database
and Redis index with TEST_DATABASE_URL and TEST_REDIS_URL.
"""

import base64
import os
import tempfile
from collections.abc import AsyncIterator

import pytest

from scb_core.clock import FrozenClock
from scb_core.redis_store import RedisStore
from scb_core.settings import AppSettings, Environment

DEFAULT_TEST_DATABASE_URL = "postgresql+asyncpg://scb:scb@localhost:55432/scb_test"
DEFAULT_TEST_REDIS_URL = "redis://localhost:56379/15"
# A fixed, test-only master key. Never use it anywhere real.
TEST_MASTER_KEY = base64.b64encode(b"scb-test-master-key-32-bytes!!!!").decode()


@pytest.fixture(scope="session")
def settings() -> AppSettings:
    """Settings for tests, independent of the developer's real environment."""
    return AppSettings(
        environment=Environment.TEST,
        database_url=os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL),
        redis_url=os.environ.get("TEST_REDIS_URL", DEFAULT_TEST_REDIS_URL),
        app_master_key=TEST_MASTER_KEY,
        chat_domain="chat.test.example",
        # Cloudflare's published always-pass Turnstile test keys.
        turnstile_site_key="1x00000000000000000000AA",
        turnstile_secret_key="1x0000000000000000000000000000000AA",  # noqa: S106
        media_dir=os.path.join(tempfile.gettempdir(), "scb-test-media"),
    )


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock()


@pytest.fixture
async def redis_store(settings: AppSettings) -> AsyncIterator[RedisStore]:
    """A RedisStore on the test Redis index, emptied before each test."""
    store = RedisStore(settings.redis_url)
    await store.client.flushdb()
    yield store
    await store.close()

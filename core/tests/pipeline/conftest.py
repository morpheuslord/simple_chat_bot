"""Shared fixtures for the model layer tests. Real model calls are blocked."""

from __future__ import annotations

import os
from uuid import UUID, uuid4

import pytest
from pydantic_ai import models
from scb_core.llm.providers import ProviderConfig

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
models.ALLOW_MODEL_REQUESTS = False


class InMemoryProviders:
    """A ProviderSource backed by a dict."""

    def __init__(self, *configs: ProviderConfig) -> None:
        self.configs = {c.id: c for c in configs}
        self.lookups = 0

    async def get(self, provider_id: UUID) -> ProviderConfig | None:
        self.lookups += 1
        return self.configs.get(provider_id)


@pytest.fixture
def provider_id() -> UUID:
    return uuid4()

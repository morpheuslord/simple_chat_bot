"""Provider configuration as the model layer sees it (already decrypted)."""

from __future__ import annotations

from enum import StrEnum
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, SecretStr


class ProviderKind(StrEnum):
    """Every provider kind the `providers` table allows."""

    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    GROQ = "groq"
    MISTRAL = "mistral"
    OPENROUTER = "openrouter"
    BEDROCK = "bedrock"
    OLLAMA = "ollama"
    OPENAI_COMPATIBLE = "openai_compatible"


class ProviderCredentials(BaseModel):
    """What sits inside the sealed `providers.credentials` blob, as JSON.

    Most providers only need `api_key`. Bedrock uses the AWS fields (or an
    `api_key` for Bedrock API keys). Ollama usually needs nothing.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    api_key: SecretStr | None = None
    aws_access_key_id: str | None = None
    aws_secret_access_key: SecretStr | None = None
    aws_session_token: SecretStr | None = None
    region: str | None = None


class ProviderConfig(BaseModel):
    """One configured provider, ready to build models from.

    `revision` changes whenever the provider row changes (its `updated_at`),
    so cached model objects built from an older version are not reused.
    """

    model_config = ConfigDict(frozen=True)

    id: UUID
    kind: ProviderKind
    name: str = ""
    base_url: str | None = None
    credentials: ProviderCredentials = ProviderCredentials()
    enabled: bool = True
    revision: str = ""


class ProviderSource(Protocol):
    """Looks up decrypted provider configs by id."""

    async def get(self, provider_id: UUID) -> ProviderConfig | None: ...

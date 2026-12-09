"""Provider configuration as the model layer sees it (already decrypted)."""

from __future__ import annotations

import json
import logging
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, SecretStr

from scb_core.crypto import DecryptionError, SecretBox
from scb_core.db import Database
from scb_core.db.enums import ProviderKind
from scb_core.db.models import Provider

logger = logging.getLogger(__name__)


class ProviderCredentials(BaseModel):
    """What sits inside the sealed `providers.credentials` blob, as JSON.

    The field names are the ones the admin API accepts. Most providers only
    need `api_key`. Bedrock uses the AWS fields (or an `api_key` for Bedrock
    API keys). Ollama usually needs nothing.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    api_key: SecretStr | None = None
    access_key_id: str | None = None
    secret_access_key: SecretStr | None = None
    session_token: SecretStr | None = None
    region: str | None = None

    def field_names(self) -> list[str]:
        """Names of the fields that hold a value (never the values)."""
        return sorted(name for name, value in self if value is not None)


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


class ProviderCredentialSealer:
    """The one place that knows how provider credentials are sealed.

    Credentials are stored as JSON sealed by `SecretBox`, bound to the
    provider row id, so a sealed blob copied into another row won't open.
    The admin API writes with `seal`; the model layer reads with `open`.
    There is no other format: anything that can't be opened here is unusable.
    """

    def __init__(self, box: SecretBox) -> None:
        self._box = box

    def seal(self, provider_id: UUID, credentials: ProviderCredentials) -> bytes:
        plain = {
            name: value.get_secret_value() if isinstance(value, SecretStr) else value
            for name, value in credentials
            if value is not None
        }
        return self._box.seal(json.dumps(plain).encode(), self._context(provider_id))

    def open(self, provider_id: UUID, sealed: bytes) -> ProviderCredentials:
        """Raises `DecryptionError` or `ValueError` when the blob is unusable."""
        raw = self._box.open(sealed, self._context(provider_id))
        return ProviderCredentials.model_validate_json(raw)

    @staticmethod
    def _context(provider_id: UUID) -> bytes:
        return b"providers:" + str(provider_id).encode()


class ProviderStore:
    """Reads provider rows from Postgres and opens their credentials."""

    def __init__(self, database: Database, sealer: ProviderCredentialSealer) -> None:
        self._database = database
        self._sealer = sealer

    async def get(self, provider_id: UUID) -> ProviderConfig | None:
        async with self._database.session() as session:
            row = await session.get(Provider, provider_id)
        if row is None:
            return None
        try:
            credentials = self._sealer.open(row.id, row.credentials)
        except (DecryptionError, ValueError):
            # Sealed under another master key or tampered with: unusable.
            logger.warning("provider credentials could not be opened")
            return None
        return ProviderConfig(
            id=row.id,
            kind=ProviderKind(row.kind),
            name=row.name,
            base_url=row.base_url,
            credentials=credentials,
            enabled=row.enabled,
            revision=row.updated_at.isoformat(),
        )

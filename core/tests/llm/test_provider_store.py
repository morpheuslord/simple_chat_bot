"""ProviderStore, ProviderCredentialSealer and PriceTable against real Postgres."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import SecretStr
from scb_core.bots import ModelRef
from scb_core.clock import FrozenClock
from scb_core.crypto import DecryptionError, KeyDerivation, SecretBox
from scb_core.db import Database
from scb_core.db.enums import PriceSource, ProviderKind, UsageStage
from scb_core.db.models import ModelPrice, Provider, StageUsage
from scb_core.llm.factory import ModelCallLimits, ModelFactory
from scb_core.llm.prices import PriceTable, TokenCounts
from scb_core.llm.providers import ProviderCredentials, ProviderCredentialSealer, ProviderStore
from scb_core.llm.usage import StageUsageRecord, StageUsageWriter
from scb_core.settings import AppSettings
from scb_core.testing import BotFactory
from sqlalchemy import select


@pytest.fixture
def sealer(settings: AppSettings) -> ProviderCredentialSealer:
    return ProviderCredentialSealer(
        SecretBox.from_key_derivation(KeyDerivation.from_settings(settings))
    )


async def _provider(
    database: Database,
    sealer: ProviderCredentialSealer,
    kind: ProviderKind = ProviderKind.OPENAI,
    enabled: bool = True,
    sealed: bytes | None = None,
) -> Provider:
    provider_id = uuid4()
    creds = ProviderCredentials(api_key=SecretStr("sk-test-123"))
    async with database.session() as session:
        row = Provider(
            id=provider_id,
            name="Main",
            kind=kind,
            base_url=None,
            credentials=sealed if sealed is not None else sealer.seal(provider_id, creds),
            enabled=enabled,
        )
        session.add(row)
        await session.commit()
        return row


async def test_store_opens_credentials_and_builds_a_model(
    database: Database, sealer: ProviderCredentialSealer
) -> None:
    row = await _provider(database, sealer)
    store = ProviderStore(database, sealer)
    config = await store.get(row.id)
    assert config is not None
    assert config.kind is ProviderKind.OPENAI
    assert config.credentials.api_key is not None
    assert config.credentials.api_key.get_secret_value() == "sk-test-123"
    assert config.revision
    built = await ModelFactory(store).build(
        ModelRef(provider_id=row.id, model_name="gpt-4.1-mini"), ModelCallLimits()
    )
    assert built.primary.provider_kind is ProviderKind.OPENAI


async def test_unknown_provider_is_none(
    database: Database, sealer: ProviderCredentialSealer
) -> None:
    assert await ProviderStore(database, sealer).get(uuid4()) is None


async def test_disabled_provider_is_returned_but_flagged(
    database: Database, sealer: ProviderCredentialSealer
) -> None:
    row = await _provider(database, sealer, enabled=False)
    config = await ProviderStore(database, sealer).get(row.id)
    assert config is not None and config.enabled is False


async def test_credentials_sealed_for_another_row_do_not_open(
    database: Database, sealer: ProviderCredentialSealer
) -> None:
    stolen = sealer.seal(uuid4(), ProviderCredentials(api_key=SecretStr("k")))
    row = await _provider(database, sealer, sealed=stolen)
    assert await ProviderStore(database, sealer).get(row.id) is None


@pytest.mark.parametrize("sealed", [b"", b"\x01" + b"0" * 40, b"garbage"])
async def test_corrupt_credentials_make_the_provider_unusable(
    database: Database, sealer: ProviderCredentialSealer, sealed: bytes
) -> None:
    row = await _provider(database, sealer, sealed=sealed)
    assert await ProviderStore(database, sealer).get(row.id) is None


def test_sealer_round_trip_and_wrong_key(sealer: ProviderCredentialSealer) -> None:
    provider_id = uuid4()
    creds = ProviderCredentials(
        aws_access_key_id="AKID",
        aws_secret_access_key=SecretStr("secret"),
        region="eu-west-1",
    )
    sealed = sealer.seal(provider_id, creds)
    assert b"secret" not in sealed
    assert sealer.open(provider_id, sealed) == creds
    other = ProviderCredentialSealer(SecretBox(b"k" * 32))
    with pytest.raises(DecryptionError):
        other.open(provider_id, sealed)


async def test_price_table_rows_win_and_zero_cache_means_unset(database: Database) -> None:
    async with database.session() as session:
        session.add(
            ModelPrice(
                provider_kind=ProviderKind.ANTHROPIC,
                model_name="claude-haiku-4-5",
                input_per_mtok=Decimal("2"),
                output_per_mtok=Decimal("4"),
                source=PriceSource.MANUAL,
            )
        )
        await session.commit()
    book = await PriceTable(database).load()
    price = book.price(ProviderKind.ANTHROPIC, "claude-haiku-4-5")
    assert price is not None
    assert price.source is PriceSource.MANUAL
    assert price.cache_read_per_mtok is None
    tokens = TokenCounts(input_tokens=1_000_000, cache_read_tokens=1_000_000)
    assert book.cost(ProviderKind.ANTHROPIC, "claude-haiku-4-5", tokens) == Decimal(2)
    # Models not in the table still get genai-prices defaults.
    assert book.price(ProviderKind.OPENAI, "gpt-4.1-mini") is not None
    assert (await PriceTable(database).load(use_defaults=False)).price(
        ProviderKind.OPENAI, "gpt-4.1-mini"
    ) is None


async def test_price_table_book_is_cached_until_the_ttl(database: Database) -> None:
    clock = FrozenClock()
    table = PriceTable(database, clock, ttl=timedelta(seconds=60))
    first = await table.book()
    assert first.price(ProviderKind.OLLAMA, "m") is None
    async with database.session() as session:
        session.add(
            ModelPrice(
                provider_kind=ProviderKind.OLLAMA,
                model_name="m",
                input_per_mtok=Decimal(1),
                output_per_mtok=Decimal(1),
            )
        )
        await session.commit()
    assert await table.book() is first
    clock.advance(61)
    assert (await table.book()).price(ProviderKind.OLLAMA, "m") is not None


async def test_usage_writer_saves_rows_and_ignores_empty(
    database: Database, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    writer = StageUsageWriter(database)
    await writer.save(bot.id, [])
    record = StageUsageRecord(
        stage=UsageStage.JUDGE,
        provider_kind="x" * 50,
        model_name="m" * 300,
        cost_usd=Decimal("0.000001"),
        is_test=True,
    )
    await writer.save(bot.id, [record])
    async with database.session() as session:
        rows = list(await session.scalars(select(StageUsage)))
    assert len(rows) == 1
    assert (len(rows[0].provider_kind), len(rows[0].model_name)) == (32, 200)
    assert rows[0].is_test and rows[0].request_id is None

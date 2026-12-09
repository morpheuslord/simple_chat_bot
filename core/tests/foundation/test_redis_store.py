import pytest
from scb_core.redis_store import RedisStore
from scb_core.settings import AppSettings


class TestKeys:
    def test_prefixes_and_joins_parts(self, settings: AppSettings) -> None:
        store = RedisStore(settings.redis_url)
        assert store.key("session", "abc") == "scb:session:abc"
        assert store.key("spend", "bot", "20260101") == "scb:spend:bot:20260101"

    def test_single_part(self, settings: AppSettings) -> None:
        assert RedisStore(settings.redis_url).key("exempt") == "scb:exempt"

    def test_requires_at_least_one_part(self, settings: AppSettings) -> None:
        with pytest.raises(ValueError, match="part"):
            RedisStore(settings.redis_url).key()

    @pytest.mark.parametrize("parts", [("",), ("a", ""), ("a", "b\nc"), ("a", " "), ("x" * 600,)])
    def test_rejects_empty_or_unsafe_parts(
        self, settings: AppSettings, parts: tuple[str, ...]
    ) -> None:
        with pytest.raises(ValueError):
            RedisStore(settings.redis_url).key(*parts)

    def test_rejects_unsupported_url(self) -> None:
        with pytest.raises(ValueError):
            RedisStore("http://localhost:6379")


class TestLiveClient:
    async def test_round_trip_returns_text(self, redis_store: RedisStore) -> None:
        key = redis_store.key("test", "roundtrip")
        await redis_store.client.set(key, "héllo", ex=30)
        assert await redis_store.client.get(key) == "héllo"

    async def test_fixture_starts_with_an_empty_database(self, redis_store: RedisStore) -> None:
        assert await redis_store.client.dbsize() == 0

    async def test_ping(self, redis_store: RedisStore) -> None:
        assert await redis_store.ping() is True

    async def test_ping_reports_unreachable_server(self) -> None:
        store = RedisStore("redis://127.0.0.1:1/0")
        try:
            assert await store.ping() is False
        finally:
            await store.close()

    async def test_close_is_idempotent(self, settings: AppSettings) -> None:
        store = RedisStore(settings.redis_url)
        await store.close()
        await store.close()

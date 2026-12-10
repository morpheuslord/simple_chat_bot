"""Automatic price updates: download, checks, storage, and the table refresh.

Nothing here touches the real network; downloads go through httpx.MockTransport.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from scb_core.clock import FrozenClock
from scb_core.db import Database
from scb_core.db.enums import PriceSource, ProviderKind
from scb_core.db.models import ModelPrice, SettingEntry
from scb_core.llm import (
    CatalogRejected,
    ModelPriceEntry,
    PriceBook,
    PriceCatalog,
    PriceCatalogFetcher,
    PriceCatalogStore,
    PriceCatalogUpdater,
    PriceTable,
    TokenPrice,
)
from scb_core.llm.price_updates import CatalogValidator
from sqlalchemy import select

Handler = Callable[[httpx.Request], httpx.Response]


def model(name: str, inp: float, out: float, **extra: Any) -> dict[str, Any]:
    prices = {"input_mtok": inp, "output_mtok": out, **extra}
    return {"id": name, "match": {"equals": name}, "prices": prices}


def provider(pid: str, *models: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": pid,
        "name": pid.title(),
        "api_pattern": f"https://{pid}\\.test",
        "models": list(models),
    }


def payload(*providers: dict[str, Any]) -> list[dict[str, Any]]:
    return list(providers)


def v1() -> list[dict[str, Any]]:
    return payload(
        provider("openai", model("gpt-a", 1, 2), model("gpt-b", 3, 4)),
        provider("anthropic", model("claude-a", 5, 6)),
    )


def v2() -> list[dict[str, Any]]:
    """A newer list: gpt-a got cheaper and a brand-new model appeared."""
    return payload(
        provider("openai", model("gpt-a", 0.5, 1), model("gpt-b", 3, 4), model("gpt-new", 7, 8)),
        provider("anthropic", model("claude-a", 5, 6)),
    )


def body(raw: object) -> bytes:
    return json.dumps(raw).encode()


class ScriptedFetcher(PriceCatalogFetcher):
    """A fetcher whose 'server' is a function, counting how often it is asked."""

    def __init__(self, handler: Handler) -> None:
        self.calls = 0

        def counted(request: httpx.Request) -> httpx.Response:
            self.calls += 1
            return handler(request)

        super().__init__(httpx.MockTransport(counted))


def serve(content: bytes, status: int = 200, headers: dict[str, str] | None = None) -> Handler:
    return lambda request: httpx.Response(status, content=content, headers=headers or {})


def fail_with(exc: type[httpx.HTTPError]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc("boom", request=request)  # type: ignore[call-arg]

    return handler


# ---- Fetcher ---------------------------------------------------------------


class TestFetcher:
    async def test_url_is_pinned_to_the_official_https_source(self) -> None:
        assert PriceCatalogFetcher.URL == "https://genai-prices.pydantic.dev/v1/prices"
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, content=b"[]")

        assert await ScriptedFetcher(handler).download() == b"[]"
        assert str(seen[0].url) == PriceCatalogFetcher.URL

    async def test_plain_http_url_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            PriceCatalogFetcher, "URL", "http://genai-prices.pydantic.dev/v1/prices"
        )
        with pytest.raises(ValueError, match="https"):
            PriceCatalogFetcher()

    @pytest.mark.parametrize("status", [301, 302, 304, 404, 500, 503])
    async def test_anything_but_200_is_refused_and_redirects_are_not_followed(
        self, status: int
    ) -> None:
        fetcher = ScriptedFetcher(serve(b"[]", status, {"location": "https://evil.test/prices"}))
        with pytest.raises(CatalogRejected, match=f"HTTP {status}"):
            await fetcher.download()
        assert fetcher.calls == 1

    @pytest.mark.parametrize(
        "exc", [httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout, httpx.ReadError]
    )
    async def test_network_failures_become_a_short_reason(self, exc: type[httpx.HTTPError]) -> None:
        with pytest.raises(CatalogRejected, match=exc.__name__) as info:
            await ScriptedFetcher(fail_with(exc)).download()
        assert "boom" not in str(info.value)

    async def test_declared_oversized_body_is_refused(self) -> None:
        size = str(PriceCatalogFetcher.MAX_BYTES + 1)
        with pytest.raises(CatalogRejected, match="larger"):
            await ScriptedFetcher(serve(b"[]", headers={"content-length": size})).download()

    async def test_undeclared_oversized_body_is_cut_off(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(PriceCatalogFetcher, "MAX_BYTES", 1000)

        async def stream() -> Any:
            for _ in range(100):
                yield b"x" * 100

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=stream())

        with pytest.raises(CatalogRejected, match="larger"):
            await ScriptedFetcher(handler).download()

    async def test_slow_drip_hits_the_overall_deadline(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(PriceCatalogFetcher, "DEADLINE_S", 0.05)

        async def stream() -> Any:
            while True:
                await asyncio.sleep(0.01)
                yield b" "

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=stream())

        with pytest.raises(CatalogRejected, match="timed out"):
            await ScriptedFetcher(handler).download()


# ---- Validator -------------------------------------------------------------


class TestValidator:
    reference = PriceCatalog.from_providers(v1())

    def parse(self, data: bytes) -> PriceCatalog:
        return CatalogValidator().parse(data, self.reference, FrozenClock().now())[1]

    def test_good_list_is_accepted_with_a_digest(self) -> None:
        catalog = self.parse(body(v2()))
        assert catalog.digest and len(catalog.digest) == 64 and not catalog.is_bundled
        price = catalog.price(ProviderKind.OPENAI, "gpt-new")
        assert price is not None and price.input_per_mtok == 7

    @pytest.mark.parametrize(
        ("data", "reason"),
        [
            (b"", "not valid JSON"),
            (b"{not json", "not valid JSON"),
            (b"\xff\xfe\x00", "not valid JSON"),
            (b"[" * 100_000 + b"]" * 100_000, "JSON|nested"),
            (b"[]", "empty"),
            (b"{}", "empty"),
            (b'{"providers": []}', "empty"),
            (b"null", "empty"),
            (b"42", "empty"),
            (b'"text"', "empty"),
            (b"[1, 2, 3]", "genai-prices format"),
            (b'[{"id": "openai"}]', "genai-prices format"),
        ],
    )
    def test_malformed_lists_are_refused(self, data: bytes, reason: str) -> None:
        with pytest.raises(CatalogRejected, match=reason):
            self.parse(data)

    @pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
    def test_non_finite_json_constants_are_refused(self, constant: str) -> None:
        raw = body(v1()).replace(b'"input_mtok": 1,', f'"input_mtok": {constant},'.encode())
        with pytest.raises(CatalogRejected, match=constant.lstrip("-")):
            self.parse(raw)

    @pytest.mark.parametrize("value", ["-1", "1e400", "10001", "99999999999999", "-0.000001"])
    def test_absurd_prices_are_refused(self, value: str) -> None:
        raw = body(v1()).replace(b'"output_mtok": 2', f'"output_mtok": {value}'.encode())
        # 1e400 parses as infinity, which genai-prices' own schema already refuses.
        with pytest.raises(CatalogRejected, match=r"impossible price|genai-prices format"):
            self.parse(raw)

    def test_absurd_tier_or_conditional_prices_are_refused(self) -> None:
        tiered = v1()
        tiered[0]["models"][0]["prices"]["input_mtok"] = {
            "base": 1,
            "tiers": [{"start": 200000, "price": -5}],
        }
        with pytest.raises(CatalogRejected, match="impossible price"):
            self.parse(body(tiered))
        conditional = v1()
        conditional[0]["models"][0]["prices"] = [
            {"prices": {"input_mtok": 1, "output_mtok": 2}},
            {
                "constraint": {"start_date": "2025-01-01"},
                "prices": {"input_mtok": 1, "output_mtok": 1e9},
            },
        ]
        with pytest.raises(CatalogRejected, match="impossible price"):
            self.parse(body(conditional))

    def test_absurd_price_in_a_provider_we_do_not_use_still_refuses_the_list(self) -> None:
        raw = [*v1(), provider("someone-else", model("x", 1, 1e7))]
        with pytest.raises(CatalogRejected, match="impossible price"):
            self.parse(body(raw))

    def test_a_list_that_lost_a_provider_is_refused(self) -> None:
        with pytest.raises(CatalogRejected, match="anthropic"):
            self.parse(body(payload(provider("openai", model("gpt-a", 1, 2), model("b", 1, 1)))))

    def test_a_list_that_lost_most_models_is_refused(self) -> None:
        big = PriceCatalog.from_providers(
            payload(
                provider("openai", *(model(f"gpt-{i}", 1, 2) for i in range(10))),
                provider("anthropic", model("claude-a", 5, 6)),
            )
        )
        with pytest.raises(CatalogRejected, match="only has 3 models"):
            CatalogValidator().parse(body(v1()), big, FrozenClock().now())

    def test_a_tiny_list_is_refused_against_the_bundled_data(self) -> None:
        with pytest.raises(CatalogRejected):
            CatalogValidator().parse(body(v1()), PriceCatalog.bundled(), FrozenClock().now())

    @pytest.mark.parametrize(
        ("pattern", "reason"),
        [
            ("(a+)+$", "unsafe"),
            ("(x|y)*z", "unsafe"),
            ("(ab){2,}", "unsafe"),
            ("a*b*c*d*e", "unsafe"),
            ("a" * 300, "oversized"),
            ("(unclosed", "broken"),
            (123, "oversized"),
        ],
    )
    def test_dangerous_model_patterns_are_refused(self, pattern: object, reason: str) -> None:
        raw = v1()
        raw[0]["models"][0]["match"] = {"regex": pattern}
        with pytest.raises(CatalogRejected, match=reason):
            self.parse(body(raw))

    def test_ordinary_model_patterns_are_fine(self) -> None:
        raw = v1()
        raw[0]["models"][0]["match"] = {"regex": r"^gpt-a(-\d{4}-\d{2}-\d{2})?$"}
        catalog = self.parse(body(raw))
        assert catalog.price(ProviderKind.OPENAI, "gpt-a-2026-01-01") is not None


# ---- Catalog lookups ---------------------------------------------------------


class TestPriceBookOrder:
    catalog = PriceCatalog.from_providers(v2())

    def entry(self, name: str, inp: str, source: PriceSource) -> ModelPriceEntry:
        price = TokenPrice(input_per_mtok=Decimal(inp), output_per_mtok=Decimal(1), source=source)
        return ModelPriceEntry(provider_kind=ProviderKind.OPENAI, model_name=name, price=price)

    def test_manual_beats_catalog_beats_stored_default(self) -> None:
        book = PriceBook(
            [
                self.entry("gpt-a", "9", PriceSource.MANUAL),
                self.entry("gpt-b", "9", PriceSource.DEFAULT),  # stale copy
                self.entry("gpt-gone", "2", PriceSource.DEFAULT),  # dropped from the catalog
            ],
            catalog=self.catalog,
        )
        manual = book.price("openai", "gpt-a")
        assert manual is not None and manual.input_per_mtok == 9
        fresh = book.price("openai", "gpt-b")
        assert fresh is not None and fresh.input_per_mtok == 3
        kept = book.price("openai", "gpt-gone")
        assert kept is not None and kept.input_per_mtok == 2

    def test_new_model_gets_an_auto_price_and_unknown_stays_missing(self) -> None:
        book = PriceBook(catalog=self.catalog)
        auto = book.price(ProviderKind.OPENAI, "gpt-new")
        assert auto is not None and auto.source is PriceSource.DEFAULT
        assert book.price(ProviderKind.OPENAI, "gpt-unheard-of") is None
        assert book.price(ProviderKind.OLLAMA, "gpt-new") is None
        assert book.price("no-such-kind", "gpt-new") is None

    def test_catalog_entries_are_unique_and_only_for_known_kinds(self) -> None:
        names = sorted(e.model_name for e in self.catalog.entries())
        assert names == ["claude-a", "gpt-a", "gpt-b", "gpt-new"]


# ---- Store, table and updater (real database) ------------------------------


class Rig:
    def __init__(self, database: Database, clock: FrozenClock) -> None:
        self.database = database
        self.clock = clock
        self.store = PriceCatalogStore(database)
        self.table = PriceTable(database, clock, catalogs=self.store)

    def updater(self, handler: Handler) -> tuple[PriceCatalogUpdater, ScriptedFetcher]:
        fetcher = ScriptedFetcher(handler)
        return PriceCatalogUpdater(self.store, self.table, self.clock, fetcher), fetcher

    async def seed_v1(self) -> None:
        """A stored v1 list with its rows imported, so later checks compare against v1."""
        reference = PriceCatalog.from_providers(v1())
        _, catalog = CatalogValidator().parse(body(v1()), reference, self.clock.now())
        assert (await self.store.save(v1(), catalog)).last_error is None
        await self.table.import_catalog(await self.store.current())

    async def override(self, name: str, inp: str) -> None:
        """What the dashboard's "Save price" does to an existing row."""
        async with self.database.session() as s:
            row = await s.scalar(select(ModelPrice).where(ModelPrice.model_name == name))
            assert row is not None
            row.input_per_mtok, row.source = Decimal(inp), PriceSource.MANUAL
            await s.commit()

    async def add_row(self, name: str, inp: str, source: PriceSource) -> None:
        async with self.database.session() as s:
            s.add(
                ModelPrice(
                    provider_kind=ProviderKind.OPENAI,
                    model_name=name,
                    input_per_mtok=Decimal(inp),
                    output_per_mtok=Decimal(1),
                    source=source,
                )
            )
            await s.commit()

    async def rows(self) -> dict[str, ModelPrice]:
        async with self.database.session() as s:
            return {r.model_name: r for r in await s.scalars(select(ModelPrice))}


@pytest.fixture
def rig(database: Database, clock: FrozenClock) -> Rig:
    return Rig(database, clock)


class TestUpdater:
    async def test_nothing_stored_means_the_bundled_catalog(self, rig: Rig) -> None:
        assert (await rig.store.current()).is_bundled
        status = await rig.store.status()
        assert status.digest is None and status.last_attempt_at is None
        assert await rig.store.auto_updates_enabled() is True

    async def test_refresh_updates_default_rows_but_never_manual_ones(self, rig: Rig) -> None:
        await rig.seed_v1()
        await rig.override("gpt-b", "99")
        rig.clock.advance(timedelta(days=1))
        updater, fetcher = rig.updater(serve(body(v2())))
        status = await updater.refresh()
        assert fetcher.calls == 1 and status.last_error is None and status.models == 4
        assert status.fetched_at == rig.clock.now()
        rows = await rig.rows()
        assert rows["gpt-a"].input_per_mtok == Decimal("0.5")  # default row refreshed in place
        assert rows["gpt-a"].source is PriceSource.DEFAULT
        assert rows["gpt-b"].input_per_mtok == 99 and rows["gpt-b"].source is PriceSource.MANUAL
        assert "gpt-new" not in rows  # the refresh never adds rows...
        book = await rig.table.book()
        new = book.price("openai", "gpt-new")  # ...but the new model is priced anyway
        assert new is not None and new.input_per_mtok == 7

    @pytest.mark.parametrize(
        "handler",
        [
            fail_with(httpx.ConnectError),
            fail_with(httpx.ReadTimeout),
            serve(b"oops", 500),
            serve(b"[]", headers={"content-length": str(10**9)}),
            serve(b"{broken"),
            serve(b"[]"),
            serve(body(payload(provider("openai", model("gpt-a", 1, 2))))),  # partial
            serve(body(v1()).replace(b'"output_mtok": 2', b'"output_mtok": 1e300')),  # absurd
            serve(body(v1()).replace(b'"output_mtok": 2', b'"output_mtok": -2')),  # negative
            serve(body(v1()).replace(b'"input_mtok": 1,', b'"input_mtok": NaN,')),
        ],
        ids=[
            "network",
            "timeout",
            "http-500",
            "oversized",
            "malformed",
            "empty",
            "partial",
            "absurd",
            "negative",
            "nan",
        ],
    )
    async def test_bad_refresh_keeps_the_last_good_catalog(
        self, rig: Rig, handler: Handler
    ) -> None:
        await rig.seed_v1()
        before = await rig.store.status()
        rows_before = {k: r.input_per_mtok for k, r in (await rig.rows()).items()}
        rig.clock.advance(timedelta(days=1))
        updater, _ = rig.updater(handler)
        status = await updater.refresh()
        assert status.last_error  # a short reason for the dashboard
        assert status.last_attempt_at == rig.clock.now()
        assert status.last_success_at == before.last_success_at
        assert status.digest == before.digest and status.fetched_at == before.fetched_at
        assert (await rig.store.current()).digest == before.digest
        assert {k: r.input_per_mtok for k, r in (await rig.rows()).items()} == rows_before
        book = await PriceTable(rig.database, rig.clock, catalogs=rig.store).book()
        assert book.price("openai", "gpt-new") is None  # still the old list

    async def test_failure_then_success_clears_the_error(self, rig: Rig) -> None:
        await rig.seed_v1()
        failing, _ = rig.updater(fail_with(httpx.ConnectError))
        assert (await failing.refresh()).last_error
        working, _ = rig.updater(serve(body(v2())))
        assert (await working.refresh()).last_error is None

    async def test_unchanged_list_only_moves_the_timestamps(self, rig: Rig) -> None:
        await rig.seed_v1()
        before = await rig.store.status()
        rig.clock.advance(timedelta(hours=5))
        updater, _ = rig.updater(serve(body(v1())))
        status = await updater.refresh()
        assert status.digest == before.digest and status.fetched_at == before.fetched_at
        assert status.last_success_at == rig.clock.now()

    async def test_disabled_setting_means_no_fetch(self, rig: Rig) -> None:
        async with rig.database.session() as s:
            s.add(SettingEntry(key=PriceCatalogStore.AUTO_UPDATE_KEY, value=False))
            await s.commit()
        updater, fetcher = rig.updater(serve(body(v2())))
        assert await updater.refresh_if_due() is False
        assert fetcher.calls == 0
        assert (await rig.store.status()).last_attempt_at is None

    @pytest.mark.parametrize("stored", [True, None, "false", 0, {"x": 1}])
    async def test_only_a_stored_false_turns_updates_off(self, rig: Rig, stored: object) -> None:
        async with rig.database.session() as s:
            s.add(SettingEntry(key=PriceCatalogStore.AUTO_UPDATE_KEY, value=stored))
            await s.commit()
        assert await rig.store.auto_updates_enabled() is True

    async def test_schedule_runs_at_start_up_then_daily(self, rig: Rig) -> None:
        await rig.seed_v1()
        updater, fetcher = rig.updater(serve(body(v1())))
        assert await updater.refresh_if_due() is True  # first check after start-up
        rig.clock.advance(timedelta(hours=23))
        assert await updater.refresh_if_due() is False
        rig.clock.advance(timedelta(hours=1))
        assert await updater.refresh_if_due() is True
        assert fetcher.calls == 2

    async def test_scheduled_refresh_never_raises_on_bad_data(self, rig: Rig) -> None:
        updater, _ = rig.updater(serve(b"\x00garbage"))
        assert await updater.refresh_if_due() is True
        assert (await rig.store.status()).last_error

    async def test_unreadable_stored_catalog_falls_back_to_bundled(self, rig: Rig) -> None:
        await rig.seed_v1()
        async with rig.database.session() as s:
            row = await s.get(SettingEntry, PriceCatalogStore.PAYLOAD_KEY)
            assert row is not None
            row.value = {"digest": "x", "fetched_at": "yesterday", "providers": "nope"}
            await s.commit()
        assert (await PriceCatalogStore(rig.database).current()).is_bundled

    async def test_garbage_status_reads_as_empty(self, rig: Rig) -> None:
        async with rig.database.session() as s:
            s.add(SettingEntry(key=PriceCatalogStore.STATUS_KEY, value=["not", "a", "dict"]))
            await s.commit()
        assert (await rig.store.status()).digest is None
        assert (await rig.store.current()).is_bundled

    async def test_stored_catalog_is_shared_with_other_processes(self, rig: Rig) -> None:
        await rig.seed_v1()
        updater, _ = rig.updater(serve(body(v2())))
        await updater.refresh()
        elsewhere = PriceTable(rig.database, rig.clock, catalogs=PriceCatalogStore(rig.database))
        price = (await elsewhere.book()).price("openai", "gpt-new")
        assert price is not None and price.output_per_mtok == 8


class TestImportCatalog:
    async def test_import_all_adds_and_keeps_manual(self, rig: Rig) -> None:
        await rig.add_row("gpt-a", "9", PriceSource.MANUAL)
        result = await rig.table.import_catalog(PriceCatalog.from_providers(v2()))
        assert (result.added, result.updated, result.kept_manual) == (3, 0, 1)
        rows = await rig.rows()
        assert rows["gpt-a"].input_per_mtok == 9 and rows["gpt-new"].source is PriceSource.DEFAULT

    async def test_existing_only_never_adds(self, rig: Rig) -> None:
        await rig.add_row("gpt-a", "9", PriceSource.DEFAULT)
        result = await rig.table.import_catalog(
            PriceCatalog.from_providers(v2()), existing_only=True
        )
        assert (result.added, result.updated) == (0, 1)
        assert set(await rig.rows()) == {"gpt-a"}
        assert (await rig.rows())["gpt-a"].input_per_mtok == Decimal("0.5")

    async def test_catalog_upsert_never_replaces_a_manual_row(self, rig: Rig) -> None:
        await rig.add_row("gpt-a", "9", PriceSource.MANUAL)
        auto = PriceCatalog.from_providers(v2()).entries()[0]
        async with rig.database.session() as s:
            assert await PriceTable.upsert(s, auto) is None
            await s.commit()
        assert (await rig.rows())["gpt-a"].input_per_mtok == 9

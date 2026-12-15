"""AbuseIPDB lookups: settings, the client, the cache, address rules and who may use them."""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from scb_api.admin import AdminAppFactory
from scb_api.admin.ports import IpIntelRecord
from scb_api.admin.services.ip_intel import (
    KEY_CONTEXT,
    AbuseIpdbAnswer,
    AbuseIpdbClient,
    IpIntelService,
    IpReputationCache,
    MemoryIpIntelStore,
    SqlIpIntelStore,
)
from scb_core.db.enums import AdminRole

from .conftest import Harness
from .fakes import FakeClock, FakeSealer, MemoryEphemeral

KEY = "a" * 76 + "b1c2"
OTHER_KEY = "f" * 76 + "9z8y"
ENV_KEY = "e" * 76 + "envk"
IP = "203.0.113.9"  # documentation range: not public, used only where no lookup happens
PUBLIC = "8.8.8.8"
COMMENT = "secret reporter comment: attacked my box from here"

Handler = Callable[[httpx.Request], httpx.Response]


def answer(**data: Any) -> dict[str, Any]:
    """A full, normal AbuseIPDB check answer, with `data` fields overridden."""
    base: dict[str, Any] = {
        "ipAddress": PUBLIC,
        "isPublic": True,
        "ipVersion": 4,
        "isWhitelisted": False,
        "abuseConfidenceScore": 87,
        "countryCode": "us",
        "countryName": "United States",
        "usageType": "Data Center/Web Hosting/Transit",
        "isp": "Example Hosting",
        "domain": "example.net",
        "hostnames": ["host-1.example.net"],
        "isTor": True,
        "totalReports": 42,
        "numDistinctUsers": 7,
        "lastReportedAt": "2026-12-08T10:00:00+00:00",
        "reports": [
            {
                "reportedAt": "2026-12-08T10:00:00+00:00",
                "comment": COMMENT,
                "categories": [18, 22, 22],
                "reporterId": 1,
                "reporterCountryCode": "DE",
            },
            {"comment": COMMENT, "categories": [18, 14]},
            {"comment": COMMENT, "categories": [18]},
        ],
    }
    base.update(data)
    return {"data": base}


class FakeAbuseIpdb:
    """Stands in for api.abuseipdb.com and remembers what it was asked."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.reply: Handler = lambda _r: httpx.Response(200, json=answer())

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.reply(request)

    def answers(self, status: int = 200, **kw: Any) -> None:
        self.reply = lambda _r: httpx.Response(status, **kw)

    def fails_with(self, error: Exception) -> None:
        def reply(_r: httpx.Request) -> httpx.Response:
            raise error

        self.reply = reply


class Intel:
    """A signed-in harness with an in-memory AbuseIPDB setting and a fake AbuseIPDB."""

    def __init__(self, h: Harness, store: MemoryIpIntelStore, remote: FakeAbuseIpdb) -> None:
        self.h, self.store, self.remote = h, store, remote

    async def lookup(self, ip: str = PUBLIC, refresh: bool | None = None) -> httpx.Response:
        params: dict[str, Any] = {"ip": ip}
        if refresh is not None:
            params["refresh"] = str(refresh).lower()
        return await self.h.get("/ip-intel/lookup", params=params)

    async def save(self, **body: Any) -> httpx.Response:
        return await self.h.put("/ip-intel/settings", json=body)


async def open_intel(record: IpIntelRecord | None = None, **config: Any) -> Intel:
    h = Harness(**config)
    store = MemoryIpIntelStore(record)
    remote = FakeAbuseIpdb()
    h.services.ip_intel = store
    h.services.ip_reputation = AbuseIpdbClient(h.clock, httpx.MockTransport(remote.handle))
    h.app = AdminAppFactory(h.config, h.services).build()
    await h.open()
    await h.add_admin()
    await h.sign_in()
    return Intel(h, store, remote)


@pytest.fixture
async def intel() -> AsyncIterator[Intel]:
    it = await open_intel()
    yield it
    await it.h.close()


@pytest.fixture
async def keyed() -> AsyncIterator[Intel]:
    """Configured with a key saved from the dashboard."""
    it = await open_intel(IpIntelRecord(FakeSealer().seal(KEY.encode(), KEY_CONTEXT)))
    yield it
    await it.h.close()


def error_code(r: httpx.Response) -> str:
    return str(r.json()["error"]["code"])


# ---- settings ----


class TestSettings:
    async def test_nothing_set_by_default(self, intel: Intel) -> None:
        r = await intel.h.get("/ip-intel/settings")
        assert r.status_code == 200
        assert r.json() == {
            "configured": False,
            "source": None,
            "key_hint": None,
            "max_age_days": 90,
        }

    async def test_saving_seals_the_key_and_never_echoes_it(self, intel: Intel) -> None:
        r = await intel.save(api_key=f"  {KEY}\n")
        assert r.status_code == 200, r.text
        assert r.json() == {
            "configured": True,
            "source": "dashboard",
            "key_hint": "…b1c2",
            "max_age_days": 90,
        }
        assert KEY not in r.text
        sealed = intel.store.record.api_key_sealed
        assert sealed is not None and KEY.encode() not in sealed
        assert FakeSealer().open(sealed, KEY_CONTEXT) == KEY.encode()  # stripped, right context
        event = intel.h.audit.events[-1]
        assert event["event"] == "admin.ip_intel.settings"
        assert event["details"]["fields"] == ["api_key"]
        assert event["details"]["saved_value_replaced"] is True
        assert event["details"]["saved_value_removed"] is False
        assert KEY not in json.dumps(intel.h.audit.events, default=str)

    async def test_left_out_keeps_null_and_empty_remove(self, keyed: Intel) -> None:
        r = await keyed.save(max_age_days=30)
        assert r.json()["configured"] is True and r.json()["max_age_days"] == 30
        r = await keyed.save(api_key=None)
        assert r.json()["configured"] is False and keyed.store.record.api_key_sealed is None
        assert keyed.h.audit.events[-1]["details"]["saved_value_removed"] is True
        await keyed.save(api_key=KEY)
        r = await keyed.save(api_key="")
        assert r.json() == {
            "configured": False,
            "source": None,
            "key_hint": None,
            "max_age_days": 30,
        }

    async def test_removing_when_nothing_is_saved_is_harmless(self, intel: Intel) -> None:
        r = await intel.save(api_key="")
        assert r.status_code == 200 and r.json()["configured"] is False

    async def test_empty_body_changes_nothing(self, keyed: Intel) -> None:
        before = keyed.store.record
        r = await keyed.save()
        assert r.status_code == 200 and r.json()["configured"] is True
        assert keyed.store.record == before

    @pytest.mark.parametrize(
        "bad",
        [
            "   ",
            "has a space",
            "x" * 201,
            "ключ-api",
            "tab\tinside",
            "nul\x00byte",
            "new\nline-in-the-middle",
            "x" * 10_000,
        ],
    )
    async def test_bad_keys_are_refused_without_echoing_them(self, intel: Intel, bad: str) -> None:
        r = await intel.save(api_key=bad)
        assert r.status_code == 422 and error_code(r) == "validation_error"
        assert bad.strip() not in r.text or not bad.strip()
        assert intel.store.record.api_key_sealed is None

    @pytest.mark.parametrize("key", ["k", "x" * 200, "!#$%&'()*+,-./:;<=>?@[]^_`{|}~"])
    async def test_any_visible_ascii_key_up_to_200_is_accepted(
        self, intel: Intel, key: str
    ) -> None:
        r = await intel.save(api_key=key)
        assert r.status_code == 200 and r.json()["configured"] is True

    @pytest.mark.parametrize(
        "key,hint", [("k", "…"), ("ab", "…b"), ("abcdefg", "…efg"), ("abcdefgh", "…efgh")]
    )
    async def test_short_keys_show_less(self, intel: Intel, key: str, hint: str) -> None:
        r = await intel.save(api_key=key)
        assert r.json()["key_hint"] == hint

    @pytest.mark.parametrize("days", [1, 365])
    async def test_max_age_bounds(self, intel: Intel, days: int) -> None:
        r = await intel.save(max_age_days=days)
        assert r.status_code == 200 and r.json()["max_age_days"] == days

    @pytest.mark.parametrize("days", [0, 366, -1, 10**12, "abc", 1.5, [], {}])
    async def test_bad_max_age_is_refused(self, intel: Intel, days: Any) -> None:
        r = await intel.save(max_age_days=days)
        assert r.status_code == 422 and error_code(r) == "validation_error"
        assert intel.store.record.max_age_days == 90

    @pytest.mark.parametrize(
        "body", [{"api_key": 12345}, {"api_key": ["x"]}, {"unknown": 1}, {"key": KEY}]
    )
    async def test_wrong_shapes_are_refused(self, intel: Intel, body: dict[str, Any]) -> None:
        r = await intel.h.put("/ip-intel/settings", json=body)
        assert r.status_code == 422

    async def test_not_json_is_refused(self, intel: Intel) -> None:
        r = await intel.h.put(
            "/ip-intel/settings", content=b"{not json", headers={"Content-Type": "application/json"}
        )
        assert r.status_code == 422

    async def test_a_key_this_master_key_cannot_open_counts_as_missing(self) -> None:
        wrong = FakeSealer().seal(KEY.encode(), b"some.other.context")
        it = await open_intel(IpIntelRecord(wrong))
        try:
            r = await it.h.get("/ip-intel/settings")
            assert r.json()["configured"] is False and r.json()["key_hint"] is None
            r = await it.lookup()
            assert r.status_code == 409 and error_code(r) == "ip_intel_not_configured"
            assert "APP_MASTER_KEY" in r.json()["error"]["message"]
            assert it.remote.requests == []
            # Entering the key again fixes it.
            assert (await it.save(api_key=KEY)).json()["configured"] is True
        finally:
            await it.h.close()


class TestEnvironmentKey:
    @pytest.fixture
    async def env(self) -> AsyncIterator[Intel]:
        it = await open_intel(abuseipdb_api_key=SecretStr(ENV_KEY))
        yield it
        await it.h.close()

    async def test_environment_key_wins_and_is_flagged(self, env: Intel) -> None:
        r = await env.h.get("/ip-intel/settings")
        assert r.json() == {
            "configured": True,
            "source": "env",
            "key_hint": "…envk",
            "max_age_days": 90,
        }
        assert ENV_KEY not in r.text

    async def test_a_saved_key_is_kept_but_the_environment_one_is_used(self, env: Intel) -> None:
        r = await env.save(api_key=KEY)
        assert r.json()["source"] == "env" and r.json()["key_hint"] == "…envk"
        assert env.store.record.api_key_sealed is not None
        assert (await env.lookup()).status_code == 200
        assert env.remote.requests[-1].headers["Key"] == ENV_KEY

    async def test_removing_the_saved_key_leaves_the_environment_one(self, env: Intel) -> None:
        await env.save(api_key=KEY)
        r = await env.save(api_key="")
        assert r.json()["configured"] is True and r.json()["source"] == "env"
        assert env.store.record.api_key_sealed is None

    async def test_max_age_still_comes_from_the_dashboard(self, env: Intel) -> None:
        r = await env.save(max_age_days=7)
        assert r.json()["max_age_days"] == 7
        await env.lookup()
        assert env.remote.requests[-1].url.params["maxAgeInDays"] == "7"

    async def test_the_admin_config_never_shows_the_key(self, env: Intel) -> None:
        config = env.h.config
        assert ENV_KEY not in repr(config) + str(config.model_dump())


# ---- lookups ----


class TestLookup:
    async def test_without_a_key_nothing_is_sent(self, intel: Intel) -> None:
        r = await intel.lookup()
        assert r.status_code == 409 and error_code(r) == "ip_intel_not_configured"
        assert intel.remote.requests == []

    async def test_a_normal_answer(self, keyed: Intel) -> None:
        r = await keyed.lookup()
        assert r.status_code == 200, r.text
        assert r.json() == {
            "ip": PUBLIC,
            "abuse_confidence_score": 87,
            "total_reports": 42,
            "distinct_reporters": 7,
            "last_reported_at": "2026-12-08T10:00:00Z",
            "country_code": "US",
            "usage_type": "Data Center/Web Hosting/Transit",
            "isp": "Example Hosting",
            "domain": "example.net",
            "hostnames": ["host-1.example.net"],
            "is_tor": True,
            "is_whitelisted": False,
            # 18 is in three reports, 22 twice in one report (counted once), 14 once.
            "categories": [
                {"id": 18, "name": "Brute-Force", "count": 3},
                {"id": 14, "name": "Port Scan", "count": 1},
                {"id": 22, "name": "SSH", "count": 1},
            ],
            "checked_at": keyed.h.clock.now().isoformat().replace("+00:00", "Z"),
            "cached": False,
            "report_url": f"https://www.abuseipdb.com/check/{PUBLIC}",
        }
        assert COMMENT not in r.text

    async def test_the_request_goes_only_to_abuseipdb_with_the_key_in_a_header(
        self, keyed: Intel
    ) -> None:
        await keyed.lookup()
        (sent,) = keyed.remote.requests
        assert sent.method == "GET"
        assert str(sent.url).startswith("https://api.abuseipdb.com/api/v2/check?")
        assert dict(sent.url.params) == {
            "ipAddress": PUBLIC,
            "maxAgeInDays": "90",
            "verbose": "true",
        }
        assert sent.headers["Key"] == KEY and sent.headers["Accept"] == "application/json"
        assert KEY not in str(sent.url)

    async def test_answers_are_cached_and_refresh_asks_again(self, keyed: Intel) -> None:
        first = await keyed.lookup()
        second = await keyed.lookup()
        assert first.json()["cached"] is False and second.json()["cached"] is True
        assert {**second.json(), "cached": False} == first.json()
        assert len(keyed.remote.requests) == 1
        fresh = await keyed.lookup(refresh=True)
        assert fresh.json()["cached"] is False and len(keyed.remote.requests) == 2
        assert (await keyed.lookup(refresh=False)).json()["cached"] is True

    async def test_the_cache_lasts_a_day(self, keyed: Intel) -> None:
        await keyed.lookup()
        # Signing in again after each jump, since dashboard sessions time out sooner.
        keyed.h.clock.advance(24 * 3600 - 120)
        await keyed.h.sign_in()  # moves the clock on 30 s
        assert (await keyed.lookup()).json()["cached"] is True
        keyed.h.clock.advance(120)
        await keyed.h.sign_in()
        assert (await keyed.lookup()).json()["cached"] is False
        assert len(keyed.remote.requests) == 2

    async def test_the_same_address_written_differently_shares_one_entry(
        self, keyed: Intel
    ) -> None:
        await keyed.lookup("2606:4700:4700::1111")
        r = await keyed.lookup("2606:4700:4700:0000:0000:0000:0000:1111")
        assert r.json()["cached"] is True and r.json()["ip"] == "2606:4700:4700::1111"
        r = await keyed.lookup("::ffff:8.8.8.8")
        assert r.json()["ip"] == PUBLIC and r.json()["cached"] is False
        assert (await keyed.lookup(PUBLIC)).json()["cached"] is True

    async def test_a_new_key_or_window_starts_afresh(self, keyed: Intel) -> None:
        await keyed.lookup()
        await keyed.save(api_key=OTHER_KEY)
        assert (await keyed.lookup()).json()["cached"] is False
        assert keyed.remote.requests[-1].headers["Key"] == OTHER_KEY
        await keyed.save(max_age_days=30)
        assert (await keyed.lookup()).json()["cached"] is False
        assert keyed.remote.requests[-1].url.params["maxAgeInDays"] == "30"
        await keyed.save(max_age_days=30)  # the same again: nothing changed
        assert (await keyed.lookup()).json()["cached"] is True
        assert len(keyed.remote.requests) == 3

    async def test_removing_the_key_stops_cached_answers_too(self, keyed: Intel) -> None:
        await keyed.lookup()
        await keyed.save(api_key=None)
        r = await keyed.lookup()
        assert r.status_code == 409 and error_code(r) == "ip_intel_not_configured"

    async def test_a_damaged_cache_entry_is_asked_again(self, keyed: Intel) -> None:
        await keyed.lookup()
        for key in list(keyed.h.ephemeral._data):
            if ":lookup:" in key:
                keyed.h.ephemeral._data[key] = ("{not json", keyed.h.ephemeral._data[key][1])
        r = await keyed.lookup()
        assert r.status_code == 200 and r.json()["cached"] is False

    async def test_failures_are_not_cached(self, keyed: Intel) -> None:
        keyed.remote.answers(503)
        assert (await keyed.lookup()).status_code == 502
        keyed.remote.answers(200, json=answer())
        r = await keyed.lookup()
        assert r.status_code == 200 and r.json()["cached"] is False

    @pytest.mark.parametrize("refresh", ["maybe", "2"])
    async def test_refresh_must_be_a_boolean(self, keyed: Intel, refresh: str) -> None:
        r = await keyed.h.get("/ip-intel/lookup", params={"ip": PUBLIC, "refresh": refresh})
        assert r.status_code == 422

    async def test_ip_is_required(self, keyed: Intel) -> None:
        r = await keyed.h.get("/ip-intel/lookup")
        assert r.status_code == 422 and error_code(r) == "validation_error"


class TestAddresses:
    @pytest.mark.parametrize(
        "raw,normal",
        [
            ("8.8.8.8", "8.8.8.8"),
            ("  1.1.1.1\n", "1.1.1.1"),
            ("2606:4700:4700::1111", "2606:4700:4700::1111"),
            ("2606:4700:4700:0:0:0:0:1111", "2606:4700:4700::1111"),
            ("2606:4700:4700::ABCD", "2606:4700:4700::abcd"),
            ("::ffff:8.8.8.8", "8.8.8.8"),
            ("::ffff:808:808", "8.8.8.8"),
        ],
    )
    async def test_public_addresses_are_looked_up_in_normal_form(
        self, keyed: Intel, raw: str, normal: str
    ) -> None:
        r = await keyed.lookup(raw)
        assert r.status_code == 200, r.text
        assert r.json()["ip"] == normal
        assert keyed.remote.requests[-1].url.params["ipAddress"] == normal

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "   ",
            "10.0.0.1",
            "172.16.5.4",
            "192.168.1.1",
            "127.0.0.1",
            "169.254.169.254",
            "100.64.0.1",
            "0.0.0.0",  # noqa: S104 - an address to refuse, not one to bind
            "255.255.255.255",
            "240.0.0.1",
            "224.0.0.1",
            "239.255.255.250",
            "192.0.2.1",
            "203.0.113.9",
            "::",
            "::1",
            "fe80::1",
            "fc00::1",
            "fd12:3456::1",
            "ff02::1",
            "2001:db8::1",
            "::ffff:10.0.0.1",
            "::ffff:127.0.0.1",
            "::ffff:169.254.169.254",
            "2606:4700::1111%eth0",
            "8.8.8.0/24",
            "8.8.8.8/32",
            "2606:4700::/32",
            "8.8.8",
            "8.8.8.8.8",
            "08.8.8.8",
            "8.8.8.256",
            "8.8.8.8:53",
            "[2606:4700::1111]",
            "8.8.8.8,1.1.1.1",
            "8.8.8.8 1.1.1.1",
            "１.１.１.１",
            "134744072",
            "0x08080808",
            "dns.google",
            "http://8.8.8.8/",
            "not an ip",
            "8.8.8.8\x00",
            "' OR 1=1 --",
            "8" * 10_000,
            "8.8.8.8" + " " * 10_000,
        ],
    )
    async def test_anything_but_one_public_address_is_refused(self, keyed: Intel, raw: str) -> None:
        r = await keyed.lookup(raw)
        assert r.status_code == 400 and error_code(r) == "invalid_ip"
        assert keyed.remote.requests == []
        if raw.strip():
            assert raw.strip() not in r.json()["error"]["message"]

    async def test_addresses_are_checked_before_the_key(self, intel: Intel) -> None:
        r = await intel.lookup("10.0.0.1")
        assert r.status_code == 400 and error_code(r) == "invalid_ip"

    @pytest.mark.parametrize("raw", ["2001:4860:4860::8888", "1.0.0.1", "::ffff:1.1.1.1"])
    def test_the_rule_on_its_own(self, raw: str) -> None:
        assert IpIntelService.public_ip(raw) in {"2001:4860:4860::8888", "1.0.0.1", "1.1.1.1"}


class TestAbuseIpdbAnswers:
    async def test_only_the_score_is_required(self, keyed: Intel) -> None:
        keyed.remote.answers(json={"data": {"abuseConfidenceScore": 0}})
        r = await keyed.lookup()
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["abuse_confidence_score"] == 0 and body["total_reports"] == 0
        assert body["distinct_reporters"] == 0 and body["last_reported_at"] is None
        assert body["country_code"] is None and body["isp"] is None and body["domain"] is None
        assert body["hostnames"] == [] and body["categories"] == []
        assert body["is_tor"] is False and body["is_whitelisted"] is None

    async def test_extra_fields_are_ignored(self, keyed: Intel) -> None:
        payload = answer(newField={"deep": [1, 2, 3]}, anotherOne="x")
        payload["meta"] = {"unexpected": True}
        keyed.remote.answers(json=payload)
        r = await keyed.lookup()
        assert r.status_code == 200 and "newField" not in r.text and "unexpected" not in r.text

    async def test_wrong_types_are_shown_as_unknown(self, keyed: Intel) -> None:
        keyed.remote.answers(
            json=answer(
                totalReports="42",
                numDistinctUsers=True,
                lastReportedAt=12345,
                countryCode=7,
                usageType=["x"],
                isp={"name": "x"},
                domain=None,
                hostnames="host.example.net",
                isTor="yes",
                isWhitelisted="no",
                reports={"categories": [18]},
            )
        )
        r = await keyed.lookup()
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["total_reports"] == 0 and body["distinct_reporters"] == 0
        assert body["last_reported_at"] is None and body["country_code"] is None
        assert body["usage_type"] is None and body["isp"] is None and body["domain"] is None
        assert body["hostnames"] == [] and body["categories"] == []
        assert body["is_tor"] is False and body["is_whitelisted"] is None

    async def test_odd_values_are_tidied(self, keyed: Intel) -> None:
        keyed.remote.answers(
            json=answer(
                abuseConfidenceScore=150,
                totalReports=-3,
                countryCode="usa",
                lastReportedAt="2026-12-08T10:00:00",  # no zone: read as UTC
                isp="  Evil\x00 ISP\x1b[31m " + "x" * 500,
                hostnames=["ok.example", 5, None, "", "bad\nname", *["h.example"] * 100],
                reports=[
                    {"categories": [999, 0, -1, True, "18", 18.0, 18]},
                    "not a report",
                    None,
                    {"categories": "18"},
                    {"categories": [999]},
                ],
            )
        )
        r = await keyed.lookup()
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["abuse_confidence_score"] == 100 and body["total_reports"] == 0
        assert body["country_code"] is None
        assert body["last_reported_at"] == "2026-12-08T10:00:00Z"
        assert body["isp"].startswith("Evil ISP[31m") and len(body["isp"]) == 200
        assert body["hostnames"][:2] == ["ok.example", "badname"]
        assert len(body["hostnames"]) == 20
        assert body["categories"] == [
            {"id": 999, "name": "Category 999", "count": 2},
            {"id": 18, "name": "Brute-Force", "count": 1},
        ]

    async def test_negative_score_is_zero(self, keyed: Intel) -> None:
        keyed.remote.answers(json=answer(abuseConfidenceScore=-5))
        assert (await keyed.lookup()).json()["abuse_confidence_score"] == 0

    async def test_only_the_top_eight_categories(self, keyed: Intel) -> None:
        reports = [{"categories": [c]} for c in range(1, 24) for _ in range(c)]
        keyed.remote.answers(json=answer(reports=reports))
        cats = (await keyed.lookup()).json()["categories"]
        assert [c["id"] for c in cats] == [23, 22, 21, 20, 19, 18, 17, 16]
        assert cats[0] == {"id": 23, "name": "IoT Targeted", "count": 23}

    def test_every_published_category_has_a_name(self) -> None:
        assert sorted(AbuseIpdbAnswer.CATEGORIES) == list(range(1, 24))

    @pytest.mark.parametrize(
        "content",
        [
            b"",
            b"not json at all",
            b"<html>Cloudflare error</html>",
            b"[]",
            b"null",
            b'"data"',
            b'{"errors": [{"detail": "oops"}]}',
            b'{"data": []}',
            b'{"data": null}',
            b'{"data": {}}',
            b'{"data": {"abuseConfidenceScore": "87"}}',
            b'{"data": {"abuseConfidenceScore": 87.5}}',
            b'{"data": {"abuseConfidenceScore": true}}',
            b'{"data": {"abuseConfidenceScore": null}}',
            b'{"data": {"abuseConfidenceScore": 87}',
            b"\xff\xfe\x00garbage",
            b"[" * 100_000 + b"]" * 100_000,
        ],
    )
    async def test_unreadable_answers_are_unavailable(self, keyed: Intel, content: bytes) -> None:
        keyed.remote.answers(content=content, headers={"Content-Type": "application/json"})
        r = await keyed.lookup()
        assert r.status_code == 502 and error_code(r) == "ip_intel_unavailable"

    async def test_a_huge_answer_is_refused(self, keyed: Intel) -> None:
        keyed.remote.answers(content=b" " * (AbuseIpdbClient.MAX_BODY + 1))
        r = await keyed.lookup()
        assert r.status_code == 502 and error_code(r) == "ip_intel_unavailable"
        assert "too large" in r.json()["error"]["message"]

    async def test_a_huge_answer_without_a_length_is_cut_off(self, keyed: Intel) -> None:
        async def endless() -> AsyncIterator[bytes]:
            chunk = b'{"data": {"isp": "' + b"x" * 65_536
            for _ in range(200):  # about 13 MB, more than the cap
                yield chunk

        keyed.remote.reply = lambda _r: httpx.Response(200, content=endless())
        r = await keyed.lookup()
        assert r.status_code == 502 and "too large" in r.json()["error"]["message"]


class TestAbuseIpdbFailures:
    @pytest.mark.parametrize("status", [401, 403])
    async def test_a_rejected_key(self, keyed: Intel, status: int) -> None:
        keyed.remote.answers(status, json={"errors": [{"detail": "Authentication failed"}]})
        r = await keyed.lookup()
        assert r.status_code == 502 and error_code(r) == "ip_intel_key_rejected"
        assert KEY not in r.text

    async def test_rate_limited_with_retry_after(self, keyed: Intel) -> None:
        keyed.remote.answers(429, headers={"Retry-After": "3600"}, json={"errors": []})
        r = await keyed.lookup()
        assert r.status_code == 429 and error_code(r) == "ip_intel_rate_limited"
        assert r.headers["Retry-After"] == "3600"
        assert "3600 seconds" in r.json()["error"]["message"]
        assert set(r.json()) == {"error", "request_id"}

    @pytest.mark.parametrize(
        "header,expected",
        [
            (None, None),
            ("", None),
            ("soon", None),
            ("-5", None),
            ("1.5", None),
            ("Wed, 21 Oct 2026 07:28:00 GMT", None),
            ("99999999999999999999", None),
            ("0", "1"),
            ("999999", "86400"),
        ],
    )
    async def test_rate_limited_retry_after_values(
        self, keyed: Intel, header: str | None, expected: str | None
    ) -> None:
        headers = {"Retry-After": header} if header is not None else {}
        keyed.remote.answers(429, headers=headers)
        r = await keyed.lookup()
        assert r.status_code == 429 and error_code(r) == "ip_intel_rate_limited"
        assert r.headers.get("Retry-After") == expected

    @pytest.mark.parametrize("status", [301, 302, 307, 400, 402, 404, 422, 500, 502, 503, 504])
    async def test_other_statuses_are_unavailable(self, keyed: Intel, status: int) -> None:
        keyed.remote.answers(status, headers={"Location": "https://evil.example/steal"})
        r = await keyed.lookup()
        assert r.status_code == 502 and error_code(r) == "ip_intel_unavailable"
        # Redirects are never followed, so the key goes nowhere else.
        assert [str(q.url.host) for q in keyed.remote.requests] == ["api.abuseipdb.com"]

    @pytest.mark.parametrize(
        "error",
        [
            httpx.ConnectTimeout("connect timed out"),
            httpx.ReadTimeout("read timed out"),
            httpx.PoolTimeout("pool"),
            httpx.ConnectError("name or service not known"),
            httpx.ReadError("Connection reset by peer"),
            httpx.RemoteProtocolError("peer closed connection without sending complete message"),
            httpx.ProxyError("proxy refused"),
        ],
    )
    async def test_network_failures_are_unavailable(self, keyed: Intel, error: Exception) -> None:
        keyed.remote.fails_with(error)
        r = await keyed.lookup()
        assert r.status_code == 502 and error_code(r) == "ip_intel_unavailable"
        assert KEY not in r.text

    async def test_timeouts_say_so(self, keyed: Intel) -> None:
        keyed.remote.fails_with(httpx.ReadTimeout("slow"))
        r = await keyed.lookup()
        assert "in time" in r.json()["error"]["message"]

    def test_timeouts_are_short_and_redirects_off(self) -> None:
        assert AbuseIpdbClient.TIMEOUT.connect == 5.0 and AbuseIpdbClient.TIMEOUT.read == 5.0
        assert AbuseIpdbClient.URL == "https://api.abuseipdb.com/api/v2/check"


# ---- who may use it ----


class TestAccess:
    async def as_user(self, it: Intel, permissions: dict[str, str]) -> None:
        email = f"user-{len(it.h.directory.rows)}@example.com"
        await it.h.add_admin(email, role=AdminRole.CUSTOM, permissions=permissions)
        await it.h.sign_in(email)

    async def test_request_log_viewers_can_look_up_but_not_see_settings(self, keyed: Intel) -> None:
        await self.as_user(keyed, {"requests": "view"})
        assert (await keyed.lookup()).status_code == 200
        assert (await keyed.h.get("/ip-intel/settings")).status_code == 403
        assert (await keyed.save(api_key=OTHER_KEY)).status_code == 403

    async def test_settings_viewers_see_settings_but_cannot_change_or_look_up(
        self, keyed: Intel
    ) -> None:
        await self.as_user(keyed, {"settings": "view"})
        assert (await keyed.h.get("/ip-intel/settings")).status_code == 200
        r = await keyed.save(api_key=OTHER_KEY)
        assert r.status_code == 403 and error_code(r) == "forbidden"
        assert (await keyed.lookup()).status_code == 403

    async def test_settings_editors_who_are_not_owners_can_change_it(self, intel: Intel) -> None:
        await self.as_user(intel, {"settings": "edit"})
        assert (await intel.save(api_key=KEY)).status_code == 200

    async def test_no_access_means_nothing(self, keyed: Intel) -> None:
        await self.as_user(keyed, {})
        assert (await keyed.h.get("/ip-intel/settings")).status_code == 403
        assert (await keyed.save(max_age_days=5)).status_code == 403
        assert (await keyed.lookup()).status_code == 403
        assert keyed.remote.requests == []

    async def test_signed_out_callers_get_nothing(self, keyed: Intel) -> None:
        transport = httpx.ASGITransport(app=keyed.h.app)
        anonymous = httpx.AsyncClient(transport=transport, base_url="https://a.test")
        async with anonymous:
            for method, path in [
                ("GET", "/api/v1/ip-intel/settings"),
                ("PUT", "/api/v1/ip-intel/settings"),
                ("GET", f"/api/v1/ip-intel/lookup?ip={PUBLIC}"),
            ]:
                r = await anonymous.request(method, path, json={"api_key": KEY})
                assert r.status_code == 401, (method, path)
        assert keyed.remote.requests == []

    async def test_changes_need_the_csrf_token(self, intel: Intel) -> None:
        r = await intel.h.call("PUT", "/ip-intel/settings", json={"api_key": KEY}, csrf=False)
        assert r.status_code == 403 and error_code(r) == "csrf_failed"
        assert intel.store.record.api_key_sealed is None


# ---- the stored row ----


class TestStoredRow:
    def test_round_trip(self) -> None:
        record = IpIntelRecord(b"\x00sealed\xff", 30)
        encoded = SqlIpIntelStore.encode(record)
        assert encoded == {
            "api_key_sealed": base64.b64encode(b"\x00sealed\xff").decode(),
            "max_age_days": 30,
        }
        assert SqlIpIntelStore.decode(json.loads(json.dumps(encoded))) == record

    def test_nothing_saved(self) -> None:
        assert SqlIpIntelStore.encode(IpIntelRecord()) == {
            "api_key_sealed": None,
            "max_age_days": 90,
        }

    @pytest.mark.parametrize("value", [None, [], "text", 5, {"unrelated": True}])
    def test_a_missing_or_odd_row_means_defaults(self, value: Any) -> None:
        assert SqlIpIntelStore.decode(value) == IpIntelRecord()

    @pytest.mark.parametrize("sealed", ["!!not base64!!", 123, "", ["x"]])
    def test_a_damaged_key_is_treated_as_missing(self, sealed: Any) -> None:
        assert SqlIpIntelStore.decode({"api_key_sealed": sealed}).api_key_sealed is None

    @pytest.mark.parametrize("days", [0, 366, -1, True, "30", 30.0, None])
    def test_an_odd_window_falls_back_to_90_days(self, days: Any) -> None:
        assert SqlIpIntelStore.decode({"max_age_days": days}).max_age_days == 90

    async def test_the_memory_store_hands_out_copies(self) -> None:
        store = MemoryIpIntelStore()
        loaded = await store.load()
        loaded.max_age_days = 5
        assert (await store.load()).max_age_days == 90

    async def test_the_cache_generation_hides_older_answers(self) -> None:
        cache = IpReputationCache(MemoryEphemeral(FakeClock()))
        assert await cache.get(PUBLIC, 90) is None
        await cache.invalidate()
        assert await cache.get(PUBLIC, 90) is None

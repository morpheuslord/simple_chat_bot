"""AbuseIPDB lookups: who is behind an address in the request log or a ban.

Lookups only. Nothing here ever reports an address to AbuseIPDB.

The key comes from ABUSEIPDB_API_KEY or from the dashboard, where it is kept
in the `ip_intel` row of `settings`, sealed with the install's SecretBox (the
same way as the console tunnel token). The environment wins. Answers are
cached in Redis for a day, because the free plan allows 1000 checks a day.
"""

from __future__ import annotations

import json
import logging
import secrets
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from ipaddress import IPv6Address
from typing import Any, ClassVar, Literal

import httpx
from pydantic import SecretStr, ValidationError

from ..config import AdminConfig
from ..errors import (
    InvalidIp,
    IpIntelKeyRejected,
    IpIntelNotConfigured,
    IpIntelRateLimited,
    IpIntelUnavailable,
)
from ..ports import (
    Clock,
    EphemeralStore,
    IpIntelRecord,
    IpIntelStore,
    IpReputationSource,
    Sealer,
)
from ..schemas.ip_intel import (
    DEFAULT_MAX_AGE_DAYS,
    IpCategory,
    IpIntelSettings,
    IpIntelSettingsUpdate,
    IpReputation,
)
from ..security.client import ClientIp
from .setting_rows import MemorySettingRow, SqlSettingRow

log = logging.getLogger(__name__)

# Ties the sealed key to its purpose, so no other sealed value can stand in for it.
KEY_CONTEXT = b"settings.ip-intel.abuseipdb-key"
REPORT_PAGE = "https://www.abuseipdb.com/check/{ip}"


# ---- the stored settings ----


class SqlIpIntelStore(SqlSettingRow[IpIntelRecord]):
    """The `ip_intel` row in `settings`; a missing or damaged row reads as "no key"."""

    KEY = "ip_intel"

    @staticmethod
    def encode(record: IpIntelRecord) -> dict[str, Any]:
        return {
            "api_key_sealed": SqlSettingRow.pack_sealed(record.api_key_sealed),
            "max_age_days": record.max_age_days,
        }

    @staticmethod
    def decode(value: Any) -> IpIntelRecord:
        if not isinstance(value, dict):
            return IpIntelRecord()
        days = value.get("max_age_days")
        sealed = value.get("api_key_sealed")
        return IpIntelRecord(
            api_key_sealed=SqlSettingRow.unpack_sealed(sealed, "AbuseIPDB key"),
            # `type(...) is int` keeps out True and False, which Python counts as ints.
            max_age_days=days if type(days) is int and 1 <= days <= 365 else DEFAULT_MAX_AGE_DAYS,
        )


class MemoryIpIntelStore(MemorySettingRow[IpIntelRecord]):
    """AbuseIPDB settings kept in memory: for tests and an app built without a database."""

    def __init__(self, record: IpIntelRecord | None = None) -> None:
        super().__init__(record or IpIntelRecord())


@dataclass(frozen=True)
class IpIntelView:
    """The AbuseIPDB settings in force right now: the stored ones with the environment on top."""

    key: SecretStr | None
    source: Literal["env", "dashboard"] | None
    max_age_days: int
    # A key is saved but this APP_MASTER_KEY cannot open it.
    unreadable: bool = False

    @classmethod
    def of(cls, record: IpIntelRecord, config: AdminConfig, sealer: Sealer) -> IpIntelView:
        days = record.max_age_days
        if config.abuseipdb_api_key is not None:
            return cls(config.abuseipdb_api_key, "env", days)
        if record.api_key_sealed is None:
            return cls(None, None, days)
        try:
            key = sealer.open(record.api_key_sealed, KEY_CONTEXT).decode()
        except Exception:
            log.warning("the saved AbuseIPDB key cannot be opened with this APP_MASTER_KEY")
            return cls(None, None, days, unreadable=True)
        return cls(SecretStr(key), "dashboard", days)

    @property
    def hint(self) -> str | None:
        """The key's last four characters, or fewer for a short key so most of it stays hidden."""
        if self.key is None:
            return None
        key = self.key.get_secret_value()
        shown = min(4, len(key) // 2)
        return "…" + (key[-shown:] if shown else "")

    def settings(self) -> IpIntelSettings:
        return IpIntelSettings(
            configured=self.key is not None,
            source=self.source,
            key_hint=self.hint,
            max_age_days=self.max_age_days,
        )


# ---- talking to AbuseIPDB ----


class AbuseIpdbAnswer:
    """The `data` object of one AbuseIPDB check answer, read with suspicion.

    Only the confidence score is required. Any other field that is missing or
    of the wrong type is shown as unknown, never guessed. Reporters' comments
    and identities are never read; only the category ids of each report are.
    """

    # AbuseIPDB's published report categories (https://www.abuseipdb.com/categories).
    CATEGORIES: ClassVar[dict[int, str]] = {
        1: "DNS Compromise",
        2: "DNS Poisoning",
        3: "Fraud Orders",
        4: "DDoS Attack",
        5: "FTP Brute-Force",
        6: "Ping of Death",
        7: "Phishing",
        8: "Fraud VoIP",
        9: "Open Proxy",
        10: "Web Spam",
        11: "Email Spam",
        12: "Blog Spam",
        13: "VPN IP",
        14: "Port Scan",
        15: "Hacking",
        16: "SQL Injection",
        17: "Spoofing",
        18: "Brute-Force",
        19: "Bad Web Bot",
        20: "Exploited Host",
        21: "Web App Attack",
        22: "SSH",
        23: "IoT Targeted",
    }
    TOP_CATEGORIES = 8
    MAX_REPORTS = 10_000  # reports looked at for the category counts
    MAX_HOSTNAMES = 20
    UNREADABLE = "AbuseIPDB sent an answer that could not be read. Try again later."

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    @classmethod
    def from_body(cls, body: bytes) -> AbuseIpdbAnswer:
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            raise IpIntelUnavailable(cls.UNREADABLE) from None
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise IpIntelUnavailable(cls.UNREADABLE)
        return cls(data)

    def to_reputation(self, ip: str, checked_at: datetime) -> IpReputation:
        score = self._data.get("abuseConfidenceScore")
        if type(score) is not int:  # True and False are ints to Python, but not scores
            raise IpIntelUnavailable(self.UNREADABLE)
        return IpReputation(
            # Our own normalised address, not whatever the answer claims it was about.
            ip=ip,
            abuse_confidence_score=min(100, max(0, score)),
            total_reports=self.count("totalReports"),
            distinct_reporters=self.count("numDistinctUsers"),
            last_reported_at=self.moment("lastReportedAt"),
            country_code=self.country(),
            usage_type=self.text("usageType", 100),
            isp=self.text("isp", 200),
            domain=self.text("domain", 253),
            hostnames=self.hostnames(),
            is_tor=self._data.get("isTor") is True,
            is_whitelisted=self.flag("isWhitelisted"),
            categories=self.categories(),
            checked_at=checked_at,
            cached=False,
            report_url=REPORT_PAGE.format(ip=ip),
        )

    def count(self, name: str) -> int:
        value = self._data.get(name)
        return max(0, value) if type(value) is int else 0

    def flag(self, name: str) -> bool | None:
        value = self._data.get(name)
        return value if isinstance(value, bool) else None

    @classmethod
    def _clean(cls, value: Any, limit: int) -> str | None:
        """Printable text cut to `limit`, or None for anything that is not text."""
        if not isinstance(value, str):
            return None
        text = "".join(ch for ch in value[: limit * 2] if ch.isprintable()).strip()
        return text[:limit] or None

    def text(self, name: str, limit: int) -> str | None:
        return self._clean(self._data.get(name), limit)

    def country(self) -> str | None:
        code = self.text("countryCode", 8)
        usable = code is not None and len(code) == 2 and code.isascii() and code.isalpha()
        return code.upper() if usable and code else None

    def moment(self, name: str) -> datetime | None:
        value = self._data.get(name)
        if not isinstance(value, str) or len(value) > 64:
            return None
        try:
            when = datetime.fromisoformat(value)
        except ValueError:
            return None
        return when if when.tzinfo else when.replace(tzinfo=UTC)

    def hostnames(self) -> list[str]:
        value = self._data.get("hostnames")
        if not isinstance(value, list):
            return []
        names = (self._clean(item, 253) for item in value[: self.MAX_HOSTNAMES * 5])
        return [name for name in names if name][: self.MAX_HOSTNAMES]

    def categories(self) -> list[IpCategory]:
        """How many recent reports named each category (a report counts once per category)."""
        reports = self._data.get("reports")
        if not isinstance(reports, list):
            return []
        counts: Counter[int] = Counter()
        for report in reports[: self.MAX_REPORTS]:
            ids = report.get("categories") if isinstance(report, dict) else None
            if isinstance(ids, list):
                counts.update({i for i in ids if type(i) is int and 1 <= i <= 1000})
        top = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[: self.TOP_CATEGORIES]
        return [
            IpCategory(id=i, name=self.CATEGORIES.get(i, f"Category {i}"), count=n) for i, n in top
        ]


class AbuseIpdbClient:
    """Asks AbuseIPDB's v2 `check` endpoint about one address.

    The key only ever goes to api.abuseipdb.com: the URL is fixed, redirects
    are not followed, timeouts are short and the answer's size is capped.
    `transport` lets tests answer instead of the real service.
    """

    URL = "https://api.abuseipdb.com/api/v2/check"
    TIMEOUT = httpx.Timeout(5.0)
    MAX_BODY = 4 * 1024 * 1024
    MAX_RETRY_AFTER_S = 24 * 3600

    def __init__(self, clock: Clock, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._clock = clock
        self._transport = transport

    async def check(self, ip: str, max_age_days: int, api_key: str) -> IpReputation:
        status, retry_after, body = await self._fetch(ip, max_age_days, api_key)
        if status in {401, 403}:
            raise IpIntelKeyRejected()
        if status == 429:
            raise IpIntelRateLimited(self._seconds(retry_after))
        if status != 200:
            log.warning("AbuseIPDB answered HTTP %s to a check", status)
            raise IpIntelUnavailable(f"AbuseIPDB answered HTTP {status}. Try again later.")
        return AbuseIpdbAnswer.from_body(body).to_reputation(ip, self._clock.now())

    async def _fetch(
        self, ip: str, max_age_days: int, api_key: str
    ) -> tuple[int, str | None, bytes]:
        """One GET: the status, any Retry-After, and the body (read only for a 200)."""
        params = {"ipAddress": ip, "maxAgeInDays": str(max_age_days), "verbose": "true"}
        headers = {"Key": api_key, "Accept": "application/json"}
        try:
            async with (
                httpx.AsyncClient(
                    transport=self._transport,
                    timeout=self.TIMEOUT,
                    follow_redirects=False,
                    headers={"User-Agent": "scb-ip-lookup"},
                ) as client,
                client.stream("GET", self.URL, params=params, headers=headers) as response,
            ):
                if response.status_code != 200:
                    return response.status_code, response.headers.get("retry-after"), b""
                return 200, None, await self._read_capped(response)
        except httpx.TimeoutException:
            raise IpIntelUnavailable("AbuseIPDB did not answer in time. Try again later.") from None
        except httpx.HTTPError as exc:
            log.warning("could not reach AbuseIPDB: %s", type(exc).__name__)
            raise IpIntelUnavailable() from None

    @classmethod
    async def _read_capped(cls, response: httpx.Response) -> bytes:
        too_large = IpIntelUnavailable("AbuseIPDB sent an answer that is too large to use.")
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > cls.MAX_BODY:
            raise too_large
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > cls.MAX_BODY:
                raise too_large
        return bytes(body)

    @classmethod
    def _seconds(cls, retry_after: str | None) -> int | None:
        """Retry-After in whole seconds; a date or anything odd counts as not given."""
        value = (retry_after or "").strip()
        if not value.isascii() or not value.isdigit() or len(value) > 10:
            return None
        return min(int(value), cls.MAX_RETRY_AFTER_S)


# ---- the cache and the service ----


class IpReputationCache:
    """Answers kept for a day, per address and look-back window.

    Every key carries a generation. Changing the settings starts a new one, so
    older answers are no longer found and simply expire.
    """

    TTL_S = 24 * 3600
    PREFIX = "admin:ip-intel"
    GENERATION_KEY = f"{PREFIX}:generation"

    def __init__(self, ephemeral: EphemeralStore) -> None:
        self._ephemeral = ephemeral

    async def get(self, ip: str, max_age_days: int) -> IpReputation | None:
        raw = await self._ephemeral.get(await self._key(ip, max_age_days))
        if raw is None:
            return None
        try:
            found = IpReputation.model_validate_json(raw)
        except ValidationError:
            return None  # damaged or from an older shape: ask again
        return found.model_copy(update={"cached": True}) if found.ip == ip else None

    async def put(self, reputation: IpReputation, max_age_days: int) -> None:
        key = await self._key(reputation.ip, max_age_days)
        await self._ephemeral.put(key, reputation.model_dump_json(), self.TTL_S)

    async def invalidate(self) -> None:
        # Kept as long as the answers it hides, so an expired generation hides nothing alive.
        await self._ephemeral.put(self.GENERATION_KEY, secrets.token_hex(8), self.TTL_S * 2)

    async def _key(self, ip: str, max_age_days: int) -> str:
        generation = await self._ephemeral.get(self.GENERATION_KEY) or "0"
        return f"{self.PREFIX}:lookup:{generation}:{max_age_days}:{ip}"


class IpIntelService:
    """The AbuseIPDB settings and lookups behind /ip-intel.

    The key is sealed on the way in and only its last characters are shown.
    ABUSEIPDB_API_KEY wins over a saved key; saving or removing one is still
    allowed then, it just is not used until the environment value goes.
    """

    def __init__(
        self,
        config: AdminConfig,
        store: IpIntelStore,
        sealer: Sealer,
        source: IpReputationSource,
        cache: IpReputationCache,
    ) -> None:
        self._config = config
        self._store = store
        self._sealer = sealer
        self._source = source
        self._cache = cache

    async def settings(self) -> IpIntelSettings:
        return (await self._view()).settings()

    async def update(self, body: IpIntelSettingsUpdate) -> IpIntelSettings:
        current = await self._store.load()
        record = IpIntelRecord(current.api_key_sealed, current.max_age_days)
        if body.clears_key:
            record.api_key_sealed = None
        elif body.changes_key and body.api_key:
            record.api_key_sealed = self._sealer.seal(body.api_key.encode(), KEY_CONTEXT)
        if body.max_age_days is not None:
            record.max_age_days = body.max_age_days
        await self._store.save(record)
        if record != current:
            await self._cache.invalidate()
        return await self.settings()

    async def lookup(self, raw_ip: str, refresh: bool = False) -> IpReputation:
        ip = self.public_ip(raw_ip)
        view = await self._view()
        if view.key is None:
            if view.unreadable:
                raise IpIntelNotConfigured(
                    "The saved AbuseIPDB key cannot be opened with this APP_MASTER_KEY. "
                    "Enter it again in Settings."
                )
            raise IpIntelNotConfigured()
        if not refresh and (found := await self._cache.get(ip, view.max_age_days)):
            return found
        reputation = await self._source.check(ip, view.max_age_days, view.key.get_secret_value())
        await self._cache.put(reputation, view.max_age_days)
        return reputation

    @staticmethod
    def public_ip(raw: str) -> str:
        """The address in its normal written form, or InvalidIp unless it is one public address.

        IPv4-mapped IPv6 is unwrapped first, so ::ffff:10.0.0.1 is the private 10.0.0.1.
        """
        address = ClientIp.parse(raw)
        if address is None or (isinstance(address, IPv6Address) and address.scope_id):
            raise InvalidIp()
        if (
            not address.is_global
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
            or address.is_loopback
            or address.is_link_local
        ):
            raise InvalidIp()
        return str(address)

    async def _view(self) -> IpIntelView:
        return IpIntelView.of(await self._store.load(), self._config, self._sealer)

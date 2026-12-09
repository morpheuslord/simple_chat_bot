"""Login rate limiting."""

from __future__ import annotations

import hashlib

from ..config import AdminConfig
from ..errors import RateLimited
from ..ports import EphemeralStore


class LoginThrottle:
    """Counts failed logins per email+IP and per IP in a fixed window."""

    def __init__(self, config: AdminConfig, ephemeral: EphemeralStore) -> None:
        self._config = config
        self._ephemeral = ephemeral

    @staticmethod
    def _account_key(ip: str, email: str) -> str:
        digest = hashlib.sha256(email.strip().lower().encode()).hexdigest()[:32]
        return f"admin:login-fail:acct:{ip}:{digest}"

    @staticmethod
    def _ip_key(ip: str) -> str:
        return f"admin:login-fail:ip:{ip}"

    async def check(self, ip: str, email: str) -> None:
        limits = (
            (self._account_key(ip, email), self._config.login_max_failures_per_account),
            (self._ip_key(ip), self._config.login_max_failures_per_ip),
        )
        for key, limit in limits:
            if int(await self._ephemeral.get(key) or 0) >= limit:
                raise RateLimited(await self._ephemeral.ttl(key))

    async def record_failure(self, ip: str, email: str) -> None:
        window = self._config.login_window_s
        await self._ephemeral.increment(self._account_key(ip, email), window)
        await self._ephemeral.increment(self._ip_key(ip), window)

    async def clear(self, ip: str, email: str) -> None:
        await self._ephemeral.delete(self._account_key(ip, email))

"""Login rate limiting and the TOTP lockout."""

from __future__ import annotations

import hashlib
from uuid import UUID

from ..config import AdminConfig
from ..errors import RateLimited
from ..ports import EphemeralStore


class LoginThrottle:
    """Counts sign-in attempts, wrong current passwords and wrong TOTP codes.

    Sign-in attempts are counted three ways within `login_window_s`: per
    address, per account from that address, and per account from every
    address together (so guesses spread over many addresses still run out).
    Each attempt is counted before the password is checked, so a burst of
    parallel guesses cannot all pass the check before any of them is recorded;
    a correct password then takes its own attempt back and clears the
    per-address account counter.

    The TOTP counter belongs to the admin, not to the pending login or the
    caller's address, so signing in again with the right password does not
    buy more guesses. Only a correct code clears it. Every time the limit is
    hit the account is locked for twice as long as the time before, up to a
    ceiling; the doubling is forgotten `totp_failure_memory_s` after the last lock.
    """

    MAX_DOUBLINGS = 20  # keeps the lock arithmetic small; the ceiling applies long before

    def __init__(self, config: AdminConfig, ephemeral: EphemeralStore) -> None:
        self._config = config
        self._ephemeral = ephemeral

    @staticmethod
    def _email_digest(email: str) -> str:
        return hashlib.sha256(email.strip().lower().encode()).hexdigest()[:32]

    @classmethod
    def _account_key(cls, ip: str, email: str) -> str:
        return f"admin:login-fail:acct:{ip}:{cls._email_digest(email)}"

    @classmethod
    def _any_ip_key(cls, email: str) -> str:
        return f"admin:login-fail:acct-any:{cls._email_digest(email)}"

    @staticmethod
    def _ip_key(ip: str) -> str:
        return f"admin:login-fail:ip:{ip}"

    @staticmethod
    def _password_key(admin_id: UUID) -> str:
        return f"admin:password-fail:{admin_id}"

    @staticmethod
    def _totp_key(kind: str, admin_id: UUID) -> str:
        return f"admin:totp-{kind}:{admin_id}"

    async def begin(self, ip: str, email: str) -> None:
        """Count one sign-in attempt, before its password is checked.

        Raises RateLimited when any budget is spent. The address is counted
        first and a refusal stops there, so a blocked address cannot also run
        down an account's budget for everyone else.
        """
        limits = (
            (self._ip_key(ip), self._config.login_max_failures_per_ip),
            (self._account_key(ip, email), self._config.login_max_failures_per_account),
            (self._any_ip_key(email), self._config.login_max_failures_per_account_any_ip),
        )
        for key, limit in limits:
            if await self._ephemeral.increment(key, self._config.login_window_s) > limit:
                raise RateLimited(await self._ephemeral.ttl(key))

    async def succeeded(self, ip: str, email: str) -> None:
        """A correct password: take its attempt back and clear the per-address account count.

        The all-addresses count only loses this one attempt, so someone else's
        wrong guesses keep counting after the owner signs in.
        """
        await self._ephemeral.delete(self._account_key(ip, email))
        await self._ephemeral.decrement(self._ip_key(ip))
        await self._ephemeral.decrement(self._any_ip_key(email))

    # ---- current password checks (signed-in users) ----

    async def begin_password_check(self, admin_id: UUID) -> None:
        """Count one current-password check before it runs; RateLimited once spent."""
        key = self._password_key(admin_id)
        count = await self._ephemeral.increment(key, self._config.login_window_s)
        if count > self._config.password_change_max_failures:
            raise RateLimited(await self._ephemeral.ttl(key))

    async def password_check_passed(self, admin_id: UUID) -> None:
        await self._ephemeral.delete(self._password_key(admin_id))

    # ---- TOTP lockout (per admin) ----

    async def check_totp(self, admin_id: UUID) -> None:
        """Raise RateLimited while the admin's two-factor step is locked."""
        key = self._totp_key("lock", admin_id)
        if await self._ephemeral.get(key) is not None:
            raise RateLimited(await self._ephemeral.ttl(key))

    async def count_totp_attempt(self, admin_id: UUID) -> None:
        """Count one code attempt before the code is checked.

        Counting first means a burst of parallel guesses cannot all slip in
        before the lock lands. The attempt after the last allowed failure
        locks the account and is refused without looking at its code.
        """
        await self.check_totp(admin_id)
        key = self._totp_key("fail", admin_id)
        attempts = await self._ephemeral.increment(key, self._config.totp_failure_memory_s)
        if attempts > self._config.totp_max_failures:
            raise RateLimited(await self._lock_totp(admin_id))

    async def clear_totp(self, admin_id: UUID) -> None:
        """Forget the admin's wrong codes and lock history after a correct code."""
        for kind in ("fail", "lock", "strikes"):
            await self._ephemeral.delete(self._totp_key(kind, admin_id))

    async def _lock_totp(self, admin_id: UUID) -> int:
        """Lock the two-factor step and return the lock length in seconds."""
        # Rewritten (not incremented) so the history lives on from the latest lock.
        key = self._totp_key("strikes", admin_id)
        strikes = int(await self._ephemeral.get(key) or 0) + 1
        await self._ephemeral.put(key, str(strikes), self._config.totp_failure_memory_s)
        doublings = min(strikes - 1, self.MAX_DOUBLINGS)
        seconds = min(self._config.totp_lock_s << doublings, self._config.totp_lock_max_s)
        await self._ephemeral.put(self._totp_key("lock", admin_id), "1", seconds)
        await self._ephemeral.delete(self._totp_key("fail", admin_id))
        return seconds

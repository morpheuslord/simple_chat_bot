"""Server-side keys for signing tokens, stored sealed in ``signing_keys``."""

import asyncio
import logging
import re
import secrets
from datetime import datetime, timedelta
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, or_, select, update

from scb_core.clock import Clock
from scb_core.crypto.errors import DecryptionError
from scb_core.crypto.secret_box import SecretBox
from scb_core.db import Database
from scb_core.db.models import SigningKeyRecord

logger = logging.getLogger(__name__)


class SigningKey(BaseModel):
    """One HMAC key. ``retired_at`` is set once a newer key has replaced it."""

    model_config = ConfigDict(frozen=True)

    kid: str
    secret: bytes = Field(repr=False)
    created_at: datetime
    retired_at: datetime | None = None


class SigningKeyRing:
    """Hands out the current signing key and finds older ones for verification.

    The current key is replaced lazily: the first caller that finds it older
    than ``rotate_after`` creates a new one. A Postgres advisory lock makes
    sure only one process rotates at a time. A retired key still verifies for
    ``max_token_lifetime + grace`` so tokens it signed live out their time.
    Keys are cached in memory for ``cache_ttl``.
    """

    KID_PATTERN: ClassVar[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_-]{1,64}")
    # Arbitrary fixed id for pg_advisory_xact_lock, shared by every process.
    ROTATION_LOCK_ID: ClassVar[int] = 0x5CB0_0001
    MIN_REFRESH_INTERVAL: ClassVar[timedelta] = timedelta(seconds=1)

    def __init__(
        self,
        database: Database,
        secret_box: SecretBox,
        clock: Clock,
        rotate_after: timedelta = timedelta(hours=24),
        max_token_lifetime: timedelta = timedelta(hours=24),
        grace: timedelta = timedelta(hours=1),
        cache_ttl: timedelta = timedelta(seconds=60),
    ) -> None:
        self._database = database
        self._box = secret_box
        self._clock = clock
        self._rotate_after = rotate_after
        self._max_token_lifetime = max_token_lifetime
        self._verify_window = max_token_lifetime + grace
        self._cache_ttl = cache_ttl
        self._keys: dict[str, SigningKey] = {}
        self._loaded_at: datetime | None = None
        self._lock = asyncio.Lock()

    @property
    def max_token_lifetime(self) -> timedelta:
        return self._max_token_lifetime

    async def current(self) -> SigningKey:
        """The key to sign new tokens with, rotating it first if it is too old."""
        now = self._clock.now()
        if self._is_stale(now):
            await self._reload(now)
        active = self._newest_active()
        if active is not None and now - active.created_at < self._rotate_after:
            return active
        async with self._lock:
            return await self._rotate(now)

    async def get(self, kid: str) -> SigningKey | None:
        """The key with this id, if it may still be used to verify tokens."""
        if not isinstance(kid, str) or not self.KID_PATTERN.fullmatch(kid):
            return None
        now = self._clock.now()
        if self._is_stale(now) or (kid not in self._keys and self._may_refresh(now)):
            await self._reload(now)
        key = self._keys.get(kid)
        if key is None or not self._verifiable(key, now):
            return None
        return key

    def _is_stale(self, now: datetime) -> bool:
        return self._loaded_at is None or now - self._loaded_at >= self._cache_ttl

    def _may_refresh(self, now: datetime) -> bool:
        # Unknown kids trigger at most one reload per interval, so forged
        # tokens cannot turn into a flood of database queries.
        return self._loaded_at is None or now - self._loaded_at >= self.MIN_REFRESH_INTERVAL

    def _verifiable(self, key: SigningKey, now: datetime) -> bool:
        return key.retired_at is None or now < key.retired_at + self._verify_window

    def _newest_active(self) -> SigningKey | None:
        active = [key for key in self._keys.values() if key.retired_at is None]
        return max(active, key=lambda key: key.created_at, default=None)

    async def _reload(self, now: datetime) -> None:
        async with self._database.session() as session:
            records = await session.scalars(
                select(SigningKeyRecord).where(
                    or_(
                        SigningKeyRecord.retired_at.is_(None),
                        SigningKeyRecord.retired_at > now - self._verify_window,
                    )
                )
            )
            self._keys = {key.kid: key for key in map(self._unseal, records) if key is not None}
        self._loaded_at = now

    async def _rotate(self, now: datetime) -> SigningKey:
        async with self._database.session() as session:
            await session.execute(select(func.pg_advisory_xact_lock(self.ROTATION_LOCK_ID)))
            records = await session.scalars(
                select(SigningKeyRecord)
                .where(SigningKeyRecord.retired_at.is_(None))
                .order_by(SigningKeyRecord.created_at.desc())
            )
            for record in records:
                key = self._unseal(record)
                if key is not None and now - key.created_at < self._rotate_after:
                    # Another process rotated while we waited for the lock.
                    await session.commit()
                    await self._reload(now)
                    return key
            await session.execute(
                update(SigningKeyRecord)
                .where(SigningKeyRecord.retired_at.is_(None))
                .values(retired_at=now)
            )
            await session.execute(
                delete(SigningKeyRecord).where(
                    SigningKeyRecord.retired_at <= now - self._verify_window
                )
            )
            kid = secrets.token_urlsafe(9)
            secret = secrets.token_bytes(32)
            session.add(
                SigningKeyRecord(
                    kid=kid,
                    secret=self._box.seal(secret, self._context(kid)),
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.commit()
        await self._reload(now)
        return SigningKey(kid=kid, secret=secret, created_at=now)

    def _unseal(self, record: SigningKeyRecord) -> SigningKey | None:
        try:
            secret = self._box.open(record.secret, self._context(record.kid))
        except DecryptionError:
            # A key sealed under another master key (or tampered with) is unusable.
            logger.warning("signing key %s could not be opened and is ignored", record.kid)
            return None
        return SigningKey(
            kid=record.kid,
            secret=secret,
            created_at=record.created_at,
            retired_at=record.retired_at,
        )

    @staticmethod
    def _context(kid: str) -> bytes:
        return b"signing_keys:" + kid.encode()

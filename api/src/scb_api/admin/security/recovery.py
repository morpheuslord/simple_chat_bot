"""Single-use recovery codes for two-factor sign-in.

Ten codes like `k7m2-9xqp`, drawn from an alphabet without look-alike
characters (about 40 bits each). Only a keyed hash is stored: HMAC-SHA256
under a key derived from the master key, bound to the admin's id, so a
leaked table is useless without the key and a code works for one account
only. The two-factor lockout counts recovery codes like any other code, so
they cannot be guessed online either.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from uuid import UUID

from ..ports import RecoveryCodeStore


class RecoveryCodes:
    COUNT = 10
    ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"  # no 0/o, 1/l/i
    HALF = 4
    _SHAPE = re.compile(r"[a-z0-9]{4}-?[a-z0-9]{4}", re.ASCII)
    KEY_LABEL = b"scb/admin/recovery-codes/v1"

    def __init__(self, key: bytes, store: RecoveryCodeStore) -> None:
        if len(key) < 32:
            raise ValueError("the recovery code key must be at least 32 bytes")
        self._key = key
        self._store = store

    @classmethod
    def key_from(cls, secret: bytes) -> bytes:
        """A key for this purpose only, derived from another secret key."""
        return hmac.new(secret, cls.KEY_LABEL, hashlib.sha256).digest()

    @classmethod
    def looks_like(cls, code: str) -> bool:
        """True for something shaped like a recovery code (a TOTP code never is)."""
        return cls._SHAPE.fullmatch(code.strip().lower()) is not None

    @staticmethod
    def _normalise(code: str) -> str:
        return code.strip().lower().replace("-", "")

    def _hash(self, admin_id: UUID, code: str) -> str:
        message = f"{admin_id}:{self._normalise(code)}".encode()
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

    def _new_code(self) -> str:
        chars = "".join(secrets.choice(self.ALPHABET) for _ in range(self.HALF * 2))
        return f"{chars[: self.HALF]}-{chars[self.HALF :]}"

    async def issue(self, admin_id: UUID) -> list[str]:
        """A fresh set of codes, replacing any old ones. Only shown this once."""
        codes: list[str] = []
        while len(codes) < self.COUNT:
            code = self._new_code()
            if code not in codes:
                codes.append(code)
        await self._store.replace(admin_id, [self._hash(admin_id, c) for c in codes])
        return codes

    async def use(self, admin_id: UUID, code: str) -> bool:
        """Spend one code. True once per code; anything else is False."""
        if not self.looks_like(code):
            return False
        return await self._store.consume(admin_id, self._hash(admin_id, code))

    async def left(self, admin_id: UUID) -> int:
        return await self._store.count(admin_id)

    async def clear(self, admin_id: UUID) -> None:
        await self._store.clear(admin_id)

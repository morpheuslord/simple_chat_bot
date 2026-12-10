"""TOTP second factor."""

from __future__ import annotations

import hmac
from uuid import UUID

import pyotp

from ..ports import AdminRecord, Clock, EphemeralStore, Sealer, SettingsService

STEP_SECONDS = 30
ISSUER = "Source-Locked Chatbot"


class TotpService:
    """Creates secrets and checks codes, accepting each code only once."""

    def __init__(self, clock: Clock, sealer: Sealer, ephemeral: EphemeralStore) -> None:
        self._clock = clock
        self._sealer = sealer
        self._ephemeral = ephemeral

    def new_secret(self) -> str:
        return pyotp.random_base32()

    def uri(self, secret: str, email: str) -> str:
        return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER)

    @staticmethod
    def _context(admin_id: UUID) -> bytes:
        return b"admins.totp:" + str(admin_id).encode()

    def seal(self, admin_id: UUID, secret: str) -> bytes:
        return self._sealer.seal(secret.encode(), self._context(admin_id))

    def open(self, admin_id: UUID, sealed: bytes) -> str:
        return self._sealer.open(sealed, self._context(admin_id)).decode()

    async def verify(self, admin_id: UUID, secret: str, code: str) -> bool:
        """True when the code matches now or one step either side and was not used before."""
        step = int(self._clock.now().timestamp()) // STEP_SECONDS
        totp = pyotp.TOTP(secret, interval=STEP_SECONDS)
        matched: int | None = None
        for candidate in (step - 1, step, step + 1):
            expected = totp.at(candidate * STEP_SECONDS)
            if hmac.compare_digest(expected.encode(), code.encode()):
                matched = candidate
        if matched is None:
            return False
        key = f"admin:totp:used:{admin_id}:{matched}"
        return await self._ephemeral.put_if_absent(key, "1", STEP_SECONDS * 4)


class TotpPolicy:
    """Who must use two-factor sign-in.

    A user must when their own `totp_required` flag is on, or when the
    install-wide switch requires it for everyone. Anyone else may skip
    enrolling. Once enrolled, the code is always asked for: this only decides
    whether someone without two-factor may get in (or turn it off).
    """

    def __init__(self, settings: SettingsService) -> None:
        self._settings = settings

    async def required_for_all(self) -> bool:
        return await self._settings.totp_required_for_all()

    async def required_for(self, admin: AdminRecord) -> bool:
        return admin.totp_required or await self.required_for_all()

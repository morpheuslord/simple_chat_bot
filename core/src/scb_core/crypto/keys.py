"""Purpose-specific keys derived from the install's master key."""

import re
from typing import ClassVar

from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from scb_core.settings import AppSettings


class KeyDerivation:
    """Derives independent sub-keys from APP_MASTER_KEY with HKDF-SHA256.

    Each purpose uses its own label (for example ``"scb/secret-box/v1"``), so
    a key leaked from one purpose says nothing about the others.
    """

    MASTER_KEY_BYTES: ClassVar[int] = 32
    SALT: ClassVar[bytes] = b"scb-key-derivation-v1"
    _LABEL: ClassVar[re.Pattern[str]] = re.compile(r"[\x21-\x7e]{1,128}")

    def __init__(self, master_key: bytes) -> None:
        if not isinstance(master_key, bytes) or len(master_key) != self.MASTER_KEY_BYTES:
            raise ValueError("the master key must be exactly 32 bytes")
        self._master_key = master_key

    @classmethod
    def from_settings(cls, settings: AppSettings) -> "KeyDerivation":
        return cls(settings.master_key)

    def derive(self, label: str, length: int = 32) -> bytes:
        """Return ``length`` bytes of key material for the purpose named by ``label``."""
        if not isinstance(label, str) or not self._LABEL.fullmatch(label):
            raise ValueError("key labels are 1-128 printable ASCII characters without spaces")
        if not 16 <= length <= 1024:
            raise ValueError("derived keys must be between 16 and 1024 bytes")
        hkdf = HKDF(algorithm=SHA256(), length=length, salt=self.SALT, info=label.encode())
        return hkdf.derive(self._master_key)

    def __repr__(self) -> str:
        return "KeyDerivation(<hidden>)"

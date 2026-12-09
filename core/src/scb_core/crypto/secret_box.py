"""Encryption for secrets kept in Postgres (provider keys, TOTP seeds, signing keys)."""

import secrets
from typing import ClassVar

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from scb_core.crypto.errors import DecryptionError
from scb_core.crypto.keys import KeyDerivation


class SecretBox:
    """AES-256-GCM with a random 12-byte nonce.

    Sealed layout: ``version (1 byte) | nonce (12) | ciphertext + tag (16)``.
    The version byte is authenticated too. An optional ``context`` (for
    example the row's id) binds a sealed value to where it is stored, so it
    cannot be copied into another row and still open.
    """

    KEY_LABEL: ClassVar[str] = "scb/secret-box/v1"
    VERSION: ClassVar[int] = 1
    NONCE_BYTES: ClassVar[int] = 12
    TAG_BYTES: ClassVar[int] = 16
    KEY_BYTES: ClassVar[int] = 32

    def __init__(self, key: bytes) -> None:
        if not isinstance(key, bytes) or len(key) != self.KEY_BYTES:
            raise ValueError("SecretBox needs a 32-byte key")
        self._aead = AESGCM(key)

    @classmethod
    def from_key_derivation(cls, keys: KeyDerivation) -> "SecretBox":
        return cls(keys.derive(cls.KEY_LABEL))

    def seal(self, plaintext: bytes, context: bytes = b"") -> bytes:
        self._require_bytes(plaintext, context)
        header = bytes([self.VERSION])
        nonce = secrets.token_bytes(self.NONCE_BYTES)
        return header + nonce + self._aead.encrypt(nonce, plaintext, header + context)

    def open(self, sealed: bytes, context: bytes = b"") -> bytes:
        self._require_bytes(sealed, context)
        if len(sealed) < 1 + self.NONCE_BYTES + self.TAG_BYTES:
            raise DecryptionError("sealed value is too short")
        if sealed[0] != self.VERSION:
            raise DecryptionError("sealed value has an unknown version")
        header, nonce = sealed[:1], sealed[1 : 1 + self.NONCE_BYTES]
        try:
            return self._aead.decrypt(nonce, sealed[1 + self.NONCE_BYTES :], header + context)
        except InvalidTag:
            raise DecryptionError("sealed value could not be opened") from None

    @staticmethod
    def _require_bytes(*values: object) -> None:
        if not all(isinstance(value, bytes) for value in values):
            raise TypeError("SecretBox works on bytes only")

    def __repr__(self) -> str:
        return "SecretBox(<hidden>)"

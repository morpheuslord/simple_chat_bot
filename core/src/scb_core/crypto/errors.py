"""Errors raised by the crypto package. Messages never contain key material."""


class CryptoError(Exception):
    """Base class for crypto failures."""


class DecryptionError(CryptoError):
    """Sealed data could not be opened: wrong key, wrong context, or tampered."""


class TokenError(CryptoError):
    """Base class for token verification failures."""


class TokenInvalid(TokenError):
    """The token is malformed, forged, for another audience, or signed by an unknown key."""


class TokenExpired(TokenError):
    """The token was genuine but its lifetime is over."""

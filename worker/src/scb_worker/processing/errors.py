"""Errors raised while turning a source into knowledge. Messages are safe to show admins."""

from __future__ import annotations


class SourceError(Exception):
    """Base class: the source cannot be ingested, and retrying will not help."""


class UnsupportedFormatError(SourceError):
    """The file type is not one we ingest (legacy Office formats land here)."""


class SourceTooLargeError(SourceError):
    """The file, or what it expands to, is over the allowed size."""


class EmptySourceError(SourceError):
    """The source has no usable text."""


class CorruptSourceError(SourceError):
    """The file could not be parsed."""


class ProtectedSourceError(SourceError):
    """The file is encrypted or password protected."""


class UnsafeUrlError(SourceError):
    """The URL points somewhere we refuse to fetch (private network, bad scheme, ...)."""


class FetchError(SourceError):
    """A page could not be fetched (status, type, size or network problem)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status

"""Which host sites may embed a bot."""

import re
from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from scb_core.settings import HostName


class InvalidOrigin(ValueError):
    """An allowed-origin entry is not in one of the accepted forms."""


class Origin(BaseModel):
    """A parsed origin: scheme, host and port (None means the default port)."""

    model_config = ConfigDict(frozen=True)

    SHAPE: ClassVar[re.Pattern[str]] = re.compile(
        r"(https?)://(\*\.)?([a-z0-9.-]+)(?::([1-9][0-9]{0,4}))?"
    )
    DEFAULT_PORTS: ClassVar[dict[str, int]] = {"https": 443, "http": 80}
    MAX_LENGTH: ClassVar[int] = 300

    scheme: str
    host: str
    port: int | None
    wildcard: bool = False

    @classmethod
    def parse(cls, value: str, allow_wildcard: bool) -> "Origin | None":
        """Parse ``scheme://host[:port]``; anything else (paths, userinfo, unicode) is None."""
        if not isinstance(value, str) or len(value) > cls.MAX_LENGTH or not value.isascii():
            return None
        match = cls.SHAPE.fullmatch(value.lower())
        if match is None:
            return None
        scheme, star, host, port_text = match.groups()
        if star and not allow_wildcard:
            return None
        if not HostName.is_valid(host):
            return None
        port = int(port_text) if port_text else None
        if port is not None and port > 65535:
            return None
        if port == cls.DEFAULT_PORTS[scheme]:
            port = None
        return cls(scheme=scheme, host=host, port=port, wildcard=bool(star))

    @property
    def is_localhost(self) -> bool:
        return self.scheme == "http" and self.host == "localhost" and not self.wildcard

    def matches(self, other: "Origin") -> bool:
        """True when ``other`` (a real browser origin) is covered by this entry."""
        if (self.scheme, self.port) != (other.scheme, other.port):
            return False
        if self.wildcard:
            return other.host.endswith("." + self.host)
        return other.host == self.host

    def __str__(self) -> str:
        host = f"*.{self.host}" if self.wildcard else self.host
        port = f":{self.port}" if self.port is not None else ""
        return f"{self.scheme}://{host}{port}"


class OriginPolicy:
    """Decides whether a browser origin may embed a bot.

    Accepted entries:
    - exact ``https://host[:port]`` origins;
    - ``https://*.example.com``, which matches any subdomain of example.com
      but never example.com itself or look-alikes such as evilexample.com;
    - ``http://localhost[:port]``, honoured only when ``allow_http_localhost``.

    Paths, query strings, user info, unicode hosts (use punycode) and
    wildcards anywhere else are rejected.
    """

    MAX_ENTRIES = 50

    def __init__(self, allowed: list[str], allow_http_localhost: bool = False) -> None:
        if len(allowed) > self.MAX_ENTRIES:
            raise InvalidOrigin(f"at most {self.MAX_ENTRIES} allowed origins per bot")
        self._allow_localhost = allow_http_localhost
        self._entries: list[Origin] = []
        for entry in allowed:
            origin = self._parse_entry(entry)
            if origin not in self._entries:
                self._entries.append(origin)

    @property
    def origins(self) -> list[str]:
        """Every configured entry in normalised form, including localhost ones."""
        return [str(entry) for entry in self._entries]

    def allows(self, origin: str | None) -> bool:
        """True only for an origin that one of the active entries covers."""
        if origin is None:
            return False
        parsed = Origin.parse(origin, allow_wildcard=False)
        if parsed is None:
            return False
        return any(entry.matches(parsed) for entry in self._active())

    def listed(self, origin: str | None) -> bool:
        """True when any entry covers the origin, active or not.

        Tells an owner's own localhost entry, switched off outside development,
        from an origin nobody listed.
        """
        if origin is None:
            return False
        parsed = Origin.parse(origin, allow_wildcard=False)
        if parsed is None:
            return False
        return any(entry.matches(parsed) for entry in self._entries)

    def frame_ancestors(self) -> str:
        """The source list for a CSP ``frame-ancestors`` directive."""
        sources = [str(entry) for entry in self._active()]
        return " ".join(sources) if sources else "'none'"

    def _active(self) -> list[Origin]:
        return [entry for entry in self._entries if self._allow_localhost or not entry.is_localhost]

    @staticmethod
    def _parse_entry(entry: str) -> Origin:
        origin = Origin.parse(entry, allow_wildcard=True)
        if origin is None:
            raise InvalidOrigin("origins must look like https://www.example.com")
        if origin.scheme == "http" and not origin.is_localhost:
            raise InvalidOrigin("plain http is only allowed for http://localhost")
        if origin.wildcard and origin.host.count(".") < 1:
            raise InvalidOrigin("a wildcard needs a registered domain, e.g. https://*.example.com")
        return origin

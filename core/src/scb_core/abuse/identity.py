"""Who is asking: the visitor's address, scoring network, and keyed hashes."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


class InvalidClientAddress(Exception):
    """The trusted client-IP header was missing or unusable."""


class ClientIdentity(BaseModel):
    """A visitor as the gateway sees them.

    ``network`` is the unit that gets scored and banned: the address itself
    for IPv4, the /64 for IPv6. ``ip_hash`` is a keyed hash of that network,
    so Redis never holds a raw address.
    """

    model_config = ConfigDict(frozen=True)

    ip: str
    network: str
    ip_hash: str
    ua_hash: str
    country: str | None = None


class IdentityResolver:
    """Builds a ClientIdentity from the Cloudflare-provided headers only.

    The public app sits behind cloudflared and nothing else, so
    ``CF-Connecting-IP`` is the only source of truth. Anything that does not
    look like exactly one plain address is refused rather than guessed at.
    """

    MAX_HEADER_LENGTH = 64
    IPV6_SCORING_PREFIX = 64
    _COUNTRY = re.compile(r"^[A-Z0-9]{2}$")
    _ADDRESS_CHARS = re.compile(r"^[0-9A-Fa-f:.]+$")

    def __init__(self, hash_key: bytes) -> None:
        if len(hash_key) < 16:
            raise ValueError("hash key must be at least 16 bytes")
        self._key = hash_key

    def resolve(
        self,
        connecting_ip: Sequence[str],
        user_agent: str | None = None,
        country: str | None = None,
    ) -> ClientIdentity:
        """Turn the raw header values into an identity or raise InvalidClientAddress."""
        address = self._parse_address(connecting_ip)
        network = self._network_for(address)
        return ClientIdentity(
            ip=str(address),
            network=network,
            ip_hash=self.hash_network(network),
            ua_hash=self._digest(b"ua", (user_agent or "").encode("utf-8", "replace")),
            country=self._parse_country(country),
        )

    def hash_network(self, network: str) -> str:
        """Keyed hash of a scoring network, as used in Redis keys."""
        return self._digest(b"ip", network.encode("ascii"))

    def network_of(self, raw_ip: str) -> str:
        """Scoring network for a single address (used for bans and exemptions)."""
        return self._network_for(self._parse_address([raw_ip]))

    def _parse_address(self, values: Sequence[str]) -> IPAddress:
        if len(values) != 1:
            raise InvalidClientAddress("expected exactly one CF-Connecting-IP header")
        raw = values[0].strip()
        if not raw or len(raw) > self.MAX_HEADER_LENGTH or not self._ADDRESS_CHARS.match(raw):
            raise InvalidClientAddress("CF-Connecting-IP is not a plain address")
        try:
            address = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise InvalidClientAddress("CF-Connecting-IP is not a valid address") from exc
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        if address.is_unspecified or address.is_multicast:
            raise InvalidClientAddress("CF-Connecting-IP is not a unicast address")
        return address

    def _network_for(self, address: IPAddress) -> str:
        if isinstance(address, ipaddress.IPv4Address):
            return f"{address}/32"
        net = ipaddress.IPv6Network((address, self.IPV6_SCORING_PREFIX), strict=False)
        return str(net)

    def _parse_country(self, country: str | None) -> str | None:
        if country is None:
            return None
        value = country.strip().upper()
        return value if self._COUNTRY.match(value) else None

    def _digest(self, purpose: bytes, value: bytes) -> str:
        mac = hmac.new(self._key, purpose + b"\x00" + value, hashlib.sha256)
        return mac.hexdigest()[:32]

"""Who is calling: the caller's address and which dashboard listener they came through."""

from __future__ import annotations

from ipaddress import IPv4Address, IPv6Address, ip_address
from typing import Literal

from fastapi import Request

from ..config import AdminConfig

Route = Literal["local", "console"]
ROUTE_HEADER = "x-scb-route"


class ClientIp:
    """Finds the caller's address for throttling and the audit trail.

    The direct peer is normally the dashboard's nginx, so every admin would
    share one address. When (and only when) the peer is a trusted proxy, the
    address it reports is used instead: `Cf-Connecting-IP` first if Cloudflare
    Access is on, then `client_ip_header` (X-Forwarded-For). From any other
    peer those headers are ignored, because anyone can send them.
    """

    MAX_HEADER_LENGTH = 256

    def __init__(self, config: AdminConfig) -> None:
        headers = ["cf-connecting-ip"] if config.cloudflare_access_enabled else []
        if config.client_ip_header:
            headers.append(config.client_ip_header.lower())
        self._headers = tuple(headers)
        self._trusted = config.trusted_proxies

    def of(self, request: Request) -> str | None:
        """A valid IP address string, or None when the caller's address is unknown."""
        peer = self.parse(request.client.host if request.client else None)
        if peer is None or not any(peer in net for net in self._trusted):
            return str(peer) if peer else None
        for header in self._headers:
            # The trusted proxy sets this header; its value is the last entry.
            reported = self.parse(request.headers.get(header, "").split(",")[-1])
            if reported is not None:
                return str(reported)
        return str(peer)

    @classmethod
    def parse(cls, value: str | None) -> IPv4Address | IPv6Address | None:
        """One plain address (IPv4-mapped IPv6 unwrapped to IPv4), or None for anything else."""
        if not value or len(value) > cls.MAX_HEADER_LENGTH:
            return None
        try:
            address = ip_address(value.strip())
        except ValueError:
            return None
        if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
            return address.ipv4_mapped
        return address

    def from_trusted_proxy(self, request: Request) -> bool:
        """True when the direct peer is one of the trusted proxies (the dashboard's nginx)."""
        peer = self.parse(request.client.host if request.client else None)
        return peer is not None and any(peer in net for net in self._trusted)

    def route_of(self, request: Request) -> Route:
        """`console` when nginx's console listener (the tunnel's) sent the request.

        That listener sets `X-SCB-Route: console`; the LAN listener removes any
        such header. From a peer that is not a trusted proxy it means nothing.
        """
        claimed = request.headers.get(ROUTE_HEADER, "").strip().lower()
        if claimed == "console" and self.from_trusted_proxy(request):
            return "console"
        return "local"

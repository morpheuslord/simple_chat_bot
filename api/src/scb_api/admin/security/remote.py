"""Remote access: the effective settings, and the Cloudflare Access check that uses them.

The console is the dashboard on its own domain, reached through its own
Cloudflare Tunnel connector. Its settings live in the database and can be
changed from the dashboard; CF_ACCESS_TEAM_DOMAIN and CF_ACCESS_AUD in the
environment, when set, win over the stored Access values, and CONSOLE_DOMAIN and
CONSOLE_TUNNEL_TOKEN each win over the stored domain and token.

With both CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN set, remote access is on
until an owner turns it off in the dashboard; that choice is saved and wins
from then on (see `RemoteAccessRecord.turned_on`).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response
from starlette.types import ASGIApp

from ..config import AdminConfig
from ..errors import error_response
from ..ports import Clock, RemoteAccessRecord, RemoteAccessStore
from .client import ClientIp
from .cloudflare import HEADER, CloudflareAccessVerifier, HttpJwksSource, JwksSource

log = logging.getLogger(__name__)


def access_issuer_host(team_domain: str) -> str:
    """`acme` means `acme.cloudflareaccess.com`; a full host name is used as it is."""
    team = team_domain.strip().lower()
    return team if "." in team else f"{team}.cloudflareaccess.com"


@dataclass(frozen=True)
class RemoteAccessView:
    """The remote access settings in force right now (stored values, environment on top).

    `enabled_from_environment` says remote access is on only because the
    environment sets up the console and nobody has turned it off.
    """

    enabled: bool = False
    enabled_from_environment: bool = False
    console_domain: str | None = None
    token_set: bool = False
    access_team_domain: str | None = None
    access_aud: str | None = None
    access_from_environment: bool = False
    console_domain_from_environment: bool = False
    token_from_environment: bool = False

    @property
    def access_enabled(self) -> bool:
        return bool(self.access_team_domain and self.access_aud)

    @classmethod
    def of(cls, record: RemoteAccessRecord, config: AdminConfig) -> RemoteAccessView:
        from_env = config.cloudflare_access_enabled
        domain_from_env = config.console_domain is not None
        token_from_env = config.console_tunnel_token_set
        enabled = record.turned_on(domain_from_env and token_from_env)
        return cls(
            enabled=enabled,
            enabled_from_environment=enabled and record.enabled is None,
            console_domain=config.console_domain if domain_from_env else record.console_domain,
            token_set=token_from_env or record.tunnel_token_sealed is not None,
            access_team_domain=config.cf_access_team_domain
            if from_env
            else record.access_team_domain,
            access_aud=config.cf_access_aud if from_env else record.access_aud,
            access_from_environment=from_env,
            console_domain_from_environment=domain_from_env,
            token_from_environment=token_from_env,
        )

    def is_console_host(self, host: str | None) -> bool:
        return bool(self.console_domain and host and host.lower() == self.console_domain)


class RemoteAccessSettings:
    """Reads the effective settings, cached for `CACHE` so requests do not each hit the database.

    A change saved through this process is seen at once (`invalidate`);
    another process sees it within `CACHE`. The first time remote access is
    found on only because of the environment, one line is logged saying so
    (the app reads the settings once at startup, so it shows up there).
    """

    CACHE = timedelta(seconds=10)

    def __init__(self, config: AdminConfig, store: RemoteAccessStore, clock: Clock) -> None:
        self._config = config
        self._store = store
        self._clock = clock
        self._cached: tuple[datetime, RemoteAccessView] | None = None
        self._lock = asyncio.Lock()
        self._announced = False

    async def current(self) -> RemoteAccessView:
        """The settings in force. If they cannot be read, remote access counts as off,
        even when the environment would turn it on (environment Access still
        applies), and the next request tries again."""
        async with self._lock:
            now = self._clock.now()
            if self._cached is not None and now - self._cached[0] < self.CACHE:
                return self._cached[1]
            try:
                record = await self._store.load()
            except Exception:
                log.warning("could not read the remote access settings", exc_info=True)
                # An explicit "off": an unreadable database must never open the console.
                return RemoteAccessView.of(RemoteAccessRecord(enabled=False), self._config)
            view = RemoteAccessView.of(record, self._config)
            self._cached = (now, view)
            if view.enabled_from_environment and not self._announced:
                self._announced = True
                log.info(
                    "remote access is on for %s: CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN are "
                    "set and it has not been turned off in the dashboard",
                    view.console_domain,
                )
            return view

    def invalidate(self) -> None:
        self._cached = None


class AccessVerifiers:
    """One Cloudflare Access verifier per (team, audience), built when first needed.

    `jwks` (tests) replaces the key download for every team.
    """

    MAX_VERIFIERS = 8

    def __init__(self, clock: Clock, jwks: JwksSource | None = None) -> None:
        self._clock = clock
        self._jwks = jwks
        self._sources: dict[str, JwksSource] = {}
        self._verifiers: dict[tuple[str, str], CloudflareAccessVerifier] = {}

    def _source(self, issuer_host: str) -> JwksSource:
        if self._jwks is not None:
            return self._jwks
        if issuer_host not in self._sources:
            self._sources[issuer_host] = HttpJwksSource(issuer_host, self._clock)
        return self._sources[issuer_host]

    async def verify(self, team_domain: str, audience: str, token: str) -> bool:
        host = access_issuer_host(team_domain)
        key = (host, audience)
        verifier = self._verifiers.get(key)
        if verifier is None:
            if len(self._verifiers) >= self.MAX_VERIFIERS:  # old settings; start afresh
                self._verifiers.clear()
                self._sources.clear()
            verifier = CloudflareAccessVerifier(host, audience, self._source(host))
            self._verifiers[key] = verifier
        return await verifier.verify(token)


class RemoteAccessMiddleware(BaseHTTPMiddleware):
    """Loads the effective remote access settings and applies them to every request.

    The settings go on `request.state.remote_access` (cookies and the Origin
    check read them). A request through the console route is refused while
    remote access is off. A valid `Cf-Access-Jwt-Assertion` is required on
    the console route whenever Access is set up, and on every route when it
    comes from the environment (as before remote access existed). `/healthz`
    is never checked.
    """

    def __init__(
        self,
        app: ASGIApp,
        settings: RemoteAccessSettings,
        verifiers: AccessVerifiers,
        client_ip: ClientIp,
    ) -> None:
        super().__init__(app)
        self._settings = settings
        self._verifiers = verifiers
        self._client_ip = client_ip

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path == "/healthz":
            return await call_next(request)
        view = await self._settings.current()
        request.state.remote_access = view
        console = self._client_ip.route_of(request) == "console" or view.is_console_host(
            request.url.hostname
        )
        request.state.console_route = console
        if console and not view.enabled:
            return self._deny(request)
        if view.access_enabled and (console or view.access_from_environment):
            assert view.access_team_domain and view.access_aud
            token = request.headers.get(HEADER)
            if not token or not await self._verifiers.verify(
                view.access_team_domain, view.access_aud, token
            ):
                return self._deny(request)
        return await call_next(request)

    @staticmethod
    def _deny(request: Request) -> Response:
        return error_response(request, 403, "access_denied", "Access denied.")

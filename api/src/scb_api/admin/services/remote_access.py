"""Remote access settings, the connector's status and the checks the dashboard shows.

The settings are one row in `settings` (key `remote_access`); the tunnel
token in it is sealed with the install's SecretBox. The `console-tunnel`
service reads the same row, runs cloudflared, and reports its state to Redis,
which `RedisConnectorStatus` reads back here.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

import httpx
from scb_core.db import Database
from scb_core.db.enums import AdminRole
from scb_core.db.models import SettingEntry
from scb_core.redis_store import RedisStore
from scb_core.settings import HostName
from sqlalchemy.dialects.postgresql import insert

from ..config import AdminConfig
from ..errors import Forbidden, ValidationFailed
from ..ports import (
    AdminRecord,
    Clock,
    ConnectorStatus,
    ConnectorStatusSource,
    DomainProbe,
    DomainProbeResult,
    EphemeralStore,
    RemoteAccessRecord,
    RemoteAccessStore,
    Sealer,
)
from ..schemas.remote_access import (
    CheckState,
    ConnectorOut,
    ConnectorState,
    RemoteAccessCheck,
    RemoteAccessIn,
    RemoteAccessOut,
)
from ..security.remote import RemoteAccessSettings, RemoteAccessView, access_issuer_host

log = logging.getLogger(__name__)

SETTINGS_KEY = "remote_access"
# Ties the sealed token to its purpose, so no other sealed value can stand in for it.
TOKEN_CONTEXT = b"settings.remote-access.tunnel-token"
STATUS_KEY = ("console-tunnel", "status")
_CONNECTOR_STATES: dict[str, ConnectorState] = {
    "stopped": "stopped",
    "starting": "starting",
    "connected": "connected",
    "error": "error",
}
_CHECK_STATES: dict[str, CheckState] = {
    "ok": "ok",
    "warn": "warn",
    "fail": "fail",
    "unknown": "unknown",
}


class SqlRemoteAccessStore:
    """The `remote_access` row in `settings`; a missing or damaged row reads as "off"."""

    def __init__(self, database: Database) -> None:
        self._db = database

    async def load(self) -> RemoteAccessRecord:
        async with self._db.session() as s:
            row = await s.get(SettingEntry, SETTINGS_KEY)
        return self.decode(row.value if row else None)

    async def save(self, record: RemoteAccessRecord) -> None:
        value = self.encode(record)
        async with self._db.session() as s:
            stmt = insert(SettingEntry).values(key=SETTINGS_KEY, value=value)
            await s.execute(
                stmt.on_conflict_do_update(index_elements=["key"], set_={"value": value})
            )
            await s.commit()

    @staticmethod
    def encode(record: RemoteAccessRecord) -> dict[str, Any]:
        sealed = record.tunnel_token_sealed
        return {
            "enabled": record.enabled,
            "console_domain": record.console_domain,
            "tunnel_token_sealed": base64.b64encode(sealed).decode() if sealed else None,
            "access_team_domain": record.access_team_domain,
            "access_aud": record.access_aud,
        }

    @staticmethod
    def decode(value: Any) -> RemoteAccessRecord:
        if not isinstance(value, dict):
            return RemoteAccessRecord()

        def text(name: str) -> str | None:
            item = value.get(name)
            return item if isinstance(item, str) and item else None

        sealed: bytes | None = None
        if raw := text("tunnel_token_sealed"):
            try:
                sealed = base64.b64decode(raw, validate=True)
            except (binascii.Error, ValueError):
                log.warning("the stored tunnel token is damaged; treating it as missing")
        return RemoteAccessRecord(
            enabled=value.get("enabled") is True,
            console_domain=text("console_domain"),
            tunnel_token_sealed=sealed,
            access_team_domain=text("access_team_domain"),
            access_aud=text("access_aud"),
        )


class RedisConnectorStatus:
    """The console-tunnel supervisor's latest report, kept in Redis with a short expiry.

    No key means no supervisor has reported lately: the service is not deployed
    or not running.
    """

    def __init__(self, store: RedisStore) -> None:
        self._store = store
        self._key = store.key(*STATUS_KEY)

    async def read(self) -> ConnectorStatus | None:
        raw = await self._store.client.get(self._key)
        if raw is None:
            return None
        try:
            data = json.loads(raw)
            state = str(data["state"])
            updated = data.get("updated_at")
            return ConnectorStatus(
                state=state if state in _CONNECTOR_STATES else "error",
                connections=max(0, int(data.get("connections") or 0)),
                detail=str(data["detail"])[:500] if data.get("detail") else None,
                updated_at=datetime.fromisoformat(updated) if isinstance(updated, str) else None,
            )
        except (KeyError, TypeError, ValueError):
            return ConnectorStatus("error", 0, "The connector's status report is unreadable.", None)

    async def write(self, status: ConnectorStatus, ttl_s: int) -> None:
        data = asdict(status)
        data["updated_at"] = status.updated_at.isoformat() if status.updated_at else None
        await self._store.client.set(self._key, json.dumps(data), ex=ttl_s)


class HttpDomainProbe:
    """GET https://<domain>/healthz once: short timeout, no redirects, a small body."""

    TIMEOUT_S = 5.0
    MAX_BODY = 256

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def probe(self, domain: str) -> DomainProbeResult:
        url = f"https://{domain}/healthz"
        try:
            async with (
                httpx.AsyncClient(
                    transport=self._transport,
                    timeout=self.TIMEOUT_S,
                    follow_redirects=False,
                    headers={"User-Agent": "scb-remote-access-check"},
                ) as client,
                client.stream("GET", url) as response,
            ):
                body = b""
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) >= self.MAX_BODY:
                        break
                return DomainProbeResult(
                    status=response.status_code,
                    body=body[: self.MAX_BODY].decode("utf-8", "replace"),
                    location=response.headers.get("location"),
                    cf_ray="cf-ray" in response.headers,
                )
        except httpx.TimeoutException:
            return DomainProbeResult(status=None, error="timed out")
        except httpx.HTTPError as exc:
            return DomainProbeResult(status=None, error=type(exc).__name__)


@dataclass
class DomainCheck:
    domain: str
    state: CheckState
    detail: str
    checked_at: datetime


class RemoteAccessService:
    """Read, change and check the remote access settings.

    The tunnel token never leaves: it is sealed on the way in and only
    `token_set` is shown. Access values from the environment win over the
    stored ones and are shown as such.
    """

    DOMAIN_CHECK_KEY = "admin:remote-access:domain-check"
    DOMAIN_CHECK_TTL_S = 24 * 3600

    def __init__(
        self,
        config: AdminConfig,
        settings: RemoteAccessSettings,
        store: RemoteAccessStore,
        sealer: Sealer,
        status: ConnectorStatusSource,
        probe: DomainProbe,
        ephemeral: EphemeralStore,
        clock: Clock,
    ) -> None:
        self._config = config
        self._settings = settings
        self._store = store
        self._sealer = sealer
        self._status = status
        self._probe = probe
        self._ephemeral = ephemeral
        self._clock = clock

    async def get(self, cookies_secure: bool | None = None) -> RemoteAccessOut:
        """The settings with the checks that need no network, plus the last domain check."""
        view = RemoteAccessView.of(await self._store.load(), self._config)
        domain = await self._last_domain_check(view)
        return await self._out(view, domain, cookies_secure)

    async def check(self, cookies_secure: bool | None = None) -> RemoteAccessOut:
        """Everything, with the console domain tested now."""
        view = RemoteAccessView.of(await self._store.load(), self._config)
        domain: DomainCheck | None = None
        if view.console_domain:
            state, detail = self._judge(view, await self._probe.probe(view.console_domain))
            domain = DomainCheck(view.console_domain, state, detail, self._clock.now())
            payload = {**asdict(domain), "checked_at": domain.checked_at.isoformat()}
            await self._ephemeral.put(
                self.DOMAIN_CHECK_KEY, json.dumps(payload), self.DOMAIN_CHECK_TTL_S
            )
        return await self._out(view, domain, cookies_secure)

    async def update(self, actor: AdminRecord, body: RemoteAccessIn) -> RemoteAccessOut:
        if actor.role != AdminRole.OWNER:
            raise Forbidden("Only an owner can change remote access.")
        current = await self._store.load()
        fields: list[dict[str, str]] = []
        domain = self._domain(body.console_domain, fields)
        team = self._team(body.access_team_domain, fields)
        if (team is None) != (body.access_aud is None):
            fields.append(
                {
                    "path": "body.access_aud" if team else "body.access_team_domain",
                    "message": "the team domain and the audience tag go together",
                }
            )
        sealed = current.tunnel_token_sealed
        if body.tunnel_token == "":
            sealed = None
        elif body.tunnel_token is not None:
            sealed = self._sealer.seal(body.tunnel_token.encode(), TOKEN_CONTEXT)
        if body.enabled and domain is None:
            fields.append({"path": "body.console_domain", "message": "needed to turn it on"})
        if body.enabled and sealed is None:
            fields.append({"path": "body.tunnel_token", "message": "needed to turn it on"})
        if fields:
            raise ValidationFailed("The remote access settings are not valid.", fields=fields)
        record = RemoteAccessRecord(
            enabled=body.enabled,
            console_domain=domain,
            tunnel_token_sealed=sealed,
            access_team_domain=team,
            access_aud=body.access_aud,
        )
        await self._store.save(record)
        self._settings.invalidate()
        if domain != current.console_domain:
            await self._ephemeral.delete(self.DOMAIN_CHECK_KEY)
        return await self.get()

    def _domain(self, value: str | None, fields: list[dict[str, str]]) -> str | None:
        if value is None:
            return None
        problem = None
        try:
            host = HostName.normalise(value.removesuffix("."))
        except ValueError:
            host, problem = None, "must be a host name only, e.g. console.example.com"
        if host is not None:
            labels = host.split(".")
            if len(labels) < 2 or labels[-1].isdigit():
                problem = "must be a full host name, e.g. console.example.com"
            elif host == self._config.chat_domain:
                problem = "must not be the chat domain"
        if problem:
            fields.append({"path": "body.console_domain", "message": problem})
            return None
        return host

    @staticmethod
    def _team(value: str | None, fields: list[dict[str, str]]) -> str | None:
        if value is None:
            return None
        try:
            return HostName.normalise(value.removeprefix("https://").removesuffix("/"))
        except ValueError:
            fields.append(
                {
                    "path": "body.access_team_domain",
                    "message": "must be your team name or team domain, e.g. acme",
                }
            )
            return None

    async def _last_domain_check(self, view: RemoteAccessView) -> DomainCheck | None:
        raw = await self._ephemeral.get(self.DOMAIN_CHECK_KEY)
        if raw is None or not view.console_domain:
            return None
        try:
            data = json.loads(raw)
            check = DomainCheck(
                domain=str(data["domain"]),
                state=_CHECK_STATES[str(data["state"])],
                detail=str(data["detail"]),
                checked_at=datetime.fromisoformat(str(data["checked_at"])),
            )
        except (KeyError, TypeError, ValueError):
            return None
        return check if check.domain == view.console_domain else None

    async def _out(
        self, view: RemoteAccessView, domain: DomainCheck | None, cookies_secure: bool | None
    ) -> RemoteAccessOut:
        status = await self._status.read()
        connector = (
            ConnectorOut(
                state=_CONNECTOR_STATES.get(status.state, "error"),
                connections=status.connections,
                detail=status.detail,
                updated_at=status.updated_at,
            )
            if status is not None
            else ConnectorOut(state="not_deployed", connections=0, detail=None, updated_at=None)
        )
        checks = [
            self._connector_check(view, connector),
            self._domain_check(view, domain),
            self._access_check(view),
            self._cookie_check(view, cookies_secure),
        ]
        return RemoteAccessOut(
            enabled=view.enabled,
            console_domain=view.console_domain,
            chat_domain=self._config.chat_domain,
            token_set=view.token_set,
            access_team_domain=view.access_team_domain,
            access_aud=view.access_aud,
            access_from_environment=view.access_from_environment,
            connector=connector,
            checks=checks,
            checked_at=domain.checked_at if domain else None,
        )

    # ---- the checks ----

    @staticmethod
    def _connector_check(view: RemoteAccessView, connector: ConnectorOut) -> RemoteAccessCheck:
        title = "Tunnel connector"
        table: dict[ConnectorState, tuple[CheckState, str]] = {
            "not_deployed": (
                "fail" if view.enabled else "unknown",
                "The console-tunnel service is not running. Add it to your compose file "
                "and start it.",
            ),
            "stopped": (
                "fail" if view.enabled else "unknown",
                connector.detail or "The connector is stopped.",
            ),
            "starting": ("warn", connector.detail or "The connector is starting."),
            "connected": (
                "ok",
                f"Connected to Cloudflare with {connector.connections} "
                f"connection{'' if connector.connections == 1 else 's'}.",
            ),
            "error": ("fail", connector.detail or "The connector reported an error."),
        }
        state, detail = table[connector.state]
        if not view.enabled and connector.state in {"not_deployed", "stopped"}:
            detail = "Remote access is off."
        return RemoteAccessCheck(id="connector", state=state, title=title, detail=detail)

    @staticmethod
    def _domain_check(view: RemoteAccessView, domain: DomainCheck | None) -> RemoteAccessCheck:
        title = "Console domain"
        if not view.console_domain:
            return RemoteAccessCheck(
                id="domain", state="unknown", title=title, detail="No console domain is set."
            )
        if domain is None:
            return RemoteAccessCheck(
                id="domain",
                state="unknown",
                title=title,
                detail=f"Run the checks to test https://{view.console_domain}.",
            )
        return RemoteAccessCheck(id="domain", state=domain.state, title=title, detail=domain.detail)

    @staticmethod
    def _judge(view: RemoteAccessView, result: DomainProbeResult) -> tuple[CheckState, str]:
        """What one probe of https://<console_domain>/healthz says about the route."""
        url = f"https://{view.console_domain}"
        if result.status is None:
            return "fail", f"Could not reach {url} ({result.error or 'no answer'})."
        location = (result.location or "").lower()
        to_access = ".cloudflareaccess.com/" in location or "/cdn-cgi/access/" in location
        if result.status == 200 and result.body.strip() == "ok":
            if view.access_enabled:
                return (
                    "warn",
                    f"{url} answers without a Cloudflare Access sign-in. Check that the "
                    "Access application covers this host name.",
                )
            return "ok", f"{url} answers through the tunnel."
        if (result.status in {301, 302, 303, 307} and to_access) or (
            result.status == 403 and result.cf_ray
        ):
            return "ok", f"{url} answers through the tunnel, behind Cloudflare Access."
        if 300 <= result.status < 400:
            return "fail", f"{url} redirects somewhere else (HTTP {result.status})."
        if result.status in {502, 503, 530} and result.cf_ray:
            return (
                "fail",
                f"Cloudflare could not reach the console through the tunnel (HTTP "
                f"{result.status}). Check the connector and that the hostname's service is "
                "http://dashboard:8088.",
            )
        return "fail", f"{url} answered HTTP {result.status} instead of the console."

    @staticmethod
    def _access_check(view: RemoteAccessView) -> RemoteAccessCheck:
        title = "Cloudflare Access"
        if view.access_enabled:
            assert view.access_team_domain
            where = "in the environment" if view.access_from_environment else "here"
            return RemoteAccessCheck(
                id="access",
                state="ok",
                title=title,
                detail=(
                    f"Every console request needs a Cloudflare Access sign-in from "
                    f"{access_issuer_host(view.access_team_domain)} (set {where})."
                ),
            )
        if not view.enabled:
            return RemoteAccessCheck(
                id="access", state="unknown", title=title, detail="Cloudflare Access is not set up."
            )
        return RemoteAccessCheck(
            id="access",
            state="warn",
            title=title,
            detail=(
                "Cloudflare Access is not set up, so anyone who finds the console domain "
                "reaches the sign-in page. Add an Access application for it and enter its "
                "team domain and audience tag."
            ),
        )

    @staticmethod
    def _cookie_check(view: RemoteAccessView, secure_here: bool | None) -> RemoteAccessCheck:
        """`secure_here` is set when the request itself came through the console route."""
        title = "Secure cookies"
        if not view.console_domain:
            return RemoteAccessCheck(
                id="cookies", state="unknown", title=title, detail="Set a console domain first."
            )
        if secure_here is False:
            return RemoteAccessCheck(
                id="cookies",
                state="fail",
                title=title,
                detail="This console request did not get Secure cookies. Check the nginx "
                "console listener sets X-Forwarded-Proto https.",
            )
        return RemoteAccessCheck(
            id="cookies",
            state="ok",
            title=title,
            detail=f"Sign-in cookies on {view.console_domain} are Secure and host-only.",
        )

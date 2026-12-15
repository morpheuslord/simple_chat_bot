"""Remote access settings, the connector's status and the checks the dashboard shows.

The settings are one row in `settings` (key `remote_access`); the tunnel
token in it is sealed with the install's SecretBox. The `console-tunnel`
service (`ConsoleTunnelSupervisor`) reads the same row, runs cloudflared, and
reports its state to Redis, which `RedisConnectorStatus` reads back here.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import json
import logging
import math
import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Protocol

import httpx
from pydantic import SecretStr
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


class MemoryRemoteAccessStore:
    """Settings kept in memory: for tests and an app built without a database."""

    def __init__(self, record: RemoteAccessRecord | None = None) -> None:
        self.record = record or RemoteAccessRecord()

    async def load(self) -> RemoteAccessRecord:
        return replace(self.record)

    async def save(self, record: RemoteAccessRecord) -> None:
        self.record = replace(record)


class NoConnectorStatus:
    """No console-tunnel service reports anywhere: it shows as not deployed."""

    async def read(self) -> ConnectorStatus | None:
        return None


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

    async def clear(self) -> None:
        """Remove the report, so the dashboard shows the service as not running."""
        await self._store.client.delete(self._key)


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
    `token_set` is shown. Access values, the console domain and the tunnel
    token from the environment win over the stored ones and are shown as such;
    while one is set there, a value for it in a PUT is ignored.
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
        env_domain = self._config.console_domain
        env_token = self._config.console_tunnel_token_set
        # A value set in the environment cannot be changed here: the body's is
        # ignored and the stored one is kept as it is.
        domain = current.console_domain if env_domain else self._domain(body.console_domain, fields)
        team = self._team(body.access_team_domain, fields)
        if (team is None) != (body.access_aud is None):
            fields.append(
                {
                    "path": "body.access_aud" if team else "body.access_team_domain",
                    "message": "the team domain and the audience tag go together",
                }
            )
        sealed = current.tunnel_token_sealed
        if not env_token and body.tunnel_token == "":
            sealed = None
        elif not env_token and body.tunnel_token is not None:
            sealed = self._sealer.seal(body.tunnel_token.encode(), TOKEN_CONTEXT)
        if body.enabled and domain is None and not env_domain:
            fields.append({"path": "body.console_domain", "message": "needed to turn it on"})
        if body.enabled and sealed is None and not env_token:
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
            console_domain_from_environment=view.console_domain_from_environment,
            token_from_environment=view.token_from_environment,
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


# ---- the console-tunnel service ----


class TunnelProcess(Protocol):
    """A running cloudflared."""

    @property
    def returncode(self) -> int | None: ...
    async def wait(self) -> int: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...


class TunnelLauncher(Protocol):
    async def start(self, token: str) -> TunnelProcess: ...


class TunnelReadiness(Protocol):
    async def connections(self) -> int | None:
        """Open connections to Cloudflare, or None when cloudflared does not answer."""
        ...


class ConnectorStatusSink(Protocol):
    async def write(self, status: ConnectorStatus, ttl_s: int) -> None: ...
    async def clear(self) -> None: ...


class CloudflaredLauncher:
    """Starts `cloudflared tunnel run` with the token in its environment, never in argv.

    The child gets a small environment of its own: the app's secrets
    (APP_MASTER_KEY, DATABASE_URL and the rest) are not passed on.
    """

    METRICS = "127.0.0.1:20241"
    _PASSED_ON = ("PATH", "HOME", "TZ", "LANG", "SSL_CERT_FILE", "SSL_CERT_DIR")
    _PROXIES = ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy")

    def __init__(
        self,
        binary: str = "cloudflared",
        metrics: str = METRICS,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._binary = binary
        self._metrics = metrics
        self._environ = os.environ if environ is None else environ

    def argv(self) -> list[str]:
        return [self._binary, "tunnel", "--no-autoupdate", "--metrics", self._metrics, "run"]

    def environment(self, token: str) -> dict[str, str]:
        env = {k: v for k in (*self._PASSED_ON, *self._PROXIES) if (v := self._environ.get(k))}
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        env["TUNNEL_TOKEN"] = token
        return env

    async def start(self, token: str) -> TunnelProcess:
        # cloudflared's own log goes to this container's output.
        return await asyncio.create_subprocess_exec(
            *self.argv(), env=self.environment(token), stdin=asyncio.subprocess.DEVNULL
        )


class CloudflaredReadiness:
    """Reads cloudflared's `/ready` endpoint: `{"readyConnections": n, ...}`."""

    def __init__(
        self,
        metrics: str = CloudflaredLauncher.METRICS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = f"http://{metrics}/ready"
        self._transport = transport

    async def connections(self) -> int | None:
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=2.0) as client:
                response = await client.get(self._url)
            data = response.json()
            return max(0, int(data.get("readyConnections") or 0))
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            return None


@dataclass(frozen=True)
class TunnelPlan:
    """What should run: cloudflared with `token`, or nothing (`state` and `detail` say why)."""

    token: str | None
    state: str = "stopped"
    detail: str | None = None


class ConsoleTunnelSupervisor:
    """Keeps one cloudflared running exactly while remote access is on.

    Every `poll_s` it re-reads the settings: a new token restarts the
    connector, turning remote access off stops it. A connector that keeps
    exiting is restarted with a growing delay (1 s doubling to `max_backoff_s`;
    a run longer than `stable_s` resets it). Each round's state goes to Redis
    with an expiry, so a dead supervisor soon shows as "not deployed".
    """

    def __init__(
        self,
        store: RemoteAccessStore,
        sealer: Sealer,
        status: ConnectorStatusSink,
        launcher: TunnelLauncher,
        readiness: TunnelReadiness,
        clock: Clock,
        *,
        env_token: SecretStr | None = None,
        poll_s: float = 10.0,
        stop_timeout_s: float = 10.0,
        max_backoff_s: float = 60.0,
        stable_s: float = 60.0,
    ) -> None:
        self._store = store
        self._sealer = sealer
        self._status = status
        self._launcher = launcher
        self._readiness = readiness
        self._clock = clock
        # CONSOLE_TUNNEL_TOKEN: when set it is used instead of the stored token.
        self._env_token = env_token
        self.poll_s = poll_s
        self._stop_timeout_s = stop_timeout_s
        self._max_backoff_s = max_backoff_s
        self._stable_s = stable_s
        self.status_ttl_s = max(15, math.ceil(poll_s * 3))
        self._process: TunnelProcess | None = None
        self._fingerprint: str | None = None  # of the token the process was started with
        self._started_at: datetime | None = None
        self._failures = 0
        self._last_exit: int | None = None
        self._restart_at: datetime | None = None

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.returncode is None

    async def run(self, stop: asyncio.Event) -> None:
        """Supervise until `stop` is set, then stop cloudflared and withdraw the report."""
        try:
            while not stop.is_set():
                await self.step()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=self._wait_s())
        finally:
            await self._stop_process()
            try:
                await self._status.clear()
            except Exception:
                log.warning("could not clear the connector status", exc_info=True)

    def _wait_s(self) -> float:
        if self._restart_at is None:
            return self.poll_s
        until = (self._restart_at - self._clock.now()).total_seconds()
        return min(self.poll_s, max(0.5, until))

    async def step(self) -> ConnectorStatus:
        """One round: read the settings, start, stop or restart, then report."""
        plan = await self._plan()
        if plan is None:  # unreadable settings: leave things as they are
            status = await self._observe(note="Could not read the remote access settings.")
            return await self._publish(status)
        fingerprint = self._fingerprint_of(plan.token)
        if fingerprint != self._fingerprint:
            await self._stop_process()
            self._fingerprint = fingerprint
            self._failures = 0
            self._last_exit = None
            self._restart_at = None
        if plan.token is None:
            now = self._clock.now()
            return await self._publish(ConnectorStatus(plan.state, 0, plan.detail, now))
        self._reap()
        if self._process is None:
            now = self._clock.now()
            if self._restart_at is not None and now < self._restart_at:
                wait = math.ceil((self._restart_at - now).total_seconds())
                detail = f"cloudflared exited with code {self._last_exit}; restarting in {wait} s."
                return await self._publish(ConnectorStatus("error", 0, detail, now))
            failed = await self._start(plan.token)
            if failed is not None:
                return await self._publish(failed)
        return await self._publish(await self._observe())

    async def _plan(self) -> TunnelPlan | None:
        try:
            record = await self._store.load()
        except Exception:
            log.warning("could not read the remote access settings", exc_info=True)
            return None
        if not record.enabled:
            return TunnelPlan(None, "stopped", "Remote access is off.")
        if self._env_token is not None:
            return TunnelPlan(self._env_token.get_secret_value())
        if record.tunnel_token_sealed is None:
            return TunnelPlan(None, "stopped", "No tunnel token is saved.")
        try:
            token = self._sealer.open(record.tunnel_token_sealed, TOKEN_CONTEXT).decode()
        except Exception:
            return TunnelPlan(
                None,
                "error",
                "The saved tunnel token cannot be opened with this APP_MASTER_KEY. "
                "Enter the token again.",
            )
        return TunnelPlan(token)

    @staticmethod
    def _fingerprint_of(token: str | None) -> str | None:
        return hashlib.sha256(token.encode()).hexdigest() if token is not None else None

    def _reap(self) -> None:
        """Notice a cloudflared that exited and schedule its restart."""
        process = self._process
        if process is None or process.returncode is None:
            return
        now = self._clock.now()
        ran = (now - self._started_at).total_seconds() if self._started_at else 0.0
        self._failures = 1 if ran >= self._stable_s else self._failures + 1
        self._last_exit = process.returncode
        self._process = None
        delay = min(self._max_backoff_s, float(2 ** (self._failures - 1)))
        self._restart_at = now + timedelta(seconds=delay)
        log.warning("cloudflared exited with code %s; restarting in %.0f s", self._last_exit, delay)

    async def _start(self, token: str) -> ConnectorStatus | None:
        now = self._clock.now()
        try:
            self._process = await self._launcher.start(token)
        except OSError as exc:
            self._failures += 1
            delay = min(self._max_backoff_s, float(2 ** (self._failures - 1)))
            self._restart_at = now + timedelta(seconds=delay)
            missing = isinstance(exc, FileNotFoundError)
            detail = (
                "cloudflared is not installed in this image."
                if missing
                else f"cloudflared could not start ({exc.strerror or type(exc).__name__})."
            )
            log.error("could not start cloudflared: %s", detail)
            return ConnectorStatus("error", 0, detail, now)
        self._started_at = now
        self._restart_at = None
        log.info("cloudflared started")
        return None

    async def _observe(self, note: str | None = None) -> ConnectorStatus:
        now = self._clock.now()
        if not self.running:
            return ConnectorStatus("stopped", 0, note, now)
        connections = await self._readiness.connections()
        if connections:
            if self._started_at and (now - self._started_at).total_seconds() >= self._stable_s:
                self._failures = 0
            return ConnectorStatus("connected", connections, note, now)
        return ConnectorStatus(
            "starting", 0, note or "Waiting for cloudflared to connect to Cloudflare.", now
        )

    async def _publish(self, status: ConnectorStatus) -> ConnectorStatus:
        try:
            await self._status.write(status, self.status_ttl_s)
        except Exception:
            log.warning("could not publish the connector status", exc_info=True)
        return status

    async def _stop_process(self) -> None:
        process, self._process = self._process, None
        self._started_at = None
        if process is None or process.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=self._stop_timeout_s)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
        log.info("cloudflared stopped")

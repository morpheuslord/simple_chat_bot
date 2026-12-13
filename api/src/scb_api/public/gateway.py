"""Checks every public request goes through, and how refusals are recorded."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from scb_api.public.schemas import ErrorBody
from scb_api.security.errors import ErrorCode, GatewayRejection
from scb_api.security.middleware import BodyTooLarge
from scb_core.abuse.bans import ActiveBan
from scb_core.abuse.events import ScoringEvent
from scb_core.abuse.guard import GuardOutcome, Standing
from scb_core.abuse.identity import ClientIdentity, InvalidClientAddress
from scb_core.abuse.policy import GatewayPolicy

if TYPE_CHECKING:
    from scb_core.abuse.guard import AbuseGuard
    from scb_core.abuse.identity import IdentityResolver
    from scb_core.abuse.policy import PolicySource
    from scb_core.abuse.rate_limit import RateLimiter
    from scb_core.bots import BotView
    from scb_core.clock import Clock
    from scb_core.request_log import RequestLog

logger = logging.getLogger(__name__)


class BannedRejection(GatewayRejection):
    """A refusal because the visitor's network is banned; keeps the ban so the
    reply can quote its reference."""

    def __init__(
        self, ban: ActiveBan, *, bot: BotView | None = None, retry_after_s: int | None = None
    ) -> None:
        super().__init__(ErrorCode.BLOCKED, "banned", bot=bot, retry_after_s=retry_after_s)
        self.ban = ban


class PublicGateway:
    """Shared per-request checks for the public routes.

    Every refusal goes through ``report``: it scores the event (if any),
    writes one ``requests`` row of kind ``security``, and builds the coarse
    JSON error. Raw reasons stay in the log, never in the response.
    """

    DEFAULT_RETRY_AFTER_S = 60
    _JSON_TYPE = re.compile(r"^application/json\s*(;\s*charset=(\"?)utf-8\2\s*)?$", re.IGNORECASE)

    def __init__(
        self,
        identities: IdentityResolver,
        guard: AbuseGuard,
        limiter: RateLimiter,
        log: RequestLog,
        policies: PolicySource,
        clock: Clock,
        chat_origins: frozenset[str],
    ) -> None:
        self._identities = identities
        self._guard = guard
        self._limiter = limiter
        self._log = log
        self._policies = policies
        self._clock = clock
        self._chat_origins = chat_origins

    @property
    def guard(self) -> AbuseGuard:
        return self._guard

    @property
    def log(self) -> RequestLog:
        return self._log

    def now(self) -> datetime:
        return self._clock.now()

    async def policy(self) -> GatewayPolicy:
        return await self._policies.current()

    def identify(self, request: Request) -> ClientIdentity:
        """Resolve the visitor or refuse the request.

        CF-Connecting-IP (else X-Forwarded-For) counts only when the request
        came straight from a trusted proxy (the cloudflared connector);
        otherwise the peer is the visitor.
        """
        try:
            identity = self._identities.resolve_from_peer(
                request.client.host if request.client else None,
                request.headers.getlist("cf-connecting-ip"),
                request.headers.get("user-agent"),
                request.headers.get("cf-ipcountry"),
                forwarded_for=request.headers.getlist("x-forwarded-for"),
            )
        except InvalidClientAddress as exc:
            raise GatewayRejection(ErrorCode.BAD_REQUEST, "client-ip") from exc
        request.state.identity = identity
        return identity

    async def admit(self, identity: ClientIdentity, bot: BotView | None = None) -> Standing:
        """Current standing; refuses banned networks outright."""
        standing = await self._guard.standing(identity, bot)
        if standing.ban is not None:
            raise BannedRejection(
                standing.ban,
                bot=bot,
                retry_after_s=standing.ban.retry_after_s(self._clock.now()),
            )
        return standing

    def require_same_origin(self, request: Request) -> None:
        """API calls come only from our own widget page."""
        origin = request.headers.get("origin")
        site = request.headers.get("sec-fetch-site")
        if origin not in self._chat_origins or site != "same-origin":
            raise GatewayRejection(
                ErrorCode.BAD_REQUEST,
                "origin",
                ScoringEvent.HEADER_MISMATCH,
                details={"origin": (origin or "")[:200], "sec_fetch_site": (site or "")[:40]},
            )

    async def read_json[T: BaseModel](self, request: Request, model: type[T]) -> T:
        """Read and strictly validate a small JSON body."""
        content_type = request.headers.get("content-type", "")
        if not self._JSON_TYPE.match(content_type):
            raise GatewayRejection(
                ErrorCode.BAD_REQUEST, "content-type", ScoringEvent.PROTOCOL_VIOLATION
            )
        try:
            body = await request.body()
        except BodyTooLarge as exc:
            raise GatewayRejection(
                ErrorCode.BAD_REQUEST, "body-size", ScoringEvent.PROTOCOL_VIOLATION
            ) from exc
        try:
            return model.model_validate_json(body)
        except ValidationError as exc:
            raise GatewayRejection(
                ErrorCode.BAD_REQUEST, "schema", ScoringEvent.PROTOCOL_VIOLATION
            ) from exc

    async def limit(
        self,
        kind: str,
        identity: ClientIdentity,
        standing: Standing,
        limit: int,
        window_s: int,
        bot: BotView | None = None,
    ) -> None:
        """Per-network rate limit; exempt networks get a relaxed limit."""
        policy = await self.policy()
        if standing.exempt:
            limit *= policy.exempt_rate_multiplier
        decision = await self._limiter.hit(kind, identity.ip_hash, limit, window_s)
        if not decision.allowed:
            raise GatewayRejection(
                ErrorCode.SLOW_DOWN,
                f"rate:{kind}",
                ScoringEvent.RATE_LIMITED,
                bot=bot,
                retry_after_s=decision.retry_after_s,
            )

    async def limit_bot(self, bot: BotView) -> None:
        """Per-bot global message rate. Not the visitor's fault, so not scored."""
        decision = await self._limiter.hit(
            "bot", str(bot.id), bot.config.limits.bot_messages_per_minute, 60
        )
        if not decision.allowed:
            raise GatewayRejection(
                ErrorCode.SLOW_DOWN, "rate:bot", bot=bot, retry_after_s=decision.retry_after_s
            )

    def parent_origin(self, referer: str | None) -> str | None:
        """Origin part of a Referer header, or None if it isn't a clean http(s) URL."""
        if not referer or len(referer) > 2048:
            return None
        try:
            parts = urlsplit(referer)
            port = parts.port
        except ValueError:
            return None
        if parts.scheme not in ("https", "http") or not parts.hostname:
            return None
        if parts.username is not None or parts.password is not None:
            return None
        host = parts.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        return f"{parts.scheme}://{host}" + (f":{port}" if port is not None else "")

    async def report(self, request: Request, rejection: GatewayRejection) -> GuardOutcome | None:
        """Score (if there is an event and a known visitor) and log one refusal."""
        identity: ClientIdentity | None = getattr(request.state, "identity", None)
        outcome: GuardOutcome | None = None
        if rejection.event is not None and identity is not None:
            outcome = await self._guard.record(rejection.event, identity, rejection.bot)
        await self._log.security(
            identity=identity,
            bot=rejection.bot,
            event=rejection.event,
            outcome=rejection.code.value,
            score_delta=round(outcome.points) if outcome else 0,
            details=self._details(request, rejection),
        )
        return outcome

    async def reject(self, request: Request, rejection: GatewayRejection) -> JSONResponse:
        """Turn a refusal into the contract's JSON error, after reporting it.

        A refusal is answered even when it cannot be recorded (Redis or
        Postgres down): the caller still gets its coarse error, and the failure
        to record it is logged with its traceback.
        """
        try:
            outcome = await self.report(request, rejection)
        except Exception:
            logger.exception(
                "could not record refusal %s (request %s)",
                rejection.reason,
                self.request_id(request),
            )
            outcome = None
        code = rejection.code
        retry_after = rejection.retry_after_s
        ban = rejection.ban if isinstance(rejection, BannedRejection) else None
        if outcome is not None and outcome.ban is not None:
            code = ErrorCode.BLOCKED
            ban = outcome.ban
            retry_after = ban.retry_after_s(self._clock.now())
        if ban is not None:
            return self.banned_response(request, ban, retry_after)
        return self.error_response(request, code, retry_after)

    def banned_response(
        self, request: Request, ban: ActiveBan, retry_after_s: int | None
    ) -> JSONResponse:
        """403 ``blocked`` whose body also says when to try again and quotes the ban."""
        code = ErrorCode.BLOCKED
        retry_after = self._retry_after(code, retry_after_s)
        body = ErrorBody(
            error=code.value,
            request_id=self.request_id(request),
            retry_after_s=retry_after,
            reference=ban.reference,
        )
        return self._json(body, code.status, retry_after)

    def error_response(
        self, request: Request, code: ErrorCode, retry_after_s: int | None = None
    ) -> JSONResponse:
        return self.json_error(
            request, code.value, code.status, self._retry_after(code, retry_after_s)
        )

    def json_error(
        self, request: Request, error: str, status: int, retry_after_s: int | None = None
    ) -> JSONResponse:
        """The one JSON error envelope every public failure uses."""
        body = ErrorBody(error=error, request_id=self.request_id(request))
        return self._json(body, status, retry_after_s)

    @staticmethod
    def _json(body: ErrorBody, status: int, retry_after_s: int | None) -> JSONResponse:
        headers = {} if retry_after_s is None else {"Retry-After": str(retry_after_s)}
        return JSONResponse(
            body.model_dump(exclude_unset=True), status_code=status, headers=headers
        )

    @classmethod
    def _retry_after(cls, code: ErrorCode, retry_after_s: int | None) -> int | None:
        """Seconds to wait: always set on 429, on 403 only for a ban that ends."""
        if code is ErrorCode.SLOW_DOWN:
            return max(1, retry_after_s if retry_after_s is not None else cls.DEFAULT_RETRY_AFTER_S)
        if code is ErrorCode.BLOCKED and retry_after_s is not None:
            return max(1, retry_after_s)
        return None

    @staticmethod
    def request_id(request: Request) -> str:
        return str(getattr(request.state, "request_id", ""))

    def _details(self, request: Request, rejection: GatewayRejection) -> dict[str, Any]:
        return {
            "reason": rejection.reason,
            "request_id": self.request_id(request),
            "method": request.method,
            "path": request.url.path[:200],
            **rejection.details,
        }

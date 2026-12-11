"""POST /v1/session/challenge and /v1/session/verify."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from fastapi import APIRouter, Request
from scb_api.public.schemas import (
    ChallengeRequest,
    ChallengeResponse,
    VerifyRequest,
    VerifyResponse,
)
from scb_api.security.challenges import ChallengeService
from scb_api.security.errors import ErrorCode, GatewayRejection
from scb_api.security.tokens import EmbedTicketClaims, SessionKeyClaims
from scb_api.security.turnstile import TurnstileUnavailable
from scb_core.abuse.events import ScoringEvent
from scb_core.bots import OriginPolicy
from scb_core.crypto import TokenAudience, TokenExpired, TokenInvalid

if TYPE_CHECKING:
    from scb_api.public.gateway import PublicGateway
    from scb_api.security.sessions import SessionService
    from scb_api.security.turnstile import TurnstileVerifier
    from scb_core.abuse.guard import Standing
    from scb_core.abuse.identity import ClientIdentity
    from scb_core.bots import BotRepository, BotView
    from scb_core.crypto import SignedTokenCodec


class SessionController:
    """Turns an embed ticket into a challenge, and a solved challenge into a session."""

    def __init__(
        self,
        gateway: PublicGateway,
        bots: BotRepository,
        codec: SignedTokenCodec,
        challenges: ChallengeService,
        sessions: SessionService,
        turnstile: TurnstileVerifier,
        allow_http_localhost: bool = False,
    ) -> None:
        self._gateway = gateway
        self._bots = bots
        self._codec = codec
        self._challenges = challenges
        self._sessions = sessions
        self._turnstile = turnstile
        self._allow_http_localhost = allow_http_localhost
        self.router = APIRouter()
        self.router.add_api_route("/v1/session/challenge", self.challenge, methods=["POST"])
        self.router.add_api_route("/v1/session/verify", self.verify, methods=["POST"])

    async def challenge(self, request: Request) -> ChallengeResponse:
        identity = self._gateway.identify(request)
        standing = await self._gateway.admit(identity)
        self._gateway.require_same_origin(request)
        body = await self._gateway.read_json(request, ChallengeRequest)
        policy = await self._gateway.policy()

        try:
            ticket = await self._codec.verify(body.ticket, TokenAudience.EMBED, EmbedTicketClaims)
        except TokenExpired as exc:
            raise GatewayRejection(ErrorCode.REVERIFY, "ticket-expired") from exc
        except TokenInvalid as exc:
            raise GatewayRejection(
                ErrorCode.REVERIFY, "ticket-invalid", ScoringEvent.FAILED_VERIFICATION
            ) from exc
        if ticket.ip_hash != identity.ip_hash:
            raise GatewayRejection(ErrorCode.REVERIFY, "ticket-ip-changed")

        bot, standing = await self._usable_bot(identity, ticket.bot_id, ticket.parent_origin)
        await self._gateway.limit(
            "challenge",
            identity,
            standing,
            policy.challenges_per_window,
            policy.challenge_window_s,
            bot=bot,
        )
        issued = await self._challenges.issue(
            bot.public_id,
            identity.ip_hash,
            identity.ua_hash,
            ticket.parent_origin,
            policy.challenge_ttl_s,
        )
        return ChallengeResponse(challenge_id=issued.challenge_id, nonce=issued.nonce)

    async def verify(self, request: Request) -> VerifyResponse:
        identity = self._gateway.identify(request)
        await self._gateway.admit(identity)
        self._gateway.require_same_origin(request)
        body = await self._gateway.read_json(request, VerifyRequest)
        policy = await self._gateway.policy()

        pending = await self._challenges.consume(body.challenge_id)
        if pending is None:
            raise GatewayRejection(
                ErrorCode.REVERIFY, "challenge-unknown", ScoringEvent.FAILED_VERIFICATION
            )
        if pending.is_expired(self._gateway.now().timestamp()):
            raise GatewayRejection(ErrorCode.REVERIFY, "challenge-expired")
        if pending.ip_hash != identity.ip_hash:
            raise GatewayRejection(ErrorCode.REVERIFY, "challenge-ip-changed")
        bot, _ = await self._usable_bot(identity, pending.bot_id, pending.parent_origin)
        if pending.ua_hash != identity.ua_hash:
            raise GatewayRejection(
                ErrorCode.REVERIFY,
                "challenge-ua-changed",
                ScoringEvent.FAILED_VERIFICATION,
                bot=bot,
            )

        try:
            verdict = await self._turnstile.verify(
                body.turnstile_token, identity.ip, ChallengeService.ACTION, pending.nonce
            )
        except TurnstileUnavailable as exc:
            raise GatewayRejection(ErrorCode.UNAVAILABLE, "turnstile-down", bot=bot) from exc
        if not verdict.passed:
            raise GatewayRejection(
                ErrorCode.REVERIFY,
                "turnstile-failed",
                ScoringEvent.FAILED_VERIFICATION,
                bot=bot,
                details={"turnstile": list(verdict.reasons)},
            )

        session = await self._sessions.create(
            bot.public_id,
            identity.ip_hash,
            identity.ua_hash,
            pending.parent_origin,
            bot.config.limits.messages_per_session,
            policy.session_absolute_ttl_s,
        )
        key = await self._codec.issue(
            TokenAudience.SESSION,
            SessionKeyClaims(
                sid=session.sid,
                bot_id=bot.public_id,
                ip_hash=identity.ip_hash,
                ua_hash=identity.ua_hash,
            ),
            timedelta(seconds=policy.session_absolute_ttl_s),
        )
        return VerifyResponse(
            session_key=key,
            expires_in=policy.session_idle_ttl_s,
            messages_left=session.messages_left,
        )

    async def _usable_bot(
        self, identity: ClientIdentity, public_id: str, parent_origin: str
    ) -> tuple[BotView, Standing]:
        """The bot, if it is still enabled, still allows the parent page and
        the visitor is not banned from it; plus the visitor's standing with it."""
        bot = await self._bots.get_public(public_id)
        if bot is None or not bot.enabled:
            raise GatewayRejection(ErrorCode.UNAVAILABLE, "bot-unavailable")
        standing = await self._gateway.admit(identity, bot)
        origins = OriginPolicy(bot.allowed_origins, self._allow_http_localhost)
        if not origins.allows(parent_origin):
            # Never scored: the ticket was ours, so the entry was removed or is inactive here.
            reason = "origin-inactive" if origins.listed(parent_origin) else "origin-removed"
            raise GatewayRejection(ErrorCode.UNAVAILABLE, reason, bot=bot)
        return bot, standing

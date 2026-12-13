"""POST /v1/chat: one visitor message in, one answer out."""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import TYPE_CHECKING

from fastapi import APIRouter, Request
from scb_api.public.responder import ChatReply, ChatTurn, ReplyLabel
from scb_api.public.schemas import ChatRequest, ChatResponse, ReplyImage
from scb_api.security.errors import ErrorCode, GatewayRejection
from scb_api.security.sessions import AdvanceStatus, HistoryTurn
from scb_api.security.tokens import MediaClaims, SessionKeyClaims
from scb_core.abuse.events import ScoringEvent
from scb_core.abuse.policy import ScoreState
from scb_core.bots import OriginPolicy
from scb_core.crypto import TokenAudience, TokenExpired, TokenInvalid
from scb_core.pipeline import ConversationHistory, InputGuard

if TYPE_CHECKING:
    from scb_api.public.gateway import PublicGateway
    from scb_api.public.media import KnowledgeImageSource
    from scb_api.public.responder import Responder
    from scb_api.security.sessions import SessionService
    from scb_core.abuse.guard import Standing
    from scb_core.abuse.identity import ClientIdentity
    from scb_core.abuse.policy import GatewayPolicy
    from scb_core.bots import BotRepository, BotView
    from scb_core.crypto import SignedTokenCodec
    from scb_core.llm import StageUsageWriter

logger = logging.getLogger(__name__)


class ChatController:
    """Runs every check in spec 7.6, then hands the message to the responder.

    Only turns the pipeline actually answered go back into the history, and
    only as the guard's cleaned text. A refused message (injection, abuse,
    off topic, ...) is stored as a neutral placeholder, so it can never reach
    the model through the next, harmless-looking message.
    """

    _REMEMBERED = frozenset(
        {ReplyLabel.PLEASANTRY, ReplyLabel.ANSWERED, ReplyLabel.NOT_IN_KNOWLEDGE}
    )
    # Only a real answer counts as good use; pleasantries are too cheap to earn trust.
    _GOOD = frozenset({ReplyLabel.ANSWERED})
    _WITHHELD = "(earlier message withheld)"
    _SEQ = re.compile(r"^[1-9][0-9]{0,8}$")
    _BEARER = re.compile(r"^Bearer ([A-Za-z0-9._~+/=-]{1,2048})$")

    def __init__(
        self,
        gateway: PublicGateway,
        bots: BotRepository,
        codec: SignedTokenCodec,
        sessions: SessionService,
        responder: Responder,
        images: KnowledgeImageSource,
        allow_http_localhost: bool = False,
        usage: StageUsageWriter | None = None,
        input_guard: InputGuard | None = None,
    ) -> None:
        self._gateway = gateway
        self._bots = bots
        self._codec = codec
        self._sessions = sessions
        self._responder = responder
        self._image_source = images
        self._allow_http_localhost = allow_http_localhost
        self._usage = usage
        self._input_guard = input_guard or InputGuard()
        self.router = APIRouter()
        self.router.add_api_route("/v1/chat", self.chat, methods=["POST"])

    async def chat(self, request: Request) -> ChatResponse:
        identity = self._gateway.identify(request)
        standing = await self._gateway.admit(identity)
        self._gateway.require_same_origin(request)
        claims = await self._session_claims(request, identity)
        seq = self._seq(request)
        body = await self._gateway.read_json(request, ChatRequest)
        policy = await self._gateway.policy()

        bot = await self._bots.get_public(claims.bot_id)
        if bot is None or not bot.enabled:
            raise GatewayRejection(ErrorCode.UNAVAILABLE, "bot-unavailable")
        # The first check only saw install-wide bans; now the bot is known.
        standing = await self._gateway.admit(identity, bot)
        if len(body.message) > bot.config.limits.max_message_chars:
            raise GatewayRejection(
                ErrorCode.BAD_REQUEST, "message-length", ScoringEvent.PROTOCOL_VIOLATION, bot=bot
            )

        await self._rate_limit(identity, standing, policy, bot)
        progress = await self._sessions.advance(
            claims.sid,
            seq,
            bot_id=bot.public_id,
            ip_hash=identity.ip_hash,
            ua_hash=identity.ua_hash,
            idle_ttl_s=policy.session_idle_ttl_s,
            absolute_ttl_s=policy.session_absolute_ttl_s,
            reverify_after=standing.reverify_after,
        )
        self._check_progress(progress.status, bot)
        origins = OriginPolicy(bot.allowed_origins, self._allow_http_localhost)
        if not origins.allows(progress.parent_origin):
            # Never scored: the session was ours, so the entry was removed or is inactive here.
            reason = (
                "origin-inactive" if origins.listed(progress.parent_origin) else "origin-removed"
            )
            raise GatewayRejection(ErrorCode.UNAVAILABLE, reason, bot=bot)

        reply = await self._answer(bot, claims.sid, body.message)
        score_delta: float = 0
        notice_state = standing.state
        for event in reply.events:
            outcome = await self._gateway.guard.record(event, identity, bot)
            score_delta += outcome.points
            notice_state = outcome.state
        if not reply.events and reply.label in self._GOOD:
            # Normal answered replies earn trust credit against soft and medium signals.
            await self._gateway.guard.record_good(identity, bot)
        remaining = max(0, policy.session_absolute_ttl_s - int(self._age(progress.created_at)))
        await self._sessions.remember(
            claims.sid,
            self._history_turn(bot, body.message, reply),
            bot.config.limits.history_turns,
            remaining,
        )
        request_id = await self._gateway.log.chat(
            identity=identity,
            bot=bot,
            session_id=claims.sid,
            message=body.message,
            reply=reply.text,
            label=reply.label.value,
            event=reply.events[0] if reply.events else None,
            score_delta=round(score_delta),
            details=self._details(request, seq, reply),
        )
        if self._usage is not None:
            await self._usage.save(bot.id, reply.usage, request_id=request_id)
        return ChatResponse(
            reply=reply.text,
            label=reply.label.value,
            images=await self._images(reply, bot, claims.sid, remaining),
            messages_left=progress.messages_left,
            notice="warning" if notice_state is not ScoreState.CLEAR else None,
        )

    def _details(self, request: Request, seq: int, reply: ChatReply) -> dict[str, object]:
        """Safe request-log details; a cached reply says how it matched."""
        details: dict[str, object] = {"request_id": self._gateway.request_id(request), "seq": seq}
        if reply.cache is not None:
            details.update(
                cache_hit=True,
                cache_match=reply.cache.match.value,
                cache_similarity=reply.cache.similarity,
            )
        return details

    async def _session_claims(self, request: Request, identity: ClientIdentity) -> SessionKeyClaims:
        header = request.headers.get("authorization")
        if not header:
            raise GatewayRejection(ErrorCode.REVERIFY, "no-session-key")
        match = self._BEARER.match(header)
        if match is None:
            raise GatewayRejection(ErrorCode.REVERIFY, "session-key-shape", ScoringEvent.TAMPERING)
        try:
            claims = await self._codec.verify(
                match.group(1), TokenAudience.SESSION, SessionKeyClaims
            )
        except TokenExpired as exc:
            raise GatewayRejection(ErrorCode.REVERIFY, "session-key-expired") from exc
        except TokenInvalid as exc:
            raise GatewayRejection(
                ErrorCode.REVERIFY, "session-key-invalid", ScoringEvent.TAMPERING
            ) from exc
        if claims.ip_hash != identity.ip_hash:
            raise GatewayRejection(ErrorCode.REVERIFY, "session-ip-changed")
        if claims.ua_hash != identity.ua_hash:
            raise GatewayRejection(
                ErrorCode.REVERIFY, "session-ua-changed", ScoringEvent.HEADER_MISMATCH
            )
        return claims

    def _seq(self, request: Request) -> int:
        values = request.headers.getlist("x-seq")
        if len(values) != 1 or not self._SEQ.match(values[0]):
            raise GatewayRejection(ErrorCode.BAD_REQUEST, "seq-shape", ScoringEvent.TAMPERING)
        return int(values[0])

    async def _rate_limit(
        self, identity: ClientIdentity, standing: Standing, policy: GatewayPolicy, bot: BotView
    ) -> None:
        if standing.state in (ScoreState.THROTTLED, ScoreState.BAN):
            await self._gateway.limit(
                "throttle", identity, standing, 1, policy.throttled_message_interval_s, bot=bot
            )
        await self._gateway.limit(
            "chat", identity, standing, policy.messages_per_window, policy.message_window_s, bot=bot
        )
        await self._gateway.limit_bot(bot)

    @staticmethod
    def _check_progress(status: AdvanceStatus, bot: BotView) -> None:
        if status is AdvanceStatus.OK:
            return
        if status is AdvanceStatus.BAD_SEQ:
            raise GatewayRejection(ErrorCode.REVERIFY, "seq", ScoringEvent.TAMPERING, bot=bot)
        if status is AdvanceStatus.MISMATCH:
            raise GatewayRejection(
                ErrorCode.REVERIFY, "session-binding", ScoringEvent.TAMPERING, bot=bot
            )
        raise GatewayRejection(ErrorCode.REVERIFY, f"session-{status.value}", bot=bot)

    async def _answer(self, bot: BotView, sid: str, message: str) -> ChatReply:
        turns = await self._sessions.history(sid)
        history = ConversationHistory.from_turns((t.user, t.bot) for t in turns)
        turn = ChatTurn(bot=bot, session_id=sid, message=message, history=history)
        try:
            return await self._responder.respond(turn)
        except Exception:
            logger.exception("responder failed")
            return ChatReply(text=bot.config.messages.unavailable, label=ReplyLabel.UNAVAILABLE)

    def _history_turn(self, bot: BotView, message: str, reply: ChatReply) -> HistoryTurn:
        """What this turn leaves behind for the next one's prompt."""
        if reply.label not in self._REMEMBERED:
            return HistoryTurn(user=self._WITHHELD, bot=reply.text)
        return HistoryTurn(user=self._input_guard.inspect(message, bot).text, bot=reply.text)

    async def _images(
        self, reply: ChatReply, bot: BotView, sid: str, ttl_s: int
    ) -> list[ReplyImage]:
        """Signed URLs and captions for the reply's images that are still approved."""
        images: list[ReplyImage] = []
        for image in await self._image_source.approved(bot.id, reply.image_ids):
            token = await self._codec.issue(
                TokenAudience.MEDIA,
                MediaClaims(image_id=image.id, bot_id=bot.public_id, sid=sid),
                timedelta(seconds=max(1, ttl_s)),
            )
            images.append(
                ReplyImage(url=f"/v1/media/{image.id}?sig={token}", caption=image.caption)
            )
        return images

    def _age(self, created_at: float | None) -> float:
        if created_at is None:
            return 0.0
        return self._gateway.now().timestamp() - created_at

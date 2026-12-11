"""GET /embed/{public_id}: the page that hosts the widget inside the iframe."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from scb_api.security.errors import ErrorCode, GatewayRejection
from scb_api.security.tokens import EmbedTicketClaims
from scb_core.abuse.events import ScoringEvent
from scb_core.bots import OriginPolicy
from scb_core.crypto import TokenAudience

if TYPE_CHECKING:
    from scb_api.public.gateway import PublicGateway
    from scb_api.public.pages import PageRenderer
    from scb_core.abuse.identity import ClientIdentity
    from scb_core.bots import BotRepository, BotView
    from scb_core.crypto import SignedTokenCodec


class EmbedController:
    """Serves the embed page only inside an allowed parent, with a fresh ticket.

    Any failure serves the same neutral page, so bot ids cannot be probed.
    Missing Referer is logged but not scored (privacy settings strip it);
    a wrong Referer or Sec-Fetch-Dest is scored as a header mismatch.
    """

    _PUBLIC_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

    def __init__(
        self,
        gateway: PublicGateway,
        bots: BotRepository,
        codec: SignedTokenCodec,
        pages: PageRenderer,
        turnstile_site_key: str,
        allow_http_localhost: bool = False,
    ) -> None:
        self._gateway = gateway
        self._bots = bots
        self._codec = codec
        self._pages = pages
        self._site_key = turnstile_site_key
        self._allow_http_localhost = allow_http_localhost
        self.router = APIRouter()
        self.router.add_api_route(
            "/embed/{public_id}", self.embed, methods=["GET"], response_class=HTMLResponse
        )

    async def embed(self, public_id: str, request: Request) -> HTMLResponse:
        try:
            return await self._render(public_id, request)
        except GatewayRejection as rejection:
            await self._gateway.report(request, rejection)
            return self._pages.unavailable()

    async def _render(self, public_id: str, request: Request) -> HTMLResponse:
        identity = self._gateway.identify(request)
        bot = await self._bots.get_public(public_id) if self._PUBLIC_ID.match(public_id) else None
        if bot is None or not bot.enabled:
            raise GatewayRejection(ErrorCode.UNAVAILABLE, "bot-unavailable")
        await self._gateway.admit(identity, bot)

        dest = request.headers.get("sec-fetch-dest")
        if dest != "iframe":
            raise GatewayRejection(
                ErrorCode.UNAVAILABLE,
                "sec-fetch-dest",
                ScoringEvent.HEADER_MISMATCH,
                bot=bot,
                details={"sec_fetch_dest": (dest or "")[:40]},
            )
        referer = request.headers.get("referer")
        if not referer:
            raise GatewayRejection(ErrorCode.UNAVAILABLE, "referer-missing", bot=bot)
        origins = OriginPolicy(bot.allowed_origins, self._allow_http_localhost)
        parent = self._gateway.parent_origin(referer)
        if parent is None or not origins.allows(parent):
            # The owner listed it themselves (e.g. localhost on a production server), so
            # it is a setup slip, not abuse: refuse the same way but do not score.
            inactive = origins.listed(parent)
            raise GatewayRejection(
                ErrorCode.UNAVAILABLE,
                "origin-inactive" if inactive else "referer-mismatch",
                None if inactive else ScoringEvent.HEADER_MISMATCH,
                bot=bot,
                details={"referer_origin": (parent or "")[:200]},
            )

        ticket = await self._ticket(bot, identity, parent)
        return self._pages.embed(
            self._config(bot, ticket), bot.config.look.title, origins.frame_ancestors()
        )

    async def _ticket(self, bot: BotView, identity: ClientIdentity, parent: str) -> str:
        policy = await self._gateway.policy()
        claims = EmbedTicketClaims(
            bot_id=bot.public_id,
            parent_origin=parent,
            ip_hash=identity.ip_hash,
            issued_at=int(self._gateway.now().timestamp()),
        )
        return await self._codec.issue(
            TokenAudience.EMBED, claims, timedelta(seconds=policy.embed_ticket_ttl_s)
        )

    # Look sections that hold only presentation, sent to the widget as they are stored.
    _STYLE_SECTIONS = ("typography", "shape", "panel", "header", "launcher")

    def _config(self, bot: BotView, ticket: str) -> dict[str, Any]:
        """The widget's scb-config, shaped exactly as widget/src/widget/types.ts reads it.

        Only look fields and the diagram switch go out; media ids become public URLs and
        unset colours are left out.
        """
        look = bot.config.look
        logo_id = look.logo_media_id
        icon_id = look.bubble_icon_media_id
        colors = look.colors.model_dump() if isinstance(look.colors, BaseModel) else look.colors
        styles = {
            name: getattr(look, name).model_dump(mode="json") for name in self._STYLE_SECTIONS
        }
        return {
            "bot_id": bot.public_id,
            "ticket": ticket,
            "allowed_origins": list(bot.allowed_origins),
            "turnstile_site_key": self._site_key,
            "look": {
                "title": look.title,
                "logo_media_id": str(logo_id) if logo_id else None,
                "logo_url": f"/media/{bot.public_id}/logo" if logo_id else None,
                "bubble_icon_url": f"/media/{bot.public_id}/bubble-icon" if icon_id else None,
                "bubble_position": "left" if "left" in str(look.bubble_position) else "right",
                "colors": {
                    key: str(colors[key])
                    for key in (
                        "accent",
                        "background",
                        "text",
                        "user_bubble",
                        "bot_bubble",
                        "header_background",
                    )
                    if colors and colors.get(key)
                },
                "placeholder": look.placeholder,
                "theme": str(look.theme),
                **styles,
                "starter_questions": list(look.starter_questions),
            },
            "messages": {
                "greeting": bot.config.messages.greeting,
                "privacy_notice": look.privacy_notice,
            },
            "max_message_chars": bot.config.limits.max_message_chars,
            # The widget draws ```mermaid blocks only when the bot allows diagrams.
            "diagrams": bot.config.diagrams,
        }

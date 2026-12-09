"""A ban on one bot must hold on every public route, not only on /embed.

The first ban check of a request runs before the bot is known, so it can
only see install-wide bans. Each route checks again once it has loaded the
bot; these tests impose the bot ban after the visitor already holds a
ticket, challenge, session key or media link, so only that second check
can stop them.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from scb_api.public.responder import ChatReply, ReplyLabel

if TYPE_CHECKING:
    import httpx
    from scb_core.testing import BotFactory

    from tests.public.conftest import Harness


def error_of(response: httpx.Response) -> str:
    return str(response.json()["error"])


async def ban_from(harness: Harness, bot_id: uuid.UUID | None = None) -> None:
    await harness.factory.bans.impose_manual(harness.ip, "test", bot_id=bot_id or harness.bot.id)


async def assert_blocked(harness: Harness, response: httpx.Response) -> None:
    assert (response.status_code, error_of(response)) == (403, "blocked")
    assert "retry-after" not in response.headers  # an open-ended manual ban
    assert (await harness.reasons())[-1] == "banned"


class TestChat:
    async def test_bot_ban_blocks_a_live_session(self, harness: Harness) -> None:
        key = await harness.session_key()
        assert (await harness.chat(key, 1)).status_code == 200
        await ban_from(harness)
        await assert_blocked(harness, await harness.chat(key, 2))
        assert len(harness.responder.turns) == 1

    async def test_ban_on_another_bot_does_not_block(
        self, harness: Harness, bot_factory: BotFactory
    ) -> None:
        other = await bot_factory()
        key = await harness.session_key()
        await ban_from(harness, other.id)
        assert (await harness.chat(key, 1)).status_code == 200

    async def test_bot_ban_for_another_address_does_not_block(self, harness: Harness) -> None:
        key = await harness.session_key()
        await harness.factory.bans.impose_manual("198.51.100.7", "test", bot_id=harness.bot.id)
        assert (await harness.chat(key, 1)).status_code == 200

    async def test_lifted_bot_ban_lets_the_visitor_back(self, harness: Harness) -> None:
        key = await harness.session_key()
        ban = await harness.factory.bans.impose_manual(harness.ip, "x", bot_id=harness.bot.id)
        await assert_blocked(harness, await harness.chat(key, 1))
        await harness.factory.bans.lift(ban.id)
        # The refused request never used up its sequence number.
        assert (await harness.chat(key, 1)).status_code == 200


class TestSession:
    async def test_bot_ban_blocks_the_challenge(self, harness: Harness) -> None:
        ticket = await harness.ticket()
        await ban_from(harness)
        await assert_blocked(harness, await harness.challenge(ticket))

    async def test_bot_ban_blocks_the_verify(self, harness: Harness) -> None:
        challenge = (await harness.challenge()).json()
        await ban_from(harness)
        await assert_blocked(harness, await harness.verify(challenge))
        assert harness.turnstile.calls == []

    async def test_ban_on_another_bot_does_not_block(
        self, harness: Harness, bot_factory: BotFactory
    ) -> None:
        other = await bot_factory()
        await ban_from(harness, other.id)
        assert (await harness.verify()).status_code == 200


class TestMedia:
    async def signed_url(self, harness: Harness) -> str:
        image_id = await harness.knowledge_image()  # replies only sign approved images
        harness.responder.queue.append(
            ChatReply(text="see", label=ReplyLabel.ANSWERED, image_ids=[image_id])
        )
        key = await harness.session_key()
        return str((await harness.chat(key, 1)).json()["images"][0]["url"])

    async def test_bot_ban_blocks_signed_images(self, harness: Harness) -> None:
        url = await self.signed_url(harness)
        await ban_from(harness)
        response = await harness.client.get(url, headers=harness.headers())
        assert (response.status_code, response.content) == (404, b"")
        assert (await harness.reasons())[-1] == "banned"
        assert await harness.score() == 0

    async def test_ban_on_another_bot_does_not_block(
        self, harness: Harness, bot_factory: BotFactory
    ) -> None:
        other = await bot_factory()
        url = await self.signed_url(harness)
        await ban_from(harness, other.id)
        await harness.client.get(url, headers=harness.headers())
        assert "banned" not in await harness.reasons()

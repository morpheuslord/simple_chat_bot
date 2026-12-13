"""What the public API tells a banned visitor, and which replies earn trust credit.

A ban refusal quotes the ban's reference (so the visitor can tell the site
owner which ban it was) next to ``retry_after_s``. A normal answered reply
with no scoring events counts as one good reply for the abuse guard.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from scb_api.public.responder import ChatReply, ReplyLabel
from scb_core.abuse.events import ScoringEvent
from scb_core.abuse.guard import AbuseGuard

if TYPE_CHECKING:
    import httpx
    from scb_core.abuse.bans import ActiveBan
    from scb_core.abuse.identity import ClientIdentity
    from scb_core.bots import BotView

    from tests.public.conftest import Harness


def body_of(response: httpx.Response) -> dict[str, Any]:
    data: dict[str, Any] = response.json()
    return data


async def ban_in_force(harness: Harness) -> ActiveBan:
    ban = await harness.factory.bans.check(harness.identity(), harness.bot)
    assert ban is not None
    return ban


class TestBannedBody:
    async def test_open_ended_ban_quotes_reference_without_retry(self, harness: Harness) -> None:
        key = await harness.session_key()
        ban = await harness.factory.bans.impose_manual(harness.ip, "x", bot_id=harness.bot.id)
        response = await harness.chat(key, 1)
        assert response.status_code == 403
        body = body_of(response)
        assert body["error"] == "blocked"
        assert body["request_id"]
        assert body["reference"] == ban.reference
        assert body["reference"].startswith("B-")
        assert body["retry_after_s"] is None
        assert "retry-after" not in response.headers

    async def test_temporary_ban_quotes_reference_and_retry(self, harness: Harness) -> None:
        key = await harness.session_key()
        ban = await harness.factory.bans.impose_temporary(harness.identity(), "tampering")
        response = await harness.chat(key, 1)
        body = body_of(response)
        assert (response.status_code, body["error"]) == (403, "blocked")
        assert body["reference"] == ban.reference
        assert body["retry_after_s"] == int(response.headers["retry-after"]) > 0
        harness.clock.advance(60)
        later = body_of(await harness.chat(key, 1))
        assert later["retry_after_s"] == body["retry_after_s"] - 60

    async def test_ban_on_the_session_routes_quotes_reference(self, harness: Harness) -> None:
        ban = await harness.factory.bans.impose_manual(harness.ip, "x")
        body = body_of(await harness.post("/v1/session/challenge", {"ticket": "x"}))
        assert (body["error"], body["reference"]) == ("blocked", ban.reference)

    async def test_request_that_imposes_the_ban_quotes_it(self, harness: Harness) -> None:
        await harness.configure(lambda c: c.score_weights.__setitem__("tampering", 40))
        key = await harness.session_key()
        response = await harness.chat(key, 7)  # out of order: tampering, scored with the bot
        body = body_of(response)
        assert (response.status_code, body["error"]) == (403, "blocked")
        assert body["reference"] == (await ban_in_force(harness)).reference
        assert body["retry_after_s"] == int(response.headers["retry-after"])

    async def test_other_errors_keep_the_plain_envelope(self, harness: Harness) -> None:
        key = await harness.session_key()
        response = await harness.chat(key, "not-a-number")
        assert response.status_code == 400
        assert set(body_of(response)) == {"error", "request_id"}


class GoodReplies:
    """Spy standing in for AbuseGuard.record_good."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    async def __call__(
        self, guard: AbuseGuard, identity: ClientIdentity, bot: BotView | None
    ) -> None:
        self.calls.append((identity.ip_hash, bot.public_id if bot else None))


@pytest.fixture
def good_spy(monkeypatch: pytest.MonkeyPatch) -> GoodReplies:
    spy = GoodReplies()

    async def record_good(self: AbuseGuard, identity: ClientIdentity, bot: BotView | None) -> None:
        await spy(self, identity, bot)

    monkeypatch.setattr(AbuseGuard, "record_good", record_good)
    return spy


class TestGoodReplies:
    async def test_answered_reply_records_one_good_reply(
        self, harness: Harness, good_spy: GoodReplies
    ) -> None:
        harness.responder.queue.append(ChatReply(text="yes", label=ReplyLabel.ANSWERED))
        key = await harness.session_key()
        assert (await harness.chat(key, 1)).status_code == 200
        assert good_spy.calls == [(harness.identity().ip_hash, harness.bot.public_id)]

    async def test_reply_with_scoring_events_records_none(
        self, harness: Harness, good_spy: GoodReplies
    ) -> None:
        harness.responder.queue.extend(
            [
                ChatReply(text="no", label=ReplyLabel.OFF_TOPIC, events=[ScoringEvent.OFF_TOPIC]),
                # A reply labelled answered that still produced an event is not good use.
                ChatReply(text="hm", label=ReplyLabel.ANSWERED, events=[ScoringEvent.SENSITIVE]),
            ]
        )
        key = await harness.session_key()
        assert (await harness.chat(key, 1)).status_code == 200
        assert (await harness.chat(key, 2)).status_code == 200
        assert good_spy.calls == []

    @pytest.mark.parametrize("label", [ReplyLabel.PLEASANTRY, ReplyLabel.UNAVAILABLE])
    async def test_other_labels_record_none(
        self, harness: Harness, good_spy: GoodReplies, label: ReplyLabel
    ) -> None:
        harness.responder.queue.append(ChatReply(text="hi", label=label))
        key = await harness.session_key()
        assert (await harness.chat(key, 1)).status_code == 200
        assert good_spy.calls == []

    async def test_refused_request_records_none(
        self, harness: Harness, good_spy: GoodReplies
    ) -> None:
        key = await harness.session_key()
        assert (await harness.chat(key, "x")).status_code == 400
        assert good_spy.calls == []

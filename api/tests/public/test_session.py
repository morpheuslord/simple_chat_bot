from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from scb_api.security.tokens import EmbedTicketClaims
from scb_core.crypto import TokenAudience
from scb_core.crypto.tokens import Base64Url

if TYPE_CHECKING:
    from tests.public.conftest import Harness


def error_of(response: object) -> str:
    return str(response.json()["error"])  # type: ignore[attr-defined]


class TestChallenge:
    async def test_happy_path(self, harness: Harness) -> None:
        response = await harness.challenge()
        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"challenge_id", "nonce", "action"}
        assert body["action"] == "chat"
        assert "access-control-allow-origin" not in response.headers

    async def test_expired_ticket_is_reverify_without_score(self, harness: Harness) -> None:
        ticket = await harness.ticket()
        harness.clock.advance(601)
        response = await harness.challenge(ticket)
        assert (response.status_code, error_of(response)) == (401, "reverify")
        assert await harness.score() == 0
        assert (await harness.reasons()) == ["ticket-expired"]

    @pytest.mark.parametrize(
        "ticket",
        [
            "garbage",
            "v1.k1.e30.AAAA",
            "v1.k2.x.y",
            "x" * 1900,
            "v1.k1.e30",
            "v1.k1.e30.AAAA.extra",
        ],
    )
    async def test_forged_ticket_scores_failed_verification(
        self, harness: Harness, ticket: str
    ) -> None:
        response = await harness.challenge(ticket)
        assert error_of(response) == "reverify"
        assert await harness.score() == 4
        assert (await harness.security_rows())[0].event == "failed_verification"

    @pytest.mark.parametrize("ticket", ["v1.k1.\u202e.\u200b", "v1 k1", "v1.k1.<x>.y"])
    async def test_non_token_characters_are_protocol_violations(
        self, harness: Harness, ticket: str
    ) -> None:
        assert error_of(await harness.challenge(ticket)) == "bad_request"
        assert await harness.score() == 5

    async def test_ticket_signed_with_another_key(self, harness: Harness) -> None:
        genuine = await harness.ticket()
        version, kid, _, _ = genuine.split(".")
        claims = EmbedTicketClaims(
            bot_id=harness.bot.public_id,
            parent_origin="https://www.example.com",
            ip_hash=harness.identity().ip_hash,
            issued_at=int(harness.clock.now().timestamp()),
        )
        now = int(harness.clock.now().timestamp())
        envelope = {"aud": "embed", "iat": now, "exp": now + 600, "claims": claims.model_dump()}
        payload = Base64Url.encode(json.dumps(envelope, separators=(",", ":")).encode())
        signed = f"{version}.{kid}.{payload}"
        mac = hmac.new(secrets.token_bytes(32), signed.encode(), hashlib.sha256).digest()
        forged = f"{signed}.{Base64Url.encode(mac)}"
        assert error_of(await harness.challenge(forged)) == "reverify"
        assert await harness.score() == 4

    async def test_ticket_for_another_ip_is_reverify_without_score(self, harness: Harness) -> None:
        claims = EmbedTicketClaims(
            bot_id=harness.bot.public_id,
            parent_origin="https://www.example.com",
            ip_hash="0" * 32,
            issued_at=0,
        )
        ticket = await harness.codec().issue(TokenAudience.EMBED, claims, timedelta(minutes=10))
        assert error_of(await harness.challenge(ticket)) == "reverify"
        assert await harness.score() == 0

    async def test_session_key_used_as_ticket_is_wrong_audience(self, harness: Harness) -> None:
        key = await harness.session_key()
        assert error_of(await harness.challenge(key)) == "reverify"
        assert await harness.score() == 4

    async def test_tampered_ticket_payload(self, harness: Harness) -> None:
        ticket = await harness.ticket()
        parts = ticket.split(".")
        parts[2] = parts[2][:-2] + ("A" if parts[2][-2] != "A" else "B") + parts[2][-1]
        assert error_of(await harness.challenge(".".join(parts))) == "reverify"
        assert await harness.score() == 4

    async def test_ip_change_after_embed_is_reverify_without_score(self, harness: Harness) -> None:
        ticket = await harness.ticket()
        harness.ip = "198.51.100.77"
        response = await harness.challenge(ticket)
        assert error_of(response) == "reverify"
        assert await harness.score() == 0
        harness.ip = "203.0.113.50"
        assert await harness.score() == 0

    async def test_challenge_rate_limit(self, harness: Harness) -> None:
        ticket = await harness.ticket()
        statuses = [(await harness.challenge(ticket)).status_code for _ in range(7)]
        assert statuses == [200] * 5 + [429, 429]
        limited = await harness.challenge(ticket)
        assert int(limited.headers["retry-after"]) > 0
        assert error_of(limited) == "slow_down"
        assert await harness.score() == 9

    async def test_exempt_network_relaxed_limit_and_no_score(self, harness: Harness) -> None:
        await harness.exempt(harness.ip)
        ticket = await harness.ticket()
        statuses = [(await harness.challenge(ticket)).status_code for _ in range(26)]
        assert statuses.count(200) == 25
        assert statuses[-1] == 429
        assert await harness.score() == 0
        assert (await harness.reasons()) == ["rate:challenge"]

    async def test_bot_disabled_after_ticket(self, harness: Harness) -> None:
        ticket = await harness.ticket()
        await harness.update_bot(enabled=False)
        response = await harness.challenge(ticket)
        assert (response.status_code, error_of(response)) == (503, "unavailable")
        assert await harness.score() == 0

    async def test_origin_removed_after_ticket(self, harness: Harness) -> None:
        ticket = await harness.ticket()
        await harness.update_bot(allowed_origins=["https://other.example.org"])
        assert error_of(await harness.challenge(ticket)) == "unavailable"
        assert await harness.score() == 0


class TestVerify:
    async def test_happy_path(self, harness: Harness) -> None:
        response = await harness.verify()
        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"session_key", "expires_in", "messages_left"}
        assert body["expires_in"] == 600
        assert body["messages_left"] == 10
        form = harness.turnstile.calls[0]
        assert "remoteip=203.0.113.50" in form
        assert "idempotency_key=" in form

    async def test_challenge_cannot_be_reused(self, harness: Harness) -> None:
        challenge = (await harness.challenge()).json()
        assert (await harness.verify(challenge)).status_code == 200
        again = await harness.verify(challenge)
        assert error_of(again) == "reverify"
        assert await harness.score() == 4

    async def test_unknown_challenge(self, harness: Harness) -> None:
        response = await harness.verify({"challenge_id": "A" * 32, "nonce": "x"})
        assert error_of(response) == "reverify"
        assert await harness.score() == 4

    async def test_expired_challenge_not_scored(self, harness: Harness) -> None:
        challenge = (await harness.challenge()).json()
        harness.clock.advance(121)
        assert error_of(await harness.verify(challenge)) == "reverify"
        assert await harness.score() == 0

    @pytest.mark.parametrize(
        ("override", "reason"),
        [
            ({"cdata": "someone-elses-nonce"}, "cdata"),
            ({"action": "login"}, "action"),
            ({"hostname": "evil.example.com"}, "hostname"),
            ({"success": False}, "not-successful"),
        ],
    )
    async def test_turnstile_mismatch_scores(
        self, harness: Harness, override: dict[str, object], reason: str
    ) -> None:
        harness.turnstile.override = override
        response = await harness.verify()
        assert error_of(response) == "reverify"
        assert await harness.score() == 4
        assert reason in (await harness.security_rows())[-1].details["turnstile"]

    @pytest.mark.parametrize("mode", ["down", "timeout"])
    async def test_turnstile_outage_is_unavailable_not_scored(
        self, harness: Harness, mode: str
    ) -> None:
        challenge = (await harness.challenge()).json()
        harness.turnstile.mode = mode
        response = await harness.verify(challenge)
        assert (response.status_code, error_of(response)) == (503, "unavailable")
        assert await harness.score() == 0
        assert (await harness.reasons()) == ["turnstile-down"]

    async def test_ip_change_between_challenge_and_verify(self, harness: Harness) -> None:
        challenge = (await harness.challenge()).json()
        harness.ip = "198.51.100.1"
        assert error_of(await harness.verify(challenge)) == "reverify"
        assert await harness.score() == 0

    async def test_user_agent_change_between_challenge_and_verify(self, harness: Harness) -> None:
        challenge = (await harness.challenge()).json()
        harness.ua = "curl/8"
        assert error_of(await harness.verify(challenge)) == "reverify"
        assert await harness.score() == 4

    async def test_bot_disabled_before_verify(self, harness: Harness) -> None:
        challenge = (await harness.challenge()).json()
        await harness.update_bot(enabled=False)
        assert error_of(await harness.verify(challenge)) == "unavailable"
        assert await harness.score() == 0


class TestHostileRequests:
    @pytest.mark.parametrize("path", ["/v1/session/challenge", "/v1/session/verify", "/v1/chat"])
    @pytest.mark.parametrize(
        "change",
        [
            {"origin": "https://evil.example.net"},
            {"origin": "null"},
            {"sec-fetch-site": "cross-site"},
            {"sec-fetch-site": "same-site"},
            {"sec-fetch-site": "none"},
        ],
    )
    async def test_wrong_origin_or_fetch_site(
        self, harness: Harness, path: str, change: dict[str, str]
    ) -> None:
        headers = harness.api_headers(**{"content-type": "application/json"}) | change
        response = await harness.client.post(path, content=b"{}", headers=headers)
        assert (response.status_code, error_of(response)) == (400, "bad_request")
        assert await harness.score() == 5

    async def test_missing_origin_headers(self, harness: Harness) -> None:
        response = await harness.client.post(
            "/v1/session/challenge",
            content=b'{"ticket":"x"}',
            headers=harness.headers(**{"content-type": "application/json"}),
        )
        assert error_of(response) == "bad_request"
        assert await harness.score() == 5

    @pytest.mark.parametrize(
        "ip", [None, "", "1.1.1.1,2.2.2.2", "nonsense", "1.1.1.1 2.2.2.2", "::1%lo"]
    )
    async def test_bad_client_ip_rejected_without_identity(
        self, harness: Harness, ip: str | None
    ) -> None:
        headers = harness.api_headers(**{"content-type": "application/json"})
        headers.pop("cf-connecting-ip")
        if ip is not None:
            headers["cf-connecting-ip"] = ip
        response = await harness.client.post(
            "/v1/session/challenge", content=b'{"ticket":"x"}', headers=headers
        )
        assert (response.status_code, error_of(response)) == (400, "bad_request")
        assert (await harness.security_rows())[-1].ip is None
        assert response.json()["request_id"] == response.headers["x-request-id"]

    @pytest.mark.parametrize(
        "content_type",
        [
            "text/plain",
            "application/x-www-form-urlencoded",
            "multipart/form-data; boundary=x",
            "application/json; charset=latin-1",
            "application/jsonp",
            "",
        ],
    )
    async def test_wrong_content_type(self, harness: Harness, content_type: str) -> None:
        ticket = await harness.ticket()
        headers = harness.api_headers(**{"content-type": content_type})
        response = await harness.client.post(
            "/v1/session/challenge", content=f'{{"ticket":"{ticket}"}}'.encode(), headers=headers
        )
        assert error_of(response) == "bad_request"
        assert await harness.score() == 5

    @pytest.mark.parametrize(
        "content_type",
        ["application/json", "application/json; charset=utf-8", "Application/JSON;charset=UTF-8"],
    )
    async def test_acceptable_content_types(self, harness: Harness, content_type: str) -> None:
        ticket = await harness.ticket()
        headers = harness.api_headers(**{"content-type": content_type})
        response = await harness.client.post(
            "/v1/session/challenge", content=f'{{"ticket":"{ticket}"}}'.encode(), headers=headers
        )
        assert response.status_code == 200

    @pytest.mark.parametrize(
        "body",
        [
            b"",
            b"null",
            b"[]",
            b'"ticket"',
            b"{",
            b'{"ticket": 123}',
            b'{"ticket": null}',
            b'{"ticket": ["a"]}',
            b'{"ticket": ""}',
            b'{"ticket": "x", "extra": 1}',
            b'{"Ticket": "x"}',
            b"\xff\xfe{}",
            b'{"ticket": "\\ud800"}',
        ],
    )
    async def test_malformed_bodies(self, harness: Harness, body: bytes) -> None:
        headers = harness.api_headers(**{"content-type": "application/json"})
        response = await harness.client.post("/v1/session/challenge", content=body, headers=headers)
        assert (response.status_code, error_of(response)) == (400, "bad_request")
        assert await harness.score() in (4, 5)

    async def test_oversized_body(self, harness: Harness) -> None:
        headers = harness.api_headers(**{"content-type": "application/json"})
        body = b'{"ticket": "' + b"a" * 5000 + b'"}'
        response = await harness.client.post("/v1/session/challenge", content=body, headers=headers)
        assert error_of(response) == "bad_request"
        assert (await harness.reasons()) == ["body-size"]
        assert await harness.score() == 5

    async def test_chunked_oversized_body(self, harness: Harness) -> None:
        async def chunks() -> AsyncIterator[bytes]:
            for _ in range(10):
                yield b"a" * 500

        headers = harness.api_headers(**{"content-type": "application/json"})
        response = await harness.client.post(
            "/v1/session/challenge", content=chunks(), headers=headers
        )
        assert error_of(response) == "bad_request"
        assert (await harness.reasons()) == ["body-size"]

    async def test_lying_content_length(self, harness: Harness) -> None:
        headers = harness.api_headers(
            **{"content-type": "application/json", "content-length": "999999999"}
        )
        response = await harness.client.post(
            "/v1/session/challenge", content=b'{"ticket":"x"}', headers=headers
        )
        assert response.status_code in (400, 413)

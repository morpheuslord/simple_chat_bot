import base64
import hashlib
import hmac
import json
from datetime import timedelta

import pytest
from pydantic import BaseModel, ConfigDict
from scb_core.clock import FrozenClock
from scb_core.crypto import (
    KeyDerivation,
    SecretBox,
    SignedTokenCodec,
    SigningKeyRing,
    TokenAudience,
    TokenError,
    TokenExpired,
    TokenInvalid,
)
from scb_core.db import Database
from scb_core.settings import AppSettings

TEN_MINUTES = timedelta(minutes=10)


class SessionClaims(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sid: str
    bot_id: str
    ip_hash: str


class OtherClaims(BaseModel):
    image_id: int


CLAIMS = SessionClaims(sid="s1", bot_id="b_1", ip_hash="h")


@pytest.fixture
def ring(database: Database, settings: AppSettings, clock: FrozenClock) -> SigningKeyRing:
    box = SecretBox.from_key_derivation(KeyDerivation.from_settings(settings))
    return SigningKeyRing(database, box, clock)


@pytest.fixture
def codec(ring: SigningKeyRing, clock: FrozenClock) -> SignedTokenCodec:
    return SignedTokenCodec(ring, clock)


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


async def forge(ring: SigningKeyRing, kid: str, payload: dict[str, object]) -> str:
    """Sign an arbitrary payload with a real key, as only the server could."""
    key = await ring.get(kid)
    assert key is not None
    signed = f"v1.{kid}.{b64(json.dumps(payload).encode())}"
    signature = hmac.new(key.secret, signed.encode(), hashlib.sha256).digest()
    return f"{signed}.{b64(signature)}"


class TestRoundTrip:
    async def test_issue_and_verify(self, codec: SignedTokenCodec) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        assert token.startswith("v1.")
        assert token.count(".") == 3
        assert len(token) <= 2048
        assert await codec.verify(token, TokenAudience.SESSION, SessionClaims) == CLAIMS

    async def test_payload_holds_audience_and_times(
        self, codec: SignedTokenCodec, clock: FrozenClock
    ) -> None:
        token = await codec.issue(TokenAudience.EMBED, CLAIMS, TEN_MINUTES)
        payload = json.loads(unb64(token.split(".")[2]))
        now = int(clock.now().timestamp())
        assert payload == {
            "aud": "embed",
            "iat": now,
            "exp": now + 600,
            "claims": CLAIMS.model_dump(),
        }

    async def test_tokens_differ_per_audience(self, codec: SignedTokenCodec) -> None:
        tokens = {await codec.issue(aud, CLAIMS, TEN_MINUTES) for aud in TokenAudience}
        assert len(tokens) == 3

    async def test_unicode_claims_survive(self, codec: SignedTokenCodec) -> None:
        claims = SessionClaims(sid="sé", bot_id="b_☃", ip_hash="‮")
        token = await codec.issue(TokenAudience.SESSION, claims, TEN_MINUTES)
        assert token.isascii()
        assert await codec.verify(token, TokenAudience.SESSION, SessionClaims) == claims


class TestExpiry:
    async def test_valid_until_the_last_second(
        self, codec: SignedTokenCodec, clock: FrozenClock
    ) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        clock.advance(TEN_MINUTES - timedelta(seconds=1))
        assert await codec.verify(token, TokenAudience.SESSION, SessionClaims) == CLAIMS

    async def test_expired_at_exp(self, codec: SignedTokenCodec, clock: FrozenClock) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        clock.advance(TEN_MINUTES)
        with pytest.raises(TokenExpired):
            await codec.verify(token, TokenAudience.SESSION, SessionClaims)

    async def test_expired_is_not_invalid(
        self, codec: SignedTokenCodec, clock: FrozenClock
    ) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        clock.advance(timedelta(days=365))
        with pytest.raises(TokenError) as caught:
            await codec.verify(token, TokenAudience.SESSION, SessionClaims)
        assert isinstance(caught.value, TokenExpired)
        assert not isinstance(caught.value, TokenInvalid)

    async def test_token_from_the_future_is_invalid(
        self, ring: SigningKeyRing, clock: FrozenClock
    ) -> None:
        future_clock = FrozenClock(clock.now() + timedelta(minutes=5))
        token = await SignedTokenCodec(ring, future_clock).issue(
            TokenAudience.SESSION, CLAIMS, TEN_MINUTES
        )
        with pytest.raises(TokenInvalid):
            await SignedTokenCodec(ring, clock).verify(token, TokenAudience.SESSION, SessionClaims)

    async def test_small_clock_drift_is_tolerated(
        self, ring: SigningKeyRing, clock: FrozenClock
    ) -> None:
        ahead = FrozenClock(clock.now() + timedelta(seconds=30))
        token = await SignedTokenCodec(ring, ahead).issue(
            TokenAudience.SESSION, CLAIMS, TEN_MINUTES
        )
        assert await SignedTokenCodec(ring, clock).verify(
            token, TokenAudience.SESSION, SessionClaims
        )

    @pytest.mark.parametrize(
        "ttl",
        [timedelta(0), timedelta(seconds=-1), timedelta(milliseconds=500), timedelta(days=2)],
    )
    async def test_rejects_bad_lifetimes(self, codec: SignedTokenCodec, ttl: timedelta) -> None:
        with pytest.raises(ValueError):
            await codec.issue(TokenAudience.SESSION, CLAIMS, ttl)

    async def test_maximum_lifetime_is_allowed(self, codec: SignedTokenCodec) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, timedelta(hours=24))
        assert await codec.verify(token, TokenAudience.SESSION, SessionClaims)


class TestRotation:
    async def test_old_token_verifies_after_rotation(
        self, codec: SignedTokenCodec, ring: SigningKeyRing, clock: FrozenClock
    ) -> None:
        await ring.current()
        clock.advance(timedelta(hours=23, minutes=59))
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, timedelta(hours=24))
        old_kid = token.split(".")[1]
        clock.advance(timedelta(minutes=2))
        fresh = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        assert fresh.split(".")[1] != old_kid
        clock.advance(timedelta(hours=23))
        assert await codec.verify(token, TokenAudience.SESSION, SessionClaims) == CLAIMS

    async def test_token_of_a_purged_key_is_invalid(
        self, codec: SignedTokenCodec, ring: SigningKeyRing, clock: FrozenClock
    ) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        for _ in range(3):
            clock.advance(timedelta(hours=24))
            await ring.current()
        with pytest.raises(TokenInvalid):
            await codec.verify(token, TokenAudience.SESSION, SessionClaims)


class TestTampering:
    async def test_wrong_audience(self, codec: SignedTokenCodec) -> None:
        token = await codec.issue(TokenAudience.EMBED, CLAIMS, TEN_MINUTES)
        for audience in (TokenAudience.SESSION, TokenAudience.MEDIA):
            with pytest.raises(TokenInvalid):
                await codec.verify(token, audience, SessionClaims)

    async def test_changed_payload(self, codec: SignedTokenCodec) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        version, kid, payload, signature = token.split(".")
        data = json.loads(unb64(payload))
        for change in (
            {"claims": {**data["claims"], "sid": "s2"}},
            {"aud": "media"},
            {"exp": data["exp"] + 3600},
        ):
            forged = b64(json.dumps({**data, **change}).encode())
            with pytest.raises(TokenInvalid):
                await codec.verify(
                    f"{version}.{kid}.{forged}.{signature}", TokenAudience.SESSION, SessionClaims
                )

    async def test_every_flipped_character_is_rejected(self, codec: SignedTokenCodec) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        for index, char in enumerate(token):
            if char == ".":
                continue
            replacement = "B" if char != "B" else "C"
            tampered = token[:index] + replacement + token[index + 1 :]
            with pytest.raises(TokenInvalid):
                await codec.verify(tampered, TokenAudience.SESSION, SessionClaims)

    async def test_signature_from_another_key(
        self, codec: SignedTokenCodec, clock: FrozenClock
    ) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        version, kid, payload, _ = token.split(".")
        signature = hmac.new(b"k" * 32, f"{version}.{kid}.{payload}".encode(), hashlib.sha256)
        forged = f"{version}.{kid}.{payload}.{b64(signature.digest())}"
        with pytest.raises(TokenInvalid):
            await codec.verify(forged, TokenAudience.SESSION, SessionClaims)

    async def test_unknown_kid(self, codec: SignedTokenCodec) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        version, _, payload, signature = token.split(".")
        with pytest.raises(TokenInvalid):
            await codec.verify(
                f"{version}.unknownkid.{payload}.{signature}", TokenAudience.SESSION, SessionClaims
            )

    async def test_other_version(self, codec: SignedTokenCodec) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        for version in ("v2", "V1", "v0", ""):
            with pytest.raises(TokenInvalid):
                await codec.verify(version + token[2:], TokenAudience.SESSION, SessionClaims)

    async def test_truncated_signature(self, codec: SignedTokenCodec) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        for cut in (1, 4, 20, 42):
            with pytest.raises(TokenInvalid):
                await codec.verify(token[:-cut], TokenAudience.SESSION, SessionClaims)

    async def test_padding_and_standard_alphabet_are_refused(self, codec: SignedTokenCodec) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        version, kid, payload, signature = token.split(".")
        variants = [
            f"{version}.{kid}.{payload}=.{signature}",
            f"{version}.{kid}.{payload}.{signature}=",
            f"{version}.{kid}.{payload.replace('-', '+').replace('_', '/')}.{signature}",
            f"{version}.{kid}.{payload}.{signature.replace('-', '+').replace('_', '/')}",
            f"{version}.{kid}. {payload}.{signature}",
        ]
        for variant in variants:
            if variant == token:
                continue
            with pytest.raises(TokenInvalid):
                await codec.verify(variant, TokenAudience.SESSION, SessionClaims)

    async def test_claims_for_another_model_are_invalid(self, codec: SignedTokenCodec) -> None:
        token = await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        with pytest.raises(TokenInvalid):
            await codec.verify(token, TokenAudience.SESSION, OtherClaims)

    async def test_signed_but_malformed_payloads_are_invalid(
        self, codec: SignedTokenCodec, ring: SigningKeyRing, clock: FrozenClock
    ) -> None:
        kid = (await ring.current()).kid
        now = int(clock.now().timestamp())
        good = {"aud": "session", "iat": now, "exp": now + 60, "claims": CLAIMS.model_dump()}
        payloads: list[dict[str, object]] = [
            {**good, "extra": 1},
            {key: value for key, value in good.items() if key != "aud"},
            {**good, "iat": str(now)},
            {**good, "exp": float(now + 60)},
            {**good, "exp": now},
            {**good, "exp": now - 10},
            {**good, "exp": now + 3 * 86400},
            {**good, "claims": []},
            {**good, "claims": {"sid": 1}},
            {**good, "aud": ["session"]},
        ]
        for payload in payloads:
            token = await forge(ring, kid, payload)
            with pytest.raises(TokenInvalid):
                await codec.verify(token, TokenAudience.SESSION, SessionClaims)


class TestAbsurdInput:
    @pytest.mark.parametrize(
        "token",
        [
            "",
            ".",
            "...",
            "....",
            "v1",
            "v1...",
            "v1.a.b",
            "v1.a.b.c.d",
            "v1.kid.e30.AAAA.extra",
            "x" * 10_000,
            "v1." + "a" * 2100 + ".b.c",
            "v1.kíd.e30.AAAA",
            "v1.kid.e30.AAAA\n",
            "v1.kid.e30.AAAA ",
            "Bearer v1.kid.e30.AAAA",
            "v1.kid.%00.AAAA",
            "v1.kid.e30.A",
            "v1." + "k" * 65 + ".e30.AAAA",
            "\u0000",
            "☃.☃.☃.☃",
        ],
    )
    async def test_garbage_is_invalid(self, codec: SignedTokenCodec, token: str) -> None:
        await codec.issue(TokenAudience.SESSION, CLAIMS, TEN_MINUTES)
        with pytest.raises(TokenInvalid):
            await codec.verify(token, TokenAudience.SESSION, SessionClaims)

    @pytest.mark.parametrize("token", [None, 42, b"v1.a.b.c", ["v1"]])
    async def test_non_strings_are_invalid(self, codec: SignedTokenCodec, token: object) -> None:
        with pytest.raises(TokenInvalid):
            await codec.verify(token, TokenAudience.SESSION, SessionClaims)  # type: ignore[arg-type]

    async def test_oversized_claims_are_refused_at_issue(self, codec: SignedTokenCodec) -> None:
        huge = SessionClaims(sid="x" * 3000, bot_id="b", ip_hash="h")
        with pytest.raises(ValueError, match="too large"):
            await codec.issue(TokenAudience.SESSION, huge, TEN_MINUTES)

    async def test_error_messages_do_not_echo_the_token(self, codec: SignedTokenCodec) -> None:
        token = await codec.issue(TokenAudience.EMBED, CLAIMS, TEN_MINUTES)
        with pytest.raises(TokenInvalid) as caught:
            await codec.verify(token, TokenAudience.SESSION, SessionClaims)
        assert token not in str(caught.value)
        assert token.split(".")[3] not in str(caught.value)

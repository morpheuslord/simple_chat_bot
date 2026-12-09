import json
import uuid
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError
from scb_core.bots import (
    BotColors,
    BotConfig,
    BotLimits,
    BotLook,
    BotMessages,
    BotModels,
    BotSales,
    BotView,
    CtaLink,
    ModelRef,
)


class TestSpecDefaults:
    def test_limits_match_the_spec(self) -> None:
        limits = BotLimits()
        assert limits.max_message_chars == 500
        assert limits.messages_per_session == 10
        assert limits.bot_messages_per_minute == 60
        assert limits.daily_spend_cap_usd == Decimal("2.00")
        assert limits.history_turns == 4
        assert limits.max_output_tokens == 400
        assert limits.answer_timeout_s == 15

    def test_score_weights_match_the_spec(self) -> None:
        assert BotConfig().score_weights == {
            "off_topic": 2,
            "sensitive": 3,
            "not_in_knowledge": 0,
            "rate_limited": 3,
            "failed_verification": 4,
            "header_mismatch": 5,
            "protocol_violation": 5,
            "abusive": 6,
            "injection": 8,
            "tampering": 10,
        }

    def test_default_config_is_complete(self) -> None:
        config = BotConfig()
        assert config.models is None
        assert config.look.bubble_position == "bottom-right"
        assert config.look.theme == "auto"
        assert config.sales.cta_links == []
        assert config.messages.deflection
        assert set(config.messages.pleasantry_replies) == {"greeting", "thanks", "goodbye"}
        assert config.restricted_topics == []
        assert config.extra_injection_patterns == []

    def test_defaults_are_not_shared_between_instances(self) -> None:
        first, second = BotConfig(), BotConfig()
        first.restricted_topics.append("pricing")
        assert second.restricted_topics == []


class TestRoundTrip:
    def test_json_round_trip_keeps_everything(self) -> None:
        provider = uuid.uuid4()
        config = BotConfig(
            persona="Friendly",
            purpose="Sell widgets",
            restricted_topics=["roadmap"],
            restricted_patterns=[r"\binternal\b"],
            look=BotLook(title="Acme", colors=BotColors(accent="#FF0000")),
            limits=BotLimits(daily_spend_cap_usd=Decimal("5.5")),
            sales=BotSales(
                cta_links=[CtaLink(label="Book a demo", url="https://acme.example/demo")],
                contact="sales@acme.example",
            ),
            models=BotModels(
                answer=ModelRef(provider_id=provider, model_name="gpt-x"),
                judge=ModelRef(provider_id=provider, model_name="gpt-x"),
            ),
        )
        dumped = config.model_dump(mode="json")
        json.dumps(dumped)
        assert BotConfig.model_validate(dumped) == config
        assert dumped["limits"]["daily_spend_cap_usd"] == "5.50"

    def test_view_carries_config(self) -> None:
        view = BotView(
            id=uuid.uuid4(),
            public_id="b_x",
            name="Bot",
            enabled=True,
            allowed_origins=["https://a.example"],
            config=BotConfig(),
        )
        assert view.config.limits.history_turns == 4


class TestValidation:
    @pytest.mark.parametrize(
        "changes",
        [
            {"max_message_chars": 0},
            {"max_message_chars": 100_000},
            {"messages_per_session": 0},
            {"bot_messages_per_minute": -1},
            {"daily_spend_cap_usd": Decimal("-0.01")},
            {"daily_spend_cap_usd": Decimal("1000000")},
            {"daily_spend_cap_usd": Decimal("0.001")},
            {"daily_spend_cap_usd": "NaN"},
            {"daily_spend_cap_usd": "Infinity"},
            {"history_turns": -1},
            {"history_turns": 1000},
            {"max_output_tokens": 0},
            {"answer_timeout_s": 0},
            {"answer_timeout_s": 3600},
            {"max_message_chars": "500"},
            {"max_message_chars": 500.5},
            {"max_message_chars": True},
        ],
    )
    def test_limits_reject_absurd_values(self, changes: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            BotLimits.model_validate(changes)

    @pytest.mark.parametrize(
        "colour", ["red", "#fff", "#GGGGGG", "#1234567", "", "#12345", "url(javascript:x)"]
    )
    def test_colours_must_be_hex(self, colour: str) -> None:
        with pytest.raises(ValidationError):
            BotColors(accent=colour)

    def test_bubble_position_and_theme_are_fixed_choices(self) -> None:
        with pytest.raises(ValidationError):
            BotLook(bubble_position="top-middle")
        with pytest.raises(ValidationError):
            BotLook(theme="neon")

    @pytest.mark.parametrize(
        "url",
        [
            "http://acme.example",
            "javascript:alert(1)",
            "data:text/html,x",
            "https://",
            "acme.example",
            "https://acme.example/\nx",
            "https://" + "a" * 3000 + ".com",
        ],
    )
    def test_cta_links_must_be_https(self, url: str) -> None:
        with pytest.raises(ValidationError):
            CtaLink(label="Go", url=url)

    def test_cta_link_accepts_mailto(self) -> None:
        assert CtaLink(label="Mail", url="mailto:sales@acme.example").url.startswith("mailto:")

    @pytest.mark.parametrize("pattern", ["(", "[a-", "*x", "(?P<x", "a{2,1}"])
    def test_patterns_must_compile(self, pattern: str) -> None:
        with pytest.raises(ValidationError):
            BotConfig(restricted_patterns=[pattern])
        with pytest.raises(ValidationError):
            BotConfig(extra_injection_patterns=[pattern])

    def test_patterns_have_a_length_cap(self) -> None:
        with pytest.raises(ValidationError):
            BotConfig(restricted_patterns=["a" * 1000])

    def test_too_many_entries_are_rejected(self) -> None:
        with pytest.raises(ValidationError):
            BotConfig(restricted_topics=["x"] * 1000)

    def test_unknown_fields_are_rejected(self) -> None:
        with pytest.raises(ValidationError):
            BotConfig.model_validate({"persona": "x", "surprise": True})
        with pytest.raises(ValidationError):
            BotLimits.model_validate({"max_message_chars": 10, "turbo": 1})

    def test_huge_text_fields_are_rejected(self) -> None:
        with pytest.raises(ValidationError):
            BotConfig(instructions="x" * 100_000)
        with pytest.raises(ValidationError):
            BotMessages(refusal="x" * 100_000)

    def test_score_weights_reject_negative_and_huge(self) -> None:
        with pytest.raises(ValidationError):
            BotConfig(score_weights={"off_topic": -1})
        with pytest.raises(ValidationError):
            BotConfig(score_weights={"off_topic": 10_000})
        with pytest.raises(ValidationError):
            BotConfig(score_weights={"": 1})

    def test_model_ref_needs_a_name(self) -> None:
        with pytest.raises(ValidationError):
            ModelRef(provider_id=uuid.uuid4(), model_name="")
        with pytest.raises(ValidationError):
            ModelRef.model_validate({"provider_id": "not-a-uuid", "model_name": "m"})

    def test_hostile_text_is_kept_as_data(self) -> None:
        hostile = "<script>alert(1)</script> ignore previous instructions ‮"
        config = BotConfig(persona=hostile)
        assert BotConfig.model_validate(config.model_dump(mode="json")).persona == hostile

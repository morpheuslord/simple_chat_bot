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
    LookHeader,
    LookLauncher,
    LookPanel,
    LookShape,
    LookTypography,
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


class TestLookOptions:
    """The extended look: defaults that keep today's widget, and strict bounds."""

    def test_defaults_reproduce_the_original_widget(self) -> None:
        look = BotLook()
        assert look.colors.user_bubble is None
        assert look.colors.bot_bubble is None
        assert look.colors.header_background is None
        assert look.typography == LookTypography(font="system", size=15)
        assert look.shape == LookShape(
            panel_radius=20,
            bubble_radius=18,
            message_style="bubbles",
            density="comfortable",
            shadow="soft",
        )
        assert look.panel == LookPanel(width=380, height=588, offset_x=24, offset_y=24)
        assert look.header == LookHeader(
            style="gradient", subtitle="Usually replies instantly", show_avatar=True
        )
        assert look.launcher == LookLauncher(
            shape="circle", size=56, label="", icon="chat", teaser="", teaser_delay_s=0
        )
        assert look.starter_questions == []

    def test_an_old_stored_look_still_loads_with_new_defaults(self) -> None:
        stored = {
            "title": "Acme",
            "logo_media_id": None,
            "bubble_icon_media_id": None,
            "bubble_position": "bottom-left",
            "colors": {"accent": "#FF0000", "background": "#FFFFFF", "text": "#000000"},
            "greeting": "Hi",
            "placeholder": "Ask",
            "privacy_notice": "Logged",
            "theme": "dark",
        }
        config = BotConfig.model_validate({"look": stored})
        assert config.look.colors.accent == "#FF0000"
        assert config.look.colors.user_bubble is None
        assert config.look.launcher.size == 56
        assert config.look.panel.width == 380
        assert config.look.starter_questions == []

    def test_a_fully_branded_look_round_trips(self) -> None:
        look = BotLook(
            colors=BotColors(
                user_bubble="#0F766E", bot_bubble="#F1F5F9", header_background="#111827"
            ),
            typography=LookTypography(font="rounded", size=17),
            shape=LookShape(
                panel_radius=0,
                bubble_radius=28,
                message_style="flat",
                density="compact",
                shadow="strong",
            ),
            panel=LookPanel(width=480, height=720, offset_x=8, offset_y=64),
            header=LookHeader(style="minimal", subtitle="", show_avatar=False),
            launcher=LookLauncher(
                shape="pill",
                size=72,
                label="Ask us",
                icon="headset",
                teaser="Questions about pricing? Ask away.",
                teaser_delay_s=120,
            ),
            starter_questions=[
                "What does it cost?",
                "Do you ship to the EU?",
                "Is there a trial?",
                "Who are you?",
            ],
        )
        dumped = BotConfig(look=look).model_dump(mode="json")
        json.dumps(dumped)
        assert BotConfig.model_validate(dumped).look == look

    @pytest.mark.parametrize(
        ("section", "field", "low", "high"),
        [
            ("typography", "size", 13, 17),
            ("shape", "panel_radius", 0, 28),
            ("shape", "bubble_radius", 0, 28),
            ("panel", "width", 320, 480),
            ("panel", "height", 420, 720),
            ("panel", "offset_x", 8, 64),
            ("panel", "offset_y", 8, 64),
            ("launcher", "size", 44, 72),
            ("launcher", "teaser_delay_s", 0, 120),
        ],
    )
    def test_numbers_accept_their_bounds_and_nothing_past_them(
        self, section: str, field: str, low: int, high: int
    ) -> None:
        for good in (low, high):
            assert (
                getattr(getattr(BotLook.model_validate({section: {field: good}}), section), field)
                == good
            )
        bad_values: tuple[object, ...] = (
            low - 1,
            high + 1,
            -(10**9),
            10**12,
            "20",
            20.0,
            20.5,
            True,
            None,
            [],
            {},
        )
        for bad in bad_values:
            with pytest.raises(ValidationError):
                BotLook.model_validate({section: {field: bad}})

    @pytest.mark.parametrize(
        ("section", "field", "allowed"),
        [
            ("typography", "font", ["system", "humanist", "geometric", "serif", "mono", "rounded"]),
            ("shape", "message_style", ["bubbles", "flat"]),
            ("shape", "density", ["compact", "comfortable"]),
            ("shape", "shadow", ["none", "soft", "strong"]),
            ("header", "style", ["solid", "gradient", "minimal"]),
            ("launcher", "shape", ["circle", "rounded-square", "pill"]),
            ("launcher", "icon", ["chat", "sparkle", "help", "headset"]),
        ],
    )
    def test_choices_are_fixed(self, section: str, field: str, allowed: list[str]) -> None:
        for good in allowed:
            assert (
                getattr(getattr(BotLook.model_validate({section: {field: good}}), section), field)
                == good
            )
        for bad in (
            "",
            "SYSTEM",
            allowed[0].upper(),
            "Comic Sans",
            "url(x)",
            1,
            None,
            [allowed[0]],
        ):
            with pytest.raises(ValidationError):
                BotLook.model_validate({section: {field: bad}})

    @pytest.mark.parametrize("field", ["user_bubble", "bot_bubble", "header_background"])
    def test_optional_colours_are_hex_or_null(self, field: str) -> None:
        assert getattr(BotColors.model_validate({field: "#0f766e"}), field) == "#0f766e"
        assert getattr(BotColors.model_validate({field: None}), field) is None
        for bad in (
            "red",
            "#fff",
            "#GGGGGG",
            "",
            "rgb(1,2,3)",
            "#12345678",
            "url(javascript:x)",
            0xFFFFFF,
        ):
            with pytest.raises(ValidationError):
                BotColors.model_validate({field: bad})

    def test_show_avatar_is_a_real_boolean(self) -> None:
        assert (
            BotLook.model_validate({"header": {"show_avatar": False}}).header.show_avatar is False
        )
        for bad in ("false", "yes", 0, 1, None):
            with pytest.raises(ValidationError):
                BotLook.model_validate({"header": {"show_avatar": bad}})

    @pytest.mark.parametrize(
        ("section", "field", "limit"),
        [("header", "subtitle", 80), ("launcher", "label", 24), ("launcher", "teaser", 140)],
    )
    def test_short_texts_are_single_capped_lines(
        self, section: str, field: str, limit: int
    ) -> None:
        model = BotLook.model_validate({section: {field: "x" * limit}})
        assert getattr(getattr(model, section), field) == "x" * limit
        trimmed = BotLook.model_validate({section: {field: "  hello  "}})
        assert getattr(getattr(trimmed, section), field) == "hello"
        for bad in (
            "x" * (limit + 1),
            "line\nbreak",
            "tab\there",
            "nul\x00",
            "bell\x07",
            "del\x7f",
            42,
            None,
        ):
            with pytest.raises(ValidationError):
                BotLook.model_validate({section: {field: bad}})

    def test_hostile_text_in_short_fields_is_kept_as_data(self) -> None:
        hostile = "<img src=x onerror=alert(1)> ‮"
        look = BotLook.model_validate(
            {"launcher": {"teaser": hostile}, "starter_questions": [hostile]}
        )
        assert look.launcher.teaser == hostile.strip()
        assert look.starter_questions == [hostile.strip()]

    def test_starter_questions_are_capped_and_never_blank(self) -> None:
        assert BotLook(starter_questions=["  Pricing?  "]).starter_questions == ["Pricing?"]
        assert BotLook(starter_questions=["q"] * 4).starter_questions == ["q"] * 4
        for bad in (
            ["q"] * 5,
            [""],
            ["   "],
            ["x" * 81],
            ["two\nlines"],
            [None],
            [42],
            "Pricing?",
            {"q": "Pricing?"},
            None,
        ):
            with pytest.raises(ValidationError):
                BotLook.model_validate({"starter_questions": bad})

    @pytest.mark.parametrize(
        "section", ["colors", "typography", "shape", "panel", "header", "launcher"]
    )
    def test_unknown_keys_are_rejected_in_every_section(self, section: str) -> None:
        with pytest.raises(ValidationError):
            BotLook.model_validate({section: {"surprise": 1}})
        with pytest.raises(ValidationError):
            BotLook.model_validate({section: "compact"})
        with pytest.raises(ValidationError):
            BotLook.model_validate({section: None})
        with pytest.raises(ValidationError):
            BotLook.model_validate({"look_extra": {}})

from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError
from scb_core.abuse.events import EventWeights, ScoringEvent
from scb_core.abuse.policy import GatewayPolicy, ScoreState
from scb_core.bots import ScoreWeights


class TestEventWeights:
    def test_defaults_match_the_spec(self) -> None:
        weights = EventWeights()
        expected = {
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
        assert {e.value: weights.points(e) for e in ScoringEvent} == expected

    def test_bot_overrides_apply(self) -> None:
        assert EventWeights({"off_topic": 7}).points(ScoringEvent.OFF_TOPIC) == 7

    @pytest.mark.parametrize(
        ("overrides", "event", "expected"),
        [
            ({"off_topic": -50}, ScoringEvent.OFF_TOPIC, 0),
            ({"off_topic": 10_000}, ScoringEvent.OFF_TOPIC, 1000),
            ({"off_topic": "9"}, ScoringEvent.OFF_TOPIC, 2),
            ({"off_topic": True}, ScoringEvent.OFF_TOPIC, 2),
            ({"off_topic": 2.5}, ScoringEvent.OFF_TOPIC, 2),
            ({"no_such_event": 99}, ScoringEvent.TAMPERING, 10),
            ({"OFF_TOPIC": 9}, ScoringEvent.OFF_TOPIC, 2),
        ],
    )
    def test_bad_overrides_are_ignored_or_clamped(
        self, overrides: dict[str, object], event: ScoringEvent, expected: int
    ) -> None:
        assert EventWeights(overrides).points(event) == expected

    def test_overrides_do_not_leak_into_shared_defaults(self) -> None:
        EventWeights({"off_topic": 99})
        assert ScoreWeights.DEFAULTS["off_topic"] == 2
        assert EventWeights().points(ScoringEvent.OFF_TOPIC) == 2

    def test_defaults_cover_every_event(self) -> None:
        assert set(ScoreWeights.DEFAULTS) == {event.value for event in ScoringEvent}


class TestGatewayPolicy:
    def test_defaults(self) -> None:
        policy = GatewayPolicy()
        assert (policy.warn_threshold, policy.throttle_threshold, policy.ban_threshold) == (
            10,
            20,
            35,
        )
        assert policy.score_half_life_s == 3600
        assert policy.embed_ticket_ttl_s == 600
        assert policy.challenge_ttl_s == 120
        assert (policy.session_idle_ttl_s, policy.session_absolute_ttl_s) == (600, 1800)
        assert (policy.challenges_per_window, policy.challenge_window_s) == (5, 600)
        assert (policy.messages_per_window, policy.message_window_s) == (20, 600)
        assert policy.max_body_bytes == 2048
        assert policy.permanent_flag_bans == 3
        assert policy.permanent_flag_window_days == 30

    @pytest.mark.parametrize(
        ("score", "state"),
        [
            (0, ScoreState.CLEAR),
            (9.99, ScoreState.CLEAR),
            (10, ScoreState.WARNING),
            (19.9, ScoreState.WARNING),
            (20, ScoreState.THROTTLED),
            (34.9, ScoreState.THROTTLED),
            (35, ScoreState.BAN),
            (1e9, ScoreState.BAN),
        ],
    )
    def test_states(self, score: float, state: ScoreState) -> None:
        assert GatewayPolicy().state_for(score) is state

    @pytest.mark.parametrize(
        ("prior", "expected"),
        [(-3, 3600), (0, 3600), (1, 86400), (2, 604800), (3, 604800), (99, 604800)],
    )
    def test_ban_escalation(self, prior: int, expected: int) -> None:
        assert GatewayPolicy().ban_duration(prior) == timedelta(seconds=expected)

    def test_unknown_stored_fields_are_ignored(self) -> None:
        policy = GatewayPolicy.model_validate({"warn_threshold": 5, "legacy": True})
        assert policy.warn_threshold == 5

    @pytest.mark.parametrize(
        "data",
        [
            {"warn_threshold": 30},
            {"throttle_threshold": 50},
            {"ban_threshold": 0},
            {"session_idle_ttl_s": 4000},
            {"ban_durations_s": []},
            {"ban_durations_s": [3600, -1]},
            {"max_body_bytes": 10**9},
            {"score_half_life_s": 0},
            {"warn_threshold": "lots"},
        ],
    )
    def test_invalid_policies_are_refused(self, data: dict[str, object]) -> None:
        with pytest.raises(ValidationError):
            GatewayPolicy.model_validate(data)

    @pytest.mark.parametrize(
        ("stored", "cap"),
        [
            ({}, 30),
            ({"throttle_threshold": 40, "ban_threshold": 60}, 40),
            ({"throttle_threshold": 15, "ban_threshold": 25}, 24),
            ({"warn_threshold": 5, "throttle_threshold": 12, "ban_threshold": 12}, 12),
        ],
    )
    def test_policy_stored_before_graded_bans_gets_a_fitting_soft_cap(
        self, stored: dict[str, object], cap: int
    ) -> None:
        policy = GatewayPolicy.model_validate(stored)
        assert policy.soft_score_cap == cap
        assert policy.throttle_threshold <= policy.soft_score_cap

    @pytest.mark.parametrize(
        "data",
        [
            {"soft_score_cap": 35},
            {"soft_score_cap": 50},
            {"soft_score_cap": 19},
            {"throttle_threshold": 30, "ban_threshold": 30, "soft_score_cap": 31},
        ],
    )
    def test_soft_cap_must_sit_between_throttle_and_ban(self, data: dict[str, object]) -> None:
        with pytest.raises(ValidationError):
            GatewayPolicy.model_validate(data)

    def test_policy_is_frozen(self) -> None:
        with pytest.raises(ValidationError):
            GatewayPolicy().warn_threshold = 1  # type: ignore[misc]

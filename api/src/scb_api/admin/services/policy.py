"""Translates the dashboard's ban-policy form to the gateway's stored policy."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError
from scb_core.abuse import GatewayPolicy as StoredPolicy

from ..errors import ValidationFailed
from ..schemas.providers import GatewayPolicy as PolicyForm

SECONDS_PER_MINUTE = 60
SECONDS_PER_HOUR = 3600


class PolicyMapper:
    """The gateway keeps seconds and its own field names; the form uses minutes and hours.

    Stored fields the form does not know about (token lifetimes, rate windows)
    are kept as they are when the form is saved.
    """

    @staticmethod
    def to_form(stored: dict[str, Any] | None) -> PolicyForm:
        try:
            policy = StoredPolicy.model_validate(stored or {})
        except ValidationError:
            policy = StoredPolicy()
        return PolicyForm(
            score_half_life_minutes=max(1, policy.score_half_life_s // SECONDS_PER_MINUTE),
            warn_at=policy.warn_threshold,
            throttle_at=policy.throttle_threshold,
            ban_at=policy.ban_threshold,
            throttle_seconds=policy.throttled_message_interval_s,
            ban_escalation_hours=[max(1, s // SECONDS_PER_HOUR) for s in policy.ban_durations_s],
            permanent_flag_after=policy.permanent_flag_bans,
            permanent_flag_window_days=policy.permanent_flag_window_days,
            enforcement=policy.enforcement,
            soft_score_cap=policy.soft_score_cap,
            hard_points_for_ban=policy.hard_points_for_ban,
            medium_events_for_ban=policy.medium_events_for_ban,
            signal_window_s=policy.signal_window_s,
            trusted_after_replies=policy.trusted_after_replies,
            trusted_point_factor=policy.trusted_point_factor,
        )

    @staticmethod
    def to_stored(stored: dict[str, Any] | None, form: PolicyForm) -> dict[str, Any]:
        merged = {
            **(stored or {}),
            "score_half_life_s": form.score_half_life_minutes * SECONDS_PER_MINUTE,
            "warn_threshold": form.warn_at,
            "throttle_threshold": form.throttle_at,
            "ban_threshold": form.ban_at,
            "throttled_message_interval_s": form.throttle_seconds,
            "ban_durations_s": [h * SECONDS_PER_HOUR for h in form.ban_escalation_hours],
            "permanent_flag_bans": form.permanent_flag_after,
            "permanent_flag_window_days": form.permanent_flag_window_days,
            # Graded-ban fields share the gateway's names and units.
            "enforcement": form.enforcement.value,
            "soft_score_cap": form.soft_score_cap,
            "hard_points_for_ban": form.hard_points_for_ban,
            "medium_events_for_ban": form.medium_events_for_ban,
            "signal_window_s": form.signal_window_s,
            "trusted_after_replies": form.trusted_after_replies,
            "trusted_point_factor": form.trusted_point_factor,
        }
        try:
            StoredPolicy.model_validate(merged)
        except ValidationError as error:
            raise ValidationFailed(
                "The policy is not valid.",
                fields=[
                    {"path": "gateway_policy", "message": str(e["msg"])} for e in error.errors()
                ],
            ) from None
        return merged

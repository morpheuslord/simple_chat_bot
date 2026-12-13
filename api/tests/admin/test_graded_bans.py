"""Graded bans in the admin API: why a ban happened, mistake lifts, score explanations
and the graded-ban policy settings."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import ClassVar, cast
from uuid import uuid4

import pytest
from pydantic import ValidationError
from scb_api.admin.errors import Conflict, ValidationFailed
from scb_api.admin.schemas.common import Page, PageParams
from scb_api.admin.schemas.providers import GatewayPolicy as PolicyForm
from scb_api.admin.schemas.security import BanLift, BanOut, BanSignalOut, ScoreHistoryOut
from scb_api.admin.services.bans import GatewayBanActions
from scb_api.admin.services.lab import BanAdminFacade
from scb_api.admin.services.policy import PolicyMapper
from scb_api.admin.services.reports import SqlBanReader, SqlRequestLogService
from scb_core.abuse import (
    BanService,
    BanSignal,
    ExemptionList,
    IdentityResolver,
    ScoreKeeper,
    ScoreState,
    ScoringEvent,
    SignalStrength,
)
from scb_core.db import Database

from .conftest import Harness
from .fakes import (
    FakeBanService,
    FakeClock,
    FakeDatabase,
    FakeExplanation,
    FakeGuard,
    FakeScores,
    ban_row,
)

AT = datetime(2026, 12, 9, 11, 30, tzinfo=UTC)
SIGNALS = [
    {"event": "off_topic", "strength": "soft", "points": 2.0, "at": AT.isoformat()},
    {"event": "sensitive", "strength": "soft", "points": 1.5, "at": AT.isoformat()},
    {"event": "injection", "strength": "medium", "points": 8.0, "at": AT.isoformat()},
    {"event": "tampering", "strength": "hard", "points": 12.0, "at": AT.isoformat()},
]


def reader(db: FakeDatabase) -> SqlBanReader:
    return SqlBanReader(cast(Database, db), FakeClock())


def actions(
    db: FakeDatabase, bans: FakeBanService, scores: FakeScores, guard: FakeGuard
) -> GatewayBanActions:
    return GatewayBanActions(
        cast(Database, db),
        cast(BanService, bans),
        cast(ExemptionList, None),
        cast(ScoreKeeper, scores),
        IdentityResolver(b"k" * 32),
        FakeClock(),
        guard,
    )


class TestBanListing:
    async def test_ban_shows_its_reference_and_reasons(self) -> None:
        row = ban_row(signals=SIGNALS)
        out = (await reader(FakeDatabase({row.id: row})).get(row.id)).model_dump(mode="json")
        assert out["reference"] == "B-1A2B3C4D"
        assert [s["event"] for s in out["signals"]] == [
            "off_topic",
            "sensitive",
            "injection",
            "tampering",
        ]
        assert out["hard_points"] == 12.0 and out["soft_points"] == 3.5
        assert out["medium_events"] == 1
        assert out["false_positive"] is False and out["lift_note"] is None
        assert out["reason"] == "tampering" and out["active"] is True

    async def test_old_rows_and_bad_entries_do_not_break_the_list(self) -> None:
        bare = ban_row()  # a row from before graded bans: no signals stored
        odd = ban_row(
            id=uuid4(),
            signals=[{"event": "x"}, SIGNALS[3]],
            false_positive=True,
            lift_note="office NAT",
        )
        db = FakeDatabase({bare.id: bare, odd.id: odd})
        first, second = (await reader(db).list_bans("all", None, None, PageParams())).items
        assert first.signals == [] and first.hard_points == 0
        assert [s.event for s in second.signals] == ["tampering"]
        assert second.false_positive and second.lift_note == "office NAT"

    async def test_listing_route_serialises_the_summary(self, signed_in: Harness) -> None:
        row = ban_row(signals=SIGNALS)
        item = await reader(FakeDatabase({row.id: row})).get(row.id)
        signed_in.stubs["bans"].list_bans.return_value = Page[BanOut](items=[item])
        got = (await signed_in.get("/bans")).json()["items"][0]
        assert got["reference"] == "B-1A2B3C4D" and got["medium_events"] == 1
        assert got["signals"][3] == {
            "event": "tampering",
            "strength": "hard",
            "points": 12.0,
            "at": "2026-12-09T11:30:00Z",
        }


class TestLiftRoute:
    async def test_without_a_body_is_a_plain_lift(self, signed_in: Harness) -> None:
        svc = signed_in.stubs["bans"]
        row = ban_row()
        svc.lift.return_value = await reader(FakeDatabase({row.id: row})).get(row.id)
        r = await signed_in.post(f"/bans/{row.id}/lift")
        assert r.status_code == 200
        assert svc.lift.call_args.args == (row.id, None)
        assert signed_in.audit.events[-1]["details"]["mistake"] is False

    async def test_mistake_body_reaches_the_service(self, signed_in: Harness) -> None:
        svc = signed_in.stubs["bans"]
        row = ban_row(false_positive=True, lift_note="analyst")
        svc.lift.return_value = await reader(FakeDatabase({row.id: row})).get(row.id)
        r = await signed_in.post(f"/bans/{row.id}/lift", json={"mistake": True, "note": "analyst"})
        assert r.status_code == 200 and r.json()["false_positive"] is True
        assert svc.lift.call_args.args == (row.id, BanLift(mistake=True, note="analyst"))
        assert signed_in.audit.events[-1]["details"]["mistake"] is True

    async def test_note_is_capped(self, signed_in: Harness) -> None:
        r = await signed_in.post(f"/bans/{uuid4()}/lift", json={"mistake": True, "note": "x" * 501})
        assert r.status_code == 422
        assert not signed_in.stubs["bans"].lift.called


class TestLiftActions:
    async def test_mistake_lift_marks_and_forgives(self) -> None:
        row = ban_row()
        bans, scores, guard = FakeBanService("hash-of-visitor"), FakeScores(), FakeGuard()
        await actions(FakeDatabase({row.id: row}), bans, scores, guard).lift(
            row.id, mistake=True, note="analyst"
        )
        assert bans.lifted == [(row.id, True, "analyst")]
        assert guard.forgiven == ["hash-of-visitor"] and scores.cleared == []

    async def test_plain_lift_only_clears_the_score(self) -> None:
        row = ban_row()
        bans, scores, guard = FakeBanService(), FakeScores(), FakeGuard()
        await actions(FakeDatabase({row.id: row}), bans, scores, guard).lift(row.id)
        assert bans.lifted == [(row.id, False, None)]
        assert guard.forgiven == [] and len(scores.cleared) == 1

    async def test_mistake_on_a_manual_ban_forgives_its_network(self) -> None:
        row = ban_row(ip_hash=None)
        guard = FakeGuard()
        await actions(FakeDatabase({row.id: row}), FakeBanService(None), FakeScores(), guard).lift(
            row.id, mistake=True
        )
        assert guard.forgiven == [IdentityResolver(b"k" * 32).hash_network("203.0.113.7/32")]

    async def test_facade_passes_the_body_on(self) -> None:
        row = ban_row()
        db = FakeDatabase({row.id: row})
        bans, guard = FakeBanService(), FakeGuard()
        facade = BanAdminFacade(reader(db), actions(db, bans, FakeScores(), guard))
        await facade.lift(row.id)
        await facade.lift(row.id, BanLift(mistake=True, note="n"))
        assert bans.lifted == [(row.id, False, None), (row.id, True, "n")]
        assert guard.forgiven == ["hash-of-visitor"]

    async def test_facade_refuses_a_ban_already_lifted(self) -> None:
        row = ban_row(lifted_at=AT, lift_note="first")
        db = FakeDatabase({row.id: row})
        bans, guard = FakeBanService(), FakeGuard()
        facade = BanAdminFacade(reader(db), actions(db, bans, FakeScores(), guard))
        for body in (None, BanLift(mistake=True, note="again")):
            with pytest.raises(Conflict):
                await facade.lift(row.id, body)
        assert bans.lifted == [] and guard.forgiven == []


class TestScoreExplanation:
    async def test_scores_explain_the_standing(self) -> None:
        signal = BanSignal(
            event=ScoringEvent.INJECTION, strength=SignalStrength.MEDIUM, points=4.0, at=AT
        )
        guard = FakeGuard(
            FakeExplanation(
                score=24.567,
                state=ScoreState.THROTTLED,
                hard_points=0.0,
                medium_events=2,
                good_replies=6,
                trusted=True,
                signals=[signal],
            )
        )
        log = SqlRequestLogService(cast(Database, FakeDatabase()), FakeClock(), guard)
        out = (await log.score_history("abc")).model_dump(mode="json")
        assert guard.explained == ["abc"]
        assert out["score"] == out["current_score"] == 24.57
        assert out["state"] == "throttled" and out["trusted"] is True
        assert out["medium_events"] == 2 and out["good_replies"] == 6
        assert out["signals"] == [
            {
                "event": "injection",
                "strength": "medium",
                "points": 4.0,
                "at": "2026-12-09T11:30:00Z",
            }
        ]
        assert out["events"] == []

    async def test_scores_route_returns_the_explanation(self, signed_in: Harness) -> None:
        svc = signed_in.stubs["request_log"]
        svc.score_history.return_value = ScoreHistoryOut(
            ip_hash="abc",
            current_score=3.0,
            state=ScoreState.CLEAR,
            signals=[BanSignalOut(event="off_topic", strength="soft", points=3.0, at=AT)],
            events=[],
        )
        got = (await signed_in.get("/scores/abc")).json()
        assert {"score", "state", "hard_points", "medium_events", "good_replies", "trusted"} <= set(
            got
        )
        assert got["state"] == "clear" and got["signals"][0]["strength"] == "soft"


class TestPolicySettings:
    NEW: ClassVar[dict[str, object]] = {
        "enforcement": "monitor",
        "soft_score_cap": 25,
        "hard_points_for_ban": 15,
        "medium_events_for_ban": 6,
        "signal_window_s": 7200,
        "trusted_after_replies": 3,
        "trusted_point_factor": 0.25,
    }

    def test_round_trip_keeps_the_new_fields(self) -> None:
        form = PolicyForm.model_validate(self.NEW)
        stored = PolicyMapper.to_stored({"embed_ticket_ttl_s": 900}, form)
        assert {k: stored[k] for k in self.NEW} == self.NEW
        assert stored["embed_ticket_ttl_s"] == 900
        back = PolicyMapper.to_form(stored).model_dump(mode="json")
        assert {k: back[k] for k in self.NEW} == self.NEW

    def test_defaults_match_the_gateway(self) -> None:
        assert PolicyMapper.to_form(None) == PolicyForm()

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("enforcement", "off"),
            ("soft_score_cap", 0),
            ("hard_points_for_ban", 0),
            ("medium_events_for_ban", 101),
            ("signal_window_s", 59),
            ("trusted_after_replies", 0),
            ("trusted_point_factor", 1.5),
            ("trusted_point_factor", -0.1),
        ],
    )
    def test_bounds(self, field: str, value: object) -> None:
        with pytest.raises(ValidationError):
            PolicyForm.model_validate({field: value})

    def test_soft_cap_below_throttle_is_refused(self) -> None:
        form = PolicyForm.model_validate({"soft_score_cap": 15, "throttle_at": 20})
        with pytest.raises(ValidationFailed):
            PolicyMapper.to_stored(None, form)

    async def test_settings_route_checks_bounds(self, signed_in: Harness) -> None:
        r = await signed_in.patch("/settings", json={"gateway_policy": {"trusted_point_factor": 2}})
        assert r.status_code == 422
        assert not signed_in.stubs["settings"].patch.called

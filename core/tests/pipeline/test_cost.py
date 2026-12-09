"""CostCalculator: estimates, comparisons, averages and edge cases."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from scb_core.db.enums import ProviderKind, UsageStage
from scb_core.llm.prices import ModelPriceEntry, PriceBook, TokenPrice
from scb_core.llm.usage import StageUsageRecord
from scb_core.pipeline.cost import (
    AverageSource,
    CallAverages,
    CostCalculator,
    ModelSetup,
    OutcomeMix,
    PricedModel,
    StageAverages,
    TrafficProfile,
)

D = Decimal


def _book() -> PriceBook:
    def entry(name: str, inp: str, out: str, read: str | None = None) -> ModelPriceEntry:
        return ModelPriceEntry(
            provider_kind=ProviderKind.OLLAMA,
            model_name=name,
            price=TokenPrice(
                input_per_mtok=D(inp),
                output_per_mtok=D(out),
                cache_read_per_mtok=D(read) if read else None,
            ),
        )

    return PriceBook(
        [entry("cheap", "1", "2"), entry("pricey", "10", "20", read="1")], use_defaults=False
    )


def _setup(answer: str = "cheap", judge: str = "cheap", name: str = "s") -> ModelSetup:
    return ModelSetup(
        name=name,
        answer=PricedModel(provider_kind=ProviderKind.OLLAMA, model_name=answer),
        judge=PricedModel(provider_kind=ProviderKind.OLLAMA, model_name=judge),
    )


def _averages(**kw: Any) -> StageAverages:
    kw.setdefault("answer", CallAverages(input_tokens=D(1000), output_tokens=D(100)))
    kw.setdefault("judge", CallAverages(input_tokens=D(500), output_tokens=D(50)))
    kw.setdefault("judge_rate", D("0.5"))
    return StageAverages(**kw)


def _profile(
    conversations: str = "100",
    messages: str = "4",
    mix: tuple[str, str, str, str] = ("0.5", "0.2", "0.2", "0.1"),
) -> TrafficProfile:
    answered, refused, pleasantry, blocked = (D(x) for x in mix)
    return TrafficProfile(
        conversations_per_day=D(conversations),
        messages_per_conversation=D(messages),
        mix=OutcomeMix(answered=answered, refused=refused, pleasantry=pleasantry, blocked=blocked),
    )


CALC = CostCalculator(_book())


def test_estimate_breaks_down_by_stage_and_period() -> None:
    est = CALC.estimate(_profile(), _setup(), _averages(), daily_cap_usd=D("2.00"))
    # answer call: (1000*1 + 100*2)/1e6 = 0.0012; judge call: (500 + 100)/1e6 = 0.0006
    # per message: 0.7*0.0012 + 0.5*0.5*0.0006 = 0.00084 + 0.00015 = 0.00099
    assert est.per_message == D("0.000990")
    assert est.per_conversation == D("0.003960")
    assert est.per_day == D("0.396000")
    assert est.per_month == D("11.880000")
    assert [s.stage for s in est.stages] == [UsageStage.ANSWER, UsageStage.JUDGE]
    assert est.stages[0].per_call == D("0.001200")
    assert est.stages[1].per_message == D("0.000150")
    assert est.conversations_per_day_under_cap == D(505)  # floor(2 / 0.00396)
    assert est.complete


def test_zero_traffic_costs_nothing_and_cap_is_unlimited() -> None:
    est = CALC.estimate(_profile(conversations="0"), _setup(), _averages(), D("2"))
    assert est.per_day == 0
    assert est.per_month == 0
    assert est.per_message > 0  # one message still has a price
    assert est.conversations_per_day_under_cap == D(505)


def test_all_messages_blocked_means_no_spend_and_no_cap_limit() -> None:
    est = CALC.estimate(_profile(mix=("0", "0", "0", "1")), _setup(), _averages(), D("2"))
    assert est.per_message == 0
    assert est.per_day == 0
    assert est.conversations_per_day_under_cap is None


def test_zero_cap_allows_no_conversations() -> None:
    est = CALC.estimate(_profile(), _setup(), _averages(), D("0"))
    assert est.conversations_per_day_under_cap == 0


def test_no_cap_gives_none() -> None:
    assert CALC.estimate(_profile(), _setup(), _averages()).conversations_per_day_under_cap is None


@pytest.mark.parametrize("cap", [D("-1"), D("NaN"), D("Infinity")])
def test_bad_caps_are_rejected(cap: Decimal) -> None:
    with pytest.raises(ValueError):
        CALC.estimate(_profile(), _setup(), _averages(), cap)


def test_missing_prices_are_listed_and_count_as_zero() -> None:
    est = CALC.estimate(_profile(), _setup(answer="unknown", judge="unknown"), _averages())
    assert est.missing_prices == ["ollama:unknown"]
    assert not est.complete
    assert est.per_day == 0


def test_cached_tokens_use_the_cache_price() -> None:
    averages = _averages(
        answer=CallAverages(input_tokens=D(1000), output_tokens=D(0), cache_read_tokens=D(1000)),
        judge_rate=D(0),
    )
    est = CALC.estimate(_profile(mix=("1", "0", "0", "0")), _setup(answer="pricey"), averages)
    assert est.stages[0].per_call == D("0.001000")  # 1000 cached * $1/M, not $10/M


def test_huge_numbers_stay_exact() -> None:
    averages = _averages(
        answer=CallAverages(input_tokens=D(10**9), output_tokens=D(10**9)),
        judge=CallAverages(input_tokens=D(10**9), output_tokens=D(10**9)),
        judge_rate=D(1),
    )
    profile = _profile(conversations=str(10**12), messages=str(10**6), mix=("1", "0", "0", "0"))
    est = CALC.estimate(profile, _setup("pricey", "pricey"), averages, D("100000"))
    # per call 30000 USD each stage; per message 60000; per day * 1e18
    assert est.per_message == D("60000.000000")
    assert est.per_day == D(60000) * D(10**18)
    assert est.per_month == est.per_day * 30
    assert est.conversations_per_day_under_cap == 0


def test_tiny_numbers_keep_precision() -> None:
    averages = _averages(
        answer=CallAverages(input_tokens=D("0.3"), output_tokens=D(0)), judge_rate=D(0)
    )
    est = CALC.estimate(
        _profile(conversations="1", messages="1", mix=("1", "0", "0", "0")), _setup(), averages
    )
    assert est.per_message == D("0.000000")  # 0.0000003 rounds to 6 places
    assert est.stages[0].per_call == D("0.000000")


def test_compare_sorts_cheapest_first() -> None:
    results = CALC.compare(
        _profile(),
        [_setup("pricey", "pricey", "B"), _setup("cheap", "cheap", "A")],
        _averages(),
    )
    assert [r.setup for r in results] == ["A", "B"]
    assert results[0].per_day < results[1].per_day


def test_compare_with_no_setups_is_empty() -> None:
    assert CALC.compare(_profile(), [], _averages()) == []


@pytest.mark.parametrize(
    "mix",
    [("0.5", "0.5", "0.5", "0"), ("0", "0", "0", "0"), ("0.2", "0.2", "0.2", "0.2")],
)
def test_mix_must_add_up_to_one(mix: tuple[str, str, str, str]) -> None:
    with pytest.raises(ValueError):
        _profile(mix=mix)


@pytest.mark.parametrize(
    "field",
    [
        {"conversations_per_day": D(-1)},
        {"messages_per_conversation": D("NaN")},
        {"conversations_per_day": D(10**13)},
    ],
)
def test_profile_rejects_nonsense(field: dict[str, Decimal]) -> None:
    base: dict[str, Any] = {
        "conversations_per_day": D(1),
        "messages_per_conversation": D(1),
        "mix": OutcomeMix(answered=D(1), refused=D(0), pleasantry=D(0), blocked=D(0)),
    }
    with pytest.raises(ValueError):
        TrafficProfile(**(base | field))


def test_averages_prefer_traffic_then_tests_then_typed() -> None:
    calc = CostCalculator(_book(), min_samples=20)
    traffic = _averages(source=AverageSource.TRAFFIC, samples=50)
    tests = _averages(source=AverageSource.TEST_RUNS, samples=30)
    typed = _averages(source=AverageSource.TYPED)
    assert calc.choose_averages(traffic, tests, typed) is traffic
    few = traffic.model_copy(update={"samples": 5})
    assert calc.choose_averages(few, tests, typed) is tests
    assert calc.choose_averages(few, None, typed) is typed
    assert calc.choose_averages(None, None, typed) is typed


def _row(stage: UsageStage, inp: int, out: int, requests: int = 1) -> StageUsageRecord:
    return StageUsageRecord(
        stage=stage,
        provider_kind="ollama",
        model_name="cheap",
        input_tokens=inp,
        output_tokens=out,
        model_requests=requests,
    )


def test_averages_from_usage_rows() -> None:
    rows = [
        _row(UsageStage.ANSWER, 1000, 100),
        _row(UsageStage.ANSWER, 3000, 300),
        _row(UsageStage.ANSWER, 0, 0, requests=0),  # guard path, ignored
        _row(UsageStage.EMBED_QUERY, 0, 0, requests=0),
        _row(UsageStage.JUDGE, 500, 50),
    ]
    avg = CostCalculator.averages_from_usage(
        rows, answered_messages=2, source=AverageSource.TRAFFIC
    )
    assert avg.answer.input_tokens == 2000
    assert avg.answer.output_tokens == 200
    assert avg.judge.input_tokens == 500
    assert avg.judge_rate == D("0.5")
    assert avg.samples == 2
    assert avg.source is AverageSource.TRAFFIC


def test_averages_from_no_usage_are_zero() -> None:
    avg = CostCalculator.averages_from_usage([], answered_messages=0, source=AverageSource.TRAFFIC)
    assert avg.answer.input_tokens == 0
    assert avg.judge_rate == 0
    assert avg.samples == 0


def test_judge_rate_is_capped_at_one() -> None:
    rows = [_row(UsageStage.JUDGE, 1, 1)] * 5
    avg = CostCalculator.averages_from_usage(rows, answered_messages=1, source=AverageSource.TYPED)
    assert avg.judge_rate == 1


def test_calculator_rejects_bad_settings() -> None:
    with pytest.raises(ValueError):
        CostCalculator(_book(), days_per_month=0)


def test_requests_per_stage_run_multiply_the_call_cost() -> None:
    once = CALC.estimate(_profile(), _setup(), _averages())
    retried = CALC.estimate(
        _profile(),
        _setup(),
        _averages(
            answer=CallAverages(input_tokens=D(1000), output_tokens=D(100), model_requests=D(2))
        ),
    )
    assert retried.stages[0].per_call == 2 * once.stages[0].per_call


def test_a_stage_left_out_costs_nothing_and_is_not_listed() -> None:
    setup = ModelSetup(
        name="answer only",
        answer=PricedModel(provider_kind=ProviderKind.OLLAMA, model_name="cheap"),
        judge=None,
    )
    est = CALC.estimate(_profile(), setup, _averages())
    assert [s.stage for s in est.stages] == [UsageStage.ANSWER]
    assert est.stages[0].share == 1
    empty = CALC.estimate(_profile(), ModelSetup(name="none", answer=None, judge=None), _averages())
    assert empty.stages == [] and empty.per_day == 0
    assert empty.conversations_per_day_under_cap is None


def test_stage_shares_add_up_and_name_the_model() -> None:
    est = CALC.estimate(_profile(), _setup(judge="pricey"), _averages())
    assert sum(s.share for s in est.stages) == pytest.approx(1, abs=D("0.0002"))
    assert [s.model_name for s in est.stages] == ["cheap", "pricey"]


def test_averages_from_rows_are_per_model_request() -> None:
    rows = [_row(UsageStage.ANSWER, 2000, 200, requests=2), _row(UsageStage.ANSWER, 1000, 100)]
    avg = CostCalculator.averages_from_usage(
        rows, answered_messages=2, source=AverageSource.TRAFFIC
    )
    assert avg.answer.input_tokens == 1000 and avg.answer.model_requests == D("1.5")


@pytest.mark.parametrize("requests", ["-1", "101", "NaN"])
def test_absurd_requests_per_run_are_rejected(requests: str) -> None:
    with pytest.raises(ValueError):
        CallAverages(input_tokens=D(1), output_tokens=D(1), model_requests=D(requests))

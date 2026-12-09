"""The cost calculator: what-if spend from prices, token averages and traffic mix."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from scb_core.db import Database
from scb_core.db.models import ModelPrice, Provider
from sqlalchemy import select

from ..schemas.common import StageName
from ..schemas.lab import (
    CalcSetup,
    CalculatorOut,
    CalculatorRequest,
    SetupCost,
    StageCost,
    StageTokens,
)

PER_MILLION = Decimal(1_000_000)
DAYS_PER_MONTH = 30
STAGES: tuple[StageName, ...] = ("answer", "judge")


class CostEstimator:
    """Pure arithmetic over the price table.

    Answered and refused messages run every configured stage; pleasantries and
    blocked messages never reach a model, so they cost nothing.
    """

    def __init__(self, database: Database) -> None:
        self._db = database

    async def estimate(self, body: CalculatorRequest) -> CalculatorOut:
        refs = {
            (ref.provider_id, ref.model_name)
            for setup in body.setups
            for ref in (setup.models.answer, setup.models.judge)
            if ref is not None
        }
        prices, kinds = await self._load(refs)
        mix = body.outcome_mix
        paying_share = Decimal(str(mix.answered + mix.refused))
        return CalculatorOut(
            setups=[self._setup(s, body, prices, kinds, paying_share) for s in body.setups]
        )

    async def _load(
        self, refs: set[tuple[UUID, str]]
    ) -> tuple[dict[tuple[str, str], ModelPrice], dict[UUID, str]]:
        async with self._db.session() as s:
            providers = {
                p.id: p.kind.value
                for p in await s.scalars(
                    select(Provider).where(Provider.id.in_({r[0] for r in refs}))
                )
            }
            names = {r[1] for r in refs}
            rows = await s.scalars(select(ModelPrice).where(ModelPrice.model_name.in_(names)))
            prices = {(p.provider_kind.value, p.model_name): p for p in rows}
        return prices, providers

    def _call_cost(self, price: ModelPrice, tokens: StageTokens) -> Decimal:
        per_request = (
            Decimal(tokens.input_tokens) * price.input_per_mtok
            + Decimal(tokens.output_tokens) * price.output_per_mtok
            + Decimal(tokens.cache_read_tokens) * price.cache_read_per_mtok
        ) / PER_MILLION
        return per_request * Decimal(str(tokens.model_requests))

    def _setup(
        self,
        setup: CalcSetup,
        body: CalculatorRequest,
        prices: dict[tuple[str, str], ModelPrice],
        kinds: dict[UUID, str],
        paying_share: Decimal,
    ) -> SetupCost:
        stages: list[StageCost] = []
        unpriced: list[str] = []
        for stage in STAGES:
            ref = getattr(setup.models, stage)
            if ref is None:
                continue
            price = prices.get((kinds.get(ref.provider_id, ""), ref.model_name))
            if price is None:
                unpriced.append(ref.model_name)
                stages.append(
                    StageCost(
                        stage=stage,
                        model_name=ref.model_name,
                        cost_per_call_usd=Decimal(0),
                        share=0.0,
                    )
                )
                continue
            cost = self._call_cost(price, getattr(body.stage_tokens, stage))
            stages.append(
                StageCost(stage=stage, model_name=ref.model_name, cost_per_call_usd=cost, share=0.0)
            )
        call_total = sum((s.cost_per_call_usd for s in stages), Decimal(0))
        for s in stages:
            s.share = float(s.cost_per_call_usd / call_total) if call_total else 0.0
        per_message = call_total * paying_share
        per_conversation = per_message * Decimal(str(body.messages_per_conversation))
        per_day = per_conversation * Decimal(str(body.conversations_per_day))
        cap = body.daily_cap_usd
        return SetupCost(
            label=setup.label,
            cost_per_message_usd=per_message,
            cost_per_conversation_usd=per_conversation,
            cost_per_day_usd=per_day,
            cost_per_month_usd=per_day * DAYS_PER_MONTH,
            per_stage=stages,
            conversations_per_day_at_cap=(
                float(cap / per_conversation) if cap is not None and per_conversation else None
            ),
            unpriced=unpriced,
        )

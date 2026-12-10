"""Playground, test sets and cost analysis."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, Query, Request
from scb_core.db.enums import AccessLevel, AdminArea

from ..ports import AdminRecord, CostService, LabService, PlaygroundService
from ..schemas.common import Page, PageParams, page_params
from ..schemas.lab import (
    ActualQuery,
    ActualSpendOut,
    CalculatorOut,
    CalculatorRequest,
    CompareOut,
    PlaygroundCompare,
    PlaygroundRun,
    RunResult,
    TestCaseIn,
    TestCaseOut,
    TestCasePatch,
    TestRunCreate,
    TestRunDetail,
    TestRunOut,
    TestSetCreate,
    TestSetOut,
    TokenAveragesOut,
)
from ..security.audit import AuditRecorder
from .base import RouteGroup

Paging = Annotated[PageParams, Depends(page_params)]


class PlaygroundRoutes(RouteGroup):
    area = AdminArea.PLAYGROUND

    def __init__(
        self, audit: AuditRecorder, playground: PlaygroundService, lab: LabService
    ) -> None:
        super().__init__(audit)
        self._playground = playground
        self._lab = lab
        r = self.router
        r.add_api_route("/playground/run", self.run, methods=["POST"], response_model=RunResult)
        r.add_api_route(
            "/playground/compare", self.compare, methods=["POST"], response_model=CompareOut
        )
        r.add_api_route(
            "/bots/{bot_id}/test-sets",
            self.list_sets,
            methods=["GET"],
            response_model=Page[TestSetOut],
        )
        r.add_api_route(
            "/bots/{bot_id}/test-sets",
            self.create_set,
            methods=["POST"],
            response_model=TestSetOut,
            status_code=201,
        )
        r.add_api_route(
            "/test-sets/{set_id}", self.rename_set, methods=["PATCH"], response_model=TestSetOut
        )
        r.add_api_route("/test-sets/{set_id}", self.delete_set, methods=["DELETE"], status_code=204)
        r.add_api_route(
            "/test-sets/{set_id}/cases",
            self.list_cases,
            methods=["GET"],
            response_model=Page[TestCaseOut],
        )
        r.add_api_route(
            "/test-sets/{set_id}/cases",
            self.create_case,
            methods=["POST"],
            response_model=TestCaseOut,
            status_code=201,
        )
        r.add_api_route(
            "/test-cases/{case_id}", self.update_case, methods=["PATCH"], response_model=TestCaseOut
        )
        r.add_api_route(
            "/test-cases/{case_id}", self.delete_case, methods=["DELETE"], status_code=204
        )
        r.add_api_route(
            "/test-sets/{set_id}/runs",
            self.start_run,
            methods=["POST"],
            response_model=TestRunOut,
            status_code=202,
        )
        r.add_api_route(
            "/test-runs", self.list_runs, methods=["GET"], response_model=Page[TestRunOut]
        )
        r.add_api_route(
            "/test-runs/{run_id}", self.get_run, methods=["GET"], response_model=TestRunDetail
        )
        r.add_api_route(
            "/test-runs/{run_id}/cancel",
            self.cancel_run,
            methods=["POST"],
            response_model=TestRunOut,
        )

    async def run(self, body: PlaygroundRun, request: Request) -> RunResult:
        result = await self._playground.run(body)
        await self._audit.record(request, "playground.run", bot_id=body.bot_id)
        return result

    async def compare(self, body: PlaygroundCompare, request: Request) -> CompareOut:
        result = await self._playground.compare(body)
        await self._audit.record(
            request, "playground.compare", bot_id=body.bot_id, setups=len(body.setups)
        )
        return result

    async def list_sets(self, bot_id: UUID, page: Paging) -> Page[TestSetOut]:
        return await self._lab.list_sets(bot_id, page)

    async def create_set(self, bot_id: UUID, body: TestSetCreate, request: Request) -> TestSetOut:
        out = await self._lab.create_set(bot_id, body.name)
        await self._audit.record(request, "test_set.create", bot_id=bot_id, set_id=out.id)
        return out

    async def rename_set(self, set_id: UUID, body: TestSetCreate, request: Request) -> TestSetOut:
        out = await self._lab.rename_set(set_id, body.name)
        await self._audit.record(request, "test_set.rename", bot_id=out.bot_id, set_id=set_id)
        return out

    async def delete_set(self, set_id: UUID, request: Request) -> None:
        await self._lab.delete_set(set_id)
        await self._audit.record(request, "test_set.delete", set_id=set_id)

    async def list_cases(self, set_id: UUID, page: Paging) -> Page[TestCaseOut]:
        return await self._lab.list_cases(set_id, page)

    async def create_case(self, set_id: UUID, body: TestCaseIn, request: Request) -> TestCaseOut:
        out = await self._lab.create_case(set_id, body)
        await self._audit.record(request, "test_case.create", set_id=set_id, case_id=out.id)
        return out

    async def update_case(
        self, case_id: UUID, body: TestCasePatch, request: Request
    ) -> TestCaseOut:
        out = await self._lab.update_case(case_id, body)
        await self._audit.record(request, "test_case.update", case_id=case_id)
        return out

    async def delete_case(self, case_id: UUID, request: Request) -> None:
        await self._lab.delete_case(case_id)
        await self._audit.record(request, "test_case.delete", case_id=case_id)

    async def start_run(self, set_id: UUID, body: TestRunCreate, request: Request) -> TestRunOut:
        admin: AdminRecord = request.state.admin
        out = await self._lab.start_run(set_id, body, admin.id)
        await self._audit.record(request, "test_run.start", bot_id=out.bot_id, run_id=out.id)
        return out

    async def list_runs(
        self, page: Paging, test_set_id: UUID | None = None, bot_id: UUID | None = None
    ) -> Page[TestRunOut]:
        return await self._lab.list_runs(test_set_id, bot_id, page)

    async def get_run(self, run_id: UUID, include_results: bool = True) -> TestRunDetail:
        return await self._lab.get_run(run_id, include_results)

    async def cancel_run(self, run_id: UUID, request: Request) -> TestRunOut:
        out = await self._lab.cancel_run(run_id)
        await self._audit.record(request, "test_run.cancel", run_id=run_id)
        return out


class CostRoutes(RouteGroup):
    area = AdminArea.COST

    def __init__(self, audit: AuditRecorder, cost: CostService) -> None:
        super().__init__(audit)
        self._cost = cost
        r = self.router
        r.add_api_route(
            "/cost/actual",
            self.actual,
            methods=["GET"],
            response_model=ActualSpendOut,
            response_model_by_alias=True,
        )
        r.add_api_route(
            "/cost/token-averages",
            self.token_averages,
            methods=["GET"],
            response_model=TokenAveragesOut,
        )
        r.add_api_route(
            "/cost/calculator",
            self.calculate,
            methods=["POST"],
            response_model=CalculatorOut,
            level=AccessLevel.VIEW,  # only arithmetic on the posted numbers
        )

    async def actual(
        self,
        group_by: Literal["bot", "day", "stage", "model", "outcome"],
        from_: Annotated[datetime | None, Query(alias="from")] = None,
        to: datetime | None = None,
        bot_id: UUID | None = None,
        include_tests: bool = False,
    ) -> ActualSpendOut:
        query = ActualQuery.model_validate(
            {
                "group_by": group_by,
                "from": from_,
                "to": to,
                "bot_id": bot_id,
                "include_tests": include_tests,
            }
        )
        return await self._cost.actual(query)

    async def token_averages(self, bot_id: UUID | None = None) -> TokenAveragesOut:
        return await self._cost.token_averages(bot_id)

    async def calculate(self, body: CalculatorRequest) -> CalculatorOut:
        return await self._cost.calculate(body)

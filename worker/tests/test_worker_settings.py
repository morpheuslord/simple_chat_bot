"""Worker settings from the environment, and the checks that stop a bad set at startup."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from scb_worker.app import WorkerSettings
from scb_worker.processing import ProcessingLimits
from scb_worker.runner import RunnerSettings


class TestDocumentTimeout:
    """WORKER_DOCUMENT_TIMEOUT_S: the Docling time for one document, inside the job timeout."""

    def test_defaults_fit_inside_the_job(self) -> None:
        settings = WorkerSettings()
        assert settings.worker_document_timeout_s == 1200
        assert settings.worker_document_timeout_per_page_s == 6
        # Room for the 2700 s ceiling plus 900 s for chunking, screening and embedding.
        assert settings.worker_job_timeout_s == 3600
        assert RunnerSettings().job_timeout_s == settings.worker_job_timeout_s
        # The worker's default and the processing default agree.
        assert ProcessingLimits().document_timeout_s == settings.worker_document_timeout_s

    def test_read_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WORKER_DOCUMENT_TIMEOUT_S", "900")
        assert WorkerSettings().worker_document_timeout_s == 900

    def test_raising_both_together_is_allowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WORKER_DOCUMENT_TIMEOUT_S", "2700")
        monkeypatch.setenv("WORKER_JOB_TIMEOUT_S", "3600")
        settings = WorkerSettings()
        assert (settings.worker_document_timeout_s, settings.worker_job_timeout_s) == (2700, 3600)

    def test_exactly_three_quarters_of_the_job_is_allowed(self) -> None:
        settings = WorkerSettings(worker_document_timeout_s=1350, worker_job_timeout_s=1800)
        assert settings.worker_document_timeout_s == 1350

    @pytest.mark.parametrize(("document", "job"), [(1351, 1800), (1800, 1800), (5000, 1800)])
    def test_too_little_room_left_for_the_rest_of_the_job_fails_fast(
        self, document: float, job: float
    ) -> None:
        with pytest.raises(ValidationError) as caught:
            WorkerSettings(worker_document_timeout_s=document, worker_job_timeout_s=job)
        message = str(caught.value)
        assert f"WORKER_DOCUMENT_TIMEOUT_S ({document:g} s)" in message
        assert f"75% of WORKER_JOB_TIMEOUT_S ({job:g} s)" in message
        assert "Lower WORKER_DOCUMENT_TIMEOUT_S or raise WORKER_JOB_TIMEOUT_S" in message

    def test_lowering_only_the_job_timeout_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # An operator shortens the job but forgets the conversion budget it must contain.
        monkeypatch.setenv("WORKER_JOB_TIMEOUT_S", "600")
        with pytest.raises(ValidationError, match="at most 450 s"):
            WorkerSettings()

    @pytest.mark.parametrize("value", ["0", "-1", "-1e9", "inf", "-inf", "nan", "soon", ""])
    def test_nonsense_document_timeouts_are_refused(
        self, monkeypatch: pytest.MonkeyPatch, value: str
    ) -> None:
        monkeypatch.setenv("WORKER_DOCUMENT_TIMEOUT_S", value)
        with pytest.raises(ValidationError):
            WorkerSettings()

    @pytest.mark.parametrize("value", ["0", "-1800", "inf", "nan", "half an hour"])
    def test_nonsense_job_timeouts_are_refused(
        self, monkeypatch: pytest.MonkeyPatch, value: str
    ) -> None:
        monkeypatch.setenv("WORKER_JOB_TIMEOUT_S", value)
        with pytest.raises(ValidationError):
            WorkerSettings()

    def test_a_tiny_but_positive_budget_is_accepted(self) -> None:
        # Pointless, but not invalid: every conversion would stop with the clear message.
        assert WorkerSettings(worker_document_timeout_s=0.001).worker_document_timeout_s == 0.001


class TestPerPageAllowance:
    """WORKER_DOCUMENT_TIMEOUT_PER_PAGE_S grows the conversion budget with the page count,
    and the job timeout always outlasts the biggest budget the worker can hand out."""

    def test_read_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WORKER_DOCUMENT_TIMEOUT_PER_PAGE_S", "2.5")
        settings = WorkerSettings()
        assert settings.worker_document_timeout_per_page_s == 2.5
        assert settings.processing_limits().document_timeout_per_page_s == 2.5

    def test_defaults_agree_with_the_processing_defaults(self) -> None:
        settings, defaults = WorkerSettings(), ProcessingLimits()
        limits = settings.processing_limits()
        assert limits.document_timeout_per_page_s == defaults.document_timeout_per_page_s
        assert limits.max_document_timeout_s == defaults.max_document_timeout_s
        assert limits.document_timeout_s == defaults.document_timeout_s

    def test_zero_turns_the_allowance_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WORKER_DOCUMENT_TIMEOUT_PER_PAGE_S", "0")
        limits = WorkerSettings().processing_limits()
        assert limits.document_timeout_for(300) == limits.document_timeout_s

    @pytest.mark.parametrize("value", ["-1", "-0.5", "inf", "-inf", "nan", "a few", ""])
    def test_nonsense_values_are_refused(self, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
        monkeypatch.setenv("WORKER_DOCUMENT_TIMEOUT_PER_PAGE_S", value)
        with pytest.raises(ValidationError):
            WorkerSettings()

    def test_ceiling_is_three_quarters_of_the_job(self) -> None:
        settings = WorkerSettings(worker_job_timeout_s=2000, worker_document_timeout_s=100)
        assert settings.processing_limits().max_document_timeout_s == 1500

    @pytest.mark.parametrize("pages", [0, 1, 10, 188, 300, 10_000])
    @pytest.mark.parametrize("per_page", [0.0, 6.0, 60.0, 1e300])
    @pytest.mark.parametrize(("document", "job"), [(1200, 1800), (1200, 3600), (0.001, 1)])
    def test_the_job_always_outlasts_the_conversion_budget(
        self, pages: int, per_page: float, document: float, job: float
    ) -> None:
        settings = WorkerSettings(
            worker_document_timeout_s=document,
            worker_job_timeout_s=job,
            worker_document_timeout_per_page_s=per_page,
        )
        budget = settings.processing_limits().document_timeout_for(pages)
        assert budget <= job * WorkerSettings.CONVERSION_SHARE < job
        # The rest of the job keeps at least a quarter, whatever the page count.
        assert job - budget >= job * (1 - WorkerSettings.CONVERSION_SHARE)

    def test_release_1_0_1_values_still_start(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The 1.0.1 compose file pins these; the worker must keep starting with them.
        monkeypatch.setenv("WORKER_DOCUMENT_TIMEOUT_S", "1200")
        monkeypatch.setenv("WORKER_JOB_TIMEOUT_S", "1800")
        limits = WorkerSettings().processing_limits()
        # A 188-page manual now gets the whole ceiling instead of a flat 1200 s.
        assert limits.document_timeout_for(188) == 1350
        assert limits.document_timeout_for(0) == 1200

    def test_the_base_still_has_to_fit_in_the_job(self) -> None:
        # The per-page allowance does not loosen the startup check on the base.
        with pytest.raises(ValidationError, match="must be at most"):
            WorkerSettings(
                worker_document_timeout_s=1351,
                worker_job_timeout_s=1800,
                worker_document_timeout_per_page_s=0,
            )

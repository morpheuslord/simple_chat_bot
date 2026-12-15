"""Worker settings from the environment, and the checks that stop a bad set at startup."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from scb_worker.app import WorkerSettings
from scb_worker.processing import ProcessingLimits


class TestDocumentTimeout:
    """WORKER_DOCUMENT_TIMEOUT_S: the Docling time for one document, inside the job timeout."""

    def test_defaults_fit_inside_the_job(self) -> None:
        settings = WorkerSettings()
        assert settings.worker_document_timeout_s == 1200
        assert settings.worker_job_timeout_s == 1800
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

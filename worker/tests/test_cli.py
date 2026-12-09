from pathlib import Path

import pytest
from typer.testing import CliRunner

from scb_worker.cli import app
from scb_worker.models import ModelDownloader

runner = CliRunner()


def test_run_is_a_placeholder_that_fails_clearly() -> None:
    result = runner.invoke(app, ["run"])
    assert result.exit_code == 2
    assert "not implemented" in result.output


def test_no_arguments_shows_help() -> None:
    result = runner.invoke(app, [])
    assert "download-models" in result.output and "run" in result.output


def test_unknown_command_is_an_error() -> None:
    assert runner.invoke(app, ["explode"]).exit_code != 0


def test_download_models_uses_target_and_prints_runtime_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[Path] = []
    monkeypatch.setattr(ModelDownloader, "download", lambda self: calls.append(self._target))
    result = runner.invoke(app, ["download-models", "--target", str(tmp_path)])
    assert result.exit_code == 0
    assert calls == [tmp_path]
    assert "DOCLING_ARTIFACTS_PATH=" + str(tmp_path / "docling") in result.output
    assert "HF_HUB_OFFLINE=1" in result.output


def test_download_models_reads_env_target(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[Path] = []
    monkeypatch.setattr(ModelDownloader, "download", lambda self: calls.append(self._target))
    monkeypatch.setenv("SCB_MODELS_DIR", str(tmp_path / "m"))
    assert runner.invoke(app, ["download-models"]).exit_code == 0
    assert calls == [tmp_path / "m"]


def test_download_failure_is_not_swallowed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def boom(self: ModelDownloader) -> None:
        raise RuntimeError("network down")

    monkeypatch.setattr(ModelDownloader, "download", boom)
    result = runner.invoke(app, ["download-models", "--target", str(tmp_path)])
    assert result.exit_code != 0

"""`scb-worker` command line."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from scb_worker.models import ModelDownloader

app = typer.Typer(help="Ingestion worker for the source-locked chatbot.", no_args_is_help=True)


@app.command("download-models")
def download_models(
    target: Annotated[
        Path, typer.Option("--target", envvar="SCB_MODELS_DIR", help="Where to put the models.")
    ] = Path("/opt/models"),
) -> None:
    """Fetch Docling, OCR and embedding models so the worker can run offline."""
    downloader = ModelDownloader(target)
    downloader.download()
    typer.echo(f"Docling artifacts: {downloader.docling_dir}")
    typer.echo(f"Hugging Face cache: {downloader.hf_dir}")
    typer.echo(
        f"Run with DOCLING_ARTIFACTS_PATH={downloader.docling_dir} "
        f"HF_HOME={downloader.hf_dir} HF_HUB_OFFLINE=1"
    )


@app.command("run")
def run() -> None:
    """Job consumer and scheduler (not implemented yet)."""
    typer.echo("The job loop is not implemented yet.", err=True)
    raise typer.Exit(code=2)


if __name__ == "__main__":
    app()

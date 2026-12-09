"""`scb-worker` command line. Heavy imports stay inside commands so `healthcheck` is quick."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer

app = typer.Typer(help="Ingestion worker for the source-locked chatbot.", no_args_is_help=True)


@app.command("download-models")
def download_models(
    target: Annotated[
        Path, typer.Option("--target", envvar="SCB_MODELS_DIR", help="Where to put the models.")
    ] = Path("/opt/models"),
) -> None:
    """Fetch Docling, OCR and embedding models so the worker can run offline."""
    from scb_worker.models import ModelDownloader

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
    """Consume ingestion jobs and run the scheduled tasks until stopped."""
    from scb_core.settings import get_settings

    from scb_worker.app import WorkerApplication

    asyncio.run(WorkerApplication(get_settings()).run())


@app.command("healthcheck")
def healthcheck() -> None:
    """Exit 0 when the worker's heartbeat is fresh, 1 otherwise."""
    from scb_core.clock import Clock
    from scb_core.redis_store import RedisStore
    from scb_core.settings import get_settings

    from scb_worker.maintenance import Heartbeat

    async def check() -> bool:
        store = RedisStore(get_settings().redis_url)
        try:
            return await Heartbeat(store, Clock()).is_alive()
        except Exception:
            return False
        finally:
            await store.close()

    if not asyncio.run(check()):
        typer.echo("worker heartbeat missing", err=True)
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()

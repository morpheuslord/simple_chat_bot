"""Fetches the models the worker needs so it can run fully offline afterwards."""

from __future__ import annotations

from pathlib import Path

from docling.utils.model_downloader import download_models
from huggingface_hub import snapshot_download
from scb_core.knowledge.embedding import KnowledgeEmbedder


class ModelDownloader:
    """Downloads Docling (layout, tables, RapidOCR) and the embedding model."""

    def __init__(self, target: Path) -> None:
        self._target = target

    @property
    def docling_dir(self) -> Path:
        return self._target / "docling"

    @property
    def hf_dir(self) -> Path:
        return self._target / "huggingface"

    def download(self) -> None:
        self.docling_dir.mkdir(parents=True, exist_ok=True)
        download_models(
            output_dir=self.docling_dir,
            with_layout=True,
            with_tableformer=True,
            with_rapidocr=True,
            with_code_formula=False,
            with_picture_classifier=False,
            with_form_field_classifier=False,
            progress=False,
        )
        self.hf_dir.mkdir(parents=True, exist_ok=True)
        snapshot_download(
            KnowledgeEmbedder.MODEL_NAME,
            cache_dir=self.hf_dir / "hub",
            allow_patterns=[
                "*.json",
                "*.txt",
                "model.safetensors",
                "1_Pooling/*",
                "modules.json",
            ],
        )

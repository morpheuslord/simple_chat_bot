"""Local embeddings for ingestion and query time, through Pydantic AI's Embedder."""

from __future__ import annotations

from pydantic_ai import Embedder
from pydantic_ai.embeddings.sentence_transformers import SentenceTransformersEmbeddingSettings


class KnowledgeEmbedder:
    """BAAI/bge-small-en-v1.5 (384 dims, normalized) on CPU."""

    MODEL_NAME = "BAAI/bge-small-en-v1.5"
    DIMENSIONS = 384
    # bge only wants this instruction on queries, never on documents.
    QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

    def __init__(self, embedder: Embedder | None = None, batch_size: int = 32) -> None:
        self._embedder = embedder or Embedder(
            f"sentence-transformers:{self.MODEL_NAME}",
            settings=SentenceTransformersEmbeddingSettings(
                sentence_transformers_device="cpu",
                sentence_transformers_normalize_embeddings=True,
                sentence_transformers_batch_size=batch_size,
            ),
        )

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        result = await self._embedder.embed_documents(texts)
        return [list(v) for v in result.embeddings]

    async def embed_query(self, text: str) -> list[float]:
        result = await self._embedder.embed_query(self.QUERY_PREFIX + text)
        return list(result.embeddings[0])

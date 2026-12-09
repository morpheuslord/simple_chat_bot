import math

import pytest
from pydantic_ai import Embedder
from pydantic_ai.embeddings import TestEmbeddingModel

from scb_core.knowledge import ChunkDraft, ConvertedSource, ImageDraft, SourceLocation
from scb_core.knowledge.embedding import KnowledgeEmbedder


class _RecordingModel(TestEmbeddingModel):
    """Fake model that remembers the texts it was asked to embed."""

    last_inputs: list[str] | None = None

    async def embed(self, inputs, *, input_type, settings=None):  # type: ignore[no-untyped-def]
        self.last_inputs = [inputs] if isinstance(inputs, str) else list(inputs)
        return await super().embed(inputs, input_type=input_type, settings=settings)


class TestWithFakeModel:
    async def test_documents_and_query_shapes(self) -> None:
        embedder = KnowledgeEmbedder(Embedder(TestEmbeddingModel()))
        docs = await embedder.embed_documents(["a", "b"])
        assert len(docs) == 2
        assert len(await embedder.embed_query("q")) == len(docs[0])

    async def test_empty_documents_return_empty(self) -> None:
        embedder = KnowledgeEmbedder(Embedder(TestEmbeddingModel()))
        assert await embedder.embed_documents([]) == []

    async def test_query_gets_instruction_prefix_and_documents_do_not(self) -> None:
        model = _RecordingModel()
        embedder = KnowledgeEmbedder(Embedder(model))
        await embedder.embed_query("hello")
        assert model.last_inputs == [KnowledgeEmbedder.QUERY_PREFIX + "hello"]
        await embedder.embed_documents(["hello"])
        assert model.last_inputs == ["hello"]


@pytest.mark.slow
class TestWithRealModel:
    @pytest.fixture(scope="module")
    def embedder(self) -> KnowledgeEmbedder:
        return KnowledgeEmbedder()

    async def test_dimension_and_normalized(self, embedder: KnowledgeEmbedder) -> None:
        [vec] = await embedder.embed_documents(["Our store opens at nine."])
        assert len(vec) == KnowledgeEmbedder.DIMENSIONS == 384
        assert math.isclose(math.sqrt(sum(x * x for x in vec)), 1.0, abs_tol=1e-3)

    async def test_deterministic(self, embedder: KnowledgeEmbedder) -> None:
        a = await embedder.embed_query("opening hours")
        b = await embedder.embed_query("opening hours")
        assert a == b

    async def test_relevant_passage_ranks_first(self, embedder: KnowledgeEmbedder) -> None:
        docs = await embedder.embed_documents(
            ["We open at 9am and close at 5pm on weekdays.", "Our CEO loves hiking in the Alps."]
        )
        q = await embedder.embed_query("When are you open?")
        scores = [sum(x * y for x, y in zip(q, d, strict=True)) for d in docs]
        assert scores[0] > scores[1]

    @pytest.mark.parametrize("text", ["", " ", "日本語のテキスト", "x" * 20000, "\x00​"])
    async def test_odd_inputs_still_give_vectors(
        self, embedder: KnowledgeEmbedder, text: str
    ) -> None:
        [vec] = await embedder.embed_documents([text])
        assert len(vec) == 384
        assert all(math.isfinite(x) for x in vec)


class TestModels:
    def test_chunk_flag_and_defaults(self) -> None:
        chunk = ChunkDraft(ordinal=0, text="hi")
        assert not chunk.flagged
        chunk.screen_reasons.append("secret: x")
        assert chunk.flagged
        assert chunk.location == SourceLocation()

    def test_negative_ordinal_rejected(self) -> None:
        with pytest.raises(ValueError):
            ChunkDraft(ordinal=-1, text="x")

    def test_held_count_and_image_repr_hides_bytes(self) -> None:
        image = ImageDraft(data=b"\x89PNGsecretbytes", mime="image/png", screen_reasons=["r"])
        assert "secretbytes" not in repr(image)
        source = ConvertedSource(chunks=[ChunkDraft(ordinal=0, text="a")], images=[image])
        assert source.held_count == 1

    def test_drafts_do_not_share_mutable_defaults(self) -> None:
        a, b = ChunkDraft(ordinal=0, text="a"), ChunkDraft(ordinal=1, text="b")
        a.headings.append("H")
        assert b.headings == []

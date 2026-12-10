"""Knowledge sources, chunk and image browser, review queue, retrieval preview."""

from __future__ import annotations

from contextlib import AsyncExitStack
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, File, Query, Request, Response, UploadFile
from scb_core.db.enums import AccessLevel, AdminArea

from ..errors import BadRequest
from ..ports import KnowledgeService
from ..schemas.common import ItemState, Page, PageParams, page_params
from ..schemas.knowledge import (
    ChunkOut,
    ImageOut,
    PreviewOut,
    PreviewRequest,
    ReviewDecision,
    ReviewItem,
    ReviewResult,
    SourceList,
    SourceOut,
    StatePatch,
    UrlSourceCreate,
)
from ..security.audit import AuditRecorder
from ..security.uploads import KNOWLEDGE_POLICY, MAX_FILES_PER_REQUEST, UploadValidator
from .base import RouteGroup

Paging = Annotated[PageParams, Depends(page_params)]
State = Annotated[ItemState | None, Query()]


class KnowledgeRoutes(RouteGroup):
    area = AdminArea.KNOWLEDGE

    def __init__(
        self, audit: AuditRecorder, knowledge: KnowledgeService, uploads: UploadValidator
    ) -> None:
        super().__init__(audit)
        self._k = knowledge
        self._uploads = uploads
        r = self.router
        r.add_api_route(
            "/bots/{bot_id}/sources",
            self.list_sources,
            methods=["GET"],
            response_model=Page[SourceOut],
        )
        r.add_api_route(
            "/bots/{bot_id}/sources/files",
            self.add_files,
            methods=["POST"],
            response_model=SourceList,
            status_code=202,
        )
        r.add_api_route(
            "/bots/{bot_id}/sources/urls",
            self.add_url,
            methods=["POST"],
            response_model=SourceOut,
            status_code=202,
        )
        r.add_api_route(
            "/sources/{source_id}", self.get_source, methods=["GET"], response_model=SourceOut
        )
        r.add_api_route(
            "/sources/{source_id}/reingest",
            self.reingest,
            methods=["POST"],
            response_model=SourceOut,
            status_code=202,
        )
        r.add_api_route(
            "/sources/{source_id}", self.delete_source, methods=["DELETE"], status_code=204
        )
        r.add_api_route(
            "/bots/{bot_id}/chunks",
            self.list_chunks,
            methods=["GET"],
            response_model=Page[ChunkOut],
        )
        r.add_api_route(
            "/bots/{bot_id}/images",
            self.list_images,
            methods=["GET"],
            response_model=Page[ImageOut],
        )
        r.add_api_route("/images/{image_id}/file", self.image_file, methods=["GET"])
        r.add_api_route(
            "/bots/{bot_id}/review",
            self.review,
            methods=["GET"],
            response_model=Page[ReviewItem],
        )
        r.add_api_route(
            "/bots/{bot_id}/review/decisions",
            self.decide,
            methods=["POST"],
            response_model=ReviewResult,
        )
        r.add_api_route(
            "/chunks/{chunk_id}", self.patch_chunk, methods=["PATCH"], response_model=ChunkOut
        )
        r.add_api_route(
            "/images/{image_id}", self.patch_image, methods=["PATCH"], response_model=ImageOut
        )
        r.add_api_route(
            "/bots/{bot_id}/retrieval-preview",
            self.preview,
            methods=["POST"],
            response_model=PreviewOut,
            level=AccessLevel.VIEW,  # a search over the knowledge; changes nothing
        )

    async def list_sources(self, bot_id: UUID, page: Paging) -> Page[SourceOut]:
        return await self._k.list_sources(bot_id, page)

    async def add_files(
        self, bot_id: UUID, request: Request, files: Annotated[list[UploadFile], File()]
    ) -> SourceList:
        if not 1 <= len(files) <= MAX_FILES_PER_REQUEST:
            raise BadRequest(f"Send between 1 and {MAX_FILES_PER_REQUEST} files.")
        async with AsyncExitStack() as staged:
            checked = [
                await staged.enter_async_context(self._uploads.stage(f, KNOWLEDGE_POLICY))
                for f in files
            ]
            sources = await self._k.add_files(bot_id, checked)
        await self._audit.record(request, "source.add_files", bot_id=bot_id, count=len(sources))
        return SourceList(items=sources)

    async def add_url(self, bot_id: UUID, body: UrlSourceCreate, request: Request) -> SourceOut:
        source = await self._k.add_url(bot_id, body)
        await self._audit.record(
            request,
            "source.add_url",
            bot_id=bot_id,
            source_id=source.id,
            crawl=body.crawl is not None,
        )
        return source

    async def get_source(self, source_id: UUID) -> SourceOut:
        return await self._k.get_source(source_id)

    async def reingest(self, source_id: UUID, request: Request) -> SourceOut:
        source = await self._k.reingest(source_id)
        await self._audit.record(
            request, "source.reingest", bot_id=source.bot_id, source_id=source_id
        )
        return source

    async def delete_source(self, source_id: UUID, request: Request) -> None:
        source = await self._k.get_source(source_id)
        await self._k.delete_source(source_id)
        await self._audit.record(
            request, "source.delete", bot_id=source.bot_id, source_id=source_id
        )

    async def list_chunks(
        self,
        bot_id: UUID,
        page: Paging,
        state: State = None,
        source_id: UUID | None = None,
        q: Annotated[str | None, Query(max_length=200)] = None,
    ) -> Page[ChunkOut]:
        return await self._k.list_chunks(bot_id, state, source_id, q, page)

    async def list_images(
        self, bot_id: UUID, page: Paging, state: State = None, source_id: UUID | None = None
    ) -> Page[ImageOut]:
        return await self._k.list_images(bot_id, state, source_id, page)

    async def image_file(self, image_id: UUID) -> Response:
        data, mime = await self._k.image_file(image_id)
        return self.image_response(data, mime)

    async def review(
        self, bot_id: UUID, page: Paging, type: Literal["chunk", "image"] | None = None
    ) -> Page[ReviewItem]:
        return await self._k.review_queue(bot_id, type, page)

    async def decide(self, bot_id: UUID, body: ReviewDecision, request: Request) -> ReviewResult:
        result = await self._k.decide(bot_id, body)
        await self._audit.record(
            request, "review.decide", bot_id=bot_id, action=body.action, updated=result.updated
        )
        return result

    async def patch_chunk(self, chunk_id: UUID, body: StatePatch, request: Request) -> ChunkOut:
        chunk = await self._k.set_chunk_state(chunk_id, body.state)
        await self._audit.record(request, "chunk.set_state", chunk_id=chunk_id, state=body.state)
        return chunk

    async def patch_image(self, image_id: UUID, body: StatePatch, request: Request) -> ImageOut:
        image = await self._k.set_image_state(image_id, body.state)
        await self._audit.record(request, "image.set_state", image_id=image_id, state=body.state)
        return image

    async def preview(self, bot_id: UUID, body: PreviewRequest) -> PreviewOut:
        return await self._k.preview(bot_id, body.question, body.top_k)

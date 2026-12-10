"""Bot management on top of the core BotRepository, plus bot media files."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError
from scb_core.bots import BotConfig, BotNotFound, BotRepository, BotView, InvalidOrigin
from scb_core.db import Database
from scb_core.db.enums import MediaKind
from scb_core.db.models import Media, Provider
from scb_core.llm import ModelFactory, ModelUnavailable
from scb_core.pipeline.cache import AnswerCache, CacheStats
from sqlalchemy import select

from ..errors import NotFound, Unavailable, ValidationFailed
from ..schemas.bots import BotCreate, BotOut, EmbedOut, MediaOut
from ..schemas.common import Page, PageParams
from .paging import OffsetPager

logger = logging.getLogger(__name__)


def validation_fields(error: ValidationError, prefix: str) -> list[dict[str, str]]:
    """Field paths and rule text only, never the submitted values."""
    return [
        {"path": ".".join([prefix, *map(str, e["loc"])]), "message": str(e["msg"])}
        for e in error.errors()
    ]


class MediaFiles:
    """Stores uploaded files under MEDIA_DIR with random names."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def path_for(self, *parts: str) -> Path:
        path = self._root.joinpath(*parts).resolve()
        if not path.is_relative_to(self._root):
            raise ValueError("path escapes the media directory")
        return path

    async def write(self, relative: str, data: bytes) -> None:
        path = self.path_for(relative)
        await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(path.write_bytes, data)

    async def adopt(self, staged: Path, relative: str) -> None:
        """Moves a staged upload into place. Staging sits under the same root,
        so this is a rename on one disk, not a copy."""
        path = self.path_for(relative)
        await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(os.replace, staged, path)

    async def read(self, relative: str) -> bytes:
        try:
            return await asyncio.to_thread(self.path_for(relative).read_bytes)
        except (FileNotFoundError, ValueError):
            raise NotFound("The file is missing.") from None

    async def remove_tree(self, relative: str) -> None:
        path = self.path_for(relative)
        await asyncio.to_thread(shutil.rmtree, path, True)


class BotAdminService:
    """Bots for the dashboard: create, change, embed snippet, logo upload."""

    def __init__(
        self,
        repository: BotRepository,
        database: Database,
        files: MediaFiles,
        chat_domain: str,
        factory: ModelFactory,
        cache: AnswerCache | None = None,
    ) -> None:
        self._repo = repository
        self._db = database
        self._files = files
        self._chat_domain = chat_domain
        self._factory = factory
        self._cache = cache

    @staticmethod
    def _out(view: BotView) -> BotOut:
        return BotOut(
            id=view.id,
            public_id=view.public_id,
            name=view.name,
            enabled=view.enabled,
            allowed_origins=view.allowed_origins,
            config=view.config,
        )

    async def list_bots(self, page: PageParams) -> Page[BotOut]:
        views = await self._repo.list()
        start = OffsetPager.start(page)
        window = views[start : start + page.limit + 1]
        return OffsetPager.build([self._out(v) for v in window], page)

    async def get(self, bot_id: UUID) -> BotOut:
        view = await self._repo.get(bot_id)
        if view is None:
            raise NotFound("Bot not found.")
        return self._out(view)

    async def create(self, body: BotCreate) -> BotOut:
        await self._check_providers(body.config)
        try:
            view = await self._repo.create(body.name, body.allowed_origins, body.config)
        except InvalidOrigin as error:
            raise _origin_error(error) from None
        return self._out(view)

    async def update(
        self,
        bot_id: UUID,
        *,
        name: str | None,
        enabled: bool | None,
        allowed_origins: list[str] | None,
        config: dict[str, Any] | None,
    ) -> BotOut:
        changes: dict[str, Any] = {
            key: value
            for key, value in (
                ("name", name),
                ("enabled", enabled),
                ("allowed_origins", allowed_origins),
            )
            if value is not None
        }
        if config:
            current = await self._repo.get(bot_id)
            if current is None:
                raise NotFound("Bot not found.")
            merged = {**current.config.model_dump(mode="python"), **config}
            try:
                new_config = BotConfig.model_validate(merged)
            except ValidationError as error:
                raise ValidationFailed(
                    "The configuration is not valid.", fields=validation_fields(error, "config")
                ) from None
            await self._check_providers(new_config)
            changes["config"] = new_config
        try:
            updated = await self._repo.update(bot_id, **changes)
        except BotNotFound:
            raise NotFound("Bot not found.") from None
        except InvalidOrigin as error:
            raise _origin_error(error) from None
        except ValidationError as error:
            raise ValidationFailed(
                "The request is not valid.", fields=validation_fields(error, "body")
            ) from None
        await self._retire_cached_answers(bot_id)
        return self._out(updated)

    async def cache_stats(self, bot_id: UUID) -> CacheStats:
        return await self._cache_call(bot_id, clear=False)

    async def clear_cache(self, bot_id: UUID) -> CacheStats:
        return await self._cache_call(bot_id, clear=True)

    async def _cache_call(self, bot_id: UUID, *, clear: bool) -> CacheStats:
        view = await self._repo.get(bot_id)
        if view is None:
            raise NotFound("Bot not found.")
        if self._cache is None:
            raise Unavailable("The answer cache is not available.")
        try:
            return await (self._cache.clear(view) if clear else self._cache.stats(view))
        except Exception as exc:
            logger.warning("answer cache unavailable: %s", type(exc).__name__)
            raise Unavailable("The answer cache can't be reached right now.") from None

    async def _retire_cached_answers(self, bot_id: UUID) -> None:
        """A saved bot may answer differently, so its cached answers are retired.
        The save already happened; a Redis problem is only logged."""
        if self._cache is None:
            return
        try:
            await self._cache.generations.bump(bot_id)
        except Exception as exc:
            logger.warning("could not retire cached answers: %s", type(exc).__name__)

    async def _check_providers(self, config: BotConfig) -> None:
        """Every model the bot names must be a provider that exists, and must be able
        to answer with thinking off (answers are single pass)."""
        if config.models is None:
            return
        refs = {
            stage: ref
            for stage, ref in (
                ("answer", config.models.answer),
                ("judge", config.models.judge),
                ("fallback", config.models.fallback),
            )
            if ref is not None
        }
        wanted = {ref.provider_id for ref in refs.values()}
        async with self._db.session() as s:
            found = set(await s.scalars(select(Provider.id).where(Provider.id.in_(wanted))))
        if wanted - found:
            raise ValidationFailed(
                "A model refers to a provider that does not exist.",
                fields=[{"path": "config.models", "message": "unknown provider"}],
            )
        thinking = []
        for stage, ref in refs.items():
            try:
                choice = await self._factory.describe(ref)
            except ModelUnavailable:
                continue  # a disabled provider is allowed; the bot answers "unavailable"
            if not choice.single_pass_capable:
                thinking.append(stage)
        if thinking:
            raise ValidationFailed(
                "This model can't turn thinking off, so it can't answer in single-pass mode.",
                fields=[
                    {"path": f"config.models.{stage}", "message": "not single-pass capable"}
                    for stage in thinking
                ],
            )

    async def embed(self, bot_id: UUID) -> EmbedOut:
        bot = await self.get(bot_id)
        host = f"https://{self._chat_domain}"
        url = f"{host}/embed/{bot.public_id}"
        return EmbedOut(
            public_id=bot.public_id,
            loader_snippet=(
                f'<script src="{host}/loader.js" data-bot="{bot.public_id}" async></script>'
            ),
            iframe_snippet=(
                f'<iframe src="{url}" title="Chat" width="400" height="600" '
                'style="border:0" loading="lazy"></iframe>'
            ),
            embed_url=url,
        )

    async def save_media(self, bot_id: UUID, kind: str, mime: str, data: bytes) -> MediaOut:
        await self.get(bot_id)
        media_id = uuid4()
        extension = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[mime]
        relative = f"bots/{bot_id}/{media_id}.{extension}"
        await self._files.write(relative, data)
        async with self._db.session() as s:
            s.add(
                Media(
                    id=media_id,
                    bot_id=bot_id,
                    kind=MediaKind(kind),
                    path=relative,
                    mime=mime,
                    bytes=len(data),
                    sha256=hashlib.sha256(data).hexdigest(),
                )
            )
            await s.commit()
        return MediaOut(media_id=media_id, url=f"/api/v1/media/{media_id}")

    async def read_media(self, media_id: UUID) -> tuple[bytes, str]:
        async with self._db.session() as s:
            row = await s.get(Media, media_id)
        if row is None:
            raise NotFound("Media not found.")
        return await self._files.read(row.path), row.mime


def _origin_error(error: InvalidOrigin) -> ValidationFailed:
    return ValidationFailed(
        str(error), fields=[{"path": "body.allowed_origins", "message": str(error)}]
    )

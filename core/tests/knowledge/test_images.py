"""KnowledgeImageStore against real Postgres: only approved images of the bot."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from scb_core.bots import BotView
from scb_core.db import Database
from scb_core.db.enums import ItemState, MediaKind, SourceKind
from scb_core.db.models import KnowledgeImage, KnowledgeSource, Media
from scb_core.knowledge.images import KnowledgeImageStore, StoredImage
from scb_core.testing import BotFactory


@pytest.fixture
def store(database: Database, tmp_path: Path) -> KnowledgeImageStore:
    return KnowledgeImageStore(database, tmp_path)


@pytest.fixture
async def bot(bot_factory: BotFactory) -> BotView:
    return await bot_factory()


async def _image(
    database: Database,
    bot_id: UUID,
    state: ItemState = ItemState.APPROVED,
    path: str | None = None,
    mime: str = "image/png",
    kind: MediaKind = MediaKind.KNOWLEDGE_IMAGE,
) -> UUID:
    async with database.session() as session:
        source = KnowledgeSource(bot_id=bot_id, kind=SourceKind.FILE, origin="upload")
        media = Media(
            bot_id=bot_id,
            kind=kind,
            path=path or f"knowledge/{uuid4()}.png",
            mime=mime,
            bytes=1234,
            sha256="a" * 64,
        )
        session.add_all([source, media])
        await session.flush()
        image = KnowledgeImage(
            bot_id=bot_id, source_id=source.id, media_id=media.id, caption="Diagram", state=state
        )
        session.add(image)
        await session.commit()
        return image.id


async def test_find_returns_the_stored_file(
    store: KnowledgeImageStore, database: Database, bot: BotView
) -> None:
    image_id = await _image(database, bot.id, path="knowledge/a.png")
    assert await store.find(bot, image_id) == StoredImage(path="knowledge/a.png", mime="image/png")
    image = await store.get(bot.id, image_id)
    assert image is not None and image.caption == "Diagram"


async def test_only_approved_knowledge_images_of_the_bot(
    store: KnowledgeImageStore, database: Database, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    other = await bot_factory()
    approved = await _image(database, bot.id)
    held = await _image(database, bot.id, state=ItemState.HELD)
    excluded = await _image(database, bot.id, state=ItemState.EXCLUDED)
    foreign = await _image(database, other.id)
    logo = await _image(database, bot.id, kind=MediaKind.LOGO)
    asked = [held, approved, excluded, foreign, logo, uuid4(), approved]
    assert [i.id for i in await store.approved(bot.id, asked)] == [approved]
    for image_id in (held, excluded, foreign, logo):
        assert await store.find(bot, image_id) is None
    assert await store.find(other, approved) is None


async def test_order_follows_the_request(
    store: KnowledgeImageStore, database: Database, bot: BotView
) -> None:
    first, second = await _image(database, bot.id), await _image(database, bot.id)
    assert [i.id for i in await store.approved(bot.id, [second, first])] == [second, first]


async def test_unapproving_hides_the_image(
    store: KnowledgeImageStore, database: Database, bot: BotView
) -> None:
    image_id = await _image(database, bot.id)
    async with database.session() as session:
        image = await session.get(KnowledgeImage, image_id)
        assert image is not None
        image.state = ItemState.EXCLUDED
        await session.commit()
    assert await store.find(bot, image_id) is None


@pytest.mark.parametrize("path", ["../../etc/passwd", "/etc/passwd", "a/../../../x.png"])
async def test_paths_outside_the_media_dir_are_refused(
    store: KnowledgeImageStore, database: Database, bot: BotView, path: str
) -> None:
    image_id = await _image(database, bot.id, path=path)
    assert await store.find(bot, image_id) is None


@pytest.mark.parametrize("mime", ["text/html", "application/javascript", ""])
async def test_non_image_mime_is_refused(
    store: KnowledgeImageStore, database: Database, bot: BotView, mime: str
) -> None:
    image_id = await _image(database, bot.id, mime=mime)
    assert await store.find(bot, image_id) is None


async def test_no_ids_and_unknown_ids(store: KnowledgeImageStore, bot: BotView) -> None:
    assert await store.approved(bot.id, []) == []
    assert await store.find(bot, uuid4()) is None

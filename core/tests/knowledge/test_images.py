"""KnowledgeImageStore: approved lookups and session-bound signed URLs."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import pytest
from scb_core.clock import FrozenClock
from scb_core.crypto import (
    KeyDerivation,
    SecretBox,
    SignedTokenCodec,
    SigningKeyRing,
    TokenAudience,
)
from scb_core.db import Database
from scb_core.db.enums import ItemState, MediaKind, SourceKind
from scb_core.db.models import KnowledgeImage, KnowledgeSource, Media
from scb_core.knowledge.images import KnowledgeImageStore, MediaClaims
from scb_core.settings import AppSettings
from scb_core.testing import BotFactory


@pytest.fixture
def codec(database: Database, settings: AppSettings, clock: FrozenClock) -> SignedTokenCodec:
    box = SecretBox.from_key_derivation(KeyDerivation.from_settings(settings))
    return SignedTokenCodec(SigningKeyRing(database, box, clock), clock)


@pytest.fixture
def store(database: Database, codec: SignedTokenCodec, tmp_path: Path) -> KnowledgeImageStore:
    return KnowledgeImageStore(database, codec, tmp_path)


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


def _inside(path: Path, root: Path) -> bool:
    return path.is_relative_to(root.resolve())


def _sig(url: str) -> str:
    return parse_qs(urlsplit(url).query)["sig"][0]


async def test_links_are_relative_signed_and_resolve(
    store: KnowledgeImageStore, database: Database, bot_factory: BotFactory, tmp_path: Path
) -> None:
    bot = await bot_factory()
    image_id = await _image(database, bot.id)
    links = await store.links(bot.id, "sess-1", [image_id])
    assert len(links) == 1
    link = links[0]
    assert link.url.startswith(f"/v1/media/{image_id}?sig=v1.")
    assert link.caption == "Diagram"
    verified = await store.resolve(image_id, _sig(link.url))
    assert verified is not None
    assert verified.session_id == "sess-1"
    assert verified.image.mime == "image/png"
    assert _inside(verified.image.path, tmp_path)


async def test_only_approved_images_of_the_bot_get_links(
    store: KnowledgeImageStore, database: Database, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    other = await bot_factory()
    approved = await _image(database, bot.id)
    held = await _image(database, bot.id, state=ItemState.HELD)
    excluded = await _image(database, bot.id, state=ItemState.EXCLUDED)
    foreign = await _image(database, other.id)
    logo = await _image(database, bot.id, kind=MediaKind.LOGO)
    links = await store.links(
        bot.id, "s", [held, approved, excluded, foreign, logo, uuid4(), approved]
    )
    assert [link.id for link in links] == [approved]
    assert await store.get(bot.id, held) is None
    assert await store.get(other.id, approved) is None


async def test_signature_for_one_image_does_not_open_another(
    store: KnowledgeImageStore, database: Database, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    first = await _image(database, bot.id)
    second = await _image(database, bot.id)
    link = (await store.links(bot.id, "s", [first]))[0]
    assert await store.resolve(second, _sig(link.url)) is None


async def test_signature_expires(
    store: KnowledgeImageStore, database: Database, bot_factory: BotFactory, clock: FrozenClock
) -> None:
    bot = await bot_factory()
    image_id = await _image(database, bot.id)
    link = (await store.links(bot.id, "s", [image_id], ttl=timedelta(minutes=5)))[0]
    clock.advance(timedelta(minutes=6))
    assert await store.resolve(image_id, _sig(link.url)) is None


async def test_image_unapproved_after_signing_no_longer_resolves(
    store: KnowledgeImageStore, database: Database, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    image_id = await _image(database, bot.id)
    link = (await store.links(bot.id, "s", [image_id]))[0]
    async with database.session() as session:
        image = await session.get(KnowledgeImage, image_id)
        assert image is not None
        image.state = ItemState.EXCLUDED
        await session.commit()
    assert await store.resolve(image_id, _sig(link.url)) is None


@pytest.mark.parametrize(
    "sig",
    ["", "garbage", "v1.x.y.z", "a" * 5000, "v1..AAAA.BBBB", "‮​"],
)
async def test_forged_signatures_fail(
    store: KnowledgeImageStore, database: Database, bot_factory: BotFactory, sig: str
) -> None:
    bot = await bot_factory()
    image_id = await _image(database, bot.id)
    assert await store.resolve(image_id, sig) is None


async def test_other_audience_tokens_fail(
    store: KnowledgeImageStore, codec: SignedTokenCodec, database: Database, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    image_id = await _image(database, bot.id)
    claims = MediaClaims(img=image_id, bot=bot.id, sid="s")
    session_token = await codec.issue(TokenAudience.SESSION, claims, timedelta(minutes=5))
    assert await store.resolve(image_id, session_token) is None


async def test_tampered_signature_fails(
    store: KnowledgeImageStore, database: Database, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    image_id = await _image(database, bot.id)
    sig = _sig((await store.links(bot.id, "s", [image_id]))[0].url)
    tampered = sig[:-2] + ("A" if sig[-2] != "A" else "B") + sig[-1]
    assert await store.resolve(image_id, tampered) is None


@pytest.mark.parametrize("path", ["../../etc/passwd", "/etc/passwd", "a/../../../x.png"])
async def test_paths_outside_the_media_dir_are_refused(
    store: KnowledgeImageStore, database: Database, bot_factory: BotFactory, path: str
) -> None:
    bot = await bot_factory()
    image_id = await _image(database, bot.id, path=path)
    assert await store.get(bot.id, image_id) is None
    assert await store.links(bot.id, "s", [image_id]) == []


async def test_non_image_mime_is_refused(
    store: KnowledgeImageStore, database: Database, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    image_id = await _image(database, bot.id, mime="text/html")
    assert await store.get(bot.id, image_id) is None


async def test_no_ids_means_no_links(store: KnowledgeImageStore, bot_factory: BotFactory) -> None:
    bot = await bot_factory()
    assert await store.links(bot.id, "s", []) == []

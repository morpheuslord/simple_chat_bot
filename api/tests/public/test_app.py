from __future__ import annotations

import hashlib
import secrets
import uuid
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastapi.routing import APIRoute
from scb_api.public.app import PublicAppFactory
from scb_api.public.responder import ChatReply, ReplyLabel
from scb_api.security.challenges import ChallengeService
from scb_api.security.tokens import MediaClaims
from scb_core.bots import BotConfig, BotView
from scb_core.crypto import TokenAudience
from scb_core.db.enums import MediaKind
from scb_core.db.models import Media
from scb_core.knowledge.images import StoredImage
from scb_core.settings import AppSettings
from starlette.routing import BaseRoute

if TYPE_CHECKING:
    from scb_core.testing import BotFactory

    from tests.public.conftest import Harness

CONTRACT_ROUTES = {
    ("/loader.js", "GET"),
    ("/embed/{public_id}", "GET"),
    ("/static/widget/{name}", "GET"),
    ("/media/{public_id}/logo", "GET"),
    ("/media/{public_id}/bubble-icon", "GET"),
    ("/v1/media/{image_id}", "GET"),
    ("/v1/session/challenge", "POST"),
    ("/v1/session/verify", "POST"),
    ("/v1/chat", "POST"),
    ("/healthz", "GET"),
    ("/robots.txt", "GET"),
}


def api_routes(routes: Sequence[BaseRoute]) -> list[APIRoute]:
    """Every endpoint, looking inside included routers."""
    flat: list[APIRoute] = []
    for route in routes:
        included = getattr(route, "original_router", None)
        if included is not None:
            flat.extend(api_routes(included.routes))
        else:
            assert isinstance(route, APIRoute), f"unexpected route {route!r}"
            flat.append(route)
    return flat


class TestSurface:
    def test_route_inventory_is_exactly_the_contract(self, harness: Harness) -> None:
        found = set()
        for route in api_routes(harness.app.routes):
            for method in (route.methods or set()) - {"HEAD"}:
                found.add((route.path, method))
        assert found == CONTRACT_ROUTES

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", "/"),
            ("GET", "/docs"),
            ("GET", "/redoc"),
            ("GET", "/openapi.json"),
            ("GET", "/docs/oauth2-redirect"),
            ("GET", "/admin"),
            ("GET", "/api/bots"),
            ("GET", "/v1/chat"),
            ("GET", "/v1/session/challenge"),
            ("POST", "/loader.js"),
            ("PUT", "/v1/chat"),
            ("DELETE", "/v1/chat"),
            ("OPTIONS", "/v1/chat"),
            ("GET", "/static/"),
            ("GET", "/static/widget/"),
            ("GET", "/.env"),
            ("GET", "/%2e%2e/%2e%2e/etc/passwd"),
        ],
    )
    async def test_everything_else_is_an_empty_404(
        self, harness: Harness, method: str, path: str
    ) -> None:
        response = await harness.client.request(
            method,
            path,
            headers=harness.api_headers(**{"access-control-request-method": "POST"}),
        )
        assert (response.status_code, response.content) == (404, b"")
        assert not any(h.startswith("access-control-") for h in response.headers)

    async def test_security_headers_on_every_response(self, harness: Harness) -> None:
        for response in (
            await harness.client.get("/nothing"),
            await harness.client.get("/loader.js"),
            await harness.embed(),
            await harness.challenge("bad"),
        ):
            headers = response.headers
            assert headers["strict-transport-security"].startswith("max-age=")
            assert headers["x-content-type-options"] == "nosniff"
            assert headers["referrer-policy"] == "strict-origin-when-cross-origin"
            assert "content-security-policy" in headers
            assert len(headers["x-request-id"]) >= 16
            assert "server" not in headers
            assert not any(h.startswith("access-control-") for h in headers)

    async def test_request_ids_are_fresh_and_never_echoed(self, harness: Harness) -> None:
        a = await harness.client.get("/nothing", headers={"x-request-id": "attacker-chosen"})
        b = await harness.client.get("/nothing")
        assert a.headers["x-request-id"] != "attacker-chosen"
        assert a.headers["x-request-id"] != b.headers["x-request-id"]

    async def test_error_envelope_shape(self, harness: Harness) -> None:
        response = await harness.challenge("bad")
        assert set(response.json()) == {"error", "request_id"}
        assert response.json()["request_id"] == response.headers["x-request-id"]
        assert response.headers["content-type"] == "application/json"

    async def test_unexpected_crash_is_a_generic_unavailable(
        self, harness: Harness, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("secret internals")

        monkeypatch.setattr(ChallengeService, "issue", boom)
        ticket = await harness.ticket()
        transport = httpx.ASGITransport(app=harness.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url=harness.chat_origin) as client:
            response = await client.post(
                "/v1/session/challenge",
                content=f'{{"ticket":"{ticket}"}}'.encode(),
                headers=harness.api_headers(**{"content-type": "application/json"}),
            )
        assert response.status_code == 503
        assert response.json()["error"] == "unavailable"
        assert "secret" not in response.text


class TestStatic:
    async def test_loader_is_cross_origin_loadable(self, harness: Harness) -> None:
        response = await harness.client.get("/loader.js")
        assert response.status_code == 200
        assert response.text == "console.log('loader')"
        assert response.headers["content-type"].startswith("text/javascript")
        assert response.headers["cross-origin-resource-policy"] == "cross-origin"
        assert response.headers["cache-control"] == "public, max-age=300"

    async def test_widget_files_are_long_cached(self, harness: Harness) -> None:
        js = await harness.client.get("/static/widget/widget.js")
        css = await harness.client.get("/static/widget/widget.css")
        assert js.status_code == css.status_code == 200
        assert "immutable" in js.headers["cache-control"]
        assert css.headers["content-type"].startswith("text/css")
        assert js.headers["cross-origin-resource-policy"] == "same-origin"

    async def test_lazy_widget_chunks_are_served_from_the_same_folder(
        self, harness: Harness
    ) -> None:
        chunk = await harness.client.get("/static/widget/chunk-AbC_12-x.js")
        assert chunk.status_code == 200
        assert chunk.text == "export const m = 1;"
        assert chunk.headers["content-type"].startswith("text/javascript")
        assert "immutable" in chunk.headers["cache-control"]

    @pytest.mark.parametrize(
        "path",
        [
            "/static/widget/missing.js",
            "/static/widget/..%2f..%2fsecret.txt",
            "/static/widget/%2e%2e%2fsecret.txt",
            "/static/widget/secret.txt",
            "/static/widget/widget.js%00.css",
            "/static/widget/.htaccess",
            "/static/loader.js",
            "/static/widget/widget.JS",
            "/static/widget/chunks/chunk-AbC_12-x.js",
            "/static/widget/chunk-AbC_12-x.mjs",
        ],
    )
    async def test_nothing_else_is_served(self, harness: Harness, path: str) -> None:
        response = await harness.client.get(path)
        assert (response.status_code, response.content) == (404, b"")

    async def test_symlink_out_of_static_is_refused(self, harness: Harness) -> None:
        (harness.static_dir / "widget" / "leak.js").symlink_to(
            harness.static_dir.parent / "secret.txt"
        )
        response = await harness.client.get("/static/widget/leak.js")
        assert response.status_code == 404

    async def test_missing_loader_is_404(self, harness: Harness) -> None:
        (harness.static_dir / "loader.js").unlink()
        assert (await harness.client.get("/loader.js")).status_code == 404


class TestHealth:
    async def test_healthy_locally(self, harness: Harness) -> None:
        response = await harness.client.get("/healthz")
        assert (response.status_code, response.json()) == (200, {"status": "ok"})

    @pytest.mark.parametrize("ip", ["203.0.113.1", "", "garbage"])
    async def test_hidden_from_the_internet(self, harness: Harness, ip: str) -> None:
        response = await harness.client.get("/healthz", headers={"cf-connecting-ip": ip})
        assert (response.status_code, response.content) == (404, b"")

    async def test_unhealthy_when_redis_is_down(self, settings: AppSettings) -> None:
        broken = settings.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"})
        factory = PublicAppFactory(broken)
        transport = httpx.ASGITransport(app=factory.create())
        async with httpx.AsyncClient(transport=transport, base_url="http://local") as client:
            response = await client.get("/healthz")
        await factory.store.close()
        await factory.database.dispose()
        assert response.status_code == 503


class TestLifespan:
    async def test_startup_rebuilds_mirrors_and_shutdown_closes(
        self, harness: Harness, settings: AppSettings
    ) -> None:
        await harness.factory.bans.impose_manual("192.0.2.0/24", "range")
        await harness.exempt("198.51.100.0/24")
        await harness.store.client.flushdb()
        factory = PublicAppFactory(settings)
        app = factory.create()
        async with app.router.lifespan_context(app):
            assert await harness.store.client.hlen("scb:bans") == 1
            assert await harness.store.client.smembers("scb:exempt") == {"198.51.100.0/24"}


class ImageStub:
    def __init__(self) -> None:
        self.images: dict[uuid.UUID, StoredImage] = {}

    async def find(self, bot: BotView, image_id: uuid.UUID) -> StoredImage | None:
        return self.images.get(image_id)

    async def approved(self, bot_id: uuid.UUID, image_ids: Sequence[uuid.UUID]) -> list[Any]:
        return []


class TestMedia:
    @staticmethod
    def write_media(settings: AppSettings, content: bytes, suffix: str = ".png") -> str:
        settings.media_dir.mkdir(parents=True, exist_ok=True)
        name = f"{secrets.token_hex(8)}{suffix}"
        (settings.media_dir / name).write_bytes(content)
        return name

    async def add_logo(
        self,
        harness: Harness,
        path: str,
        mime: str = "image/png",
        bot_id: uuid.UUID | None = None,
        field: str = "logo_media_id",
        kind: MediaKind = MediaKind.LOGO,
    ) -> uuid.UUID:
        """A look image row, set as the bot's logo (or bubble icon with `field`)."""
        async with harness.database.session() as session:
            media = Media(
                bot_id=bot_id or harness.bot.id,
                kind=kind,
                path=path,
                mime=mime,
                bytes=1,
                sha256=hashlib.sha256(path.encode()).hexdigest(),
            )
            session.add(media)
            await session.commit()
        media_id = media.id

        def change(config: BotConfig) -> None:
            setattr(config.look, field, media_id)

        await harness.configure(change)
        return media_id

    async def test_logo_is_served(self, harness: Harness) -> None:
        name = self.write_media(harness.settings, b"\x89PNG fake")
        await self.add_logo(harness, name)
        response = await harness.client.get(f"/media/{harness.bot.public_id}/logo")
        assert response.status_code == 200
        assert response.content == b"\x89PNG fake"
        assert response.headers["content-type"] == "image/png"
        assert "sandbox" in response.headers["content-security-policy"]

    async def test_bubble_icon_is_served_and_named_in_the_embed_config(
        self, harness: Harness
    ) -> None:
        name = self.write_media(harness.settings, b"\x89PNG icon")
        await self.add_logo(harness, name, field="bubble_icon_media_id", kind=MediaKind.BUBBLE_ICON)
        response = await harness.client.get(f"/media/{harness.bot.public_id}/bubble-icon")
        assert (response.status_code, response.content) == (200, b"\x89PNG icon")
        assert "sandbox" in response.headers["content-security-policy"]
        look = harness.config_of(await harness.embed())["look"]
        assert look["bubble_icon_url"] == f"/media/{harness.bot.public_id}/bubble-icon"
        # The logo slot is still empty, so the logo route has nothing to serve.
        assert look["logo_url"] is None
        assert (await harness.client.get(f"/media/{harness.bot.public_id}/logo")).status_code == 404

    async def test_bubble_icon_edge_cases(self, harness: Harness, bot_factory: BotFactory) -> None:
        public_id = harness.bot.public_id
        assert (await harness.client.get(f"/media/{public_id}/bubble-icon")).status_code == 404
        other = await bot_factory()
        foreign = self.write_media(harness.settings, b"other")
        await self.add_logo(harness, foreign, bot_id=other.id, field="bubble_icon_media_id")
        assert (await harness.client.get(f"/media/{public_id}/bubble-icon")).status_code == 404
        unsafe = self.write_media(harness.settings, b"<script>")
        await self.add_logo(harness, unsafe, mime="text/html", field="bubble_icon_media_id")
        assert (await harness.client.get(f"/media/{public_id}/bubble-icon")).status_code == 404
        await self.add_logo(harness, "../../etc/passwd", field="bubble_icon_media_id")
        assert (await harness.client.get(f"/media/{public_id}/bubble-icon")).status_code == 404
        good = self.write_media(harness.settings, b"ok")
        await self.add_logo(harness, good, field="bubble_icon_media_id")
        await harness.update_bot(enabled=False)
        assert (await harness.client.get(f"/media/{public_id}/bubble-icon")).status_code == 404
        assert (await harness.client.get("/media/%3Cx%3E/bubble-icon")).status_code == 404

    async def test_no_logo_or_disabled_bot(self, harness: Harness) -> None:
        assert (await harness.client.get(f"/media/{harness.bot.public_id}/logo")).status_code == 404
        name = self.write_media(harness.settings, b"img")
        await self.add_logo(harness, name)
        await harness.update_bot(enabled=False)
        assert (await harness.client.get(f"/media/{harness.bot.public_id}/logo")).status_code == 404
        assert (await harness.client.get("/media/b_nobody/logo")).status_code == 404
        assert (await harness.client.get("/media/%3Cx%3E/logo")).status_code == 404

    @pytest.mark.parametrize(
        ("path", "mime"),
        [
            ("../../../../etc/passwd", "image/png"),
            ("/etc/passwd", "image/png"),
            ("missing.png", "image/png"),
            ("GOOD", "text/html"),
            ("GOOD", "application/javascript"),
        ],
    )
    async def test_unsafe_logo_records_are_refused(
        self, harness: Harness, path: str, mime: str
    ) -> None:
        if path == "GOOD":
            path = self.write_media(harness.settings, b"<script>")
        await self.add_logo(harness, path, mime)
        response = await harness.client.get(f"/media/{harness.bot.public_id}/logo")
        assert (response.status_code, response.content) == (404, b"")

    async def test_logo_of_another_bot_is_refused(self, harness: Harness, bot_factory) -> None:  # type: ignore[no-untyped-def]
        other = await bot_factory()
        name = self.write_media(harness.settings, b"img")
        await self.add_logo(harness, name, bot_id=other.id)
        assert (await harness.client.get(f"/media/{harness.bot.public_id}/logo")).status_code == 404

    async def signed_image(self, harness: Harness) -> tuple[uuid.UUID, str]:
        # An approved image row whose file is missing on disk.
        image_id = await harness.knowledge_image(content=None)
        harness.responder.queue.append(
            ChatReply(text="see", label=ReplyLabel.ANSWERED, image_ids=[image_id])
        )
        key = await harness.session_key()
        url = (await harness.chat(key, 1)).json()["images"][0]["url"]
        return image_id, str(url)

    async def test_signed_image_without_image_source_is_404_unscored(
        self, harness: Harness
    ) -> None:
        _, url = await self.signed_image(harness)
        response = await harness.client.get(url, headers=harness.headers())
        assert (response.status_code, response.content) == (404, b"")
        assert await harness.score() == 0

    async def test_signed_image_is_served_by_the_image_source(
        self, harness: Harness, settings: AppSettings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stub = ImageStub()
        controller = next(
            r.endpoint.__self__  # type: ignore[attr-defined]
            for r in api_routes(harness.app.routes)
            if r.path == "/v1/media/{image_id}"
        )
        monkeypatch.setattr(controller, "_images", stub)
        image_id, url = await self.signed_image(harness)
        stub.images[image_id] = StoredImage(
            path=self.write_media(settings, b"GIF89a", ".gif"), mime="image/gif"
        )
        response = await harness.client.get(url, headers=harness.headers())
        assert (response.status_code, response.content) == (200, b"GIF89a")

    @pytest.mark.parametrize("sig", ["", "garbage", "v1.k1.e30.AAAA", "x" * 3000, "v1.%00.a.b"])
    async def test_forged_signature_is_tampering(self, harness: Harness, sig: str) -> None:
        response = await harness.client.get(
            f"/v1/media/{uuid.uuid4()}?sig={sig}", headers=harness.headers()
        )
        assert (response.status_code, response.content) == (404, b"")
        assert await harness.score() == 10

    async def test_signature_for_another_image_is_tampering(self, harness: Harness) -> None:
        _, url = await self.signed_image(harness)
        sig = url.split("sig=")[1]
        response = await harness.client.get(
            f"/v1/media/{uuid.uuid4()}?sig={sig}", headers=harness.headers()
        )
        assert response.status_code == 404
        assert await harness.score() == 10

    async def test_session_key_as_media_signature_is_tampering(self, harness: Harness) -> None:
        key = await harness.session_key()
        response = await harness.client.get(
            f"/v1/media/{uuid.uuid4()}?sig={key}", headers=harness.headers()
        )
        assert response.status_code == 404
        assert await harness.score() == 10

    async def test_expired_signature_is_not_scored(self, harness: Harness) -> None:
        _, url = await self.signed_image(harness)
        harness.clock.advance(timedelta(hours=1))
        response = await harness.client.get(url, headers=harness.headers())
        assert response.status_code == 404
        assert await harness.score() == 0

    async def test_image_dies_with_the_session(self, harness: Harness) -> None:
        image_id, url = await self.signed_image(harness)
        claims = await harness.codec().verify(
            url.split("sig=")[1], TokenAudience.MEDIA, MediaClaims
        )
        await harness.store.client.delete(f"scb:session:{claims.sid}")
        response = await harness.client.get(url, headers=harness.headers())
        assert response.status_code == 404
        assert await harness.score() == 0
        assert claims.image_id == image_id

    async def test_media_needs_the_cloudflare_ip(self, harness: Harness) -> None:
        _, url = await self.signed_image(harness)
        assert (await harness.client.get(url)).status_code == 404


def test_static_dir_points_into_the_package() -> None:
    package = Path(str(__import__("scb_api").__file__)).parent
    assert package / "static" == PublicAppFactory.STATIC_DIR

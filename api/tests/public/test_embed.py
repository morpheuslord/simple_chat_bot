from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
from scb_api.security.tokens import EmbedTicketClaims
from scb_core.bots import BotConfig
from scb_core.crypto import TokenAudience
from scb_core.settings import AppSettings, Environment

if TYPE_CHECKING:
    from tests.public.conftest import Harness

UNAVAILABLE = "Chat is unavailable right now."


async def test_embed_page_carries_config_and_csp(harness: Harness) -> None:
    response = await harness.embed()
    assert response.status_code == 200
    csp = response.headers["content-security-policy"]
    assert "frame-ancestors https://www.example.com" in csp
    assert "script-src 'self' https://challenges.cloudflare.com" in csp
    assert "frame-src https://challenges.cloudflare.com" in csp
    assert "connect-src 'self'" in csp
    assert "img-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert "x-frame-options" not in response.headers
    assert "access-control-allow-origin" not in response.headers
    assert response.headers["cache-control"] == "no-store"
    assert '<div id="scb-root"></div>' in response.text
    assert '<script type="module" src="/static/widget/widget.js?v=' in response.text
    assert "/static/widget/widget.css?v=" in response.text
    config = harness.config_of(response)
    assert set(config) == {
        "bot_id",
        "ticket",
        "allowed_origins",
        "turnstile_site_key",
        "look",
        "messages",
        "max_message_chars",
        "diagrams",
    }
    assert config["diagrams"] is True
    assert config["bot_id"] == harness.bot.public_id
    assert config["allowed_origins"] == ["https://www.example.com"]
    assert config["turnstile_site_key"] == harness.settings.turnstile_site_key
    assert config["max_message_chars"] == 500
    assert config["look"] == {
        "title": "Chat with us",
        "logo_media_id": None,
        "logo_url": None,
        "bubble_icon_url": None,
        "bubble_position": "right",
        "colors": {"accent": "#3341D6", "background": "#FFFFFF", "text": "#111827"},
        "placeholder": "Type your question...",
        "theme": "auto",
        "typography": {"font": "system", "size": 15},
        "shape": {
            "panel_radius": 20,
            "bubble_radius": 18,
            "message_style": "bubbles",
            "density": "comfortable",
            "shadow": "soft",
        },
        "panel": {"width": 380, "height": 588, "offset_x": 24, "offset_y": 24},
        "header": {
            "style": "gradient",
            "subtitle": "Usually replies instantly",
            "show_avatar": True,
        },
        "launcher": {
            "shape": "circle",
            "size": 56,
            "label": "",
            "icon": "chat",
            "teaser": "",
            "teaser_delay_s": 0,
        },
        "starter_questions": [],
    }
    assert set(config["messages"]) == {"greeting", "privacy_notice"}
    assert await harness.security_rows() == []


async def test_look_options_are_passed_through(harness: Harness) -> None:
    logo = uuid.uuid4()

    def change(config: BotConfig) -> None:
        config.look.logo_media_id = logo
        config.look.bubble_position = "bottom-left"
        config.look.theme = "dark"

    await harness.configure(change)
    look = harness.config_of(await harness.embed())["look"]
    assert look["logo_url"] == f"/media/{harness.bot.public_id}/logo"
    assert look["logo_media_id"] == str(logo)
    assert look["bubble_position"] == "left"
    assert look["theme"] == "dark"


async def test_diagram_switch_reaches_the_widget(harness: Harness) -> None:
    def change(config: BotConfig) -> None:
        config.diagrams = False

    await harness.configure(change)
    config = harness.config_of(await harness.embed())
    assert config["diagrams"] is False
    # Only the switch goes out, never the rest of the behaviour settings.
    assert "persona" not in config
    assert "instructions" not in config


async def test_branded_look_reaches_the_widget(harness: Harness) -> None:
    def change(config: BotConfig) -> None:
        look = config.look
        look.colors.user_bubble = "#0F766E"
        look.colors.header_background = "#111827"
        look.typography.font = "serif"
        look.shape.message_style = "flat"
        look.panel.width = 440
        look.header.subtitle = "We answer in seconds"
        look.launcher.shape = "pill"
        look.launcher.label = "Ask us"
        look.launcher.teaser = "Need a hand?"
        look.launcher.teaser_delay_s = 5
        look.starter_questions = ["Pricing?", "Trial?"]

    await harness.configure(change)
    look = harness.config_of(await harness.embed())["look"]
    # Unset optional colours are left out rather than sent as null.
    assert look["colors"] == {
        "accent": "#3341D6",
        "background": "#FFFFFF",
        "text": "#111827",
        "user_bubble": "#0F766E",
        "header_background": "#111827",
    }
    assert look["typography"]["font"] == "serif"
    assert look["shape"]["message_style"] == "flat"
    assert look["panel"]["width"] == 440
    assert look["header"]["subtitle"] == "We answer in seconds"
    assert look["launcher"] == {
        "shape": "pill",
        "size": 56,
        "label": "Ask us",
        "icon": "chat",
        "teaser": "Need a hand?",
        "teaser_delay_s": 5,
    }
    assert look["starter_questions"] == ["Pricing?", "Trial?"]
    # Stored media ids, the greeting copy and other config never leak through the look.
    assert "bubble_icon_media_id" not in look
    assert "greeting" not in look
    assert "privacy_notice" not in look


async def test_starter_questions_cannot_break_out_of_script_tag(harness: Harness) -> None:
    def change(config: BotConfig) -> None:
        config.look.starter_questions = ["</script><script>alert(1)</script>"]
        config.look.launcher.teaser = "<!-- </SCRIPT> &amp;"

    await harness.configure(change)
    response = await harness.embed()
    _, _, rest = response.text.partition('id="scb-config">')
    assert "<" not in rest.split("</script>", 1)[0]
    look = harness.config_of(response)["look"]
    assert look["starter_questions"] == ["</script><script>alert(1)</script>"]
    assert look["launcher"]["teaser"] == "<!-- </SCRIPT> &amp;"


async def test_config_json_cannot_break_out_of_script_tag(harness: Harness) -> None:
    def change(config: BotConfig) -> None:
        config.look.title = "</script><script>alert(1)</script>"
        config.messages.greeting = "<!--     & ' \" </SCRIPT>"

    await harness.configure(change)
    response = await harness.embed()
    assert "<script>alert(1)" not in response.text
    _, _, rest = response.text.partition('id="scb-config">')
    inside = rest.split("</script>", 1)[0]
    assert "<" not in inside
    config = harness.config_of(response)
    assert config["messages"]["greeting"] == "<!--     & ' \" </SCRIPT>"
    assert "&lt;/script&gt;" in response.text.split("<title>")[1].split("</title>")[0]


@pytest.mark.parametrize("mode", ["bubble", "panel", "", "nonsense", "<script>"])
async def test_mode_query_never_breaks_the_page(harness: Harness, mode: str) -> None:
    response = await harness.client.get(
        f"/embed/{harness.bot.public_id}?mode={mode}",
        headers=harness.headers(referer="https://www.example.com/", **{"sec-fetch-dest": "iframe"}),
    )
    assert response.status_code == 200
    assert "scb-config" in response.text
    assert "<script>" not in response.text.split("scb-config")[0]


async def test_ticket_is_bound_to_origin_and_ip(harness: Harness) -> None:
    ticket = await harness.ticket()
    claims = await harness.codec().verify(ticket, TokenAudience.EMBED, EmbedTicketClaims)
    assert claims.parent_origin == "https://www.example.com"
    assert claims.bot_id == harness.bot.public_id
    assert claims.ip_hash == harness.identity().ip_hash


class TestUnavailable:
    async def assert_unavailable(self, harness: Harness, **kwargs: str) -> None:
        public_id = kwargs.pop("public_id", None)
        response = await harness.embed(public_id, **kwargs)
        assert response.status_code == 200
        assert UNAVAILABLE in response.text
        assert "scb-config" not in response.text
        assert "frame-ancestors *" in response.headers["content-security-policy"]

    @pytest.mark.parametrize("public_id", ["nope", "b_" + "x" * 80, "%00", "b_test%20", "B_TEST"])
    async def test_unknown_bot_not_scored(self, harness: Harness, public_id: str) -> None:
        await self.assert_unavailable(harness, public_id=public_id)
        assert await harness.score() == 0

    @pytest.mark.parametrize("path", ["/embed/..%2F..%2Fetc", "/embed/", "/embed/a/b"])
    async def test_odd_paths_are_empty_404(self, harness: Harness, path: str) -> None:
        response = await harness.client.get(path, headers=harness.headers())
        assert (response.status_code, response.content) == (404, b"")

    async def test_disabled_bot_looks_like_unknown(self, harness: Harness) -> None:
        unknown = await harness.embed("b_doesnotexist")
        await harness.update_bot(enabled=False)
        disabled = await harness.embed()
        assert disabled.text == unknown.text
        drop = {"x-request-id", "date"}
        assert {k: v for k, v in disabled.headers.items() if k not in drop} == {
            k: v for k, v in unknown.headers.items() if k not in drop
        }
        assert await harness.reasons() == ["bot-unavailable", "bot-unavailable"]

    async def test_missing_referer_logged_not_scored(self, harness: Harness) -> None:
        response = await harness.client.get(
            f"/embed/{harness.bot.public_id}",
            headers=harness.headers(**{"sec-fetch-dest": "iframe"}),
        )
        assert UNAVAILABLE in response.text
        rows = await harness.security_rows()
        assert [r.details["reason"] for r in rows] == ["referer-missing"]
        assert rows[0].score_delta == 0
        assert rows[0].bot_id == harness.bot.id
        assert await harness.score() == 0

    @pytest.mark.parametrize(
        "referer",
        [
            "https://evil.example.net/",
            "http://www.example.com/",
            "https://www.example.com.evil.net/",
            "https://user:pw@www.example.com/",
            "https://www.example.com:8443/",
            "javascript:alert(1)",
            "data:text/html,hi",
            "not a url",
            "https://",
            "https://[::1/",
            "https://www.example.com。evil/",
        ],
    )
    async def test_mismatched_referer_scores_header_mismatch(
        self, harness: Harness, referer: str
    ) -> None:
        headers = harness.headers(**{"sec-fetch-dest": "iframe"})
        response = await harness.client.get(
            f"/embed/{harness.bot.public_id}",
            headers=harness.raw_headers(headers, "referer", referer.encode()),
        )
        assert UNAVAILABLE in response.text
        rows = await harness.security_rows()
        assert [r.details["reason"] for r in rows] == ["referer-mismatch"]
        assert rows[0].score_delta == 5
        assert rows[0].event == "header_mismatch"
        assert await harness.score() == 5

    async def test_uppercase_referer_host_is_fine(self, harness: Harness) -> None:
        response = await harness.embed(referer="https://WWW.Example.COM/page")
        assert "scb-config" in response.text

    @pytest.mark.parametrize("dest", ["document", "script", "empty", "IFRAME", "iframe "])
    async def test_wrong_fetch_dest_scores(self, harness: Harness, dest: str) -> None:
        await self.assert_unavailable(harness, **{"sec-fetch-dest": dest})
        assert await harness.reasons() == ["sec-fetch-dest"]
        assert await harness.score() == 5

    async def test_missing_fetch_dest_scores(self, harness: Harness) -> None:
        response = await harness.client.get(
            f"/embed/{harness.bot.public_id}",
            headers=harness.headers(referer="https://www.example.com/"),
        )
        assert UNAVAILABLE in response.text
        assert await harness.score() == 5

    @pytest.mark.parametrize(
        "ip", [None, "", "1.2.3.4, 5.6.7.8", "garbage", "999.0.0.1", "::ffff:zz"]
    )
    async def test_bad_client_ip_header(self, harness: Harness, ip: str | None) -> None:
        headers = {"referer": "https://www.example.com/", "sec-fetch-dest": "iframe"}
        if ip is not None:
            headers["cf-connecting-ip"] = ip
        response = await harness.client.get(f"/embed/{harness.bot.public_id}", headers=headers)
        assert UNAVAILABLE in response.text
        rows = await harness.security_rows()
        assert [r.details["reason"] for r in rows] == ["client-ip"]
        assert rows[0].ip is None and rows[0].ip_hash == ""

    async def test_banned_visitor_gets_unavailable(self, harness: Harness) -> None:
        for _ in range(7):
            await harness.embed(referer="https://evil.example.net/")
        assert await harness.ban() is not None
        await self.assert_unavailable(harness)
        assert (await harness.reasons())[-1] == "banned"


async def test_wildcard_subdomain_origin(harness: Harness) -> None:
    await harness.update_bot(allowed_origins=["https://*.example.com"])
    ok = await harness.embed(referer="https://docs.example.com/page")
    assert "scb-config" in ok.text
    assert "frame-ancestors https://*.example.com" in ok.headers["content-security-policy"]
    bad = await harness.embed(referer="https://example.com.evil.net/")
    assert "scb-config" not in bad.text


class TestLocalhostOnProduction:
    """A localhost entry the owner listed is inactive in production: refused, never scored."""

    @pytest.fixture
    def app_settings(self, settings: AppSettings) -> AppSettings:
        return settings.model_copy(update={"environment": Environment.PRODUCTION})

    async def test_listed_but_inactive_localhost_is_refused_without_score(
        self, harness: Harness
    ) -> None:
        await harness.update_bot(allowed_origins=["http://localhost", "https://www.example.com"])
        for _ in range(8):
            response = await harness.embed(referer="http://localhost/page")
            assert UNAVAILABLE in response.text
            assert "scb-config" not in response.text
        rows = await harness.security_rows()
        assert {r.details["reason"] for r in rows} == {"origin-inactive"}
        assert all(r.score_delta == 0 for r in rows)
        assert await harness.score() == 0
        assert await harness.ban() is None

    async def test_unlisted_origin_still_scores(self, harness: Harness) -> None:
        await harness.update_bot(allowed_origins=["http://localhost", "https://www.example.com"])
        await harness.embed(referer="http://localhost:3000/")
        assert await harness.reasons() == ["referer-mismatch"]
        assert await harness.score() == 5


async def test_localhost_parent_allowed_outside_production(harness: Harness) -> None:
    await harness.update_bot(allowed_origins=["http://localhost:3000"])
    ok = await harness.embed(referer="http://localhost:3000/")
    assert "scb-config" in ok.text


class TestRobotsTag:
    """Every embed answer, good or refused, asks crawlers not to index it."""

    NOINDEX = "noindex, nofollow"

    async def test_embed_success(self, harness: Harness) -> None:
        response = await harness.embed()
        assert "scb-config" in response.text
        assert response.headers["x-robots-tag"] == self.NOINDEX

    @pytest.mark.parametrize(
        "extra",
        [
            {"referer": "https://evil.example.net/"},
            {"referer": "not a url"},
            {"sec-fetch-dest": "document"},
            {"sec-fetch-dest": ""},
            {"cf-connecting-ip": "garbage"},
        ],
    )
    async def test_refused_embed(self, harness: Harness, extra: dict[str, str]) -> None:
        response = await harness.embed(**extra)
        assert UNAVAILABLE in response.text
        assert response.headers["x-robots-tag"] == self.NOINDEX

    @pytest.mark.parametrize("public_id", ["nope", "b_" + "x" * 80, "%00", "B_TEST"])
    async def test_unknown_bot(self, harness: Harness, public_id: str) -> None:
        response = await harness.embed(public_id)
        assert response.headers["x-robots-tag"] == self.NOINDEX

    async def test_missing_referer_and_fetch_dest(self, harness: Harness) -> None:
        url = f"/embed/{harness.bot.public_id}"
        assert (await harness.client.get(url)).headers["x-robots-tag"] == self.NOINDEX
        bare = await harness.client.get(
            url, headers=harness.headers(**{"sec-fetch-dest": "iframe"})
        )
        assert bare.headers["x-robots-tag"] == self.NOINDEX

    async def test_disabled_bot(self, harness: Harness) -> None:
        await harness.update_bot(enabled=False)
        response = await harness.embed()
        assert UNAVAILABLE in response.text
        assert response.headers["x-robots-tag"] == self.NOINDEX

    async def test_banned_visitor(self, harness: Harness) -> None:
        for _ in range(7):
            await harness.embed(referer="https://evil.example.net/")
        assert await harness.ban() is not None
        response = await harness.embed()
        assert UNAVAILABLE in response.text
        assert response.headers["x-robots-tag"] == self.NOINDEX

    async def test_crawler_fetch_gets_the_tag_and_the_score_is_unchanged(
        self, harness: Harness
    ) -> None:
        # Scoring is a separate concern: the tag must not change what a crawler hit costs.
        response = await harness.client.get(
            f"/embed/{harness.bot.public_id}",
            headers=harness.headers(**{"user-agent": "Googlebot/2.1"}),
        )
        assert response.headers["x-robots-tag"] == self.NOINDEX
        assert await harness.score() == 5

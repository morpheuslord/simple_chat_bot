"""HTML pages rendered by the public app (Jinja2, autoescaped)."""

from __future__ import annotations

from typing import Any

from fastapi.responses import HTMLResponse
from jinja2 import Environment, PackageLoader, select_autoescape
from scb_api.security.headers import ContentSecurityPolicy


class PageRenderer:
    """Renders the embed page and the neutral "unavailable" page."""

    UNAVAILABLE_TEXT = "Chat is unavailable right now."

    def __init__(self, csp: ContentSecurityPolicy, asset_version: str = "dev") -> None:
        self._csp = csp
        self._version = asset_version
        self._env = Environment(
            loader=PackageLoader("scb_api", "templates"),
            autoescape=select_autoescape(default=True, default_for_string=True),
            auto_reload=False,
        )

    def embed(self, config: dict[str, Any], title: str, frame_ancestors: str) -> HTMLResponse:
        html = self._env.get_template("embed.html").render(
            config=config, title=title, version=self._version
        )
        return HTMLResponse(
            html, headers={"Content-Security-Policy": self._csp.embed(frame_ancestors)}
        )

    def unavailable(self) -> HTMLResponse:
        """Same page, same headers, whatever the reason, so nothing can be probed."""
        html = self._env.get_template("unavailable.html").render(text=self.UNAVAILABLE_TEXT)
        return HTMLResponse(html, headers={"Content-Security-Policy": self._csp.unavailable()})

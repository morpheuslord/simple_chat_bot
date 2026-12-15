"""GET /robots.txt: tells well-behaved crawlers to stay away from the whole chat host."""

from __future__ import annotations

from typing import ClassVar

from fastapi import APIRouter, Request
from fastapi.responses import Response


class RobotsController:
    """Answers every crawler the same way: nothing here is for indexing.

    It never touches the gateway on purpose. A crawler that asks for this file
    is doing the right thing, so it must not be identified, rate limited,
    scored or written to the security log, and it works for any Host header.
    """

    BODY: ClassVar[str] = "User-agent: *\nDisallow: /\n"
    # Robots rules change rarely, so a day of caching keeps crawler traffic cheap.
    CACHE_CONTROL: ClassVar[str] = "public, max-age=86400"

    def __init__(self) -> None:
        self.router = APIRouter()
        self.router.add_api_route("/robots.txt", self.robots, methods=["GET", "HEAD"])

    async def robots(self, request: Request) -> Response:
        # A HEAD answer carries the same headers but no body.
        body = "" if request.method == "HEAD" else self.BODY
        return Response(
            body,
            media_type="text/plain",
            headers={
                "Cache-Control": self.CACHE_CONTROL,
                "Content-Length": str(len(self.BODY)),
            },
        )

"""GET /healthz for the container healthcheck only."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

logger = logging.getLogger(__name__)

# A probe returns something truthy when healthy; falsy or raising means unhealthy.
type HealthProbe = Callable[[], Awaitable[object]]


class HealthController:
    """Answers only callers that did not come through Cloudflare.

    Every request routed by the tunnel carries CF-Connecting-IP, so its
    presence means "from the internet": those get the same empty 404 as any
    unknown path.
    """

    def __init__(self, probes: Sequence[HealthProbe] = ()) -> None:
        self._probes = list(probes)
        self.router = APIRouter()
        self.router.add_api_route("/healthz", self.healthz, methods=["GET"])

    async def healthz(self, request: Request) -> Response:
        if "cf-connecting-ip" in request.headers:
            return Response(status_code=404)
        for probe in self._probes:
            try:
                healthy = bool(await probe())
            except Exception:
                logger.warning("health probe failed", exc_info=True)
                healthy = False
            if not healthy:
                return JSONResponse({"status": "unhealthy"}, status_code=503)
        return JSONResponse({"status": "ok"})

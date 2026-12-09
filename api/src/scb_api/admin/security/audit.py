"""Audit trail for admin actions."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import Request

from ..ports import AdminRecord, AuditSink
from .guard import ClientIp

_SECRET_WORDS = ("password", "secret", "token", "credential", "api_key", "key", "totp", "code")


class AuditRecorder:
    """Writes `admin.<area>.<action>` events. Details never carry secret values."""

    def __init__(self, sink: AuditSink, client_ip: ClientIp) -> None:
        self._sink = sink
        self._client_ip = client_ip

    async def record(
        self,
        request: Request,
        event: str,
        *,
        bot_id: UUID | None = None,
        admin: AdminRecord | None = None,
        **details: Any,
    ) -> None:
        actor = admin or getattr(request.state, "admin", None)
        await self._sink.write(
            event=f"admin.{event}",
            admin_id=actor.id if actor else None,
            ip=self._client_ip.of(request),
            bot_id=bot_id,
            details=self._scrub(details),
        )

    @classmethod
    def _scrub(cls, details: dict[str, Any]) -> dict[str, Any]:
        clean: dict[str, Any] = {}
        for key, value in details.items():
            if any(word in key.lower() for word in _SECRET_WORDS):
                clean[key] = "[redacted]"
            elif isinstance(value, UUID):
                clean[key] = str(value)
            else:
                clean[key] = value
        return clean

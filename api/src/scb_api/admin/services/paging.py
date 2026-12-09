"""Opaque cursors for list endpoints."""

from __future__ import annotations

import base64
import binascii

from ..errors import BadRequest
from ..schemas.common import Page, PageParams


class OffsetPager:
    """Turns `limit` + `cursor` into an offset and builds the next cursor.

    Fetch `limit + 1` rows from `start(page)`; `build` trims the extra row and
    uses it to know whether another page exists.
    """

    @staticmethod
    def start(page: PageParams) -> int:
        if page.cursor is None:
            return 0
        try:
            value = int(base64.urlsafe_b64decode(page.cursor.encode() + b"==").decode())
        except (ValueError, binascii.Error):
            raise BadRequest("The cursor is not valid.") from None
        if value < 0:
            raise BadRequest("The cursor is not valid.")
        return value

    @classmethod
    def build[T](cls, rows: list[T], page: PageParams) -> Page[T]:
        if len(rows) <= page.limit:
            return Page[T](items=rows)
        nxt = base64.urlsafe_b64encode(str(cls.start(page) + page.limit).encode()).decode()
        return Page[T](items=rows[: page.limit], next_cursor=nxt.rstrip("="))

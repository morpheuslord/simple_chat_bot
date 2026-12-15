"""Settings the dashboard saves as one JSON row each in the `settings` table.

Remote access and the AbuseIPDB lookups both keep a small record there, with
any secret in it sealed by the install's SecretBox. These base classes hold
the parts they share: reading and upserting the row, carrying sealed bytes as
base64 text, and an in-memory twin for tests.
"""

from __future__ import annotations

import base64
import binascii
import copy
import logging
from abc import ABC, abstractmethod
from typing import Any, ClassVar

from scb_core.db import Database
from scb_core.db.models import SettingEntry
from sqlalchemy.dialects.postgresql import insert

log = logging.getLogger(__name__)


class SqlSettingRow[RecordT](ABC):
    """One `settings` row read and written as a record.

    Subclasses name the row (`KEY`) and say how a record becomes JSON and back.
    `decode` must cope with a missing or damaged row by returning the defaults,
    so a bad row never takes the dashboard down.
    """

    KEY: ClassVar[str]

    def __init__(self, database: Database) -> None:
        self._db = database

    async def load(self) -> RecordT:
        async with self._db.session() as s:
            row = await s.get(SettingEntry, self.KEY)
        record: RecordT = self.decode(row.value if row else None)
        return record

    async def save(self, record: RecordT) -> None:
        value = self.encode(record)
        async with self._db.session() as s:
            stmt = insert(SettingEntry).values(key=self.KEY, value=value)
            await s.execute(
                stmt.on_conflict_do_update(index_elements=["key"], set_={"value": value})
            )
            await s.commit()

    @staticmethod
    @abstractmethod
    def encode(record: Any) -> dict[str, Any]: ...

    @staticmethod
    @abstractmethod
    def decode(value: Any) -> Any: ...

    @staticmethod
    def pack_sealed(sealed: bytes | None) -> str | None:
        """Sealed bytes as text the JSON column can hold."""
        return base64.b64encode(sealed).decode() if sealed else None

    @staticmethod
    def unpack_sealed(value: Any, what: str) -> bytes | None:
        """The sealed bytes back, or None when missing or damaged (`what` names it in the log)."""
        if not isinstance(value, str) or not value:
            return None
        try:
            return base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            log.warning("the stored %s is damaged; treating it as missing", what)
            return None


class MemorySettingRow[RecordT]:
    """A settings record kept in memory: for tests and an app built without a database.

    Loads and saves hand out copies, the way a real row would, so a caller
    changing what it loaded does not change what is stored.
    """

    def __init__(self, record: RecordT) -> None:
        self.record = record

    async def load(self) -> RecordT:
        return copy.copy(self.record)

    async def save(self, record: RecordT) -> None:
        self.record = copy.copy(record)

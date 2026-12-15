"""The `remote_access` row on real Postgres: "never decided", saved choices and old rows."""

from __future__ import annotations

from typing import Any

import pytest
from scb_api.admin import AdminConfig
from scb_api.admin.ports import RemoteAccessRecord
from scb_api.admin.security.remote import RemoteAccessView
from scb_api.admin.services.remote_access import SETTINGS_KEY, SqlRemoteAccessStore
from scb_core.db import Database
from scb_core.db.models import SettingEntry

# CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN both set.
ENV = AdminConfig(
    environment="test",
    csrf_key=b"k" * 32,
    console_domain="admin.example.org",
    console_tunnel_token_set=True,
)


async def write_row(database: Database, value: Any) -> None:
    """Put a row there the way an older version (or a damaged write) left it."""
    async with database.session() as s:
        s.add(SettingEntry(key=SETTINGS_KEY, value=value))
        await s.commit()


async def test_no_row_is_never_decided_and_the_environment_turns_it_on(
    database: Database,
) -> None:
    record = await SqlRemoteAccessStore(database).load()
    assert record.enabled is None
    view = RemoteAccessView.of(record, ENV)
    assert view.enabled is True and view.enabled_from_environment is True


@pytest.mark.parametrize("enabled", [True, False])
async def test_a_saved_choice_reads_back_and_wins(database: Database, enabled: bool) -> None:
    store = SqlRemoteAccessStore(database)
    await store.save(RemoteAccessRecord(enabled=enabled, console_domain="console.example.com"))
    record = await store.load()
    assert record.enabled is enabled
    async with database.session() as s:
        row = await s.get(SettingEntry, SETTINGS_KEY)
    assert row is not None and row.value["enabled"] is enabled
    view = RemoteAccessView.of(record, ENV)
    assert view.enabled is enabled and view.enabled_from_environment is False


async def test_saving_twice_keeps_the_last_choice(database: Database) -> None:
    store = SqlRemoteAccessStore(database)
    await store.save(RemoteAccessRecord(enabled=True))
    await store.save(RemoteAccessRecord(enabled=False))
    assert (await store.load()).enabled is False


@pytest.mark.parametrize(
    ("value", "enabled"),
    [
        # Written by older versions from the dashboard: a choice either way.
        ({"enabled": False, "console_domain": "console.example.com"}, False),
        ({"enabled": True, "console_domain": "console.example.com"}, True),
        # No usable yes/no: never decided.
        ({"console_domain": "console.example.com"}, None),
        ({"enabled": None}, None),
        ({"enabled": "yes"}, None),
        ({"enabled": 1}, None),
        (["damaged"], None),
        ("damaged", None),
        (17, None),
    ],
)
async def test_old_and_damaged_rows(database: Database, value: Any, enabled: bool | None) -> None:
    await write_row(database, value)
    record = await SqlRemoteAccessStore(database).load()
    assert record.enabled is enabled
    on = enabled if enabled is not None else True
    assert RemoteAccessView.of(record, ENV).enabled is on

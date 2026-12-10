"""Admin endpoints for a bot's answer cache: stats and "Clear cache"."""

from __future__ import annotations

import copy
from uuid import uuid4

from scb_core.db.enums import AdminRole

from .conftest import Harness
from .fakes import make_bot


def add_bot(h: Harness) -> str:
    bot = make_bot()
    h.bots.rows[bot.id] = bot
    return str(bot.id)


async def as_role(h: Harness, role: AdminRole) -> Harness:
    await h.add_admin("subject@example.com", role=role)
    client = copy.copy(h)
    await client.open()
    client.csrf = None
    await client.sign_in("subject@example.com")
    return client


async def test_stats_show_counts_and_hit_rate(signed_in: Harness) -> None:
    bot_id = add_bot(signed_in)
    r = await signed_in.get(f"/bots/{bot_id}/cache")
    assert r.status_code == 200
    body = r.json()
    assert (body["entries"], body["hits"], body["misses"], body["hit_rate"]) == (3, 7, 3, 0.7)
    assert body["top"] == [] and body["last_cleared_at"] is None


async def test_clear_resets_and_is_audited(signed_in: Harness) -> None:
    bot_id = add_bot(signed_in)
    r = await signed_in.post(f"/bots/{bot_id}/cache/clear")
    assert r.status_code == 200
    assert (r.json()["entries"], r.json()["hits"]) == (0, 0)
    assert [str(b) for b in signed_in.bots.cleared] == [bot_id]
    assert any("bot.cache_clear" in e["event"] for e in signed_in.audit.events)


async def test_unknown_bot_is_404(signed_in: Harness) -> None:
    for call in (signed_in.get, signed_in.post):
        path = f"/bots/{uuid4()}/cache" + ("/clear" if call == signed_in.post else "")
        assert (await call(path)).status_code == 404


async def test_bad_bot_id_is_rejected(signed_in: Harness) -> None:
    assert (await signed_in.get("/bots/not-a-uuid/cache")).status_code == 422


async def test_clear_needs_csrf(signed_in: Harness) -> None:
    bot_id = add_bot(signed_in)
    r = await signed_in.post(f"/bots/{bot_id}/cache/clear", csrf=False)
    assert r.status_code == 403 and signed_in.bots.cleared == []


async def test_viewer_sees_stats_but_cannot_clear(harness: Harness) -> None:
    await harness.add_admin()
    bot_id = add_bot(harness)
    viewer = await as_role(harness, AdminRole.VIEWER)
    try:
        assert (await viewer.get(f"/bots/{bot_id}/cache")).status_code == 200
        r = await viewer.post(f"/bots/{bot_id}/cache/clear")
        assert r.status_code == 403
        assert harness.bots.cleared == []
    finally:
        await viewer.close()


async def test_signed_out_is_refused(harness: Harness) -> None:
    bot_id = add_bot(harness)
    assert (await harness.get(f"/bots/{bot_id}/cache")).status_code == 401

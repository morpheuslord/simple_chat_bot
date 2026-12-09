import asyncio
from datetime import timedelta

import pytest
from scb_core.clock import FrozenClock
from scb_core.crypto import KeyDerivation, SecretBox, SigningKeyRing
from scb_core.db import Database
from scb_core.db.models import SigningKeyRecord
from scb_core.settings import AppSettings
from sqlalchemy import func, select, update

DAY = timedelta(hours=24)


@pytest.fixture
def box(settings: AppSettings) -> SecretBox:
    return SecretBox.from_key_derivation(KeyDerivation.from_settings(settings))


@pytest.fixture
def ring(database: Database, box: SecretBox, clock: FrozenClock) -> SigningKeyRing:
    return SigningKeyRing(database, box, clock)


async def active_count(database: Database) -> int:
    async with database.session() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(SigningKeyRecord)
            .where(SigningKeyRecord.retired_at.is_(None))
        )
    return int(count or 0)


async def total_count(database: Database) -> int:
    async with database.session() as session:
        return int(await session.scalar(select(func.count()).select_from(SigningKeyRecord)) or 0)


class TestCurrentKey:
    async def test_first_call_creates_a_key(
        self, ring: SigningKeyRing, database: Database, clock: FrozenClock
    ) -> None:
        key = await ring.current()
        assert len(key.secret) == 32
        assert key.created_at == clock.now()
        assert key.retired_at is None
        assert await active_count(database) == 1

    async def test_same_key_within_a_day(self, ring: SigningKeyRing, clock: FrozenClock) -> None:
        first = await ring.current()
        clock.advance(DAY - timedelta(seconds=1))
        assert (await ring.current()).kid == first.kid

    async def test_rotates_after_a_day(
        self, ring: SigningKeyRing, clock: FrozenClock, database: Database
    ) -> None:
        first = await ring.current()
        clock.advance(DAY)
        second = await ring.current()
        assert second.kid != first.kid
        assert second.secret != first.secret
        assert await active_count(database) == 1
        assert await total_count(database) == 2

    async def test_secret_is_stored_sealed_and_bound_to_its_kid(
        self, ring: SigningKeyRing, database: Database, box: SecretBox
    ) -> None:
        key = await ring.current()
        async with database.session() as session:
            record = await session.get_one(SigningKeyRecord, key.kid)
        assert key.secret not in record.secret
        assert box.open(record.secret, b"signing_keys:" + key.kid.encode()) == key.secret

    async def test_repr_hides_the_secret(self, ring: SigningKeyRing) -> None:
        key = await ring.current()
        assert repr(key.secret) not in repr(key)

    async def test_two_processes_rotate_only_once(
        self, database: Database, box: SecretBox, clock: FrozenClock
    ) -> None:
        rings = [SigningKeyRing(database, box, clock) for _ in range(5)]
        await rings[0].current()
        clock.advance(DAY)
        keys = await asyncio.gather(*(ring.current() for ring in rings))
        assert len({key.kid for key in keys}) == 1
        assert await active_count(database) == 1
        assert await total_count(database) == 2

    async def test_concurrent_first_use_creates_one_key(
        self, database: Database, box: SecretBox, clock: FrozenClock
    ) -> None:
        rings = [SigningKeyRing(database, box, clock) for _ in range(5)]
        keys = await asyncio.gather(*(ring.current() for ring in rings))
        assert len({key.kid for key in keys}) == 1
        assert await total_count(database) == 1

    async def test_other_process_sees_rotation_after_cache_expires(
        self, database: Database, box: SecretBox, clock: FrozenClock
    ) -> None:
        worker = SigningKeyRing(database, box, clock, rotate_after=timedelta(hours=1))
        api = SigningKeyRing(database, box, clock, rotate_after=timedelta(hours=2))
        old = await worker.current()
        clock.advance(timedelta(hours=1) - timedelta(seconds=10))
        assert (await api.current()).kid == old.kid
        clock.advance(timedelta(seconds=10))
        new = await worker.current()
        assert new.kid != old.kid
        clock.advance(timedelta(seconds=30))
        assert (await api.current()).kid == old.kid  # still cached, and still valid
        clock.advance(timedelta(seconds=21))
        assert (await api.current()).kid == new.kid

    async def test_unopenable_current_key_is_replaced(
        self, ring: SigningKeyRing, database: Database, box: SecretBox, clock: FrozenClock
    ) -> None:
        broken = await ring.current()
        async with database.session() as session:
            await session.execute(
                update(SigningKeyRecord)
                .where(SigningKeyRecord.kid == broken.kid)
                .values(secret=box.seal(b"x" * 32, b"another-row"))
            )
            await session.commit()
        fresh = SigningKeyRing(database, box, clock)
        replacement = await fresh.current()
        assert replacement.kid != broken.kid
        assert await fresh.get(broken.kid) is None

    async def test_keys_sealed_under_another_master_key_are_ignored(
        self, database: Database, box: SecretBox, clock: FrozenClock
    ) -> None:
        other_box = SecretBox(KeyDerivation(b"o" * 32).derive(SecretBox.KEY_LABEL))
        foreign = await SigningKeyRing(database, other_box, clock).current()
        ours = await SigningKeyRing(database, box, clock).current()
        assert ours.kid != foreign.kid


class TestLookup:
    async def test_get_returns_known_key(self, ring: SigningKeyRing) -> None:
        key = await ring.current()
        assert await ring.get(key.kid) == key

    async def test_get_finds_a_key_made_by_another_process(
        self, database: Database, box: SecretBox, clock: FrozenClock
    ) -> None:
        verifier = SigningKeyRing(database, box, clock)
        assert await verifier.get("unknownkid") is None
        clock.advance(timedelta(seconds=2))
        key = await SigningKeyRing(database, box, clock).current()
        assert await verifier.get(key.kid) == key

    @pytest.mark.parametrize(
        "kid",
        ["", "nope", "a" * 65, "a" * 10_000, "a.b", "a b", "ä", "../x", "a\x00", None, 5],
    )
    async def test_get_unknown_or_malformed_is_none(
        self, ring: SigningKeyRing, kid: object
    ) -> None:
        await ring.current()
        assert await ring.get(kid) is None  # type: ignore[arg-type]

    async def test_retired_key_verifies_for_lifetime_plus_grace(
        self, ring: SigningKeyRing, clock: FrozenClock
    ) -> None:
        old = await ring.current()
        clock.advance(DAY)
        await ring.current()  # retires the old key now
        clock.advance(timedelta(hours=25) - timedelta(seconds=1))
        found = await ring.get(old.kid)
        assert found is not None
        assert found.retired_at is not None
        clock.advance(timedelta(seconds=1))
        assert await ring.get(old.kid) is None

    async def test_expired_keys_are_deleted_on_rotation(
        self, ring: SigningKeyRing, clock: FrozenClock, database: Database
    ) -> None:
        for _ in range(5):
            await ring.current()
            clock.advance(DAY)
        await ring.current()
        # Left: the new key, the one just retired, and the one retired a day ago.
        assert await total_count(database) == 3

    async def test_unknown_kid_lookups_do_not_hammer_the_database(
        self, ring: SigningKeyRing, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await ring.current()
        calls = 0
        original = ring._reload

        async def counting(now: object) -> None:
            nonlocal calls
            calls += 1
            await original(now)  # type: ignore[arg-type]

        monkeypatch.setattr(ring, "_reload", counting)
        for n in range(200):
            await ring.get(f"forged{n}")
        assert calls <= 1

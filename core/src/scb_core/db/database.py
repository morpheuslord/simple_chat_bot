"""Async database access shared by every process."""

from contextlib import AbstractAsyncContextManager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


class Database:
    """Owns the async engine and hands out sessions.

    Use ``async with database.session() as session:`` and commit explicitly;
    anything not committed is rolled back when the block ends.
    """

    def __init__(self, url: str) -> None:
        if not url.startswith("postgresql+asyncpg://"):
            raise ValueError("database URL must start with postgresql+asyncpg://")
        self._engine = create_async_engine(url, pool_pre_ping=True)
        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)

    @property
    def engine(self) -> AsyncEngine:
        return self._engine

    def session(self) -> AbstractAsyncContextManager[AsyncSession]:
        return self._sessions()

    async def dispose(self) -> None:
        await self._engine.dispose()

"""Engine and the transaction helper every service uses."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from uuid import uuid4

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    s = get_settings()
    if s.db_pgbouncer:
        # Transaction pooling: a prepared statement may land on another server connection.
        connect_args = {
            "statement_cache_size": 0,
            "prepared_statement_cache_size": 0,
            "prepared_statement_name_func": lambda: f"__asyncpg_{uuid4()}__",
        }
    else:
        connect_args = {
            "server_settings": {
                "application_name": "tomato-live",
                "lock_timeout": "5000",
                "statement_timeout": "15000",
                "idle_in_transaction_session_timeout": "15000",
            }
        }
    return create_async_engine(
        s.database_url,
        pool_size=s.db_pool_size,
        max_overflow=s.db_max_overflow,
        pool_pre_ping=True,
        pool_timeout=5,
        connect_args={"timeout": 5, **connect_args},
    )


@lru_cache
def _sessions() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


@asynccontextmanager
async def read_session() -> AsyncIterator[AsyncSession]:
    async with _sessions()() as session:
        yield session


@asynccontextmanager
async def transaction() -> AsyncIterator[AsyncSession]:
    """Commit on exit, then send the notifications queued with `events.notify`.

    Publishing only after the connection is back in the pool is what guarantees no
    transaction is ever held open across a Redis call.
    """
    async with _sessions()() as session:
        async with session.begin():
            yield session
        queued = session.info.pop("notify", [])
    if queued:
        from app.services.events import publish  # events imports the models built on this

        await publish(queued)


async def dispose_engine() -> None:
    await get_engine().dispose()
    get_engine.cache_clear()
    _sessions.cache_clear()

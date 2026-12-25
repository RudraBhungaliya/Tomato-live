"""Tests run against real Postgres and Redis: the guarantees under test live there.

TEST_DATABASE_URL must name a database ending in `_test`; it is created if missing and
emptied before every test. Only this application's keys are removed from TEST_REDIS_URL.
"""

import asyncio
import os
import subprocess
import sys

DB_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://tomato:tomato@localhost:5432/tomato_test"
)
REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
if not DB_URL.rsplit("/", 1)[1].endswith("_test"):
    raise RuntimeError("Refusing to run: TEST_DATABASE_URL must point at a *_test database")

os.environ.update(
    APP_ENV="test",
    DATABASE_URL=DB_URL,
    REDIS_URL=REDIS_URL,
    JWT_SECRET="test-secret-test-secret-test-secret-1234",
    WEBHOOK_SECRET="whsec_aiopen_r2_test",
    EVAL_ENABLED="true",
    SUPPORT_LLM_ENABLED="false",
    RATE_LIMIT_PER_MINUTE="100000",
    RATE_LIMIT_AUTH_PER_MINUTE="100000",
    RATE_LIMIT_SUPPORT_PER_MINUTE="100000",
    LOG_LEVEL="WARNING",
)

import asyncpg  # noqa: E402
import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import dispose_engine, transaction  # noqa: E402
from app.redis_client import close_redis, get_redis  # noqa: E402

KEYS = (
    "stream:dispatch*",
    "stream:locations",
    "dispatch:retry",
    "riders:*",
    "surge:*",
    "rider:*",
    "rl:*",
)


async def _create_database() -> None:
    dsn, name = DB_URL.replace("+asyncpg", "").rsplit("/", 1)
    conn = await asyncpg.connect(f"{dsn}/postgres")
    try:
        if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
            await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()


@pytest.fixture(scope="session", autouse=True)
async def schema():
    await _create_database()
    await asyncio.to_thread(
        subprocess.run, [sys.executable, "-m", "alembic", "upgrade", "head"], check=True
    )
    yield
    await close_redis()
    await dispose_engine()


@pytest.fixture(autouse=True)
async def clean(schema):
    async with transaction() as session:
        await session.execute(
            text(
                "TRUNCATE users, restaurants, menu_items, riders, orders, order_items,"
                " dispatch_offers, payment_events, order_events, outbox_events,"
                " rider_location_history"
            )
        )
    redis = get_redis()
    for pattern in KEYS:
        if keys := [k async for k in redis.scan_iter(pattern)]:
            await redis.delete(*keys)


@pytest.fixture
def settings(monkeypatch):
    """Change settings for one test: settings(offer_ttl_seconds=1)."""

    def change(**values):
        for name, value in values.items():
            monkeypatch.setattr(get_settings(), name, value)

    return change


@pytest.fixture
async def client():
    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
async def world(client):
    from tests.helpers import World

    return await World.create(client)

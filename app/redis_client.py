"""Redis clients and every key name the system uses."""

from functools import lru_cache

from redis.asyncio import BlockingConnectionPool, Redis

from app.config import get_settings

DISPATCH_STREAM = "stream:dispatch"
DISPATCH_GROUP = "dispatchers"
DISPATCH_RETRY = "dispatch:retry"  # sorted set, score = due time
DISPATCH_DLQ = "stream:dispatch:dlq"
LOCATION_STREAM = "stream:locations"
LOCATION_GROUP = "flushers"
GEO_KEY = "riders:geo"
RIDERS_SEEN = "riders:seen"  # sorted set, score = last ping
SURGE_KEY = "surge:city"


def heartbeat_key(rider_id) -> str:
    return f"rider:alive:{rider_id}"


def speed_key(rider_id) -> str:
    return f"rider:speed:{rider_id}"


def order_channel(order_id) -> str:
    return f"order:{order_id}:events"


def rider_channel(rider_id) -> str:
    return f"rider:{rider_id}:events"


def rider_location_channel(rider_id) -> str:
    return f"rider:{rider_id}:location"


def make_redis(read_timeout: float | None = 2) -> Redis:
    pool = BlockingConnectionPool.from_url(
        get_settings().redis_url,
        decode_responses=True,
        socket_connect_timeout=1,
        socket_timeout=read_timeout,
        health_check_interval=30,
        max_connections=get_settings().redis_max_connections,
        timeout=2,  # for a free connection
    )
    return Redis.from_pool(pool)


@lru_cache
def get_redis() -> Redis:
    return make_redis()


async def close_redis() -> None:
    await get_redis().aclose()
    get_redis.cache_clear()

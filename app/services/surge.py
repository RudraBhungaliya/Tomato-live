"""City-wide demand against supply, refreshed every 2 seconds by the reaper process."""

import time

from redis.exceptions import RedisError
from sqlalchemy import func, select

from app.config import get_settings
from app.db import read_session
from app.models import Order
from app.redis_client import RIDERS_SEEN, SURGE_KEY, get_redis

SURGE_TTL = 15  # a dead worker must not leave surge stuck on
SEEN_RETENTION = 3600
RADIUS_STEPS_KM = (3.0, 6.0, 10.0)


def multiplier(ready_orders: int, online_riders: int) -> float:
    return round(min(max(ready_orders / max(online_riders, 1), 1.0), 2.0), 2)


def search_radius_km(round_number: int, surge: float) -> float:
    """Wider after every unanswered round, and wider from the start under surge."""
    step = round_number + (surge > 1.0) + (surge >= 1.5)
    return RADIUS_STEPS_KM[min(step, len(RADIUS_STEPS_KM) - 1)]


async def online_riders() -> int:
    cutoff = time.time() - get_settings().location_ttl_seconds
    return await get_redis().zcount(RIDERS_SEEN, cutoff, "+inf")


async def refresh_surge() -> None:
    async with read_session() as session:
        ready = await session.scalar(
            select(func.count()).where(Order.status == "READY", Order.rider_id.is_(None))
        )
    value = multiplier(ready, await online_riders())
    async with get_redis().pipeline(transaction=False) as pipe:
        pipe.setex(SURGE_KEY, SURGE_TTL, value)
        pipe.zremrangebyscore(RIDERS_SEEN, "-inf", time.time() - SEEN_RETENTION)
        await pipe.execute()


async def current_surge() -> float:
    try:
        return float(await get_redis().get(SURGE_KEY) or 1.0)
    except (RedisError, OSError):
        return 1.0  # never block an order on it

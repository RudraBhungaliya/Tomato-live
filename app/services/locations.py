"""Rider positions. The hot path touches Redis only."""

import json
import time
from uuid import UUID

from app.config import get_settings
from app.redis_client import (
    GEO_KEY,
    LOCATION_STREAM,
    get_redis,
    heartbeat_key,
    rider_location_channel,
)

BREADCRUMB_CAP = 1_000_000  # bounds memory if the flusher is down for a long time


async def update_location(rider_id: UUID, lat: float, lng: float) -> None:
    now = time.time()
    message = json.dumps({"rider_id": str(rider_id), "lat": lat, "lng": lng, "at": now})
    async with get_redis().pipeline(transaction=False) as pipe:
        pipe.geoadd(GEO_KEY, (lng, lat, str(rider_id)))
        pipe.setex(heartbeat_key(rider_id), get_settings().location_ttl_seconds, int(now))
        pipe.xadd(
            LOCATION_STREAM,
            {"rider_id": str(rider_id), "lat": lat, "lng": lng},
            maxlen=BREADCRUMB_CAP,
            approximate=True,
        )
        pipe.publish(rider_location_channel(rider_id), message)
        await pipe.execute()


async def forget_location(rider_id: UUID) -> None:
    async with get_redis().pipeline(transaction=False) as pipe:
        pipe.zrem(GEO_KEY, str(rider_id))
        pipe.delete(heartbeat_key(rider_id))
        await pipe.execute()


async def nearby_riders(
    lat: float, lng: float, radius_km: float, limit: int
) -> list[tuple[UUID, float]]:
    """(rider_id, distance in metres), nearest first, live heartbeats only."""
    redis = get_redis()
    found = await redis.geosearch(
        GEO_KEY,
        longitude=lng,
        latitude=lat,
        radius=radius_km,
        unit="km",
        sort="ASC",
        count=limit,
        withdist=True,
    )
    if not found:
        return []
    beats = await redis.mget([heartbeat_key(rider) for rider, _ in found])
    stale = [rider for (rider, _), beat in zip(found, beats, strict=True) if beat is None]
    if stale:
        # Otherwise dead entries near a busy restaurant would fill the whole result page.
        await redis.zrem(GEO_KEY, *stale)
    return [
        (UUID(rider), float(km) * 1000)
        for (rider, km), beat in zip(found, beats, strict=True)
        if beat is not None
    ]


async def last_position(rider_id: UUID) -> tuple[float, float] | None:
    async with get_redis().pipeline(transaction=False) as pipe:
        pipe.geopos(GEO_KEY, str(rider_id))
        pipe.exists(heartbeat_key(rider_id))
        positions, alive = await pipe.execute()
    if not alive or not positions or positions[0] is None:
        return None
    lng, lat = positions[0]
    return float(lat), float(lng)

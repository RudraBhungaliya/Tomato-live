"""Rider positions. The hot path touches Redis only."""

import json
import time
from uuid import UUID

from app.config import get_settings
from app.geo import Point, haversine_km
from app.redis_client import (
    GEO_KEY,
    LOCATION_STREAM,
    RIDERS_SEEN,
    get_redis,
    heartbeat_key,
    rider_location_channel,
    speed_key,
)

FORGET_AFTER = 600
BREADCRUMB_CAP = 1_000_000  # bounds memory if the flusher is down for a long time


async def update_location(rider_id: UUID, lat: float, lng: float) -> None:
    now = time.time()
    async with get_redis().pipeline(transaction=False) as pipe:
        pipe.geopos(GEO_KEY, str(rider_id))
        pipe.get(heartbeat_key(rider_id))
        pipe.get(speed_key(rider_id))
        pipe.geoadd(GEO_KEY, (lng, lat, str(rider_id)))
        # The value is the ping time, so a reader can tell how fresh the position is.
        pipe.setex(heartbeat_key(rider_id), get_settings().location_ttl_seconds, f"{now:.3f}")
        pipe.zadd(RIDERS_SEEN, {str(rider_id): now})
        pipe.xadd(
            LOCATION_STREAM,
            {"rider_id": str(rider_id), "lat": lat, "lng": lng},
            maxlen=BREADCRUMB_CAP,
            approximate=True,
        )
        places, beat, speed, *_ = await pipe.execute()

    speed = _blend_speed(places[0], beat, speed, (lat, lng), now)
    message = {"rider_id": str(rider_id), "lat": lat, "lng": lng, "at": now, "speed_kmh": speed}
    async with get_redis().pipeline(transaction=False) as pipe:
        if speed is not None:
            pipe.setex(speed_key(rider_id), get_settings().location_ttl_seconds, speed)
        pipe.publish(rider_location_channel(rider_id), json.dumps(message))
        await pipe.execute()


def _blend_speed(place, beat, previous, here: Point, now: float) -> float | None:
    """Moving average of the speed between pings, ignoring gaps too short to measure."""
    previous = float(previous) if previous else None
    elapsed = now - float(beat) if beat else 0
    if not place or elapsed < 1:
        return previous
    km = haversine_km((float(place[1]), float(place[0])), here)
    latest = min(km / elapsed * 3600, 120.0)
    return round(latest if previous is None else 0.7 * previous + 0.3 * latest, 1)


async def forget_location(rider_id: UUID) -> None:
    async with get_redis().pipeline(transaction=False) as pipe:
        pipe.zrem(GEO_KEY, str(rider_id))
        pipe.zrem(RIDERS_SEEN, str(rider_id))
        pipe.delete(heartbeat_key(rider_id), speed_key(rider_id))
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
        # Entries long dead would fill the whole result page. Recent ones stay, for the ops map.
        seen = await redis.zmscore(RIDERS_SEEN, stale)
        cutoff = time.time() - FORGET_AFTER
        if gone := [r for r, at in zip(stale, seen, strict=True) if at is None or at < cutoff]:
            await redis.zrem(GEO_KEY, *gone)
    return [
        (UUID(rider), float(km) * 1000)
        for (rider, km), beat in zip(found, beats, strict=True)
        if beat is not None
    ]


async def last_position(rider_id: UUID) -> tuple[Point, float | None] | None:
    """((lat, lng), speed in km/h) of a rider with a live heartbeat."""
    async with get_redis().pipeline(transaction=False) as pipe:
        pipe.geopos(GEO_KEY, str(rider_id))
        pipe.exists(heartbeat_key(rider_id))
        pipe.get(speed_key(rider_id))
        positions, alive, speed = await pipe.execute()
    if not alive or not positions or positions[0] is None:
        return None
    lng, lat = positions[0]
    return (float(lat), float(lng)), float(speed) if speed else None

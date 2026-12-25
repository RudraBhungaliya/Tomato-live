"""One read-only snapshot for the ops dashboard, so it never has to poll per rider or order."""

import asyncio
import time
from datetime import UTC, datetime

from sqlalchemy import func, select, text

from app.db import read_session
from app.models import DispatchOffer, Order, OrderEvent, OutboxEvent, Restaurant, Rider
from app.ratelimit import limiter_healthy
from app.redis_client import (
    DISPATCH_DLQ,
    DISPATCH_STREAM,
    GEO_KEY,
    get_redis,
    heartbeat_key,
)
from app.services.surge import current_surge
from app.state_machine import TERMINAL

MAX_ORDERS = 200
MAX_RIDERS = 500
MAX_EVENTS = 60
LIVE_TTL = 1.0  # seconds; any number of open dashboards cost one query set per second
STATS_TTL = 5.0

STATS = text("""
SELECT
  (SELECT count(*) FROM orders
    WHERE status = 'DELIVERED' AND created_at > now() - interval '24 hours') AS delivered_24h,
  (SELECT count(*) FROM dispatch_offers o JOIN orders ON orders.id = o.order_id
    WHERE o.status = 'SUPERSEDED' AND orders.created_at > now() - interval '24 hours')
    AS losing_offers_24h,
  (SELECT count(*) FROM (
    SELECT order_id FROM order_events
    WHERE type = 'OFFER_ACCEPTED' AND created_at > now() - interval '24 hours'
    GROUP BY order_id HAVING count(*) > 1) t) AS double_assignments_24h,
  (SELECT percentile_cont(0.95) WITHIN GROUP (
      ORDER BY extract(epoch FROM o.created_at - orders.ready_at) * 1000)
    FROM dispatch_offers o JOIN orders ON orders.id = o.order_id
    WHERE o.round = 1 AND orders.created_at > now() - interval '1 hour') AS dispatch_p95_ms
""")

_lock = asyncio.Lock()
_cache: dict[str, tuple[float, dict]] = {}


async def _cached(key: str, ttl: float, load) -> dict:
    hit = _cache.get(key)
    if hit is None or time.monotonic() - hit[0] >= ttl:
        hit = _cache[key] = (time.monotonic(), await load())
    return hit[1]


async def _stats() -> dict:
    async with read_session() as session:
        row = (await session.execute(STATS)).one()
    p95 = row.dispatch_p95_ms
    return {**row._mapping, "dispatch_p95_ms": None if p95 is None else round(p95)}


async def _system() -> dict:
    async with read_session() as session:
        outbox = await session.scalar(
            select(func.count()).where(
                OutboxEvent.published_at.is_(None), OutboxEvent.available_at <= func.now()
            )
        )
    async with get_redis().pipeline(transaction=False) as pipe:
        pipe.xlen(DISPATCH_DLQ)
        pipe.xlen(DISPATCH_STREAM)  # finished jobs are deleted, so the length is the backlog
        dlq, stream = await pipe.execute()
    return {
        "dlq_depth": dlq,
        "stream_backlog": stream,
        "outbox_backlog": outbox,
        "rate_limiter": "ok" if limiter_healthy() else "failing open",
    }


async def _positions(rider_ids: list) -> dict:
    """rider id -> (lat, lng, last seen); riders without a live heartbeat have no last seen."""
    if not rider_ids:
        return {}
    async with get_redis().pipeline(transaction=False) as pipe:
        pipe.geopos(GEO_KEY, *map(str, rider_ids))
        pipe.mget([heartbeat_key(r) for r in rider_ids])
        places, beats = await pipe.execute()
    return {
        rider: (float(place[1]), float(place[0]), float(beat) if beat else None)
        for rider, place, beat in zip(rider_ids, places, beats, strict=True)
        if place
    }


def _rider(rider: Rider, position: tuple | None, batched: bool) -> dict:
    lat, lng, seen = position or (None, None, None)
    if not rider.online or seen is None:
        status = "OFFLINE"
    else:
        status = "ON_DELIVERY" if rider.active_orders else "FREE"
    return {
        "id": rider.id,
        "name": rider.name,
        "status": status,
        "is_batched": batched,
        "active_orders": rider.active_orders,
        "capacity": rider.capacity,
        "lat": lat,
        "lng": lng,
        "last_seen": seen and datetime.fromtimestamp(seen, UTC),
    }


async def _live() -> dict:
    async with read_session() as session:
        rider_rows = list(
            await session.scalars(select(Rider).order_by(Rider.name).limit(MAX_RIDERS))
        )
        active = Order.status.not_in(list(TERMINAL))
        by_status = dict(
            (
                await session.execute(
                    select(Order.status, func.count()).where(active).group_by(Order.status)
                )
            ).all()
        )
        orders = list(
            await session.scalars(
                select(Order).where(active).order_by(Order.created_at.desc()).limit(MAX_ORDERS)
            )
        )
        restaurants = list(await session.scalars(select(Restaurant).limit(100)))
        offers = list(
            await session.scalars(
                select(DispatchOffer)
                .where(DispatchOffer.status == "PENDING", DispatchOffer.expires_at > func.now())
                .limit(MAX_ORDERS)
            )
        )
        events = list(
            await session.scalars(
                select(OrderEvent).order_by(OrderEvent.id.desc()).limit(MAX_EVENTS)
            )
        )
    positions = await _positions([r.id for r in rider_rows])
    # Two active orders on one trip: the later one points at the earlier one.
    active_ids = {o.id for o in orders}
    batched = {o.rider_id for o in orders if o.batch_order_id in active_ids}
    riders = [_rider(r, positions.get(r.id), r.id in batched) for r in rider_rows]
    return {
        "generated_at": datetime.now(UTC),
        "surge_multiplier": await current_surge(),
        "online_riders": sum(r["status"] != "OFFLINE" for r in riders),
        "active_orders": sum(by_status.values()),
        "orders_by_status": by_status,
        "riders": riders,
        "orders": orders,
        "restaurants": restaurants,
        "offers": offers,
        "events": events,
    }


async def overview() -> dict:
    async with _lock:
        live = await _cached("live", LIVE_TTL, _live)
        stats = await _cached("stats", STATS_TTL, _stats)
        system = await _cached("system", LIVE_TTL, _system)
    return {**live, "stats": stats, "system": system}

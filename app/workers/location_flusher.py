"""python -m app.workers.location_flusher: breadcrumbs to Postgres, plus table upkeep."""

import asyncio
from datetime import UTC, datetime
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import ResponseError
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import get_settings
from app.db import transaction
from app.metrics import LOCATIONS_FLUSHED
from app.models import RiderLocation
from app.redis_client import LOCATION_GROUP, LOCATION_STREAM, get_redis
from app.services.outbox import purge_published
from app.workers.base import loop, run_worker
from app.workers.dispatch_worker import ensure_group

BATCH = 2000
CONSUMER = "flusher"  # shared name: after a crash, the replacement re-reads what was pending


async def flush_locations(redis: Redis) -> int:
    """Move one batch. Returns 0 once the stream is drained."""
    try:
        # Entries left pending by a crash first, then new ones.
        for start in ("0", ">"):
            reply = await redis.xreadgroup(
                LOCATION_GROUP, CONSUMER, {LOCATION_STREAM: start}, count=BATCH
            )
            entries = [e for _, batch in reply or [] for e in batch]
            if entries:
                break
        else:
            return 0
    except ResponseError as exc:
        if "NOGROUP" not in str(exc):
            raise
        await ensure_group(redis, LOCATION_STREAM, LOCATION_GROUP)
        return 1

    rows = [
        {
            "stream_id": id,
            "created_at": datetime.fromtimestamp(int(id.split("-")[0]) / 1000, UTC),
            "rider_id": UUID(fields["rider_id"]),
            "lat": float(fields["lat"]),
            "lng": float(fields["lng"]),
        }
        for id, fields in entries
        if fields  # None when trimmed from the stream while pending
    ]
    if rows:
        async with transaction() as session:
            # The stream id is the primary key, so flushing a batch twice changes nothing.
            await session.execute(pg_insert(RiderLocation).on_conflict_do_nothing(), rows)
    ids = [id for id, _ in entries]
    async with redis.pipeline(transaction=True) as pipe:
        pipe.xack(LOCATION_STREAM, LOCATION_GROUP, *ids)
        pipe.xdel(LOCATION_STREAM, *ids)
        await pipe.execute()
    LOCATIONS_FLUSHED.inc(len(rows))
    return len(entries)


async def maintain_tables() -> int:
    async with transaction() as session:
        for table in ("order_events", "rider_location_history"):
            await session.execute(
                text("SELECT ensure_month_partitions(:table, 3)"), {"table": table}
            )
    return await purge_published()


async def main(stop: asyncio.Event) -> None:
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(
            loop(
                "flush",
                stop,
                lambda: flush_locations(get_redis()),
                get_settings().location_flush_seconds,
            )
        )
        tasks.create_task(loop("maintenance", stop, maintain_tables, 3600))


if __name__ == "__main__":
    run_worker("location_flusher", main)

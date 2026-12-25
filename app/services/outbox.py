"""Relay from outbox_events to Redis Streams.

Claim (commit), publish, mark (commit). The claim is a short lease rather than a lock held
during the XADD, so Redis being slow never pins a database transaction. A crash after XADD
publishes the row again once the lease runs out: at-least-once, and consumers are idempotent.
"""

import json
from datetime import timedelta

from redis.asyncio import Redis
from sqlalchemy import delete, func, or_, select, update

from app.config import get_settings
from app.db import read_session, transaction
from app.metrics import OUTBOX_BACKLOG, OUTBOX_FAILURES, OUTBOX_OLDEST, OUTBOX_PUBLISHED
from app.models import OutboxEvent


def _due():
    return (
        OutboxEvent.published_at.is_(None),
        OutboxEvent.available_at <= func.now(),
        or_(OutboxEvent.claimed_until.is_(None), OutboxEvent.claimed_until < func.now()),
    )


async def relay_batch(redis: Redis) -> int:
    s = get_settings()
    async with transaction() as session:
        claim = (
            select(OutboxEvent.id)
            .where(*_due())
            .order_by(OutboxEvent.available_at, OutboxEvent.id)
            .limit(s.outbox_batch_size)
            .with_for_update(skip_locked=True)
            # Materialized so the planner cannot re-run the LIMIT for every joined row.
            .cte("claim")
            .prefix_with("MATERIALIZED")
        )
        rows = (
            await session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.id.in_(select(claim.c.id)))
                .values(
                    claimed_until=func.now() + timedelta(seconds=s.outbox_lease_seconds),
                    attempts=OutboxEvent.attempts + 1,
                )
                .returning(
                    OutboxEvent.id,
                    OutboxEvent.stream,
                    OutboxEvent.type,
                    OutboxEvent.payload,
                    OutboxEvent.headers,
                )
                .execution_options(synchronize_session=False)
            )
        ).all()
    if not rows:
        return 0

    ids = [row.id for row in rows]
    try:
        async with redis.pipeline(transaction=False) as pipe:
            for row in sorted(rows, key=lambda r: r.id):
                pipe.xadd(
                    row.stream,
                    {
                        "event_id": row.id,
                        "type": row.type,
                        "payload": json.dumps(row.payload),
                        "headers": json.dumps(row.headers),
                        "attempt": 0,
                    },
                )
            await pipe.execute()
    except Exception:
        OUTBOX_FAILURES.inc()
        await _finish(ids, claimed_until=None)  # hand the rows back right away
        raise
    await _finish(ids, published_at=func.now())
    OUTBOX_PUBLISHED.inc(len(ids))
    return len(ids)


async def _finish(ids: list[int], **values) -> None:
    async with transaction() as session:
        await session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id.in_(ids))
            .values(**values)
            .execution_options(synchronize_session=False)
        )


async def observe_backlog() -> None:
    async with read_session() as session:
        count, oldest = (
            await session.execute(
                select(
                    func.count(),
                    func.extract("epoch", func.now() - func.min(OutboxEvent.available_at)),
                ).where(OutboxEvent.published_at.is_(None), OutboxEvent.available_at <= func.now())
            )
        ).one()
    OUTBOX_BACKLOG.set(count)
    OUTBOX_OLDEST.set(float(oldest or 0))


async def purge_published(batch: int = 5000) -> int:
    cutoff = func.now() - timedelta(days=get_settings().outbox_retention_days)
    async with transaction() as session:
        old = select(OutboxEvent.id).where(OutboxEvent.published_at < cutoff).limit(batch)
        result = await session.execute(
            delete(OutboxEvent)
            .where(OutboxEvent.id.in_(old))
            .execution_options(synchronize_session=False)
        )
        return result.rowcount

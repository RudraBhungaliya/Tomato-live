"""Audit log, transactional outbox, and post-commit notifications."""

import json
from datetime import timedelta
from typing import Any
from uuid import UUID

from redis.exceptions import RedisError
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.logs import describe, get_logger
from app.models import Order, OrderEvent, OutboxEvent
from app.redis_client import DISPATCH_STREAM, get_redis, order_channel, rider_channel
from app.state_machine import Role
from app.tracing import outgoing_headers

log = get_logger()

# Customers follow their order, not how riders were chosen.
INTERNAL_EVENTS = (
    "OFFER_SENT",
    "OFFER_EXPIRED",
    "OFFER_DECLINED",
    "DISPATCH_NO_RIDERS",
    "BATCH_ASSIGNED",  # names another customer's order
)


def notify(session: AsyncSession, channel: str, message: dict[str, Any]) -> None:
    session.info.setdefault("notify", []).append((channel, json.dumps(message)))


async def publish(messages: list[tuple[str, str]]) -> None:
    """Best effort: subscribers re-read Postgres on every wake-up and heartbeat."""
    try:
        async with get_redis().pipeline(transaction=False) as pipe:
            for channel, body in messages:
                pipe.publish(channel, body)
            await pipe.execute()
    except (RedisError, OSError) as exc:
        log.warning("publish_failed", error=describe(exc), messages=len(messages))


async def record_event(
    session: AsyncSession, order: Order, type: str, actor: str, data: dict | None = None
) -> None:
    """Append to order_events. The caller must hold the order row lock.

    That lock is what makes ids for one order commit in order, so SSE clients can
    resume from Last-Event-ID without missing anything.
    """
    await session.execute(
        insert(OrderEvent).values(
            order_id=order.id, type=type, status=order.status, actor=actor, data=data or {}
        )
    )
    notify(session, order_channel(order.id), {"type": type})


def notify_rider(session: AsyncSession, rider_id: UUID) -> None:
    notify(session, rider_channel(rider_id), {"type": "offers"})


async def enqueue_dispatch(
    session: AsyncSession, order_id: UUID, reason: str, delay_seconds: float = 0
) -> None:
    """Queue a dispatch job in the same transaction as the change that needs it."""
    await session.execute(
        insert(OutboxEvent).values(
            stream=DISPATCH_STREAM,
            type="dispatch.requested",
            payload={"order_id": str(order_id), "reason": reason},
            headers=outgoing_headers(),
            available_at=func.now() + timedelta(seconds=delay_seconds),
        )
    )


def visible_events(events: list[OrderEvent], role: Role) -> list[OrderEvent]:
    if role in (Role.CUSTOMER, Role.RIDER):
        return [e for e in events if e.type not in INTERNAL_EVENTS]
    return events


async def events_after(
    session: AsyncSession, order: Order, after_id: int, role: Role, limit: int = 500
) -> list[OrderEvent]:
    query = (
        select(OrderEvent)
        .where(
            OrderEvent.order_id == order.id,
            OrderEvent.id > after_id,
            OrderEvent.created_at >= order.created_at,  # lets Postgres skip older partitions
        )
        .order_by(OrderEvent.id)
        .limit(limit)
    )
    if role in (Role.CUSTOMER, Role.RIDER):
        query = query.where(OrderEvent.type.not_in(INTERNAL_EVENTS))
    return list(await session.scalars(query))

"""SSE gateway.

One Redis Pub/Sub connection per process fans out to every local stream. Pub/Sub messages
are only wake-ups: each stream then reads what it has not sent yet from Postgres. A lost
message therefore delays an event until the next heartbeat but can never lose it.
"""

import asyncio
import json
import random
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi.encoders import jsonable_encoder
from redis.exceptions import RedisError
from sqlalchemy import func, select

from app.config import get_settings
from app.db import read_session
from app.logs import describe, get_logger
from app.metrics import SSE_ACTIVE
from app.models import OrderEvent
from app.redis_client import make_redis, order_channel, rider_channel, rider_location_channel
from app.schemas import OrderEventOut, OrderOut, Overview
from app.security import Principal
from app.services.dispatch import open_offers
from app.services.eta import eta_fields, pickup_point
from app.services.events import events_after
from app.services.locations import last_position
from app.services.orders import get_order
from app.services.overview import overview
from app.state_machine import TERMINAL

log = get_logger()
CONTROL_CHANNEL = "sse:control"  # keeps the subscriber connection open with no clients
QUEUE_SIZE = 100
OPS_PUSH_SECONDS = 1.0
CLOSE = object()


class Subscription:
    def __init__(self, hub: "Hub"):
        self._hub = hub
        self.channels: set[str] = set()
        self.queue: asyncio.Queue = asyncio.Queue(QUEUE_SIZE)

    async def add(self, channel: str) -> None:
        if channel not in self.channels:
            self.channels.add(channel)
            await self._hub.attach(channel, self)

    def push(self, item) -> None:
        if self.queue.full():
            # A slow reader only needs the latest: older items are wake-ups or positions.
            self.queue.get_nowait()
        self.queue.put_nowait(item)

    async def next(self, seconds: float):
        """The next (channel, message), CLOSE, or None after `seconds` of silence."""
        try:
            item = await asyncio.wait_for(self.queue.get(), seconds)
        except TimeoutError:
            item = None
        # Checked here too, because later messages may have pushed CLOSE out of the queue.
        return CLOSE if self._hub.draining else item


class Hub:
    def __init__(self) -> None:
        self._subs: dict[str, set[Subscription]] = defaultdict(set)
        self._open: set[Subscription] = set()
        self._task: asyncio.Task | None = None
        self.draining = False

    async def start(self) -> None:
        self._redis = make_redis(read_timeout=None)
        self._pubsub = self._redis.pubsub(ignore_subscribe_messages=True)
        self._task = asyncio.create_task(self._pump())

    async def stop(self) -> None:
        self.drain()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            await self._pubsub.aclose()
            await self._redis.aclose()

    def drain(self) -> None:
        self.draining = True
        for sub in self._open:
            sub.push(CLOSE)

    async def _pump(self) -> None:
        subscribed = False
        while True:
            try:
                if not subscribed:
                    # Includes channels attached while Redis was unreachable.
                    await self._pubsub.subscribe(CONTROL_CHANNEL, *self._subs)
                    subscribed = True
                message = await self._pubsub.get_message(timeout=30)
                if message:
                    for sub in list(self._subs.get(message["channel"], ())):
                        sub.push((message["channel"], message["data"]))
            except (RedisError, OSError) as exc:
                subscribed = False
                log.warning("pubsub_disconnected", error=describe(exc))
                await asyncio.sleep(random.uniform(0.5, 1.5))

    async def attach(self, channel: str, sub: Subscription) -> None:
        first = not self._subs[channel]
        self._subs[channel].add(sub)
        if first:
            try:
                await self._pubsub.subscribe(channel)
            except (RedisError, OSError):
                pass  # _pump resubscribes to everything once Redis is back

    async def _detach(self, sub: Subscription) -> None:
        for channel in sub.channels:
            self._subs[channel].discard(sub)
            if not self._subs[channel]:
                del self._subs[channel]
                try:
                    await self._pubsub.unsubscribe(channel)
                except (RedisError, OSError):
                    pass

    @asynccontextmanager
    async def open(self, kind: str) -> AsyncIterator[Subscription]:
        sub = Subscription(self)
        self._open.add(sub)
        SSE_ACTIVE.labels(kind).inc()
        try:
            if self.draining:
                sub.push(CLOSE)
            yield sub
        finally:
            self._open.discard(sub)
            SSE_ACTIVE.labels(kind).dec()
            await self._detach(sub)


hub = Hub()


def frame(event: str, data, id: int | None = None) -> str:
    head = f"id: {id}\n" if id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(jsonable_encoder(data))}\n\n"


def closing_frame() -> str:
    """Spread reconnects out so a deploy does not send every client back at once."""
    return f"retry: {random.randint(500, 5000)}\n" + frame("server_shutdown", {})


async def _known_position(rider_id: UUID):
    try:
        return await last_position(rider_id)
    except (RedisError, OSError):
        return None  # the next ping will bring it


async def ops_stream(principal: Principal) -> AsyncIterator[str]:
    """The ops overview, pushed every second."""
    async with hub.open("ops") as sub:
        while True:
            yield frame("overview", Overview.model_validate(await overview(), from_attributes=True))
            if await sub.next(OPS_PUSH_SECONDS) is CLOSE or time.time() >= principal.expires_at:
                yield closing_frame()
                return


async def order_stream(
    order_id: UUID, principal: Principal, last_event_id: int | None
) -> AsyncIterator[str]:
    heartbeat = get_settings().sse_heartbeat_seconds
    async with hub.open("order") as sub:
        # Subscribe before reading, so nothing falls between the snapshot and the first wake-up.
        await sub.add(order_channel(order_id))
        following = False
        async with read_session() as session:
            pickup = await pickup_point(session, order_id)
            if last_event_id is None:
                last_event_id = await session.scalar(
                    select(func.coalesce(func.max(OrderEvent.id), 0)).where(
                        OrderEvent.order_id == order_id
                    )
                )
                order = await get_order(session, order_id, principal)
                yield frame("snapshot", OrderOut.model_validate(order), last_event_id)
        while True:
            async with read_session() as session:
                order = await get_order(session, order_id, principal)
                events = await events_after(session, order, last_event_id, principal.role)
            for event in events:
                last_event_id = event.id
                yield frame("order", OrderEventOut.model_validate(event), event.id)
            if order.status in TERMINAL:
                yield frame("end", {"status": order.status})
                return
            if order.rider_id and not following:
                following = True
                await sub.add(rider_location_channel(order.rider_id))
                if known := await _known_position(order.rider_id):
                    (lat, lng), speed = known
                    known = {"rider_id": order.rider_id, "lat": lat, "lng": lng}
                    yield frame("location", {**known, **eta_fields(order, pickup, lat, lng, speed)})

            while True:  # positions are forwarded as they are; anything else re-reads the log
                item = await sub.next(heartbeat)
                if item is CLOSE or time.time() >= principal.expires_at:
                    yield closing_frame()
                    return
                if item is None:
                    yield ": keep-alive\n\n"
                    break
                channel, data = item
                if channel == order_channel(order_id):
                    break
                ping = json.loads(data)
                eta = eta_fields(order, pickup, ping["lat"], ping["lng"], ping["speed_kmh"])
                yield frame("location", {**ping, **eta})


async def rider_stream(rider_id: UUID, principal: Principal) -> AsyncIterator[str]:
    """Sends the rider's full list of open offers whenever it changes."""
    from app.routes.riders import offer_out

    heartbeat = get_settings().sse_heartbeat_seconds
    async with hub.open("rider") as sub:
        await sub.add(rider_channel(rider_id))
        sent = None
        while True:
            offers = [offer_out(*row) for row in await open_offers(rider_id)]
            current = [o.id for o in offers]
            if current != sent:
                yield frame("offers", offers)
                sent = current
            item = await sub.next(heartbeat)
            if item is CLOSE or time.time() >= principal.expires_at:
                yield closing_frame()
                return
            if item is None:
                yield ": keep-alive\n\n"

"""python -m app.workers.dispatch_worker: consumes stream:dispatch.

A message leaves the stream in exactly one of three ways: handled, moved to the retry set
with a delay, or moved to the dead letter queue. If the worker dies, or Redis is unreachable
while recording the outcome, the message stays pending and another worker claims it.
"""

import asyncio
import json
import os
import socket
import time
from collections.abc import Awaitable, Callable
from functools import partial
from uuid import UUID, uuid4

from opentelemetry.trace import SpanKind
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from app.config import get_settings
from app.logs import bind_request, describe, get_logger
from app.metrics import DISPATCH_RESULTS, DLQ_SIZE, STREAM_LAG, STREAM_PENDING
from app.redis_client import (
    DISPATCH_DLQ,
    DISPATCH_GROUP,
    DISPATCH_RETRY,
    DISPATCH_STREAM,
    make_redis,
)
from app.services.dispatch import dispatch_order
from app.tracing import extract, tracer
from app.workers.base import backoff, loop, run_worker

log = get_logger()
BLOCK_MS = 1000
DLQ_CAP = 100_000
IDLE_CONSUMER_MS = 3600 * 1000

# Moves due retries back to the stream. One script, so a crash cannot drop a message.
PROMOTE = """
local due = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1], 'LIMIT', 0, 100)
for _, member in ipairs(due) do
    local m = cjson.decode(member)
    redis.call('XADD', KEYS[2], '*', 'event_id', m.event_id, 'type', m.type,
        'payload', m.payload, 'headers', m.headers, 'attempt', m.attempt)
    redis.call('ZREM', KEYS[1], member)
end
return #due
"""


async def ensure_group(redis: Redis, stream: str, group: str) -> None:
    try:
        # From the beginning, so messages published before the first worker are not skipped.
        await redis.xgroup_create(stream, group, id="0", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


class DispatchConsumer:
    def __init__(self, redis: Redis, name: str | None = None):
        self.redis = redis
        self.name = name or f"{socket.gethostname()}-{os.getpid()}-{uuid4().hex[:6]}"

    async def with_group(self, step: Callable[[], Awaitable[int | None]]) -> int | None:
        """Create the consumer group when it is missing: first start, or Redis was wiped."""
        try:
            return await step()
        except ResponseError as exc:
            if not str(exc).startswith("NOGROUP") and "no such key" not in str(exc):
                raise
            await ensure_group(self.redis, DISPATCH_STREAM, DISPATCH_GROUP)
            return 1

    async def consume(self) -> int:
        batches = await self.redis.xreadgroup(
            DISPATCH_GROUP,
            self.name,
            {DISPATCH_STREAM: ">"},
            count=get_settings().dispatch_concurrency,
            block=BLOCK_MS,
        )
        messages = [m for _, batch in batches or [] for m in batch]
        await asyncio.gather(*(self.handle(id, fields) for id, fields in messages))
        return 1  # the blocking read already waited

    async def reclaim(self) -> int:
        """Take over messages whose worker stopped before finishing them."""
        s = get_settings()
        _, messages, *_ = await self.redis.xautoclaim(
            DISPATCH_STREAM,
            DISPATCH_GROUP,
            self.name,
            min_idle_time=s.dispatch_claim_idle_ms,
            count=s.dispatch_concurrency,
        )
        for id, fields in messages:
            if not fields:
                continue
            pending = await self.redis.xpending_range(
                DISPATCH_STREAM, DISPATCH_GROUP, min=id, max=id, count=1
            )
            deliveries = pending[0]["times_delivered"] if pending else 1
            if deliveries > s.dispatch_max_retries + 1:
                # It never fails cleanly, it takes the worker down with it.
                await self.dead_letter(id, fields, f"abandoned after {deliveries} deliveries")
            else:
                log.info("message_reclaimed", message_id=id, deliveries=deliveries)
                await self.handle(id, fields)
        return len(messages)

    async def handle(self, id: str, fields: dict[str, str]) -> None:
        try:
            headers = json.loads(fields["headers"])
            order_id = UUID(json.loads(fields["payload"])["order_id"])
            attempt = int(fields["attempt"])
        except (KeyError, ValueError, TypeError) as exc:
            return await self.dead_letter(id, fields, f"malformed message: {describe(exc)}")

        bind_request(headers.get("request_id", uuid4().hex), order_id=str(order_id))
        with tracer.start_as_current_span(
            "dispatch_order", context=extract(headers), kind=SpanKind.CONSUMER
        ):
            try:
                result = await dispatch_order(order_id)
            except Exception as exc:
                DISPATCH_RESULTS.labels("error").inc()
                log.error("dispatch_failed", attempt=attempt, error=describe(exc))
                return await self.retry_later(id, fields, attempt + 1, describe(exc))
        DISPATCH_RESULTS.labels(result).inc()
        log.info("dispatched", result=result, attempt=attempt)
        async with self.redis.pipeline(transaction=True) as pipe:
            self._remove(pipe, id)
            await pipe.execute()

    def _remove(self, pipe, id: str) -> None:
        pipe.xack(DISPATCH_STREAM, DISPATCH_GROUP, id)
        pipe.xdel(DISPATCH_STREAM, id)  # a finished job has no readers left

    async def retry_later(self, id: str, fields: dict, attempt: int, error: str) -> None:
        s = get_settings()
        if attempt > s.dispatch_max_retries:
            return await self.dead_letter(id, fields, error)
        due = time.time() + backoff(attempt, s.dispatch_retry_base_seconds)
        member = json.dumps({**fields, "attempt": str(attempt)})
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.zadd(DISPATCH_RETRY, {member: due})
            self._remove(pipe, id)
            await pipe.execute()

    async def dead_letter(self, id: str, fields: dict, error: str) -> None:
        DISPATCH_RESULTS.labels("dead_lettered").inc()
        log.error("dead_lettered", message_id=id, error=error, fields=fields)
        entry = {**fields, "error": error[:500], "failed_at": time.time()}
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.xadd(DISPATCH_DLQ, entry, maxlen=DLQ_CAP, approximate=True)
            self._remove(pipe, id)
            await pipe.execute()

    async def promote_retries(self) -> int:
        return await self.redis.eval(PROMOTE, 2, DISPATCH_RETRY, DISPATCH_STREAM, time.time())

    async def observe(self) -> None:
        for group in await self.redis.xinfo_groups(DISPATCH_STREAM):
            if group["name"] == DISPATCH_GROUP:
                lag = group.get("lag")
                if lag is None:  # Redis cannot compute it after some deletions
                    lag = max(await self.redis.xlen(DISPATCH_STREAM) - group["pending"], 0)
                STREAM_LAG.labels(DISPATCH_STREAM).set(lag)
                STREAM_PENDING.labels(DISPATCH_STREAM).set(group["pending"])
        DLQ_SIZE.set(await self.redis.xlen(DISPATCH_DLQ))
        for consumer in await self.redis.xinfo_consumers(DISPATCH_STREAM, DISPATCH_GROUP):
            if consumer["pending"] == 0 and consumer["idle"] > IDLE_CONSUMER_MS:
                await self.redis.xgroup_delconsumer(
                    DISPATCH_STREAM, DISPATCH_GROUP, consumer["name"]
                )


async def main(stop: asyncio.Event) -> None:
    redis = make_redis(read_timeout=BLOCK_MS / 1000 + 5)  # must outlast the blocking read
    consumer = DispatchConsumer(redis)
    guarded = consumer.with_group
    try:
        async with asyncio.TaskGroup() as tasks:
            # Each loop finishes its current step before noticing the stop signal.
            tasks.create_task(loop("consume", stop, partial(guarded, consumer.consume), 0))
            tasks.create_task(loop("reclaim", stop, partial(guarded, consumer.reclaim), 5))
            tasks.create_task(loop("retries", stop, consumer.promote_retries, 0.25))
            tasks.create_task(loop("observe", stop, partial(guarded, consumer.observe), 5))
    finally:
        await redis.aclose()


if __name__ == "__main__":
    run_worker("dispatch_worker", main)

"""No dispatch is lost, whichever component fails and whenever it does."""

import asyncio
import json
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app import cli
from app.redis_client import (
    DISPATCH_DLQ,
    DISPATCH_GROUP,
    DISPATCH_RETRY,
    DISPATCH_STREAM,
    LOCATION_STREAM,
    get_redis,
)
from app.services import outbox
from app.services.outbox import purge_published, relay_batch
from app.workers import dispatch_worker
from app.workers.dispatch_worker import DispatchConsumer, ensure_group
from app.workers.location_flusher import flush_locations
from tests.helpers import auth
from tests.sql import execute, scalar

UNPUBLISHED = "SELECT count(*) FROM outbox_events WHERE published_at IS NULL"
DEAD_REDIS = "redis://127.0.0.1:1/0"


async def consumer(name: str) -> DispatchConsumer:
    await ensure_group(get_redis(), DISPATCH_STREAM, DISPATCH_GROUP)
    return DispatchConsumer(get_redis(), name)


async def read_without_finishing(worker: DispatchConsumer) -> tuple[str, dict]:
    """What a worker that dies right after receiving a message leaves behind."""
    reply = await get_redis().xreadgroup(DISPATCH_GROUP, worker.name, {DISPATCH_STREAM: ">"})
    return reply[0][1][0]


@pytest.fixture
async def located(world):
    for rider in world.riders:
        await world.locate(rider)
    return world


async def test_ready_and_its_outbox_row_commit_together(world):
    order = await world.ready_order()
    assert await scalar("SELECT payload->>'order_id' FROM outbox_events") == order["id"]


async def test_order_becomes_ready_and_is_dispatched_after_a_redis_outage(located, monkeypatch):
    async with Redis.from_url(DEAD_REDIS) as dead:
        with monkeypatch.context() as outage:
            for module in ("app.services.events", "app.ratelimit"):
                outage.setattr(f"{module}.get_redis", lambda: dead)
            order = await located.ready_order()  # every request still succeeds
        assert order["status"] == "READY"
        with pytest.raises((RedisError, OSError)):
            await relay_batch(dead)
    assert await scalar(UNPUBLISHED) == 1

    assert await relay_batch(get_redis()) == 1  # Redis is back
    assert await scalar(UNPUBLISHED) == 0
    await (await consumer("w1")).consume()
    assert len(await located.offers(located.riders[0])) == 1


async def test_relay_crash_after_publishing_does_not_duplicate_offers(located, monkeypatch):
    await located.ready_order()

    async def crash(*_, **__):
        raise RuntimeError("killed before marking the row")

    with monkeypatch.context() as broken:
        broken.setattr(outbox, "_finish", crash)
        with pytest.raises(RuntimeError):
            await relay_batch(get_redis())
    assert await relay_batch(get_redis()) == 0  # still leased
    await execute("UPDATE outbox_events SET claimed_until = now() - interval '1 s'")
    assert await relay_batch(get_redis()) == 1
    assert await get_redis().xlen(DISPATCH_STREAM) == 2

    await (await consumer("w1")).consume()
    assert await scalar("SELECT count(*) FROM dispatch_offers") == 3
    assert await scalar("SELECT max(round) FROM dispatch_offers") == 1


async def test_concurrent_relays_publish_each_row_once(world):
    for _ in range(8):
        await world.ready_order()
    counts = await asyncio.gather(*(relay_batch(get_redis()) for _ in range(5)))
    assert sum(counts) == 8
    assert await get_redis().xlen(DISPATCH_STREAM) == 8


async def test_delayed_rows_wait_until_they_are_due(world):
    await world.ready_order()
    await execute("UPDATE outbox_events SET available_at = now() + interval '1 h'")
    assert await relay_batch(get_redis()) == 0


async def test_message_of_a_crashed_worker_is_reclaimed(located, settings):
    await located.ready_order()
    await relay_batch(get_redis())
    crashed, healthy = await consumer("crashed"), await consumer("healthy")
    await read_without_finishing(crashed)

    assert await healthy.reclaim() == 0  # not idle for long enough yet
    settings(dispatch_claim_idle_ms=0)
    assert await healthy.reclaim() == 1
    assert len(await located.offers(located.riders[0])) == 1
    assert (await get_redis().xpending(DISPATCH_STREAM, DISPATCH_GROUP))["pending"] == 0
    assert await get_redis().xlen(DISPATCH_STREAM) == 0


async def test_failing_job_is_retried_then_dead_lettered_then_replayed(
    located, settings, monkeypatch, capsys
):
    settings(dispatch_retry_base_seconds=0)
    await located.ready_order()
    await relay_batch(get_redis())
    worker, redis = await consumer("w1"), get_redis()
    calls = 0

    async def broken(_):
        nonlocal calls
        calls += 1
        raise RuntimeError("boom")

    with monkeypatch.context() as failing:
        failing.setattr(dispatch_worker, "dispatch_order", broken)
        await worker.consume()
        for _ in range(5):
            assert await redis.zcard(DISPATCH_RETRY) == 1
            assert await worker.promote_retries() == 1
            await worker.consume()

    assert calls == 6  # the first attempt and five retries
    assert await redis.zcard(DISPATCH_RETRY) == 0
    [(_, dead)] = await redis.xrange(DISPATCH_DLQ)
    assert "boom" in dead["error"]

    await cli.dlq_replay()
    assert await redis.xlen(DISPATCH_DLQ) == 0
    await worker.consume()
    assert len(await located.offers(located.riders[0])) == 1


async def test_retries_wait_for_their_backoff(located, monkeypatch):
    await located.ready_order()
    await relay_batch(get_redis())
    worker = await consumer("w1")

    async def broken(_):
        raise RuntimeError("boom")

    monkeypatch.setattr(dispatch_worker, "dispatch_order", broken)
    await worker.consume()
    assert await worker.promote_retries() == 0


async def test_message_that_keeps_killing_workers_is_dead_lettered(located, settings):
    settings(dispatch_claim_idle_ms=0, dispatch_max_retries=2)
    await located.ready_order()
    await relay_batch(get_redis())
    redis = get_redis()
    await read_without_finishing(await consumer("w0"))
    for n in range(1, 3):
        await redis.xautoclaim(DISPATCH_STREAM, DISPATCH_GROUP, f"w{n}", 0)
    await (await consumer("last")).reclaim()
    assert await redis.xlen(DISPATCH_DLQ) == 1


async def test_malformed_message_goes_straight_to_the_dlq():
    worker, redis = await consumer("w1"), get_redis()
    await redis.xadd(DISPATCH_STREAM, {"payload": "not json"})
    await worker.consume()
    assert await redis.xlen(DISPATCH_DLQ) == 1


async def test_worker_recovers_when_redis_loses_the_group(located):
    worker = await consumer("w1")
    await get_redis().delete(DISPATCH_STREAM)
    await located.ready_order()
    await relay_batch(get_redis())
    for step in (worker.observe, worker.reclaim, worker.consume):
        await get_redis().xgroup_destroy(DISPATCH_STREAM, DISPATCH_GROUP)
        assert await worker.with_group(step) == 1  # recreated instead of failing
    await worker.consume()
    assert len(await located.offers(located.riders[0])) == 1


async def test_request_id_travels_from_http_to_the_stream(world):
    order = await world.ready_order()
    await execute("DELETE FROM outbox_events")
    await execute("UPDATE orders SET status = 'PREPARING' WHERE id = :id", id=order["id"])
    await world.client.patch(
        f"/api/orders/{order['id']}/status",
        json={"status": "READY"},
        headers={**auth(world.restaurant), "X-Request-ID": "trace-me-123"},
    )
    await relay_batch(get_redis())
    [(_, fields)] = await get_redis().xrange(DISPATCH_STREAM)
    assert json.loads(fields["headers"])["request_id"] == "trace-me-123"


async def test_old_published_rows_are_purged(world):
    await world.ready_order()
    await relay_batch(get_redis())
    assert await purge_published() == 0
    await execute("UPDATE outbox_events SET published_at = now() - interval '30 days'")
    await world.ready_order()  # unpublished rows are never purged
    assert await purge_published() == 1
    assert await scalar(UNPUBLISHED) == 1


async def test_breadcrumbs_are_flushed_exactly_once(located):
    redis = get_redis()
    await flush_locations(redis)  # creates the group
    assert await flush_locations(redis) == 3
    assert await flush_locations(redis) == 0
    assert await redis.xlen(LOCATION_STREAM) == 0
    # A crash after the commit but before the ack makes the same ids appear again.
    entry = {"rider_id": str(uuid4()), "lat": 1, "lng": 1}
    for _ in range(2):
        await redis.delete(LOCATION_STREAM)
        await redis.xadd(LOCATION_STREAM, entry, id="1-1")
        await flush_locations(redis)  # recreates the group
        assert await flush_locations(redis) == 1
    assert await scalar("SELECT count(*) FROM rider_location_history") == 4

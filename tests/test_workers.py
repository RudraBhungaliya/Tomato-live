"""The real worker processes, end to end, including how they stop."""

import asyncio
import os
import signal
import sys

import pytest

from tests.helpers import World
from tests.sql import scalar

WORKERS = ["outbox_relay", "dispatch_worker", "offer_reaper", "location_flusher"]


@pytest.fixture
async def workers(clean):
    env = {
        **os.environ,
        "WORKER_METRICS_PORT": "0",
        "OFFER_TTL_SECONDS": "2",
        "LOCATION_FLUSH_SECONDS": "0.5",
    }
    processes = [
        await asyncio.create_subprocess_exec(sys.executable, "-m", f"app.workers.{w}", env=env)
        for w in WORKERS
    ]
    yield processes
    for process in processes:
        if process.returncode is None:
            process.kill()
        await process.wait()


async def eventually(check, seconds=15):
    async with asyncio.timeout(seconds):
        while not (result := await check()):
            await asyncio.sleep(0.1)
        return result


async def test_order_is_dispatched_expired_and_redispatched(workers, client):
    world = await World.create(client)
    for rider in world.riders:
        await world.locate(rider)
    order = await world.ready_order()

    rounds = "SELECT coalesce(max(round), 0) FROM dispatch_offers"

    async def second_round():  # nobody answers the first one
        return await scalar(rounds) >= 2

    await eventually(second_round)
    rider = world.riders[0]
    [offer] = await eventually(lambda: world.offers(rider))
    assert (await world.accept(rider, offer)).status_code == 200
    assert (await world.get(order))["rider_id"] == rider["id"]

    async def flushed():
        return await scalar("SELECT count(*) FROM rider_location_history") >= 3

    await eventually(flushed)

    for process in workers:
        process.send_signal(signal.SIGTERM)
    async with asyncio.timeout(10):
        assert [await p.wait() for p in workers] == [0, 0, 0, 0]

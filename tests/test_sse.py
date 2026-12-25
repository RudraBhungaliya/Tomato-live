"""Streaming and graceful shutdown need a real server, so this starts uvicorn."""

import asyncio
import json
import signal
import socket
import sys
from contextlib import asynccontextmanager
from uuid import UUID

import httpx
import pytest

from app.services.dispatch import dispatch_order
from tests.helpers import World, auth


@asynccontextmanager
async def running_server():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)
    )
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
        for _ in range(100):
            try:
                await client.get("/health/live")
                break
            except httpx.TransportError:
                await asyncio.sleep(0.1)
        yield client, process
    if process.returncode is None:
        process.kill()
    await process.wait()


@pytest.fixture
async def server(clean):
    async with running_server() as running:
        yield running


class Stream:
    def __init__(self, response):
        self._lines = response.aiter_lines()

    async def next(self) -> dict:
        """The next event, skipping keep-alives."""
        event = {}
        async with asyncio.timeout(10):
            async for line in self._lines:
                if not line and "event" in event:
                    return event
                key, _, value = line.partition(": ")
                if key:
                    event[key] = json.loads(value) if key == "data" else value
        raise EOFError


async def test_customer_follows_an_order_live(server):
    client, _ = server
    world = await World.create(client)
    for rider in world.riders:
        await world.locate(rider)
    order = await world.place()
    url = f"/api/orders/{order['id']}/track"
    async with client.stream("GET", url, headers=auth(world.customer)) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        stream = Stream(response)
        snapshot = await stream.next()
        assert (snapshot["event"], snapshot["data"]["status"]) == ("snapshot", "PLACED")
        latest = await stream.next()
        assert (latest["event"], latest["data"]["status"]) == ("status", "PLACED")
        assert 'sse_active_connections{kind="order"} 1.0' in (await client.get("/metrics")).text

        await world.webhook(world.payment(order))
        await world.set_status(order, "ACCEPTED")
        await world.set_status(order, "READY")
        await dispatch_order(UUID(order["id"]))
        rider = world.riders[0]
        await world.accept(rider, (await world.offers(rider))[0])
        types = [(await stream.next())["data"]["type"] for _ in range(4)]
        assert types == ["PAYMENT_SUCCEEDED", "ORDER_ACCEPTED", "ORDER_READY", "OFFER_ACCEPTED"]

        # The rider's last known position is sent at once, then every ping.
        for offset in (None, 0.002):
            if offset:
                await world.locate(rider, offset)
            location = await stream.next()
            assert location["event"] == "location"
            assert location["data"]["rider_id"] == rider["id"]
            assert 0 < location["data"]["distance_km"] < 5
            assert location["data"]["eta_seconds"] > 0

        await world.set_status(order, "PICKED_UP", rider)
        await world.set_status(order, "DELIVERED", rider)
        events = [await stream.next() for _ in range(3)]
        assert [e["event"] for e in events] == ["status", "status", "end"]

    # A client that dropped after the first status gets everything it missed, once.
    missed_from = {**auth(world.customer), "Last-Event-ID": latest["id"]}
    async with client.stream("GET", url, headers=missed_from) as response:
        stream = Stream(response)
        replay = [await stream.next() for _ in range(7)]
    assert [e["data"].get("type") for e in replay] == [
        "PAYMENT_SUCCEEDED",
        "ORDER_ACCEPTED",
        "ORDER_READY",
        "OFFER_ACCEPTED",
        "ORDER_PICKED_UP",
        "ORDER_DELIVERED",
        None,
    ]


async def test_rider_offers_are_pushed(server):
    client, _ = server
    world = await World.create(client, riders=1)
    [rider] = world.riders
    await world.locate(rider)
    url = f"/api/riders/{rider['id']}/offers/stream"
    async with client.stream("GET", url, params={"access_token": rider["token"]}) as response:
        stream = Stream(response)
        assert (await stream.next())["data"] == []
        order = await world.ready_order()
        await dispatch_order(UUID(order["id"]))
        pushed = await stream.next()
        assert [o["order_id"] for o in pushed["data"]] == [order["id"]]
        await world.accept(rider, pushed["data"][0])
        assert (await stream.next())["data"] == []


async def test_sigterm_closes_streams_and_exits_quickly(server):
    client, process = server
    world = await World.create(client)
    order = await world.place()
    url = f"/api/orders/{order['id']}/track"
    async with client.stream("GET", url, headers=auth(world.customer)) as response:
        stream = Stream(response)
        assert [(await stream.next())["event"] for _ in range(2)] == ["snapshot", "status"]
        process.send_signal(signal.SIGTERM)
        goodbye = await stream.next()
        assert goodbye["event"] == "server_shutdown"
        assert 500 <= int(goodbye["retry"]) <= 5000
    async with asyncio.timeout(5):
        await process.wait()


async def test_one_process_can_run_everything(clean, monkeypatch):
    """WORKERS_IN_API: READY leads to an offer, and SIGTERM still exits cleanly."""
    monkeypatch.setenv("WORKERS_IN_API", "true")
    async with running_server() as (client, process):
        world = await World.create(client, riders=1)
        [rider] = world.riders
        await world.locate(rider)
        order = await world.ready_order()
        async with asyncio.timeout(10):
            while not (offers := await world.offers(rider)):
                await asyncio.sleep(0.1)
        assert offers[0]["order_id"] == order["id"]
        process.send_signal(signal.SIGTERM)
        async with asyncio.timeout(10):
            assert await process.wait() in (0, -signal.SIGTERM)

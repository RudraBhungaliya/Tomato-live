"""Concurrency guarantees, exercised through the real API against real Postgres."""

import asyncio
from collections import Counter
from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError

from app.services.dispatch import dispatch_order, expire_offers, rescue_stuck_orders
from tests.helpers import World, auth
from tests.sql import execute, fetch, scalar

RACERS = 25


def code(response) -> str:
    return "WON" if response.status_code == 200 else response.json()["error"]["code"]


async def test_exactly_one_of_many_riders_wins(client, settings):
    settings(dispatch_fanout=RACERS)
    world = await World.create(client, riders=RACERS)
    order = await world.offered_order()
    offers = [(await world.offers(r))[0] for r in world.riders]

    responses = await asyncio.gather(
        *(world.accept(r, o) for r, o in zip(world.riders, offers, strict=True))
    )

    assert Counter(map(code, responses)) == {"WON": 1, "ORDER_ALREADY_ASSIGNED": RACERS - 1}
    assert {r.status_code for r in responses} == {200, 409}
    winner = next(r.json()["rider_id"] for r in responses if r.status_code == 200)
    assert (await world.get(order))["rider_id"] == winner
    assert dict(await fetch("SELECT status, count(*) FROM dispatch_offers GROUP BY 1")) == {
        "ACCEPTED": 1,
        "SUPERSEDED": RACERS - 1,
    }
    assert await scalar("SELECT sum(active_orders) FROM riders") == 1


async def test_rider_cannot_exceed_capacity_by_accepting_in_parallel(client, settings):
    settings(dispatch_fanout=1)
    world = await World.create(client, riders=1)
    await execute("UPDATE riders SET capacity = 5")
    for _ in range(5):
        await world.offered_order()
    await execute("UPDATE riders SET capacity = 2")
    [rider] = world.riders
    responses = await asyncio.gather(*(world.accept(rider, o) for o in await world.offers(rider)))
    outcomes = Counter(map(code, responses))
    assert outcomes.pop("WON") == 2
    assert set(outcomes) <= {"RIDER_AT_CAPACITY", "OFFER_EXPIRED"}
    assert await scalar("SELECT active_orders FROM riders") == 2


async def test_orders_waiting_on_a_rider_who_fills_up_move_on_at_once(client):
    world = await World.create(client, riders=1)
    [rider] = world.riders
    await execute("UPDATE riders SET capacity = 2")
    for _ in range(2):
        await world.offered_order()
    await execute("UPDATE riders SET capacity = 1")
    first, second = await world.offers(rider)
    assert (await world.accept(rider, first)).status_code == 200
    assert await world.offers(rider) == []
    assert await expire_offers() == 1  # without waiting for the 30 second timeout
    assert (
        await scalar("SELECT payload->>'order_id' FROM outbox_events WHERE published_at IS NULL")
        == second["order_id"]
    )


async def test_retrying_an_accept_returns_the_same_result(world):
    await world.offered_order()
    rider = world.riders[0]
    [offer] = await world.offers(rider)
    responses = await asyncio.gather(*(world.accept(rider, offer) for _ in range(5)))
    assert {code(r) for r in responses} == {"WON"}
    assert await scalar("SELECT sum(active_orders) FROM riders") == 1


async def test_late_accept_is_rejected_even_before_the_reaper_runs(world):
    order = await world.offered_order()
    rider = world.riders[0]
    [offer] = await world.offers(rider)
    await execute("UPDATE dispatch_offers SET expires_at = now() - interval '100 ms'")
    assert await world.offers(rider) == []
    response = await world.accept(rider, offer)
    assert (response.status_code, code(response)) == (409, "OFFER_EXPIRED")
    assert (await world.get(order))["status"] == "READY"


async def test_offer_that_expires_while_waiting_for_the_lock_is_rejected(world):
    """now() is fixed at transaction start, so a naive check would accept this one."""
    order = await world.offered_order()
    rider = world.riders[0]
    [offer] = await world.offers(rider)
    from app.db import transaction
    from app.services.orders import lock_order

    await execute("UPDATE dispatch_offers SET expires_at = now() + interval '500 ms'")
    async with transaction() as session:
        await lock_order(session, UUID(order["id"]))
        attempt = asyncio.create_task(world.accept(rider, offer))
        await asyncio.sleep(0.9)
    assert code(await attempt) == "OFFER_EXPIRED"


async def test_accepts_racing_the_reaper_never_deadlock_or_double_assign(client, settings):
    settings(dispatch_fanout=5)
    world = await World.create(client, riders=10)
    await execute("UPDATE riders SET capacity = 50")
    for _ in range(12):
        await world.offered_order()
    offers = [(r, o) for r in world.riders for o in await world.offers(r)]
    assert len(offers) == 60
    await execute("UPDATE dispatch_offers SET expires_at = clock_timestamp() + interval '150 ms'")

    async def reap():
        for _ in range(30):
            await expire_offers()
            await asyncio.sleep(0.01)

    async def accept(rider, offer, delay):
        await asyncio.sleep(delay)
        return await world.accept(rider, offer)

    *responses, _ = await asyncio.gather(
        *(accept(r, o, i * 0.004) for i, (r, o) in enumerate(offers)), reap()
    )

    assert {code(r) for r in responses} <= {"WON", "ORDER_ALREADY_ASSIGNED", "OFFER_EXPIRED"}
    wins = sum(code(r) == "WON" for r in responses)
    assert wins == await scalar("SELECT count(*) FROM orders WHERE rider_id IS NOT NULL")
    assert wins == await scalar("SELECT sum(active_orders) FROM riders")
    assert (
        await fetch(
            "SELECT order_id FROM dispatch_offers WHERE status = 'ACCEPTED'"
            " GROUP BY 1 HAVING count(*) > 1"
        )
        == []
    )


async def test_database_itself_refuses_a_second_accepted_offer(world):
    await world.offered_order()
    with pytest.raises(IntegrityError, match="uq_one_accepted_offer_per_order"):
        await execute("UPDATE dispatch_offers SET status = 'ACCEPTED'")


async def test_expired_offers_are_reaped_and_redispatched(world):
    order = await world.offered_order()
    await execute("UPDATE dispatch_offers SET expires_at = now() - interval '1 s'")
    assert await expire_offers() == 3
    assert await expire_offers() == 0
    assert await scalar("SELECT payload->>'reason' FROM outbox_events WHERE published_at IS NULL")
    assert await dispatch_order(UUID(order["id"])) == "offered"
    assert await scalar("SELECT max(round) FROM dispatch_offers") == 2


async def test_declining_moves_on_only_when_everyone_has_answered(world):
    order = await world.offered_order()
    pending = "SELECT count(*) FROM outbox_events WHERE published_at IS NULL"
    for left, rider in zip((2, 1, 0), world.riders, strict=True):
        [offer] = await world.offers(rider)
        response = await world.client.post(
            f"/api/riders/{rider['id']}/offers/{offer['offer_id']}/decline", headers=auth(rider)
        )
        assert response.status_code == 204
        assert await scalar(pending) == (0 if left else 1)
    # They all said no, so nobody is asked twice.
    assert await dispatch_order(UUID(order["id"])) == "no_riders"


async def test_duplicate_dispatch_jobs_create_one_round_of_offers(world):
    for rider in world.riders:
        await world.locate(rider)
    order = await world.ready_order()
    results = await asyncio.gather(*(dispatch_order(UUID(order["id"])) for _ in range(10)))
    assert Counter(results) == {"offered": 1, "duplicate": 9}
    assert await scalar("SELECT count(*) FROM dispatch_offers") == 3


async def test_only_available_nearby_riders_are_offered(client):
    world = await World.create(client, riders=5)
    near, far, offline, busy, silent = world.riders
    await world.locate(near)
    await world.locate(far, 0.2)  # about 22 km
    await world.locate(offline)
    await world.locate(busy)
    await world.client.patch(
        f"/api/riders/{offline['id']}/availability", json={"online": False}, headers=auth(offline)
    )
    await world.locate(offline)  # a late GPS ping must not bring the rider back
    await execute("UPDATE riders SET active_orders = capacity WHERE id = :id", id=busy["id"])
    order = await world.ready_order()
    assert await dispatch_order(UUID(order["id"])) == "offered"
    assert [str(r[0]) for r in await fetch("SELECT rider_id FROM dispatch_offers")] == [near["id"]]


async def test_no_riders_schedules_a_later_attempt(world):
    order = await world.ready_order()
    assert await dispatch_order(UUID(order["id"])) == "no_riders"
    assert (
        await scalar(
            "SELECT count(*) FROM outbox_events WHERE available_at > now() + interval '1 s'"
        )
        == 1
    )


async def test_watchdog_rescues_an_order_whose_job_was_lost(world):
    await world.ready_order()
    await execute("DELETE FROM outbox_events")
    assert await rescue_stuck_orders() == 0
    await execute("UPDATE orders SET dispatch_deadline_at = now() - interval '1 s'")
    assert await rescue_stuck_orders() == 1
    assert await rescue_stuck_orders() == 0
    assert await scalar("SELECT payload->>'reason' FROM outbox_events") == "watchdog"


async def test_riders_cannot_act_for_each_other(world):
    await world.offered_order()
    first, second, _ = world.riders
    [offer] = await world.offers(first)
    stolen = await world.client.post(
        f"/api/riders/{first['id']}/offers/{offer['offer_id']}/accept", headers=auth(second)
    )
    assert stolen.status_code == 403
    assert (await world.accept(second, offer)).status_code == 404

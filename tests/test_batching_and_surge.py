from uuid import UUID

import pytest

from app import geo
from app.redis_client import SURGE_KEY, get_redis
from app.services import surge
from app.services.dispatch import dispatch_order
from tests.helpers import auth
from tests.sql import execute, fetch, scalar

HERE = (12.97, 77.59)


def north(km: float) -> geo.Point:
    return (HERE[0] + km / geo.KM_PER_DEGREE, HERE[1])


def test_haversine_matches_a_known_distance():
    paris, london = (48.8566, 2.3522), (51.5074, -0.1278)
    assert geo.haversine_km(paris, london) == pytest.approx(343.5, abs=1)


def test_distance_to_a_route_uses_the_nearest_point_not_the_ends():
    middle = (north(5)[0], HERE[1] + 1 / geo.KM_PER_DEGREE)
    assert geo.distance_to_segment_km(middle, HERE, north(10)) == pytest.approx(0.974, abs=0.01)
    assert geo.distance_to_segment_km(north(12), HERE, north(10)) == pytest.approx(2, abs=0.01)
    assert geo.distance_to_segment_km(north(3), HERE, HERE) == pytest.approx(3, abs=0.01)


@pytest.mark.parametrize(
    "pickup,dropoff,fits",
    [
        (north(1.9), north(50), True),  # pickup near the start
        (north(50), north(11.9), True),  # drop-off near the end
        (north(-2.1), north(50), False),
        (north(50), None, False),
    ],
)
def test_batching_needs_one_end_within_two_km(pickup, dropoff, fits):
    assert geo.fits_route(pickup, dropoff, [HERE, north(10)]) is fits


def test_eta_uses_live_speed_within_limits():
    assert geo.estimate([HERE, north(25)], None).seconds == pytest.approx(3600, abs=5)
    assert geo.estimate([HERE, north(25)], 50).seconds == pytest.approx(1800, abs=5)
    assert geo.estimate([HERE, north(8)], 0.0).speed_kmh == geo.CITY_SPEED_KMH
    assert geo.estimate([HERE, north(8)], 1).speed_kmh == geo.MIN_SPEED_KMH  # waiting at a light


@pytest.mark.parametrize(
    "ready,online,expected", [(0, 0, 1), (3, 10, 1), (15, 10, 1.5), (50, 10, 2), (2, 0, 2)]
)
def test_surge_is_demand_over_supply_within_bounds(ready, online, expected):
    assert surge.multiplier(ready, online) == expected


def test_radius_widens_with_rounds_and_surge():
    assert [surge.search_radius_km(n, 1.0) for n in range(4)] == [3, 6, 10, 10]
    assert [surge.search_radius_km(0, s) for s in (1.0, 1.2, 1.5, 2.0)] == [3, 6, 10, 10]


async def test_surge_is_measured_and_stamped_on_new_orders(world):
    await world.locate(world.riders[0])
    for _ in range(2):
        await world.ready_order()
    await surge.refresh_surge()
    order = await world.place()
    assert order["surge_multiplier"] == 2.0
    assert order["total"] == world.menu[0]["price"]  # surge never changes what is charged


async def test_surge_reaches_riders_further_out(world):
    await world.locate(world.riders[0], 5 / geo.KM_PER_DEGREE)
    order = await world.ready_order()
    assert await dispatch_order(UUID(order["id"])) == "no_riders"
    await get_redis().set(SURGE_KEY, 1.2)
    order = await world.ready_order()
    assert await dispatch_order(UUID(order["id"])) == "offered"


async def _busy_rider(world) -> tuple[dict, dict]:
    """A rider carrying one order from the test kitchen to a customer 1 km away."""
    rider = world.riders[0]
    await world.locate(rider)
    first = await world.ready_order()
    await dispatch_order(UUID(first["id"]))
    [offer] = await world.offers(rider)
    assert offer["is_batched"] is False
    accepted = (await world.accept(rider, offer)).json()
    assert (accepted["is_batched"], accepted["batch_order_id"]) == (False, None)
    return rider, first


async def test_second_order_on_the_way_is_batched(world):
    rider, first = await _busy_rider(world)
    second = await world.ready_order()  # same kitchen
    assert await dispatch_order(UUID(second["id"])) == "offered"
    [offer] = await world.offers(rider)
    assert (offer["is_batched"], offer["batch_order_id"]) == (True, first["id"])
    accepted = (await world.accept(rider, offer)).json()
    assert (accepted["is_batched"], accepted["batch_order_id"]) == (True, first["id"])
    kinds = await fetch("SELECT type FROM order_events WHERE order_id = :id", id=second["id"])
    assert "BATCH_ASSIGNED" in [k[0] for k in kinds]
    overview = await world.client.get("/api/ops/overview", headers=auth(world.admin))
    pin = next(r for r in overview.json()["riders"] if r["id"] == rider["id"])
    assert (pin["is_batched"], pin["active_orders"]) == (True, 2)


async def test_second_order_off_the_route_goes_to_nobody_busy(world):
    await _busy_rider(world)
    # Move the first trip across town, so the test kitchen is no longer on its way.
    far = next(r for r in world.actors["restaurants"] if "Koramangala" in r["name"])
    await execute(
        "UPDATE orders SET restaurant_id = :r, delivery_lat = 12.90, delivery_lng = 77.65",
        r=far["id"],
    )
    second = await world.ready_order()
    assert await dispatch_order(UUID(second["id"])) == "no_riders"


async def test_a_rider_with_two_orders_is_not_offered_a_third(world):
    rider, _ = await _busy_rider(world)
    await execute("UPDATE riders SET capacity = 5")
    second = await world.ready_order()
    await dispatch_order(UUID(second["id"]))
    [offer] = await world.offers(rider)
    await world.accept(rider, offer)
    third = await world.ready_order()
    assert await dispatch_order(UUID(third["id"])) == "no_riders"
    assert await scalar("SELECT max(active_orders) FROM riders") == 2

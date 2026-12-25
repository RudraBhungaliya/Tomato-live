from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from app.db import read_session
from app.models import Order
from app.services import overview
from app.services.dispatch import dispatch_order, expire_offers
from app.services.events import events_after
from app.services.support import classify_delay_reason, get_dispatch_history
from app.state_machine import Role
from tests.helpers import auth
from tests.sql import execute, scalar


@pytest.fixture(autouse=True)
def no_cache(monkeypatch):
    monkeypatch.setattr(overview, "LIVE_TTL", 0)
    monkeypatch.setattr(overview, "STATS_TTL", 0)


async def snapshot(world) -> dict:
    response = await world.client.get("/api/ops/overview", headers=auth(world.admin))
    assert response.status_code == 200, response.text
    return response.json()


async def test_only_admins_see_the_overview(world):
    for actor in (world.customer, world.restaurant, world.riders[0]):
        response = await world.client.get("/api/ops/overview", headers=auth(actor))
        assert response.status_code == 403
    assert (await world.client.get("/api/ops/overview")).status_code == 401


async def test_empty_system_has_an_overview(world):
    body = await snapshot(world)
    assert (body["orders"], body["events"], body["online_riders"]) == ([], [], 0)
    assert body["stats"]["dispatch_p95_ms"] is None
    assert {r["status"] for r in body["riders"]} == {"OFFLINE"}


async def test_overview_follows_an_order(world):
    first, second, silent = world.riders
    await world.locate(first)
    await world.locate(second)
    order = await world.ready_order()
    assert await dispatch_order(UUID(order["id"])) == "offered"
    body = await snapshot(world)
    assert body["orders_by_status"] == {"READY": 1}
    assert {o["rider_id"] for o in body["offers"]} == {first["id"], second["id"]}

    [offer] = await world.offers(first)
    await world.accept(first, offer)
    body = await snapshot(world)
    riders = {r["id"]: r for r in body["riders"]}
    assert riders[first["id"]]["status"] == "ON_DELIVERY"
    assert riders[first["id"]]["lat"] == pytest.approx(world.detail["lat"] + 0.001, abs=1e-4)
    assert riders[second["id"]]["status"] == "FREE"
    assert riders[silent["id"]]["status"] == "OFFLINE"
    assert body["orders"][0]["rider_id"] == first["id"]
    assert body["events"][0]["type"] == "OFFER_ACCEPTED"
    assert body["events"][0]["order_id"] == order["id"]
    assert body["stats"]["losing_offers_24h"] == 1
    assert body["stats"]["double_assignments_24h"] == 0
    assert body["offers"] == []

    for status in ("PICKED_UP", "DELIVERED"):
        await world.set_status(order, status, first)
    body = await snapshot(world)
    assert (body["active_orders"], body["stats"]["delivered_24h"]) == (0, 1)


async def test_ops_stream_pushes_only_to_admins(world):
    for actor, status in ((world.customer, 403), (world.riders[0], 403)):
        response = await world.client.get("/api/ops/stream", headers=auth(actor))
        assert response.status_code == status


async def test_demo_payment_goes_through_the_real_webhook_path(world):
    order = await world.place()
    url = f"/api/eval/orders/{order['id']}/pay"
    assert (await world.client.post(url)).json()["result"] == "applied"
    assert (await world.get(order))["payment_status"] == "PAID"
    assert (await world.client.post(url)).json()["result"] == "ignored"


async def test_race_demo_has_one_winner_and_cleans_up(world):
    for _ in range(3):  # the riders must be free again for the next click
        body = (await world.client.post("/api/eval/race")).json()
        assert (body["winners"], body["blocked"]) == (1, 19)
        assert body["accepted_rows_in_database"] == 1
        assert {r["code"] for r in body["racers"]} == {"ACCEPTED", "ORDER_ALREADY_ASSIGNED"}
    assert await scalar("SELECT sum(active_orders) FROM riders") == 0
    assert (await snapshot(world))["stats"]["double_assignments_24h"] == 0


async def test_ending_offers_early_gives_409_and_a_new_round(world):
    order = await world.offered_order()
    rider = world.riders[0]
    [offer] = await world.offers(rider)
    response = await world.client.post(f"/api/eval/orders/{order['id']}/expire-offers")
    assert response.json() == {"expired": 3}
    late = await world.accept(rider, offer)
    assert (late.status_code, late.json()["error"]["code"]) == (409, "OFFER_EXPIRED")
    assert await expire_offers() == 3
    assert await dispatch_order(UUID(order["id"])) == "offered"


async def test_support_names_the_reason_for_a_delay(world):
    async def ask(order, question="Why is it late?"):
        response = await world.client.post(
            "/api/support/ask",
            json={"order_id": order["id"], "question": question},
            headers=auth(world.customer),
        )
        return response.json()

    order = await world.place()
    assert (await ask(order))["delay_reason"] == "PAYMENT_PENDING"
    await world.webhook(world.payment(order))
    await world.set_status(order, "ACCEPTED")
    on_time = await ask(order)
    assert on_time["delay_reason"] == "ON_TIME"
    assert "Nothing in its record shows a delay" in on_time["answer"]

    ready = await world.ready_order()
    assert (await ask(ready))["delay_reason"] == "ON_TIME"
    await dispatch_order(UUID(ready["id"]))
    stuck = await ask(ready)
    assert stuck["delay_reason"] == "NO_RIDER_AVAILABLE"
    assert stuck["tools_used"] == [
        "get_order_snapshot",
        "get_dispatch_history",
        "classify_delay_reason",
    ]
    assert stuck["facts_snapshot"]["get_dispatch_history"]["search_rounds"] == 1

    offered = await world.offered_order()
    waiting = await ask(offered)
    assert waiting["delay_reason"] == "WAITING_FOR_ACCEPTANCE"
    assert waiting["facts_snapshot"]["get_dispatch_history"]["offers_open"] == 3
    # Customers must not learn which riders were asked.
    assert not any(r["id"] in str(waiting) or r["name"] in str(waiting) for r in world.riders)

    rider = world.riders[0]
    offer = next(o for o in await world.offers(rider) if o["order_id"] == offered["id"])
    await world.accept(rider, offer)
    moving = await ask(offered, "Where is my order?")
    assert moving["delay_reason"] == "ON_TIME"
    assert moving["facts_snapshot"]["get_order_snapshot"]["eta"]["eta_seconds"] > 0
    await execute("UPDATE orders SET assigned_at = now() - interval '1 hour'")
    assert (await ask(offered))["delay_reason"] == "IN_TRANSIT_DELAY"


@pytest.mark.parametrize("status,minutes", [("ACCEPTED", 25), ("PLACED", 25)])
async def test_slow_kitchens_are_named(world, status, minutes):
    order = await world.place()
    await world.webhook(world.payment(order))
    if status == "ACCEPTED":
        await world.set_status(order, "ACCEPTED")
    later = datetime.now(UTC) + timedelta(minutes=minutes)
    async with read_session() as session:
        row = await session.get(Order, UUID(order["id"]))
        log = await events_after(session, row, 0, Role.ADMIN)
    history = get_dispatch_history(row, log)
    assert classify_delay_reason(row, history, log, later) == "PREP_TIME_EXCEEDED"

import asyncio

import pytest
from sqlalchemy.exc import DBAPIError

from app.errors import AppError
from app.state_machine import TERMINAL, TRANSITIONS, OrderStatus, Role, check_transition
from tests.helpers import auth
from tests.sql import execute, scalar

EVERY_PAIR = [(a, b) for a in OrderStatus for b in OrderStatus]


@pytest.mark.parametrize("current,target", EVERY_PAIR)
def test_only_listed_transitions_are_possible(current, target):
    allowed = TRANSITIONS[current].get(target, frozenset())
    for role in Role:
        if role in allowed:
            check_transition(current, target, role)
        else:
            with pytest.raises(AppError) as error:
                check_transition(current, target, role)
            assert error.value.status == (403 if allowed else 409)


def test_terminal_states_have_no_exits():
    assert {s for s in OrderStatus if not TRANSITIONS[s]} == TERMINAL


async def test_full_lifecycle(world):
    order = await world.offered_order()
    rider = world.riders[0]
    accepted = await world.accept(rider, (await world.offers(rider))[0])
    assert accepted.json()["status"] == "READY"
    assert accepted.json()["rider_id"] == rider["id"]
    for status in ("PICKED_UP", "DELIVERED"):
        response = await world.set_status(order, status, rider)
        assert (response.status_code, response.json()["status"]) == (200, status)
    assert await scalar("SELECT sum(active_orders) FROM riders") == 0

    timeline = await world.client.get(
        f"/api/orders/{order['id']}/timeline", headers=auth(world.admin)
    )
    assert [e["type"] for e in timeline.json()] == [
        "ORDER_PLACED",
        "PAYMENT_SUCCEEDED",
        "ORDER_ACCEPTED",
        "ORDER_READY",
        "OFFER_SENT",
        "OFFER_ACCEPTED",
        "ORDER_PICKED_UP",
        "ORDER_DELIVERED",
    ]


async def test_invalid_transition_is_409_in_the_standard_error_shape(world):
    order = await world.place()
    response = await world.set_status(order, "READY")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "INVALID_TRANSITION"
    assert error["request_id"] == response.headers["x-request-id"]
    assert set(error) == {"code", "message", "details", "request_id"}


async def test_kitchen_cannot_accept_an_unpaid_order(world):
    order = await world.place()
    response = await world.set_status(order, "ACCEPTED")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "PAYMENT_REQUIRED")
    await world.webhook(world.payment(order))
    assert (await world.set_status(order, "ACCEPTED")).status_code == 200


async def test_order_cannot_be_picked_up_without_a_rider(world):
    order = await world.ready_order()
    response = await world.set_status(order, "PICKED_UP", world.admin)
    assert (response.status_code, response.json()["error"]["code"]) == (409, "NO_RIDER_ASSIGNED")


async def test_preparing_is_an_optional_step(world):
    order = await world.place()
    await world.webhook(world.payment(order))
    for status in ("ACCEPTED", "PREPARING", "READY"):
        assert (await world.set_status(order, status)).json()["status"] == status


async def test_other_users_cannot_see_or_change_an_order(world):
    order = await world.place()
    stranger = await world.client.post(
        "/api/auth/register",
        json={"email": "eve@example.com", "password": "password1", "name": "Eve"},
    )
    headers = {"Authorization": f"Bearer {stranger.json()['access_token']}"}
    for method, path in (
        ("GET", ""),
        ("GET", "/timeline"),
        ("GET", "/events"),
        ("POST", "/cancel"),
    ):
        response = await world.client.request(
            method, f"/api/orders/{order['id']}{path}", headers=headers
        )
        assert response.status_code == 403, path
    assert (await world.client.get("/api/orders", headers=headers)).json() == []
    assert (await world.set_status(order, "CANCELLED", world.riders[0])).status_code == 403


async def test_cancelling_a_dispatched_order_releases_the_rider_and_flags_a_refund(world):
    order = await world.offered_order()
    rider = world.riders[0]
    await world.accept(rider, (await world.offers(rider))[0])
    response = await world.client.post(
        f"/api/orders/{order['id']}/cancel",
        json={"reason": "Kitchen fire"},
        headers=auth(world.admin),
    )
    assert response.json()["status"] == "CANCELLED"
    assert response.json()["payment_status"] == "REFUND_DUE"
    assert await scalar("SELECT sum(active_orders) FROM riders") == 0


async def test_audit_log_is_append_only(world):
    await world.place()
    for sql in ("UPDATE order_events SET type = 'X'", "DELETE FROM order_events"):
        with pytest.raises(DBAPIError, match="append-only"):
            await execute(sql)


async def test_cancelling_withdraws_open_offers(world):
    order = await world.offered_order()
    rider = world.riders[0]
    [offer] = await world.offers(rider)
    await world.client.post(f"/api/orders/{order['id']}/cancel", headers=auth(world.restaurant))
    assert await world.offers(rider) == []
    response = await world.accept(rider, offer)
    assert (response.status_code, response.json()["error"]["code"]) == (409, "ORDER_CANCELLED")


async def test_order_total_comes_from_the_menu(world):
    order = await world.place(
        items=[
            {"menu_item_id": world.menu[0]["id"], "quantity": 2},
            {"menu_item_id": world.menu[1]["id"], "quantity": 1},
            {"menu_item_id": world.menu[0]["id"], "quantity": 1},
        ]
    )
    assert order["total"] == 3 * world.menu[0]["price"] + world.menu[1]["price"]
    assert (order["status"], len(order["items"])) == ("PLACED", 2)


class TestIdempotency:
    async def post(self, world, key, quantity=1):
        return await world.client.post(
            "/api/orders",
            json=world.order_body(quantity),
            headers={**auth(world.customer), "Idempotency-Key": key},
        )

    async def test_replay_returns_the_original_order(self, world):
        first, second = await self.post(world, "k1"), await self.post(world, "k1")
        assert first.json()["id"] == second.json()["id"]
        assert "idempotent-replayed" not in first.headers
        assert second.headers["idempotent-replayed"] == "true"

    async def test_same_key_with_another_body_is_rejected(self, world):
        await self.post(world, "k1")
        response = await self.post(world, "k1", quantity=2)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"

    async def test_concurrent_duplicates_create_one_order(self, world):
        responses = await asyncio.gather(*(self.post(world, "k1") for _ in range(20)))
        assert {r.status_code for r in responses} == {201}
        assert len({r.json()["id"] for r in responses}) == 1
        assert await scalar("SELECT count(*) FROM orders") == 1
        assert await scalar("SELECT count(*) FROM order_events") == 1

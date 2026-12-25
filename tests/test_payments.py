import asyncio
import json
import time
from uuid import uuid4

import pytest

from tests.helpers import auth
from tests.sql import scalar


async def test_valid_payment_confirms_the_order(world):
    order = await world.place()
    response = await world.webhook(world.payment(order))
    assert (response.status_code, response.json()["result"]) == (200, "applied")
    paid = await world.get(order)
    assert (paid["status"], paid["payment_status"]) == ("CONFIRMED", "PAID")


async def test_forged_signature_is_rejected(world):
    order = await world.place()
    response = await world.webhook(world.payment(order), secret="whsec_wrong")
    assert (response.status_code, response.json()["error"]["code"]) == (401, "INVALID_SIGNATURE")
    assert (await world.get(order))["status"] == "PENDING_PAYMENT"


async def test_tampered_body_is_rejected(world):
    order = await world.place()
    payload = world.payment(order)
    tampered = json.dumps({**payload, "id": "evt_other"}).encode()
    assert (await world.webhook(payload, body=tampered)).status_code == 401


@pytest.mark.parametrize("skew", [-301, 301])
async def test_stale_or_future_timestamp_is_rejected(world, skew):
    order = await world.place()
    response = await world.webhook(world.payment(order), timestamp=int(time.time()) + skew)
    assert (response.status_code, response.json()["error"]["code"]) == (401, "STALE_SIGNATURE")


@pytest.mark.parametrize("header", [None, "", "garbage", "t=abc,v1=00", "t=1,t=2,v1=00", "v1=é"])
async def test_malformed_signature_header_is_401_not_500(world, header):
    headers = {} if header is None else {"X-Webhook-Signature": header.encode("latin-1")}
    response = await world.client.post("/api/payments/webhook", content=b"{}", headers=headers)
    assert response.status_code == 401


async def test_replayed_event_is_applied_once(world):
    order = await world.place()
    event = world.payment(order)
    responses = await asyncio.gather(*(world.webhook(event) for _ in range(10)))
    assert sorted(r.json()["result"] for r in responses) == ["applied"] + ["duplicate"] * 9
    assert await scalar("SELECT count(*) FROM payment_events") == 1
    assert await scalar("SELECT count(*) FROM order_events WHERE type = 'ORDER_CONFIRMED'") == 1


async def test_second_event_for_a_paid_order_changes_nothing(world):
    order = await world.place()
    await world.webhook(world.payment(order))
    assert (await world.webhook(world.payment(order))).json()["result"] == "ignored"
    late_failure = {**world.payment(order), "type": "payment.failed"}
    assert (await world.webhook(late_failure)).json()["result"] == "ignored"
    assert (await world.get(order))["payment_status"] == "PAID"


@pytest.mark.parametrize("data", [{"amount": 1}, {"currency": "USD"}])
async def test_wrong_amount_or_currency_does_not_confirm(world, data):
    order = await world.place()
    response = await world.webhook(world.payment(order, **data))
    assert response.json()["result"] == "amount_mismatch"
    assert (await world.get(order))["status"] == "PENDING_PAYMENT"


async def test_failed_payment_can_be_retried(world):
    order = await world.place()
    failed = {**world.payment(order), "type": "payment.failed"}
    assert (await world.webhook(failed)).json()["result"] == "failed"
    assert (await world.get(order))["payment_status"] == "FAILED"
    assert (await world.webhook(world.payment(order))).json()["result"] == "applied"


async def test_payment_after_cancellation_is_flagged_for_refund(world):
    order = await world.place()
    await world.client.post(f"/api/orders/{order['id']}/cancel", headers=auth(world.customer))
    assert (await world.webhook(world.payment(order))).json()["result"] == "refund_due"
    after = await world.get(order)
    assert (after["status"], after["payment_status"]) == ("CANCELLED", "REFUND_DUE")


async def test_unknown_order_is_404_and_not_recorded(world):
    response = await world.webhook(world.payment({"id": str(uuid4()), "total": 100}))
    assert response.status_code == 404
    assert await scalar("SELECT count(*) FROM payment_events") == 0


async def test_signed_but_invalid_payload_is_422(world):
    response = await world.webhook({"id": "evt_1", "type": "nope"})
    assert (response.status_code, response.json()["error"]["code"]) == (422, "VALIDATION_ERROR")

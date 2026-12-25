"""Test actors with ready-made tokens. Only mounted when EVAL_ENABLED=true."""

import time
from uuid import UUID, uuid4

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, update

from app.db import read_session, transaction
from app.errors import not_found
from app.models import DispatchOffer, Order
from app.schemas import PaymentData, PaymentWebhook, RestaurantDetail, WebhookResult
from app.security import sign_webhook, verify_webhook
from app.services.orders import lock_order
from app.services.payments import process_payment
from app.services.race import RaceResult, run_race
from app.services.seed import eval_actors

router = APIRouter(prefix="/api/eval", tags=["evaluation"])


class Actor(BaseModel):
    id: UUID
    name: str
    role: str
    token: str


class RestaurantActor(Actor):
    restaurant_id: UUID


class Actors(BaseModel):
    customer: Actor
    restaurant: RestaurantActor
    admin: Actor
    riders: list[Actor]
    restaurant_detail: RestaurantDetail
    restaurants: list[RestaurantDetail]


@router.get("/actors")
@router.post("/actors", include_in_schema=False)
async def actors(riders: int = Query(5, ge=1, le=500)) -> Actors:
    """Idempotent: the same accounts are returned every time."""
    return Actors.model_validate(await eval_actors(riders), from_attributes=True)


@router.post("/orders/{order_id}/pay")
async def pay(order_id: UUID) -> WebhookResult:
    """Play the payment provider: sign a real webhook body and put it through verification.

    Signing happens here because the secret must never reach a browser.
    """
    async with read_session() as session:
        order = await session.get(Order, order_id)
    if order is None:
        raise not_found("Order")
    event = PaymentWebhook(
        id=f"evt_demo_{uuid4().hex}",
        type="payment.succeeded",
        data=PaymentData(order_id=order.id, amount=order.total, currency=order.currency),
    )
    raw = event.model_dump_json().encode()
    verify_webhook(raw, sign_webhook(raw, int(time.time())))
    return WebhookResult(result=await process_payment(event, event.model_dump(mode="json")))


@router.post("/orders/{order_id}/expire-offers")
async def expire_offers_now(order_id: UUID) -> dict[str, int]:
    """Skip the 30 second wait: end this order's open offers so the next round starts."""
    async with transaction() as session:
        await lock_order(session, order_id)
        result = await session.execute(
            update(DispatchOffer)
            .where(DispatchOffer.order_id == order_id, DispatchOffer.status == "PENDING")
            .values(expires_at=func.clock_timestamp())
        )
    return {"expired": result.rowcount}


@router.post("/race")
async def race(riders: int = Query(20, ge=2, le=25)) -> RaceResult:
    """Offer one order to many riders and let all of them accept at the same moment."""
    return await run_race(riders)
